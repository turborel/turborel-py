"""Connecting as settings say, to one of several servers [CLIENT Several servers].

Each host is tried in the order given, or in an order drawn at random
for each connection with `load_balance=random`, and each address a
host's name resolves to in turn, every step within the connect timeout.
A server reached, logged in to and of the role the settings ask is
kept; another is left and the next tried. With none kept, the failure
says why each was not. A round that kept none, one host refusing as its
database is opened again (SQLSTATE 08T02), is made again after a wait,
each twice the one before, at least as long as the round took and at
least a millisecond, while the wait ends within the connect timeout
from the first round.
[CLIENT TLS by mode] says how each uses TLS.
"""

from __future__ import annotations

import secrets
import socket
import ssl
import time
from enum import Enum
from typing import TYPE_CHECKING, Final, TypeVar

from turborel._auth.mechanisms import (
    Certificate,
    ChannelBinding,
    Mechanism,
    Scram,
    Trust,
)
from turborel._client.connect import in_the_clear, logged_in
from turborel._errors import (
    CONNECTION_FAILURE_SQLCODE,
    Error,
    OperationalError,
    connection_failure,
)
from turborel._session.capabilities import APPLICATION, Offer
from turborel._settings.options import invalid
from turborel._settings.values import LoadBalance, TargetRole, TlsMode
from turborel._tls.contexts import (
    channel,
    present,
    present_held,
    roots,
    secure,
    tuned,
    untrusted,
)
from turborel._transport.stream import Stream
from turborel._transport.target import Local, Tcp, Tls, open_target, tcp_to
from turborel._transport.timeouts import Timeouts, io_failed

if TYPE_CHECKING:
    from turborel._auth.mechanisms import TlsChannel
    from turborel._client.connection import Connection
    from turborel._settings.settings import Host, Settings, TlsFiles
    from turborel._transport.target import Target

MULTIPLIER: Final = 6_364_136_223_846_793_005
"""The multiplier of the generator that orders hosts at random (Knuth's MMIX)."""
INCREMENT: Final = 1_442_695_040_888_963_407
"""Its increment (MMIX's)."""
DRAW_SHIFT: Final = 33
"""The high bits of its state taken for each draw, the low ones being weakest."""
_U64: Final = (1 << 64) - 1
SENT_ON: Final = "08T03"
"""SQLSTATE 08T03: sent on to the node that writes the range named."""
NO_RANGE_ASKED: Final = "08T04"
"""SQLSTATE 08T04: refused, as the range keeps bounds and `range` was not asked."""
SENDS: Final = 3
"""The most times in a row a connection is sent on (Turborel's RULES.md D3610)."""
_U16: Final = 0xFFFF
NOT_TO_RETRY: Final = "08T01"
"""SQLSTATE 08T01: a connection refused that is not to be retried."""
REOPENING: Final = "08T02"
"""SQLSTATE 08T02: a login refused while the database is opened again in
place, or while a replica's database made anew, or whose log was lost,
awaits its group's state; it passes once the database is open."""
LEAST_PAUSE: Final = 0.001
"""The shortest wait, in seconds, before a round is made again (RULES.md D3530)."""
INVALID_AUTHORIZATION: Final = "28000"
"""SQLSTATE 28000: credentials refused, or a channel binding that cannot be made."""
ROLE_QUERY: Final = "SELECT ROLE FROM INFORMATION_SCHEMA.REPLICAS WHERE IS_SELF = 'YES'"
"""The query of a server's own role in its group."""
SERVER_READ_ONLY: Final = "SERVER_READ_ONLY"
"""The session status of whether the server takes no changes."""
_NO_SUCH_TABLE_CLASSES: Final = ("2A", "42")
"""A missing REPLICAS view's classes: 42000, or 2A000 of an older server."""

_T = TypeVar("_T")


def shuffle(items: list[_T], seed: int) -> None:
    """`items` in an order drawn from `seed`, Fisher and Yates's way."""
    state = seed & _U64
    for i in range(len(items) - 1, 0, -1):
        state = (state * MULTIPLIER + INCREMENT) & _U64
        drawn = (state >> DRAW_SHIFT) % (i + 1)
        items[i], items[drawn] = items[drawn], items[i]


def seed() -> int:
    """A seed of the system's randomness."""
    return secrets.randbits(64)


