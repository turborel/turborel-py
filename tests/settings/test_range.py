"""Tests of a cluster's ranges: `range` asked, the setting, 08T03 and 08T04."""

from __future__ import annotations

import asyncio

import pytest
from tests.kit import Peer, failure, frame, ready, text
from tests.settings.test_reopening import REOPENING, Reopening

from turborel import OperationalError, aio
from turborel._codec.requests import HELLO
from turborel._settings import failover
from turborel._transport.target import Tcp
from turborel.client import Connection, Options, Settings, Trust

NO_RANGE_ASKED = frame("E", failure(-919, "08T04", "the range keeps bounds"))
"""A refusal of a Hello that did not ask for `range`, not to be retried."""


def sent_to(address: str | None) -> bytes:
    """A refusal of 08T03, its detail `address`, the node that writes the range."""
    detail = b"" if address is None else bytes([8]) + text(address)
    return frame("E", failure(-919, "08T03", "sent on") + detail)


def settings(query: str) -> Settings:
    """The settings of ANN at a server of no TLS, `query` laid over them."""
    uri = f"turborel://ANN@127.0.0.1:7001/?tls_mode=disable&{query}"
    return Settings.resolve_in(Options.from_uri(uri), lambda _: None)


def test_every_hello_asks_for_range() -> None:
    """Verifies: [PROTOCOL Capabilities] `range` asked, a range named or not.

    Turborel's RULES.md D3619: a node whose range keeps bounds refuses a
    Hello that does not ask, so every Hello asks; with no range set, no
    attribute `range` is sent.
    """
    with Peer() as peer:
        peer.reply(ready(capabilities=("range",)))
        conn = Connection.open(peer.client, "ANN", Trust())
        kind, body = peer.received()
        assert (kind, conn.granted) == (HELLO, ("range",))
        assert text("range") in body
        assert failover.offer_of(settings("")).attributes == ()


def test_a_range_setting_names_its_range() -> None:
    """Verifies: [CLIENT Connecting by settings] `range`, a whole number from 1.

    Turborel's RULES.md D3610: set by the program, a URI or TURBOREL_RANGE,
    it is sent as Hello's attribute `range` in decimal, in place of any
    attribute of that name; 0, -1, a word or nothing is refused, 08001.
    """
    named = settings("range=3")
    assert named.range == 3
    offer = failover.offer_of(named)
    assert offer.attributes == (("range", "3"),)
    assert offer.attribute("range", "9").ranged(4).attributes == (("range", "4"),)
    environment = Settings.resolve_in(
        Options.from_uri("turborel://ANN@h/"),
        {"TURBOREL_RANGE": "7"}.get,
    )
    assert environment.range == 7
    with Peer() as peer:
        peer.reply(ready())
        Connection.open(peer.client, "ANN", Trust(), offer=offer)
        assert text("range") + text("3") in peer.received()[1]
    for wrong in ("0", "-1", "x", ""):
        with pytest.raises(OperationalError) as refused:
            settings(f"range={wrong}")
        assert refused.value.sqlstate == "08001", wrong


def test_the_address_an_08t03_names() -> None:
    """Verifies: [CLIENT Several servers] 08T03's detail, a host and a port.

    A host name or an IPv4 address and a port, or an IPv6 address in
    brackets; none of no detail, no port, an empty host, or another SQLSTATE.
    """
    told = OperationalError("sent on", sqlcode=-919, sqlstate="08T03")
    assert failover.sent_on(told) is None
    cases = {
        "w1:7422": Tcp("w1", 7422),
        "[::1]:7500": Tcp("::1", 7500),
        "10.0.0.2:7422": Tcp("10.0.0.2", 7422),
        "w1": None,
        ":7422": None,
        "w1:port": None,
        "w1:70000": None,
    }
    for address, host in cases.items():
        assert failover.sent_on(with_detail("08T03", address)) == host, address
    assert failover.sent_on(with_detail("08004", "w1:7422")) is None


def with_detail(sqlstate: str, detail: str) -> OperationalError:
    """A failure of `sqlstate` whose detail is `detail`."""
    from turborel._codec.failures import Diagnostics, Failure  # noqa: PLC0415

    told = Failure(-919, sqlstate, "x", None, None, False, Diagnostics(detail=detail))  # noqa: FBT003
    return OperationalError("x", sqlcode=-919, sqlstate=sqlstate, failure=told)


def chain(made: type[Reopening], hops: int) -> tuple[Reopening, list[Reopening]]:
    """A node taking logins, and `hops` nodes each sending on to the next."""
    end = made(0)
    nodes = [end]
    for _ in range(hops):
        nodes.insert(0, made(None, sent_to(f"127.0.0.1:{nodes[0].port}")))
    return end, nodes


def test_an_08t03_is_followed_three_times(reopening: type[Reopening]) -> None:
    """Verifies: [CLIENT Several servers] 08T03 followed at once, three times.

    Turborel's RULES.md D3610: a node that does not write the range sends
    the connection on to the node its detail names, connected to next with
    the same settings, as far as three times in a row, blocking and for
    asyncio; a fourth, or an 08T03 with no address, is a refusal like any
    other, given as the server told it.
    """
    end, nodes = chain(reopening, 3)
    Settings.from_uri(nodes[0].uri(10) + "&range=2").connect().close()

    async def main() -> None:
        conn = await aio.connect(nodes[0].uri(10) + "&range=2")
        conn.client.close()

    asyncio.run(main())
    assert [len(n.times) for n in nodes] == [2, 2, 2, 2]
    _, far = chain(reopening, 4)
    with pytest.raises(OperationalError) as fourth:
        Settings.from_uri(far[0].uri(0) + "&range=2").connect()
    assert fourth.value.sqlstate == "08T03"
    assert [len(n.times) for n in far] == [1, 1, 1, 1, 0]
    nowhere = reopening(None, sent_to(None))
    with pytest.raises(OperationalError) as unsent:
        Settings.from_uri(nowhere.uri(0)).connect()
    assert (unsent.value.sqlstate, len(nowhere.times)) == ("08T03", 1)
    assert end.times


def test_an_08t04_is_passed_and_never_made_again(reopening: type[Reopening]) -> None:
    """Verifies: [CLIENT Several servers] 08T04 passed for the next, never again.

    A node refusing a Hello that did not ask for `range` with 08T04 is passed
    for the next host, and left out of every later round, as a round made
    again for another host's 08T02 is; blocking and for asyncio.
    """
    for connect in ("blocking", "asyncio"):
        bounded = reopening(None, NO_RANGE_ASKED)
        opening = reopening(1, REOPENING)
        uri = (
            f"turborel://ANN@127.0.0.1:{bounded.port},127.0.0.1:{opening.port}/"
            "?tls_mode=disable&connect_timeout=10"
        )
        if connect == "blocking":
            Settings.from_uri(uri).connect().close()
        else:

            async def main(at: str = uri) -> None:
                conn = await aio.connect(at)
                conn.client.close()

            asyncio.run(main())
        assert (len(bounded.times), len(opening.times)) == (1, 2), connect
    alone = reopening(None, NO_RANGE_ASKED)
    with pytest.raises(OperationalError) as refused:
        Settings.from_uri(alone.uri(10)).connect()
    assert (refused.value.sqlstate, len(alone.times)) == ("08T04", 1)
