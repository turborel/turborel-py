"""Tests of scrollable cursors over a peer of the test's own (RULES.md D3533)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.kit import Peer, complete, error, frame, rows, u32
from tests.statements.test_statements import opened, prepared

import turborel
from turborel import (
    InterfaceError,
    NotSupportedError,
    OperationalError,
    ProgrammingError,
)
from turborel._codec.requests import CLOSE, EXECUTE, FETCH, PREPARE, QUERY
from turborel.client import Orientation

if TYPE_CHECKING:
    from collections.abc import Callable

SCROLLED = ("cursors", "scroll")
NO_DATA = complete("02000")


def test_a_cursor_opened_scrollable_and_moved_each_way() -> None:
    """Verifies: [PROTOCOL Execute 'E'] tag 23 opens a query's cursor scrollable.

    [PROTOCOL Fetch 'F'] tag 24 moves it first, PRIOR, FIRST, LAST,
    ABSOLUTE and RELATIVE, an `i64 as u64` J after the last two, and NEXT
    writes none; the row moved to is the first given. A move off either
    end gives none, `more` false, a Complete of no data, the cursor left
    open, and a later move still taken; Close closes it.
    """
    with Peer() as peer:
        conn = opened(peer, *SCROLLED)
        peer.reply(prepared(0, 1))
        statement = conn.prepare("SELECT A FROM T")
        peer.received()
        peer.reply(rows((True,)), frame("S"))
        first = conn.open_scrollable(statement, rows=1, cursor=3)
        assert (first.rows, first.more) == ([(True,)], True)
        kind, body = peer.received()
        assert kind == EXECUTE
        assert body.endswith(u32(1) + b"\x00" + b"\x03" + u32(3) + b"\x17")
        moves = [
            (Orientation.NEXT, b""),
            (Orientation.PRIOR, b"\x18\x01"),
            (Orientation.FIRST, b"\x18\x02"),
            (Orientation.LAST, b"\x18\x03"),
            (Orientation.absolute(-2), b"\x18\x04" + (2**64 - 2).to_bytes(8, "little")),
            (Orientation.relative(5), b"\x18\x05" + (5).to_bytes(8, "little")),
        ]
        for to, field in moves:
            peer.reply(rows((False,)), frame("S"))
            moved = conn.fetch_scrolled(statement, to, rows=1, cursor=3)
            assert (moved.rows, moved.more) == ([(False,)], True)
            assert peer.received() == (
                FETCH,
                u32(0) + u32(1) + b"\x03" + u32(3) + field,
            )
        peer.reply(NO_DATA)
        off = conn.fetch_scrolled(statement, Orientation.absolute(99), rows=1, cursor=3)
        assert (off.rows, off.more) == ([], False)
        peer.received()
        peer.reply(rows((True,)), frame("S"))
        back = conn.fetch_scrolled(statement, Orientation.FIRST, rows=1, cursor=3)
        assert back.rows == [(True,)]
        peer.received()
        peer.reply(complete())
        conn.close_cursor(statement, cursor=3)
        assert peer.received() == (CLOSE, u32(0) + b"\x03" + u32(3))


def test_scroll_needs_its_capability() -> None:
    """Verifies: [PROTOCOL Capabilities] `scroll`, not granted, sends nothing.

    Opening a cursor scrollable, or a move other than NEXT, fails with
    SQLSTATE 08006 before anything is sent, the connection kept; a NEXT
    Fetch needs no `scroll`, and writes no tag 24.
    """
    with Peer() as peer:
        conn = opened(peer)
        peer.reply(prepared(0, 1))
        statement = conn.prepare("SELECT A FROM T")
        peer.received()
        calls: list[Callable[[], object]] = [
            lambda: conn.open_scrollable(statement),
            lambda: conn.fetch_scrolled(statement, Orientation.LAST),
        ]
        for call in calls:
            with pytest.raises(OperationalError) as refused:
                call()
            assert refused.value.sqlstate == "08006"
        assert not conn.is_lost
        peer.reply(complete())
        conn.fetch_scrolled(statement, Orientation.NEXT, rows=2)
        assert peer.received() == (FETCH, u32(0) + u32(2))


def test_a_move_of_a_forward_cursor_is_refused_and_leaves_it_open() -> None:
    """Verifies: [PROTOCOL Fetch 'F'] tag 24 of a cursor not scrollable, 42000.

    The server's refusal given, the connection kept, the cursor open
    where it was: a NEXT Fetch after it goes on from there. A failed Fetch
    of a scrollable cursor leaves it where it was alike.
    """
    with Peer() as peer:
        conn = opened(peer, *SCROLLED)
        peer.reply(prepared(0, 1))
        statement = conn.prepare("SELECT A FROM T")
        peer.received()
        peer.reply(rows((True,)), frame("S"))
        conn.open_cursor(statement, rows=1)
        peer.received()
        peer.reply(error(-102, "42000", "the cursor is not scrollable"))
        with pytest.raises(ProgrammingError) as refused:
            conn.fetch_scrolled(statement, Orientation.PRIOR, rows=1)
        assert refused.value.sqlstate == "42000"
        peer.received()
        assert not conn.is_lost
        peer.reply(rows((False,)), complete())
        assert conn.fetch(statement, rows=1).rows == [(False,)]


def scrollable(peer: Peer, *granted: str) -> turborel.Connection:
    """A standard API connection over `peer`, granted `granted`."""
    return turborel.Connection(opened(peer, *granted))


def at(cursor: turborel.Cursor) -> int | None:
    """The cursor's `rownumber`, read anew."""
    return cursor.rownumber


