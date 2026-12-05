"""Tests of the standard APIs' kept statements and scrollable cursors at their edges."""

from __future__ import annotations

import asyncio

import pytest
from tests.aio.test_aio import opened as opened_async
from tests.kit import Peer, complete, error, frame, rows
from tests.statements.test_statements import opened, prepared

import turborel
from turborel import InterfaceError, ProgrammingError, aio
from turborel._api import dbapi
from turborel._codec.requests import DEALLOCATE, EXECUTE, PREPARE
from turborel.client import Orientation

GONE = error(-501, "26000", "no such prepared statement")


def kinds(peer: Peer, count: int) -> list[int]:
    """The kinds of the next `count` frames the client sent."""
    return [peer.received()[0] for _ in range(count)]


def test_a_statement_a_reset_took_is_prepared_again_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies: [DESIGN] D2 a kept statement gone, prepared again once.

    An execution, or a scrollable cursor's opening, answered 26000 as the
    session's reset took the statement: prepared again and run once more.
    The least used statement past the kept count is deallocated.
    """
    monkeypatch.setattr(dbapi, "KEPT_STATEMENTS", 1)
    with Peer() as peer:
        conn = turborel.Connection(opened(peer, "cursors", "scroll"))
        cursor = conn.cursor()
        peer.reply(prepared(0, 0), GONE, prepared(1, 0), complete())
        cursor.execute("UPDATE T SET A = ?", (True,))
        assert kinds(peer, 4) == [PREPARE, EXECUTE, PREPARE, EXECUTE]
        scrolled = conn.cursor(scrollable=True)
        peer.reply(prepared(2, 1), complete(), GONE, prepared(3, 1))
        peer.reply(rows((True,)), frame("S"))
        scrolled.execute("SELECT A FROM T WHERE B = ?", (1,))
        assert kinds(peer, 5) == [PREPARE, DEALLOCATE, EXECUTE, PREPARE, EXECUTE]
        assert scrolled.fetchone() == (True,)


def test_asyncio_statements_gone_are_prepared_again_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies: [DESIGN] D2 for asyncio, a kept statement gone, prepared again."""
    monkeypatch.setattr(dbapi, "KEPT_STATEMENTS", 1)

    async def main() -> None:
        with Peer() as peer:
            conn = aio.Connection(await opened_async(peer, "cursors", "scroll"))
            cursor = conn.cursor()
            peer.reply(prepared(0, 0), GONE, prepared(1, 0), complete())
            await cursor.execute("UPDATE T SET A = ?", (True,))
            # Read in a thread, so the loop runs on: on Windows its last
            # write may still be under way.
            sent = await asyncio.to_thread(kinds, peer, 4)
            assert sent == [PREPARE, EXECUTE, PREPARE, EXECUTE]
            scrolled = conn.cursor(scrollable=True)
            peer.reply(prepared(2, 1), complete(), GONE, prepared(3, 1))
            peer.reply(rows((True,)), frame("S"))
            await scrolled.execute("SELECT A FROM T WHERE B = ?", (1,))
            sent = await asyncio.to_thread(kinds, peer, 5)
            assert sent == [PREPARE, DEALLOCATE, EXECUTE, PREPARE, EXECUTE]
            assert await scrolled.fetchone() == (True,)
            conn.client.close()

    asyncio.run(main())


def test_a_scrollable_cursor_closed_after_its_transaction_ended() -> None:
    """Verifies: [CLIENT Prepared statements] a scrollable cursor's close, quietly.

    Closing a scrollable cursor its transaction's end closed already, the
    server answering 24000, raises nothing; another failure is raised;
    one of a connection lost sends nothing. Blocking and for asyncio.
    """
    with Peer() as peer:
        conn = turborel.Connection(opened(peer, "scroll"))
        cursor = conn.cursor(scrollable=True)
        peer.reply(prepared(0, 1), rows((True,)), frame("S"))
        peer.reply(error(-501, "24000", "not open"))
        cursor.execute("SELECT A FROM T")
        cursor.close()
        refused = conn.cursor(scrollable=True)
        peer.reply(rows((True,)), frame("S"), error(-102, "42000", "refused"))
        refused.execute("SELECT A FROM T")
        with pytest.raises(ProgrammingError):
            refused.close()
        lost = conn.cursor(scrollable=True)
        peer.reply(rows((True,)), frame("S"))
        lost.execute("SELECT A FROM T")
        peer.reply(complete())
        conn.client.close()
        lost._unscroll()  # noqa: SLF001

    async def main() -> None:
        with Peer() as peer:
            conn = aio.Connection(await opened_async(peer, "scroll"))
            cursor = conn.cursor(scrollable=True)
            peer.reply(prepared(0, 1), rows((True,)), frame("S"))
            peer.reply(error(-501, "24000", "not open"))
            await cursor.execute("SELECT A FROM T")
            await cursor.close()
            refused = conn.cursor(scrollable=True)
            peer.reply(rows((True,)), frame("S"), error(-102, "42000", "refused"))
            await refused.execute("SELECT A FROM T")
            with pytest.raises(ProgrammingError):
                await refused.close()
            lost = conn.cursor(scrollable=True)
            peer.reply(rows((True,)), frame("S"))
            await lost.execute("SELECT A FROM T")
            conn.client.close()
            await lost._unscroll()  # noqa: SLF001

    asyncio.run(main())


def test_scrolling_refused_before_anything_is_sent() -> None:
    """Verifies: [CLIENT Prepared statements] moves no server could take.

    A J past an `i64`, and a scroll after a statement not a query, each an
    InterfaceError, SQLSTATE TB910, nothing sent.
    """
    with pytest.raises(InterfaceError):
        Orientation.absolute(1 << 63)
    with pytest.raises(InterfaceError):
        Orientation.relative(-(1 << 63) - 1)
    with Peer() as peer:
        conn = turborel.Connection(opened(peer))
        cursor = conn.cursor(scrollable=True)
        peer.reply(complete())
        cursor.execute("DELETE FROM T")
        with pytest.raises(InterfaceError) as refused:
            cursor.scroll(0)
        assert refused.value.sqlstate == "TB910"
