# Transactions

[Contents](README.md)

Every statement runs within a transaction. A session's transaction
begins with its first statement and lasts until the program commits or
rolls it back; under autocommit, each statement is a transaction of its
own. This chapter uses the low-level client, `turborel.client`.

## COMMIT and ROLLBACK

A program ends its transaction with the statements COMMIT and ROLLBACK.
`in_transaction` says whether a transaction is active, as the server
said after the last statement.

```python
from turborel.client import Trust, connect

conn = connect(("127.0.0.1", 7422), "ANN", Trust())
conn.query("CREATE TABLE ACCOUNTS (ID INTEGER PRIMARY KEY, BALANCE INTEGER)")
print(conn.in_transaction)
conn.query("COMMIT")
print(conn.in_transaction)
conn.query("INSERT INTO ACCOUNTS VALUES (1, 100)")
conn.query("ROLLBACK")
print(conn.query("SELECT COUNT(*) FROM ACCOUNTS").rows)
conn.query("COMMIT")
```

```text
True
False
[(0,)]
```

A statement that fails leaves the transaction active, unless its
failure rolled it back; the error's `transaction_active` says which
([Errors and Diagnostics](10-errors.md)). A failure of class 40, as a
serialization failure, 40001, rolled the transaction back, and
`in_transaction` is false after it. TB911, a conflict with another
transaction, undid the statement alone, and the transaction goes on.
The driver runs neither again on its own: the program decides.

A COMMIT in doubt fails with SQLCODE -922, SQLSTATE 08007, an
`OperationalError`: the server cannot say whether the transaction was
committed, as when its commit record was not synced. The driver gives
it as the server told it and never sends the COMMIT again, nor replays
the transaction, nor tries another server or a pooled connection in its
place. The connection is lost. The program decides, as by reading on a
new connection whether the transaction's changes are there.

## Autocommit

With `autocommit` set, each statement is its own transaction: the
server commits it as it succeeds and rolls it back as it fails, with no
COMMIT sent.

```python
conn.autocommit = True
conn.query("INSERT INTO ACCOUNTS VALUES (1, 100)")
print(conn.in_transaction)
try:
    conn.query("INSERT INTO ACCOUNTS VALUES (1, 200)")
except Exception as e:
    print(type(e).__name__, e.sqlstate, e.transaction_active)
print(conn.query("SELECT BALANCE FROM ACCOUNTS").rows)
```

```text
False
IntegrityError 23000 False
[(100,)]
```

## Cursors and locators keep their transaction

A cursor read in parts lives within its transaction
([Prepared Statements](04-prepared-statements.md)). Under autocommit,
the server granting `fetch-ends`, as it does by default, the transaction
ends as the cursor does: committed when the fetch reads its last row or
the cursor is closed, rolled back when a fetch fails. Without
`fetch-ends` the transaction is left to the program.

```python
numbers = conn.prepare("VALUES 1, 2, 3")
conn.open_cursor(numbers, rows=2)
print(conn.in_transaction)
print(conn.fetch(numbers, rows=2).rows, conn.in_transaction)
```

```text
True
[(3,)] False
```

A large object longer than the server's SERVER.LOB_INLINE_BYTES comes
by its locator, which lasts only as long as its transaction; so a result
that sent a locator keeps its transaction active, under autocommit too,
until the program ends it ([Large Objects](06-large-objects.md)).

## Reset and change of user

`reset` returns the session to what it was at login, its user and its
cancel key kept: the transaction rolled back; prepared statements,
cursors and temporary tables gone; each setting back at the database's
value. A rolled-back transaction is told by a notice of SQLSTATE 01T01;
each setting changed back, by a status the connection keeps.

```python
conn.autocommit = False
conn.query("SET TIME ZONE INTERVAL '+02:00' HOUR TO MINUTE")
conn.query("INSERT INTO ACCOUNTS VALUES (2, 50)")
print(conn.setting("SESSION.TIME_ZONE"))
conn.reset()
print([(n.sqlstate, n.diagnostics.severity) for n in conn.take_notices()])
print(conn.setting("SESSION.TIME_ZONE"), conn.in_transaction)
```

```text
+02:00
[('01T01', 'NOTICE')]
+00:00 False
```

`change_user` proves another user, or the same again, over the same
connection, by any mechanism, and renews the session as `reset` does,
under a new cancel key. A refusal fails the connection, whatever its
SQLSTATE, 0P000 of a role not granted among them.

```python
from turborel.client import Scram, connect_local

local = connect_local("/run/turborel.sock", "ANN", Trust())
local.change_user("ANN", Scram("ann's secret"))
print(local.authorization)
local.terminate()
```

```text
ANN
```

## Ending the session

`terminate` ends the session; its transaction, if one is active, is
committed or rolled back as SESSION.COMMIT_AT_END says, ON by default.
`close` never commits: it rolls an active transaction back first, then
ends the session, as the standard API's `close` does and PEP 249 asks,
and so does a pool closing a connection it discards.

## See also

[Running Queries](03-queries.md),
[Prepared Statements](04-prepared-statements.md),
[Statements and Cursors](../client/22-statements.md).