def test_a_scrollable_standard_cursor_moves_on_the_server() -> None:
    """Verifies: [CLIENT Prepared statements] PEP 249's scroll as Fetch ABSOLUTE.

    Granted `scroll`, `cursor(scrollable=True)` runs a query by opening its
    cursor scrollable, a number of its own with `cursors`, its first row
    taken; fetches move NEXT. `scroll(value)` from the next row, or
    `mode='absolute'`, moves by ABSOLUTE to that row, kept for the next
    fetch, and `rownumber` is its index; off the end, IndexError, the
    cursor open at no row. Closing the cursor closes it on the server.
    """
    with Peer() as peer:
        conn = scrollable(peer, *SCROLLED)
        cursor = conn.cursor(scrollable=True)
        peer.reply(prepared(0, 1), rows((True,)), frame("S"))
        cursor.execute("SELECT A FROM T WHERE B = ?", (1,))
        assert peer.received()[0] == PREPARE
        kind, body = peer.received()
        assert kind == EXECUTE
        assert body.endswith(u32(1) + b"\x00" + b"\x03" + u32(1) + b"\x17")
        assert (at(cursor), cursor.rowcount) == (0, -1)
        assert cursor.description is not None
        assert cursor.fetchone() == (True,)
        peer.reply(rows((False,), (True,)), frame("S"))
        assert cursor.fetchmany(2) == [(False,), (True,)]
        assert peer.received() == (FETCH, u32(0) + u32(2) + b"\x03" + u32(1))
        assert at(cursor) == 3
        peer.reply(rows((False,)), frame("S"))
        cursor.scroll(-2)
        at_two = (2).to_bytes(8, "little")
        assert peer.received() == (
            FETCH,
            u32(0) + u32(1) + b"\x03" + u32(1) + b"\x18\x04" + at_two,
        )
        assert (at(cursor), cursor.fetchone()) == (1, (False,))
        peer.reply(NO_DATA)
        with pytest.raises(IndexError):
            cursor.scroll(40, mode="absolute")
        peer.received()
        assert at(cursor) is None
        with pytest.raises(InterfaceError):
            cursor.scroll(1)
        with pytest.raises(IndexError):
            cursor.scroll(-1, mode="absolute")
        peer.reply(complete())
        cursor.close()
        assert peer.received() == (CLOSE, u32(0) + b"\x03" + u32(1))


def test_a_scrollable_standard_cursor_without_scroll_holds_its_rows() -> None:
    """Verifies: [CLIENT Prepared statements] without `scroll`, rows held.

    A server that grants no `scroll`: the scrollable cursor runs a query as
    a forward-only one does, all its rows held, and scrolls over them;
    a forward-only cursor's scroll is NotSupportedError.
    """
    with Peer() as peer:
        conn = scrollable(peer)
        cursor = conn.cursor(scrollable=True)
        peer.reply(prepared(0, 1), rows((True,), (False,), (True,)), complete())
        cursor.execute("SELECT A FROM T WHERE B = ?", (1,))
        assert cursor.fetchone() == (True,)
        cursor.scroll(1)
        assert (at(cursor), cursor.fetchone()) == (2, (True,))
        cursor.scroll(1, mode="absolute")
        assert cursor.fetchall() == [(False,), (True,)]
        with pytest.raises(IndexError):
            cursor.scroll(3, mode="absolute")
        with pytest.raises(InterfaceError):
            cursor.scroll(0, mode="sideways")
        with pytest.raises(NotSupportedError):
            conn.cursor().scroll(0)


def test_a_cursor_its_transaction_s_end_left_open_is_closed_first() -> None:
    """Verifies: [CLIENT Prepared statements] turborel#119, a stale cursor closed.

    A cursor left open, forward or scrollable, as its transaction ended:
    before its statement runs again the client sends Close, and lets go a
    24000 of a server that closed it already; one still in its transaction
    is not closed, and one read to its end or closed is not closed again.
    """
    with Peer() as peer:
        conn = opened(peer, *SCROLLED)
        peer.reply(prepared(0, 1))
        statement = conn.prepare("SELECT A FROM T")
        peer.received()
        peer.reply(rows((True,)), frame("S"), complete())
        conn.open_scrollable(statement, rows=1)
        conn.query("COMMIT")
        assert [peer.received()[0] for _ in range(2)] == [EXECUTE, QUERY]
        peer.reply(error(-501, "24000", "not open"), rows((True,)), frame("S"))
        conn.open_cursor(statement, rows=1)
        assert [peer.received()[0] for _ in range(2)] == [CLOSE, EXECUTE]
        peer.reply(complete(), complete(), rows((False,)), complete())
        conn.query("ROLLBACK")
        assert conn.execute(statement).rows == [(False,)]
        assert [peer.received()[0] for _ in range(3)] == [QUERY, CLOSE, EXECUTE]
        peer.reply(rows((True,)), complete())
        conn.open_cursor(statement, rows=1)
        peer.reply(rows((True,)), complete())
        conn.open_cursor(statement, rows=1)
        assert [peer.received()[0] for _ in range(2)] == [EXECUTE, EXECUTE]
