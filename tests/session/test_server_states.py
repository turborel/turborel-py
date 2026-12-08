"""Tests of failures that tell the server's state: gone, rolled back, or going on."""

from __future__ import annotations

import asyncio
import time

import pytest
from tests.aio.test_aio import opened as opened_async
from tests.kit import Peer, complete, error
from tests.statements.test_statements import opened

from turborel import (
    Error,
    InterfaceError,
    InternalError,
    OperationalError,
)
from turborel._aio import connect as aio_connect
from turborel._codec.requests import QUERY
from turborel._settings import failover
from turborel.client import Settings

GONE = ["TBS01", "TBR04"]
"""A store's directory a newer opener took; a member removed from its group."""


@pytest.mark.parametrize("sqlstate", GONE)
def test_a_server_gone_is_left_at_once(sqlstate: str) -> None:
    """Verifies: [PROTOCOL Errors and notices] TBS01 and TBR04, the server gone.

    Its Error given whole, SQLCODE -917, and the connection closed by the
    client without waiting for the server's end, which keeps it open:
    nothing sent after, and every later call raises the same failure.
    """
    with Peer() as peer:
        conn = opened(peer)
        peer.reply(error(-917, sqlstate, "the database serves nothing"))
        began = time.monotonic()
        with pytest.raises(OperationalError) as gone:
            conn.query("VALUES 1")
        assert time.monotonic() - began < 0.5
        assert (gone.value.sqlstate, gone.value.sqlcode, gone.value.message) == (
            sqlstate,
            -917,
            "the database serves nothing",
        )
        assert conn.is_lost
        with pytest.raises(OperationalError) as again:
            conn.query("VALUES 2")
        assert again.value is gone.value
        assert peer.received()[0] == QUERY
        peer.close()
        assert peer.rest() == b""


@pytest.mark.parametrize("sqlstate", GONE)
def test_a_server_gone_is_left_for_asyncio(sqlstate: str) -> None:
    """Verifies: [PROTOCOL Errors and notices] for asyncio, TBS01 and TBR04."""

    async def main() -> None:
        with Peer() as peer:
            client = await opened_async(peer)
            peer.reply(error(-917, sqlstate, "the database serves nothing"))
            with pytest.raises(OperationalError) as gone:
                await client.query("VALUES 1")
            assert (gone.value.sqlstate, client.is_lost) == (sqlstate, True)
            with pytest.raises(OperationalError):
                await client.query("VALUES 2")
            assert peer.received()[0] == QUERY
            peer.close()
            assert peer.rest() == b""

    asyncio.run(main())


