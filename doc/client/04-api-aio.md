# turborel.aio

[Contents](README.md)

## NAME

`turborel.aio`: the standard API for asyncio, its waits coroutines.

## SYNOPSIS

```python
await turborel.aio.connect(dsn=None, **settings) -> Connection
async with await turborel.aio.connect(...) as conn: ...
conn.cursor(scrollable=False) -> Cursor
await conn.commit() | await conn.rollback() | await conn.close()
await cursor.execute(operation, parameters=None)
await cursor.executemany(operation, seq_of_parameters)
await cursor.fetchone() | await cursor.fetchmany(size) | await cursor.fetchall()
await cursor.scroll(value, mode="relative") | cursor.rownumber
async for row in cursor: ...

client = conn.client
await client.open_cursor(statement, values=(), rows=0, cursor=0) -> Batch
await client.fetch(statement, rows=0, cursor=0) -> Batch
await client.close_cursor(statement, cursor=0)
await client.open_scrollable(statement, values=(), rows=0, cursor=0) -> Batch
await client.fetch_scrolled(statement, to, rows=0, cursor=0) -> Batch
```

## DESCRIPTION

The same objects as the blocking interface's, with the same names,
type objects, constructors and exceptions; each method that waits on
the server is a coroutine. A connection behaves as the blocking
[Connection](02-api-connection.md) does and a cursor as the
[Cursor](03-api-cursor.md) does, but that a context of either is
`async with`, and a cursor iterates by `async for`. A cursor made by
`cursor(scrollable=True)` scrolls as the blocking one does, over a
cursor the server holds open scrollable where it grants `scroll`, else
over its rows held.

Beneath is an asyncio client that runs the low-level client's own
requests, each step awaited, over asyncio's streams: TCP, a Unix socket,
or TLS begun on the same port. On Windows a named pipe's reads and
writes run in asyncio's threads. It connects by settings as the
blocking client does: each host in order or at random, TLS by mode,
SCRAM bound by the server's certificate, a server of the role asked.
A connection's `client` gives it, for `ping`, `reset`, `setting` and
the like, and a query's cursor, forward-only or scrollable, each method
as the blocking client's of its name ([Statements and
Cursors](22-statements.md)). Pipelines, pools, copy and large objects
are the blocking low-level client's.

## ERRORS

As the blocking interface gives them.

## EXAMPLES

```python
import asyncio

from turborel import aio


async def main():
    async with await aio.connect(
        host="127.0.0.1", port=7422, user="ANN", tls_roots="/etc/turborel/ca.pem"
    ) as conn:
        cursor = conn.cursor()
        await cursor.execute("VALUES 1, 2, 3")
        print([row async for row in cursor])


asyncio.run(main())
```

```text
[(1,), (2,), (3,)]
```

```python
async def scrolled():
    async with await aio.connect(
        host="127.0.0.1", port=7422, user="ANN", tls_roots="/etc/turborel/ca.pem"
    ) as conn:
        cursor = conn.cursor(scrollable=True)
        await cursor.execute("VALUES 10, 20, 30")
        await cursor.scroll(2, mode="absolute")
        print(await cursor.fetchone(), cursor.rownumber)
        await cursor.scroll(-2)
        print(await cursor.fetchall())


asyncio.run(scrolled())
```

```text
(30,) 3
[(20,), (30,)]
```

## SEE ALSO

[The turborel Module](01-api-module.md), [Connection](02-api-connection.md),
[Cursor](03-api-cursor.md).
