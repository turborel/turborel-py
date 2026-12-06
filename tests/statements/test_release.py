"""Tests of prepared statements released when the program lets go of them."""

from __future__ import annotations

import asyncio
import gc

from tests.aio.test_aio import opened as opened_async
from tests.kit import Peer, complete, error, u32
from tests.statements.test_statements import opened, prepared

from turborel._codec.requests import DEALLOCATE, DESCRIBE, PREPARE, QUERY, RESET


def test_a_statement_let_go_is_deallocated_before_the_next_request() -> None:
    """Verifies: [CLIENT Prepared statements] a statement let go is released.

    A statement no object of which the program holds is deallocated on the
    server before the connection's next request, as SERVER.MAX_STATEMENTS
    bounds them; one deallocated by the program is not deallocated again;
    one described again lives while either object does; a 26000 of one gone
    is let go; Reset destroys them all, none deallocated after it.
    """
    with Peer() as peer:
        conn = opened(peer, "describe", "reset")
        peer.reply(prepared(0, 1), prepared(1, 1))
        kept = conn.prepare("SELECT A FROM T")
        dropped = conn.prepare("SELECT B FROM T")
        assert [peer.received()[0] for _ in range(2)] == [PREPARE, PREPARE]
        del dropped
        gc.collect()
        peer.reply(complete(), complete())
        conn.query("VALUES 1")
        assert peer.received() == (DEALLOCATE, u32(1))
        assert peer.received()[0] == QUERY
        peer.reply(complete())
        conn.deallocate(kept)
        assert peer.received() == (DEALLOCATE, u32(0))
        del kept
        peer.reply(prepared(2, 1), prepared(2, 1))
        first = conn.prepare("SELECT C FROM T")
        again = conn.describe(first)
        assert [peer.received()[0] for _ in range(2)] == [PREPARE, DESCRIBE]
        del first
        peer.reply(complete())
        conn.query("VALUES 2")
        assert peer.received()[0] == QUERY
        del again
        peer.reply(error(-501, "26000", "no such statement"), complete())
        conn.query("VALUES 3")
        assert peer.received() == (DEALLOCATE, u32(2))
        assert peer.received()[0] == QUERY
        peer.reply(prepared(3, 1), complete(), complete())
        lost = conn.prepare("SELECT D FROM T")
        conn.reset()
        del lost
        conn.query("VALUES 4")
        assert [peer.received()[0] for _ in range(3)] == [PREPARE, RESET, QUERY]


def test_an_asyncio_statement_let_go_is_deallocated() -> None:
    """Verifies: [CLIENT Prepared statements] for asyncio, a statement let go."""

    async def main() -> None:
        with Peer() as peer:
            client = await opened_async(peer)
            peer.reply(prepared(0, 1))
            statement = await client.prepare("SELECT A FROM T")
            del statement
            peer.reply(complete(), complete())
            await client.query("VALUES 1")
            sent = await asyncio.to_thread(
                lambda: [peer.received()[0] for _ in range(3)]
            )
            assert sent == [PREPARE, DEALLOCATE, QUERY]
            client.close()

    asyncio.run(main())