class Role(Enum):
    """What a server is, to a connection's session."""

    READ_WRITE = "read-write"
    READ_ONLY = "read-only"
    UNKNOWN = "of a role this session cannot see"
    """A replica whose role the session cannot see."""


def role_of(rows: list[tuple[object, ...]] | None, failure: Error | None) -> Role:
    """The role the answer to `ROLE_QUERY` shows: its rows, or its failure.

    Raises:
        Error: Its failure, unless of a server alone, which has no REPLICAS.
    """
    if failure is not None:
        if failure.sqlstate.startswith(_NO_SUCH_TABLE_CLASSES):
            return Role.READ_WRITE
        raise failure
    if not rows:
        return Role.UNKNOWN
    shown = rows[0][0] if rows[0] else None
    return Role.READ_WRITE if str(shown).rstrip() == "PRIMARY" else Role.READ_ONLY


def role(connection: Connection) -> Role:
    """The role of `connection`'s server, as its session sees it.

    As SERVER_READ_ONLY last told it; else asked by a statement that is
    its own transaction, so it leaves none open.

    Raises:
        Error: The connection's; the query's, but of a server alone.
    """
    told = connection.setting(SERVER_READ_ONLY)
    if told is not None:
        return Role.READ_ONLY if told == "YES" else Role.READ_WRITE
    autocommit = connection.autocommit
    connection.autocommit = True
    try:
        outcome = connection.query(ROLE_QUERY)
    except Error as e:
        return role_of(None, e)
    finally:
        connection.autocommit = autocommit
    return role_of(getattr(outcome, "rows", []), None)


def context(mode: TlsMode, tls: TlsFiles) -> ssl.SSLContext | None:
    """The client's TLS of `mode`, of what `tls` names; none of `disable`.

    `prefer` and `require` check that the server holds the key of the
    certificate it presents but not who signed it; `verify-ca` checks it
    against the authorities trusted, not its name; `verify-full` both.

    Raises:
        OperationalError: SQLSTATE 08006, if a file cannot be read, a
            certificate is named without its key, or `verify-ca` or
            `verify-full` is asked with no authority trusted.
    """
    if mode is TlsMode.DISABLE:
        return None
    if mode.verifies():
        if tls.roots is None and not tls.system_roots:
            raise untrusted(mode.value)
        made = roots(tls.roots, platform=tls.system_roots)
        made.check_hostname = mode is TlsMode.VERIFY_FULL
    else:
        made = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        made.check_hostname = False
        made.verify_mode = ssl.CERT_NONE
    tuned(made, tls.least_version, tls.key_exchange)
    if tls.held_chain is not None and tls.held_key is not None:
        present_held(made, tls.held_chain, tls.held_key)
    elif tls.certificate is not None:
        if tls.key is None:
            msg = "a client certificate is presented with its key, and none is named"
            raise connection_failure(msg)
        present(made, tls.certificate, tls.key)
    return made


def targets_of(
    host: Host, server_name: str | None, tls: ssl.SSLContext | None
) -> list[tuple[str, Target | Error]]:
    """The targets of `host`, named: its local socket, or each address of its name."""
    if isinstance(host, Local):
        return [(host.path, host)]
    try:
        found = socket.getaddrinfo(host.host, host.port, type=socket.SOCK_STREAM)
    except OSError as e:
        return [(f"{host.host}:{host.port}", io_failed("resolve the name", e))]
    named: list[tuple[str, Target | Error]] = []
    for _, _, _, _, address in found:
        ip = str(address[0])
        shown = f"[{ip}]:{host.port}" if ":" in ip else f"{ip}:{host.port}"
        at = f"{host.host} ({shown})"
        target: Target = (
            Tcp(ip, host.port)
            if tls is None
            else Tls(ip, tls, host.port, server_name or host.host)
        )
        named.append((at, target))
    return named


def mechanism_of(settings: Settings, host: Host, target: Target) -> Mechanism:
    password = settings.password_for(host)
    over_tls = isinstance(target, Tls)
    mechanism: Mechanism
    if password is not None:
        binding = settings.binding_for(binds=True, over_tls=over_tls)
        mechanism = Scram(password, channel_binding=binding, cache=settings.key_cache)
    elif settings.tls.certificate is not None or settings.tls.held_chain is not None:
        mechanism = Certificate()
    else:
        mechanism = Trust()
    binds = isinstance(mechanism, Scram) and over_tls
    if settings.channel_binding is ChannelBinding.REQUIRE and not binds:
        msg = "channel binding is required: SCRAM over TLS alone binds one"
        raise OperationalError(
            msg, sqlcode=CONNECTION_FAILURE_SQLCODE, sqlstate=INVALID_AUTHORIZATION
        )
    return mechanism


