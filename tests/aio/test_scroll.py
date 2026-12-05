"""Tests of asyncio's cursors, forward-only and scrollable, over a test's peer."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from tests.aio.test_aio import opened, prepared
from tests.kit import Peer, complete, error, frame, rows, u32

from turborel import (
    InterfaceError,
    InternalError,
    NotSupportedError,
    OperationalError,
    ProgrammingError,
    aio,
)
from turborel._codec.requests import CLOSE, EXECUTE, FETCH, PREPARE
from turborel.client import Orientation

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

SCROLLED = ("cursors", "scroll")
NO_DATA = complete("02000")


def test_asyncio_cursors_read_in_batches() -> None:
    """Verifies: [PROTOCOL Execute 'E'] for asyncio, a cursor's rows in batches.

    [PROTOCOL Fetch 'F'] more rows, then Complete; [PROTOCOL Close 'C'];
    a numbered cursor by tag 3, with `cursors`, which a cursor other than
    0 needs, refused before anything is sent without it.
    """

    async def main() -> None:
        with Peer() as peer:
            client = await opened(peer, "cursors")
            peer.reply(prepared(0, 1))
            statement = await client.prepare("SELECT A FROM T")
            peer.received()
            peer.reply(rows((True,)), frame("S"))
            first = await client.open_cursor(statement, rows=1, cursor=2)
            assert (first.rows, first.more) == ([(True,)], True)
            kind, body = peer.received()
            assert kind == EXECUTE
            assert body.endswith(u32(1) + b"\x00" + b"\x03" + u32(2))
            peer.reply(rows((False,)), complete())
            rest = await client.fetch(statement, rows=5, cursor=2)
            assert (rest.rows, rest.more) == ([(False,)], False)
            assert peer.received() == (FETCH, u32(0) + u32(5) + b"\x03" + u32(2))
            peer.reply(complete())
            await client.close_cursor(statement, cursor=2)
            assert peer.received() == (CLOSE, u32(0) + b"\x03" + u32(2))
            peer.reply(error(-501, "24000", "the cursor is not open"))
            with pytest.raises(InternalError):
                await client.fetch(statement, cursor=2)
            client.close()
        with Peer() as peer:
            bare = await opened(peer)
            peer.reply(prepared(0, 1))
            statement = await bare.prepare("SELECT A FROM T")
            peer.received()
            refused: list[Callable[[], Awaitable[object]]] = [
                lambda: bare.open_cursor(statement, cursor=1),
                lambda: bare.open_scrollable(statement),
                lambda: bare.fetch_scrolled(statement, Orientation.FIRST),
            ]
            for call in refused:
                with pytest.raises(OperationalError) as failed:
                    await call()
                assert failed.value.sqlstate == "08006"
            assert not bare.is_lost
            bare.close()

    asyncio.run(main())


def test_an_asyncio_cursor_opened_scrollable_and_moved() -> None:
    """Verifies: [PROTOCOL Fetch 'F'] for asyncio, tag 23 and each orientation.

    A cursor opened scrollable by tag 23, moved LAST and ABSOLUTE by tag
    24, NEXT by none; off the end, no row and the cursor open; a move of
    a forward cursor refused by the server, 42000, the connection kept.
    """

    async def main() -> None:
        with Peer() as peer:
            client = await opened(peer, *SCROLLED)
            peer.reply(prepared(0, 1))
            statement = await client.prepare("SELECT A FROM T")
            peer.received()
            peer.reply(rows((True,)), frame("S"))
            await client.open_scrollable(statement, rows=1, cursor=4)
            assert peer.received()[1].endswith(b"\x03" + u32(4) + b"\x17")
            head = u32(0) + u32(1) + b"\x03" + u32(4)
            peer.reply(rows((False,)), frame("S"))
            last = await client.fetch_scrolled(statement, Orientation.LAST, 1, 4)
            assert last.rows == [(False,)]
            assert peer.received() == (FETCH, head + b"\x18\x03")
            peer.reply(NO_DATA)
            off = await client.fetch_scrolled(statement, Orientation.absolute(-7), 1, 4)
            assert (off.rows, off.more) == ([], False)
            j = (2**64 - 7).to_bytes(8, "little")
            assert peer.received() == (FETCH, head + b"\x18\x04" + j)
            peer.reply(rows((True,)), frame("S"))
            await client.fetch_scrolled(statement, Orientation.NEXT, 1, 4)
            assert peer.received() == (FETCH, head)
            peer.reply(error(-102, "42000", "the cursor is not scrollable"))
            with pytest.raises(ProgrammingError):
                await client.fetch_scrolled(statement, Orientation.PRIOR, 1, 4)
            peer.received()
            assert not client.is_lost
            client.close()

    asyncio.run(main())


async def at(cursor: aio.Cursor) -> int | None:
    """The cursor's `rownumber`, read anew."""
    return cursor.rownumber


