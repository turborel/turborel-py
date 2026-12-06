"""Live tests of prepared statements released as the program lets go of them."""

from __future__ import annotations

import asyncio
import gc
from typing import TYPE_CHECKING
from urllib.parse import quote

import turborel
from turborel import aio
from turborel.client import Rowset, Trust, connect

if TYPE_CHECKING:
    from live import Live

MANY = 3000
"""Statements prepared on one connection, past SERVER.MAX_STATEMENTS, 1024."""


def uri(live: Live) -> str:
    """A URI of ANN at the live server over TCP, its password given."""
    secret = quote(live.password, safe="")
    roots = f"tls_roots={quote(live.ca, safe='')}"
    return f"turborel://ANN:{secret}@{live.host}:{live.port}/?{roots}"


def test_statements_prepared_per_request_never_fill_the_server(live: Live) -> None:
    """Verifies: [CLIENT Prepared statements] 3000 statements, none past the bound.

    A long-lived connection preparing a statement per request, 3000 in
    all: by the standard API, each text its own, the connection keeping
    128 and deallocating the least used; by the low-level client, each
    let go as its request ends, or dropped with garbage collected, and
    deallocated before the next request. None is refused with TB918.
    """
    with turborel.connect(uri(live)) as db:
        cursor = db.cursor()
        for n in range(MANY):
            cursor.execute(f"VALUES CAST(? AS INTEGER) + {n}", (1,))
            assert cursor.fetchone() == (n + 1,)
        db.rollback()
    conn = connect((live.host, live.port), "ANN", Trust())
    for n in range(MANY):
        statement = conn.prepare(f"VALUES {n}")
        outcome = conn.execute(statement)
        assert isinstance(outcome, Rowset)
        assert outcome.rows == [(n,)]
    for n in range(MANY):
        held: list[object] = [conn.prepare(f"VALUES {n}, {n + 1}")]
        held.append(held)  # A cycle, freed by the collector alone.
        del held
        if n % 500 == 0:
            gc.collect()
    gc.collect()
    conn.query("VALUES 1")
    conn.terminate()


def test_asyncio_statements_prepared_per_request(live: Live) -> None:
    """Verifies: [CLIENT Prepared statements] for asyncio, 3000 statements."""

    async def main() -> None:
        async with await aio.connect(uri(live)) as db:
            cursor = db.cursor()
            for n in range(MANY):
                await cursor.execute(f"VALUES CAST(? AS INTEGER) + {n}", (1,))
            client = db.client
            for n in range(MANY):
                statement = await client.prepare(f"VALUES {n}")
                await client.execute(statement, ())
            await db.rollback()

    asyncio.run(main())