def _opened(
    settings: Settings, target: Target, within: float | None
) -> tuple[Target, Stream, TlsChannel | None]:
    """The stream to `target`; under `prefer`, over plain TCP if TLS cannot be begun."""
    if settings.tls_mode is TlsMode.PREFER and isinstance(target, Tls):
        tcp = tcp_to(target.host, target.port, within)
        try:
            secured = secure(tcp, target.server_name or target.host, target.context)
        except OperationalError:
            plain = Tcp(target.host, target.port)
            stream, _ = open_target(plain, within)
            return plain, stream, None
        return target, Stream(secured.socket), channel(secured.socket)
    stream, bound = open_target(target, within)
    return target, stream, bound


def offer_of(settings: Settings) -> Offer:
    """What a connection by `settings` asks for: its database, role and name."""
    offer = Offer(database=settings.database, role=settings.role)
    if settings.application_name is not None:
        offer = offer.attribute(APPLICATION, settings.application_name)
    if settings.range is not None:
        offer = offer.ranged(settings.range)
    return offer


def _attempt(settings: Settings, host: Host, target: Target) -> Connection:
    timeouts = Timeouts(connect=settings.connect_timeout, read=None)
    target, stream, bound = _opened(settings, target, timeouts.connect)
    try:
        mechanism = mechanism_of(settings, host, target)
        if isinstance(target, Tcp):
            in_the_clear(mechanism)
    except Error:
        stream.close()
        raise
    connection = logged_in(
        target,
        (stream, bound),
        (settings.user, mechanism),
        timeouts,
        offer_of(settings),
    )
    _of_role(settings, connection)
    return connection


def _of_role(settings: Settings, connection: Connection) -> None:
    """Refuse `connection`, ended, if its server is not of the role asked (08001)."""
    if settings.target is TargetRole.ANY:
        return
    wanted = (
        Role.READ_WRITE if settings.target is TargetRole.READ_WRITE else Role.READ_ONLY
    )
    try:
        found = role(connection)
    except Error:
        connection.close()
        raise
    if found is not wanted:
        connection.close()
        msg = f"the server is {found.value}, and {wanted.value} is asked"
        raise invalid(msg)


def none_kept(tried: list[tuple[str, Error]]) -> Error:
    """The failure of a connection none of `tried` gave."""
    if len(tried) == 1:
        return tried[0][1]
    refused = bool(tried) and tried[-1][1].sqlstate.startswith("28")
    reasons = "; ".join(f"{at}: {e.message}" for at, e in tried)
    message = f"no server was kept: {reasons}" if tried else "no server is named"
    state = INVALID_AUTHORIZATION if refused else "08001"
    return OperationalError(message, sqlcode=CONNECTION_FAILURE_SQLCODE, sqlstate=state)


def connect(settings: Settings) -> Connection:
    """A connection to the first server the settings let keep.

    A round of the hosts that kept none, one refusing as its database is
    opened again (08T02), is made again after a wait while the connect
    timeout allows, as `again` says.

    Raises:
        Error: As `Settings.connect` raises.
    """
    # Attributes past their bounds, as a name too long, refused before any
    # connection is made (RULES.md D3532).
    offer_of(settings).bounded()
    # The finest clock, so a round's time is measured as it took, not as
    # none, as Windows' monotonic clock would; `pause` keeps a floor too.
    began = time.perf_counter()
    wait = 0.0
    shunned: set[Host] = set()
    while True:
        start = time.perf_counter()
        kept = _round(settings, shunned)
        if not isinstance(kept, list):
            return kept
        wait = pause(wait, time.perf_counter() - start)
        if not again(kept, time.perf_counter() - began, wait, settings.connect_timeout):
            raise none_kept(kept)
        time.sleep(wait)


def round_hosts(settings: Settings, shunned: set[Host]) -> list[Host]:
    """The hosts of a round, in its order, but those `shunned` (08T04)."""
    hosts = [h for h in settings.hosts if h not in shunned]
    if settings.load_balance is LoadBalance.RANDOM:
        shuffle(hosts, seed())
    return hosts