def test_a_scrollable_asyncio_cursor_moves_on_the_server() -> None:
    """Verifies: [CLIENT Prepared statements] for asyncio, PEP 249's scroll.

    As the blocking cursor's: granted `scroll`, the query's cursor opened
    scrollable, numbered with `cursors`, its first row taken; fetches move
    NEXT; `scroll` by ABSOLUTE to the row, kept for the next fetch; off
    the end, IndexError, at no row; closing closes it on the server.
    """

    async def main() -> None:
        with Peer() as peer:
            conn = aio.Connection(await opened(peer, *SCROLLED))
            cursor = conn.cursor(scrollable=True)
            peer.reply(prepared(0, 1), rows((True,)), frame("S"))
            await cursor.execute("SELECT A FROM T WHERE B = ?", (1,))
            assert peer.received()[0] == PREPARE
            kind, body = peer.received()
            assert kind == EXECUTE
            assert body.endswith(b"\x03" + u32(1) + b"\x17")
            assert (await at(cursor), cursor.rowcount) == (0, -1)
            assert await cursor.fetchone() == (True,)
            peer.reply(rows((False,), (True,)), frame("S"))
            assert await cursor.fetchmany(2) == [(False,), (True,)]
            peer.received()
            peer.reply(rows((False,)), frame("S"))
            await cursor.scroll(-2)
            at_two = (2).to_bytes(8, "little")
            sent = u32(0) + u32(1) + b"\x03" + u32(1) + b"\x18\x04" + at_two
            assert peer.received() == (FETCH, sent)
            assert await at(cursor) == 1
            peer.reply(rows((True,)), NO_DATA)
            assert await cursor.fetchall() == [(False,), (True,)]
            assert peer.received() == (FETCH, u32(0) + u32(0) + b"\x03" + u32(1))
            peer.reply(NO_DATA)
            with pytest.raises(IndexError):
                await cursor.scroll(40, mode="absolute")
            peer.received()
            assert await at(cursor) is None
            with pytest.raises(InterfaceError):
                await cursor.scroll(1)
            peer.reply(complete())
            await cursor.close()
            assert peer.received() == (CLOSE, u32(0) + b"\x03" + u32(1))
            conn.client.close()

    asyncio.run(main())


def test_a_scrollable_asyncio_cursor_without_scroll_holds_its_rows() -> None:
    """Verifies: [CLIENT Prepared statements] for asyncio, the rows held.

    A server that grants no `scroll`: the query run as a forward-only
    cursor runs it, its rows held and scrolled over; a forward-only
    cursor's scroll is NotSupportedError.
    """

    async def main() -> None:
        with Peer() as peer:
            conn = aio.Connection(await opened(peer))
            cursor = conn.cursor(scrollable=True)
            peer.reply(prepared(0, 1), rows((True,), (False,), (True,)), complete())
            await cursor.execute("SELECT A FROM T WHERE B = ?", (1,))
            await cursor.scroll(2, mode="absolute")
            assert (await at(cursor), await cursor.fetchone()) == (2, (True,))
            with pytest.raises(IndexError):
                await cursor.scroll(-4)
            with pytest.raises(NotSupportedError):
                await conn.cursor().scroll(0)
            conn.client.close()

    asyncio.run(main())
