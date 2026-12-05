"""Live tests of scrollable cursors (RULES.md D3533)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING
from urllib.parse import quote

import pytest

import turborel
from turborel import Error, ProgrammingError, aio
from turborel.client import Connection, Orientation, Trust, connect

if TYPE_CHECKING:
    from collections.abc import Iterator

    from live import Live

ORDERED = "SELECT ID FROM SCROLLED ORDER BY ID"


@pytest.fixture
def conn(live: Live) -> Iterator[Connection]:
    """A connection by trust, granted every capability but compression, rows 1 to 5."""
    connection = connect((live.host, live.port), "ANN", Trust())
    connection.query("CREATE TABLE SCROLLED (ID INTEGER)")
    connection.query("INSERT INTO SCROLLED VALUES (1), (2), (3), (4), (5)")
    yield connection
    if not connection.is_lost:
        connection.query("ROLLBACK")
        connection.terminate()


def ids(batch: object) -> list[object]:
    """The first value of each row of a batch."""
    return [row[0] for row in getattr(batch, "rows", [])]


def test_a_cursor_scrolled_each_way(conn: Connection) -> None:
    """Verifies: [PROTOCOL Fetch 'F'] each orientation moves first, its row sent first.

    [PROTOCOL Capabilities] `scroll` granted; [PROTOCOL Execute 'E'] tag
    23 opens the cursor scrollable, its first rows sent as any cursor's.
    PRIOR, FIRST, LAST, ABSOLUTE J from either end, RELATIVE J either way,
    and NEXT; a move off either end gives none, the cursor left open,
    and the next move taken; a Complete counts its own Fetch's rows.
    """
    assert "scroll" in conn.granted
    statement = conn.prepare(ORDERED)
    first = conn.open_scrollable(statement, rows=2)
    assert (ids(first), first.more) == ([1, 2], True)
    moves = [
        (Orientation.LAST, [5]),
        (Orientation.PRIOR, [4]),
        (Orientation.FIRST, [1]),
        (Orientation.absolute(3), [3]),
        (Orientation.absolute(-2), [4]),
        (Orientation.relative(-2), [2]),
        (Orientation.NEXT, [3]),
    ]
    for to, found in moves:
        assert ids(conn.fetch_scrolled(statement, to, rows=1)) == found, to
    pair = conn.fetch_scrolled(statement, Orientation.relative(1), rows=2)
    assert ids(pair) == [4, 5]
    off = conn.fetch_scrolled(statement, Orientation.absolute(9), rows=1)
    assert (ids(off), off.more) == ([], False)
    before = conn.fetch_scrolled(statement, Orientation.absolute(0), rows=1)
    assert ids(before) == []
    assert ids(conn.fetch_scrolled(statement, Orientation.NEXT, rows=1)) == [1]
    rest = conn.fetch_scrolled(statement, Orientation.NEXT)
    assert (ids(rest), rest.more) == ([2, 3, 4, 5], False)
    assert conn.rows_affected == 4
    assert ids(conn.fetch_scrolled(statement, Orientation.PRIOR, rows=1)) == [5]
    conn.close_cursor(statement)


def test_a_failed_move_leaves_the_cursor_where_it_was(conn: Connection) -> None:
    """Verifies: [PROTOCOL Fetch 'F'] a failed Fetch, the cursor where it was.

    Tag 24 of a cursor opened forward-only fails, SQLSTATE 42000, the
    cursor left open: a NEXT Fetch goes on from the row it was at.
    """
    statement = conn.prepare(ORDERED)
    conn.open_cursor(statement, rows=2)
    with pytest.raises(ProgrammingError) as refused:
        conn.fetch_scrolled(statement, Orientation.PRIOR, rows=1)
    assert refused.value.sqlstate == "42000"
    assert not conn.is_lost
    assert ids(conn.fetch(statement, rows=1)) == [3]
    conn.close_cursor(statement)


def uri(live: Live) -> str:
    """A URI of ANN at the live server over TCP, its password given."""
    secret = quote(live.password, safe="")
    roots = f"tls_roots={quote(live.ca, safe='')}"
    return f"turborel://ANN:{secret}@{live.host}:{live.port}/?{roots}"


def test_a_scrollable_standard_cursor(live: Live) -> None:
    """Verifies: [CLIENT Prepared statements] PEP 249's scroll over the server's cursor.

    `cursor(scrollable=True)` opens the query's cursor scrollable;
    `scroll` by either mode moves it, `rownumber` the index of the next
    row; off the end, IndexError; a forward-only cursor cannot scroll.
    """
    with turborel.connect(uri(live)) as db:
        setup = db.cursor()
        setup.execute("CREATE TABLE STANDARD (ID INTEGER)")
        setup.execute("INSERT INTO STANDARD VALUES (10), (20), (30), (40)")
        cursor = db.cursor(scrollable=True)
        cursor.execute("SELECT ID FROM STANDARD WHERE ID > ? ORDER BY ID", (0,))
        assert cursor.fetchone() == (10,)
        cursor.scroll(1)
        assert (cursor.rownumber, cursor.fetchone()) == (2, (30,))
        cursor.scroll(0, mode="absolute")
        assert cursor.fetchmany(2) == [(10,), (20,)]
        assert cursor.fetchall() == [(30,), (40,)]
        cursor.scroll(-1)
        assert cursor.fetchone() == (40,)
        with pytest.raises(IndexError):
            cursor.scroll(4, mode="absolute")
        cursor.scroll(3, mode="absolute")
        assert cursor.fetchone() == (40,)
        cursor.close()
        with pytest.raises(Error):
            db.cursor().scroll(0)
        db.rollback()


def test_a_scrollable_asyncio_cursor(live: Live) -> None:
    """Verifies: [CLIENT Prepared statements] for asyncio, the same scrolling.

    `aio` cursors as the blocking ones: a server cursor read in batches
    by the asyncio client, and `cursor(scrollable=True)` moved by
    `scroll`, `rownumber` the index of the next row; off the end,
    IndexError.
    """

    async def main() -> None:
        async with await aio.connect(uri(live)) as db:
            client = db.client
            statement = await client.prepare("VALUES 1, 2, 3")
            first = await client.open_cursor(statement, rows=2)
            assert ids(first) == [1, 2]
            assert ids(await client.fetch(statement)) == [3]
            await client.open_scrollable(statement, rows=1)
            last = await client.fetch_scrolled(statement, Orientation.LAST, 1)
            assert ids(last) == [3]
            await client.close_cursor(statement)
            cursor = db.cursor(scrollable=True)
            await cursor.execute("VALUES 10, 20, 30")
            await cursor.scroll(2, mode="absolute")
            assert (await cursor.fetchone(), cursor.rownumber) == ((30,), 3)
            await cursor.scroll(-2)
            assert await cursor.fetchall() == [(20,), (30,)]
            with pytest.raises(IndexError):
                await cursor.scroll(5, mode="absolute")
            await cursor.close()
            await db.rollback()

    asyncio.run(main())


@pytest.mark.parametrize("end", ["COMMIT", "ROLLBACK"])
def test_a_transaction_s_end_closes_its_cursors(live: Live, end: str) -> None:
    """Verifies: [PROTOCOL Execute 'E'] a transaction's end closes its cursors.

    Turborel's RULES.md D3680: a cursor, forward or scrollable, left open
    at COMMIT or ROLLBACK is closed by it. A Fetch of it fails with 24000,
    and so does a Close; an Execute of its statement opens it anew with
    no Close before it, as does a plain execution or a pipeline of it.
    """
    conn = connect((live.host, live.port), "ANN", Trust())
    statement = conn.prepare("VALUES 1, 2, 3, 4, 5")
    for opener in (conn.open_cursor, conn.open_scrollable):
        assert ids(opener(statement, rows=1)) == [1]
        conn.query(end)
        with pytest.raises(Error) as closed:
            conn.fetch(statement, rows=1)
        assert closed.value.sqlstate == "24000"
        with pytest.raises(Error) as unopened:
            conn.close_cursor(statement)
        assert unopened.value.sqlstate == "24000"
        assert not conn.is_lost
        assert ids(opener(statement, rows=1)) == [1]
        conn.query(end)
        assert ids(conn.execute(statement)) == [1, 2, 3, 4, 5]
        conn.open_cursor(statement, rows=1)
        conn.query(end)
        outcome = conn.pipeline().execute(statement, ()).run()[0]
        assert ids(outcome) == [1, 2, 3, 4, 5]
        conn.query(end)
    conn.terminate()


def test_an_asyncio_transaction_s_end_closes_its_cursors(live: Live) -> None:
    """Verifies: [PROTOCOL Execute 'E'] for asyncio, the cursors a commit closed.

    A scrollable cursor left open at ROLLBACK, and a standard API one at
    COMMIT, each run again with no Close of the client's: the standard
    cursor's own Close of its old cursor, answered 24000, let go.
    """

    async def main() -> None:
        async with await aio.connect(uri(live)) as db:
            client = db.client
            statement = await client.prepare("VALUES 1, 2, 3")
            await client.open_scrollable(statement, rows=1)
            await client.query("ROLLBACK")
            with pytest.raises(Error) as closed:
                await client.fetch(statement, rows=1)
            assert closed.value.sqlstate == "24000"
            assert ids(await client.open_cursor(statement, rows=1)) == [1]
            await client.query("COMMIT")
            assert ids(await client.execute(statement, ())) == [1, 2, 3]
            cursor = db.cursor(scrollable=True)
            await cursor.execute("VALUES 1, 2, 3")
            await db.commit()
            await cursor.execute("VALUES 1, 2, 3")
            assert await cursor.fetchall() == [(1,), (2,), (3,)]
            await cursor.close()

    asyncio.run(main())