def round_tls(settings: Settings, hosts: list[Host]) -> ssl.SSLContext | None:
    """The TLS of a round, if a host over TCP or a range is named.

    A local socket or named pipe uses no TLS, so TLS is made, and a mode it
    cannot make refused, only where a host over TCP is named, or a range,
    whose writer is reached over TCP.
    """
    over_tcp = any(not isinstance(h, Local) for h in hosts)
    if not over_tcp and settings.range is None:
        return None
    return context(settings.tls_mode, settings.tls)


def sent_on(failure: Error) -> Tcp | None:
    """The node a refusal of 08T03 sends the connection on to, if it names one.

    Its detail is the host and port of the node that writes the range, an
    IPv6 address in brackets (Turborel's RULES.md D3610); an address of no
    port or no host is none.
    """
    if failure.sqlstate != SENT_ON:
        return None
    told = failure.diagnostics
    address = None if told is None else told.detail
    if not address:
        return None
    name, _, port = address.rpartition(":")
    if not port.isdigit() or not port.isascii() or int(port) > _U16:
        return None
    if name.startswith("[") and name.endswith("]"):
        name = name[1:-1]
    return Tcp(name, int(port)) if name else None


def settled(failure: Error, shunned: set[Host], host: Host) -> Error:
    """`failure`, its host shunned for later rounds if it refused with 08T04.

    Raises:
        Error: `failure` itself, if it is not to be retried (08T01): told
            whole, no next host tried.
    """
    if failure.sqlstate == NOT_TO_RETRY:
        raise failure
    if failure.sqlstate == NO_RANGE_ASKED:
        shunned.add(host)
    return failure


def _followed(
    settings: Settings, failure: Error, tls: ssl.SSLContext | None
) -> Connection:
    """A connection to the node an 08T03 sends it on to, as far as `SENDS` times.

    Raises:
        Error: `failure`, or the last refusal of a node sent on to.
    """
    for _ in range(SENDS):
        host = sent_on(failure)
        if host is None:
            raise failure
        for _, target in targets_of(host, settings.tls.server_name, tls):
            if isinstance(target, Error):
                failure = target
                continue
            try:
                return _attempt(settings, host, target)
            except Error as e:
                failure = e
    raise failure


def _round(
    settings: Settings, shunned: set[Host]
) -> Connection | list[tuple[str, Error]]:
    """One round of the hosts: a connection kept, or each failure in turn.

    A refusal of 08T03 is followed to the node it names, at once, as far
    as three times; a host refusing with 08T04 is shunned in later rounds.

    Raises:
        Error: A refusal not to be retried (08T01), or a failure of the
            settings' TLS.
    """
    hosts = round_hosts(settings, shunned)
    tls = round_tls(settings, hosts)
    tried: list[tuple[str, Error]] = []
    for host in hosts:
        tls_here = None if isinstance(host, Local) else tls
        for at, target in targets_of(host, settings.tls.server_name, tls_here):
            if isinstance(target, Error):
                tried.append((at, target))
                continue
            try:
                return _attempt(settings, host, target)
            except Error as e:
                try:
                    return _followed(settings, e, tls)
                except Error as last:
                    tried.append((at, settled(last, shunned, host)))
    return tried


def pause(before: float, round_took: float) -> float:
    """The wait, in seconds, before the next round.

    After a round that took `round_took` and the wait `before`: twice that
    wait, or the round's time if longer, so the rounds cost a server no
    more than half the time; at least `LEAST_PAUSE`, so a round a coarse
    clock measured as none still waits, and the waits double from it.
    """
    return max(before * 2, round_took, LEAST_PAUSE)


def again(
    tried: list[tuple[str, Error]],
    spent: float,
    wait: float,
    limit: float | None,
) -> bool:
    """Whether the round that `tried` is made again after `wait` seconds.

    Only if one host refused as its database is opened again (08T02) and
    the wait ends within `limit` of the first round's start, `spent` ago.
    A login refused with 53100, as the database waits for room under its
    STORAGE.MAX_BYTES, lasts until an operator acts: its host is passed
    for the next and makes no round again (Turborel's RULES.md D3641).
    With no connect timeout there is no bound to keep, and no round is
    made again.
    """
    within = limit is not None and spent + wait < limit
    return within and any(e.sqlstate == REOPENING for _, e in tried)