@pytest.mark.parametrize("sqlstate", GONE)
def test_a_server_gone_is_passed_for_the_next_host(
    sqlstate: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifies: [CLIENT Several servers] TBS01 and TBR04, the next host tried.

    A server answering either as a connection is made is passed for the
    next, blocking and for asyncio, and not tried again in that round.
    """
    tried: list[int] = []

    def answer(target: object) -> str:
        port = getattr(target, "port", 0)
        tried.append(port)
        if port == 7001:
            raise OperationalError("serves nothing", sqlcode=-917, sqlstate=sqlstate)
        return f"kept {port}"

    def attempt(_: Settings, __: object, target: object) -> str:
        return answer(target)

    async def attempt_async(_: Settings, __: object, target: object) -> str:
        return answer(target)

    monkeypatch.setattr(failover, "_attempt", attempt)
    monkeypatch.setattr(aio_connect, "_attempt", attempt_async)
    uri = "turborel://ANN@127.0.0.1:7001,127.0.0.1:7002/?tls_mode=disable"
    kept: list[object] = [failover.connect(Settings.from_uri(uri))]
    kept.append(asyncio.run(aio_connect.connect(Settings.from_uri(uri))))
    assert kept == ["kept 7002", "kept 7002"]
    assert tried == [7001, 7002, 7001, 7002]


KEPT = [
    # SQLSTATE, the active flag sent, active after, the exception.
    ("40000", True, False, OperationalError),
    ("40001", False, False, OperationalError),
    ("40002", False, False, OperationalError),
    ("TB911", True, True, OperationalError),
    ("TB918", True, True, OperationalError),
    ("TB910", False, False, InterfaceError),
    ("TB912", True, True, OperationalError),
    ("TB914", False, False, OperationalError),
    ("TB915", True, True, OperationalError),
    ("TB916", False, False, OperationalError),
    ("25000", True, True, InternalError),
    ("25001", True, True, InternalError),
    ("25006", False, False, InternalError),
    ("25007", False, False, InternalError),
]


@pytest.mark.parametrize(("sqlstate", "flag", "active", "kind"), KEPT)
def test_a_failure_that_keeps_the_connection_is_given_whole(
    sqlstate: str, *, flag: bool, active: bool, kind: type[Error]
) -> None:
    """Verifies: [PROTOCOL Errors and notices] class 40, TB911, TB918, TB91x, class 25.

    Each given whole as the server sent it, never of class 08, the
    connection kept and nothing run again: the next request sent is the
    program's own. Class 40 ends the transaction, whatever the flag;
    TB911 keeps it going; another as its active flag says. Blocking and
    for asyncio alike.
    """
    told = error(-917, sqlstate, f"failed with {sqlstate}", active=flag)
    with Peer() as peer:
        conn = opened(peer)
        peer.reply(told, complete())
        with pytest.raises(kind) as failed:
            conn.query("UPDATE T SET A = 1")
        assert (failed.value.sqlstate, failed.value.message) == (
            sqlstate,
            f"failed with {sqlstate}",
        )
        assert (conn.is_lost, conn.in_transaction) == (False, active)
        conn.query("VALUES 2")
        assert peer.received()[1].startswith(b"\x12\x00\x00\x00UPDATE")
        assert peer.received()[1].startswith(b"\x08\x00\x00\x00VALUES 2")

    async def main() -> None:
        with Peer() as peer:
            client = await opened_async(peer)
            peer.reply(told)
            with pytest.raises(kind):
                await client.query("UPDATE T SET A = 1")
            assert (client.is_lost, client.in_transaction) == (False, active)
            client.close()

    asyncio.run(main())


def test_a_backup_s_refusal_of_a_write_keeps_the_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies: [PROTOCOL Errors and notices] a server gone by SQLSTATE alone.

    A backup refusing a write answers 25000 with SQLCODE -917, the code of
    TBS01 and TBR04 too: the connection is kept, blocking and for
    asyncio, and its next request is the program's own. Connecting, a
    host refusing so is passed for the next as any failure is, and tried
    again on the next connection, never left as gone.
    """
    refusal = error(-917, "25000", "a backup takes no change", active=True)
    with Peer() as peer:
        conn = opened(peer)
        peer.reply(refusal, complete())
        with pytest.raises(InternalError) as refused:
            conn.query("INSERT INTO T VALUES (1)")
        assert (refused.value.sqlstate, refused.value.sqlcode) == ("25000", -917)
        assert not conn.is_lost
        conn.query("VALUES 1")
        assert [peer.received()[0] for _ in range(2)] == [QUERY, QUERY]

    async def main() -> None:
        with Peer() as peer:
            client = await opened_async(peer)
            peer.reply(refusal)
            with pytest.raises(InternalError):
                await client.query("INSERT INTO T VALUES (1)")
            assert not client.is_lost
            client.close()

    asyncio.run(main())
    tried: list[int] = []

    def attempt(_: Settings, __: object, target: object) -> str:
        tried.append(getattr(target, "port", 0))
        raise InternalError("a backup", sqlcode=-917, sqlstate="25000")

    monkeypatch.setattr(failover, "_attempt", attempt)
    settings = Settings.from_uri("turborel://ANN@127.0.0.1:7001/?tls_mode=disable")
    for _ in range(2):
        with pytest.raises(InternalError):
            failover.connect(settings)
    assert tried == [7001, 7001]


@pytest.mark.parametrize(
    ("told", "kind"),
    [
        (error(-104, "28T02", "the certificate binds other ranges"), OperationalError),
        (error(-104, "28000", "no such authorization"), OperationalError),
        (error(-918, "53100", "past STORAGE.MAX_BYTES", active=True), OperationalError),
    ],
)
def test_a_statement_s_refusal_keeps_the_connection(
    told: bytes, kind: type[Error]
) -> None:
    """Verifies: [PROTOCOL Errors and notices] a statement's class 28 keeps it.

    Turborel's RULES.md D3720: a statement refused with 28T02, a cluster
    node's certificate bound to other ranges, SQLCODE -104, or the 28000
    of SET SESSION AUTHORIZATION, of another SQLCODE than -919, keeps the
    connection; it is given whole and not run again. So does 53100 of a
    statement, which only at login passes to the next host. Blocking and
    for asyncio.
    """
    with Peer() as peer:
        conn = opened(peer)
        peer.reply(told, complete())
        with pytest.raises(kind) as refused:
            conn.query("SELECT * FROM RANGED")
        assert refused.value.failure is not None
        assert not conn.is_lost
        conn.query("VALUES 1")
        assert [peer.received()[0] for _ in range(2)] == [QUERY, QUERY]

    async def main() -> None:
        with Peer() as peer:
            client = await opened_async(peer)
            peer.reply(told)
            with pytest.raises(kind):
                await client.query("SELECT * FROM RANGED")
            assert not client.is_lost
            client.close()

    asyncio.run(main())


def test_a_user_dropped_mid_session_loses_the_connection() -> None:
    """Verifies: [PROTOCOL Errors and notices] 28000 of -919 mid-session ends it.

    A user dropped while its session runs: the next statement is answered
    28000 with SQLCODE -919, and the server ends the connection. The rule
    is class 28 of -919 ends it (Turborel's RULES.md D3720): the failure given whole,
    the connection lost, every later call raising it again. Blocking and
    for asyncio.
    """
    dropped = error(-919, "28000", "the user ANN no longer exists")
    with Peer() as peer:
        conn = opened(peer)
        peer.reply(dropped)
        peer.close()
        with pytest.raises(OperationalError) as gone:
            conn.query("VALUES 1")
        assert (gone.value.sqlstate, gone.value.sqlcode) == ("28000", -919)
        assert conn.is_lost
        with pytest.raises(OperationalError) as again:
            conn.query("VALUES 2")
        assert again.value is gone.value

    async def main() -> None:
        with Peer() as peer:
            client = await opened_async(peer)
            peer.reply(dropped)
            peer.close()
            with pytest.raises(OperationalError):
                await client.query("VALUES 1")
            assert client.is_lost

    asyncio.run(main())
