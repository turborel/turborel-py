# Statements and Cursors

[Contents](README.md)

## NAME

`turborel.client.Connection`: running statements, prepared statements
and their cursors, and what each completion told.

## SYNOPSIS

```python
conn.query(sql) -> Rowset | Complete
conn.query_into(sql, sink) -> int | Complete
conn.query_many(sql) -> Ran
conn.set_query_attributes(attributes)

conn.prepare(sql) -> Statement
statement.marks, statement.procedure, statement.called
conn.execute(statement, values=()) -> Rowset | Complete
conn.open_cursor(statement, values=(), rows=0, cursor=0) -> Batch
conn.fetch(statement, rows=0, cursor=0) -> Batch
conn.close_cursor(statement, cursor=0)
conn.open_scrollable(statement, values=(), rows=0, cursor=0) -> Batch
conn.fetch_scrolled(statement, to, rows=0, cursor=0) -> Batch
Orientation.NEXT | PRIOR | FIRST | LAST | Orientation.absolute(j) | Orientation.relative(j)
conn.describe(statement) -> Statement
conn.describe_cursor(statement, cursor=0) -> tuple[Column, ...]
conn.deallocate(statement)

conn.autocommit, conn.in_transaction
conn.rows_affected, conn.last_generated, conn.server_time
conn.commit_position, conn.warning, conn.conditions, conn.take_conditions()
```

## DESCRIPTION

**Running a statement.** `query` sends one statement and reads its
outcome whole: a `Rowset` of a query's `columns` and `rows`, each row a
tuple, or a `Complete` of another statement, its `sqlcode` and
`sqlstate`. `query_into` gives a query's rows to `sink` instead, a batch
at a time as they come: `sink.columns(columns)` once, then
`sink.rows(rows)` for each batch; it returns the rows given, or another
statement's `Complete`. A statement that changes no row completes with
SQLCODE 100 and SQLSTATE 02000.

**Several statements.** `query_many` sends a text of several
statements as one request, which needs `multi-statement`. The server
runs them in turn and stops at the first failure. The `Ran` it gives
holds `outcomes`, one for each statement run, and `failure`, the
exception of the one that failed, or None. A text of no statement gives
one `Complete`. A failure of the connection is raised, not held.

**Query attributes.** `set_query_attributes` takes pairs of a name and
a value, which every later statement carries until they are set again,
and which SQL reads by QUERY_ATTRIBUTE; it needs `query-attributes`
unless the pairs are none. At most 32 pairs, each name of 1 to 64 bytes
and each value of at most 1024, are taken; more are refused, nothing
sent, the connection kept.

**Prepared statements.** `prepare` prepares `sql`, its dynamic
parameters written `?`, under the connection's next statement number.
The `Statement` holds its `number`, its `parameters`, each a `Parameter`
of a `data_type`, the inputs an execution gives values for, in the order
of their marks, and its `columns`: a query's, or a CALL's, one for each
`?` of an OUT or INOUT parameter, in the order of the procedure's
parameters; none of another statement. `execute` runs it with `values`,
one for each input, as `query` runs a statement; a CALL's output values
come back as its one row. A statement lasts until it is deallocated or
the session reset, across transactions. A connection holds at most
SERVER.MAX_STATEMENTS of them, 1024 by default, past which a Prepare
fails with TB918, so a statement the program lets go of is released
too: once no `Statement` of it is held, as Python frees it or its
garbage is collected, it is deallocated on the server before the
connection's next request, a 26000 of one gone already let go.
`deallocate` releases it at once, and a statement `describe` gave anew
lives while either object of it does.

**Parameter modes.** With `parameter-modes`, which connecting asks for,
a CALL of an SQL-invoked procedure is prepared with its `called`, a
`Called` of the procedure's `schema` and specific `name` and each `?`
of the statement in the order written, OUT ones too: a `CalledParameter`
of its `mode`, a `ParameterMode` of `IN`, `INOUT` or `OUT`, its
`position`, the ordinal position of the parameter whose argument holds
it, and its `parameter`. `procedure` gives the schema and name;
`marks` each `?`, of another statement each IN, of no position. An OUT
`?` takes no value: an execution gives values for the others alone.

**Cursors.** `open_cursor` executes a query and takes at most `rows` of
its rows, all if 0; `fetch` takes the next `rows`; `close_cursor` closes
the cursor before its end. Each gives a `Batch`, its `rows` and whether
`more` are left; the cursor closes itself when its last row is read. A
cursor's number is 0 unless `cursor` gives another, which needs
`cursors`; with it, several cursors of one statement are open at once.

**Scrollable cursors.** Granted `scroll` *(extension)*, which connecting
asks for, `open_scrollable` opens a query's cursor scrollable and takes
its first `rows`, and `fetch_scrolled` moves it by an `Orientation`
first: `NEXT`, `PRIOR`, `FIRST`, `LAST`, `absolute(j)`, the `j`th row,
from the last if `j` is negative, or `relative(j)`, `j` rows on, or back
if `j` is negative. The row it moves to is the first it gives, each
after it the next. A move before the first row or after the last gives
none, `more` false, and leaves the cursor there. A scrollable cursor is
read-only and stays open past its last row, until `close_cursor` closes
it or its transaction ends; under autocommit, with `fetch-ends`, its
close ends the transaction. A failed move leaves the cursor where it
was; a move other than NEXT of a cursor not opened scrollable fails
with SQLSTATE 42000, the cursor open as it was.

**A cursor past its transaction.** A transaction's end closes every
cursor opened in it, forward or scrollable, whatever ends it: COMMIT,
ROLLBACK, a statement under autocommit, or a cursor's own end with
`fetch-ends` (Turborel's RULES.md D3680). A `fetch` or `close_cursor` of
a cursor so closed fails with SQLSTATE 24000, and `open_cursor`,
`open_scrollable` or `execute` of its statement opens it anew, with no
close before it.

**Describing.** `describe` gives a statement's parameters and columns
as the server has them now; `describe_cursor` an open cursor's columns.
Both need `describe`.

**Columns.** A `Column` holds its `name`, None of a column with none,
its `data_type`, the type its values are read by, and `not_null`. With
`declared-types`, which connecting asks for, it holds `declared` too, a
`Declared` of the type it was declared with: its `name`, as the
Information Schema's DATA_TYPE gives it, and its type as SQL `written`.
A data type stands for several declared types, so INTEGER and
NUMERIC(10,0) are both `ExactType(precision=10, scale=0)`;
`type_written` gives the declared type where the server told it, else
the type its data type says, NUMERIC(10,0).

**Transactions.** A transaction begins with the session's first
statement and lasts until COMMIT or ROLLBACK. `in_transaction` says
whether one is active, as the server said after the last request. With
`autocommit` true each statement is its own transaction, ended with it:
committed as it succeeds, rolled back as it fails. A cursor opened under
autocommit, the server granting `fetch-ends`, ends its transaction as it
ends: committed by the fetch that reads its last row or by its close,
rolled back by a fetch that fails. A result that sent a large object's
locator keeps its transaction active.

**What a completion told.** After each statement:

| Member | What | Capability |
|---|---|---|
| `rows_affected` | the rows it changed, or a query returned; None if not told | `row-counts` |
| `last_generated` | the identity values an INSERT generated, as SQL writes them, in its rows' order | `generated-values` |
| `server_time` | a `Timing`: `total`, `queued` and `locks`, in microseconds; None if not told | `row-counts` |
| `commit_position` | the log position of the last commit, kept until another; None if never told | `commit-position` |
| `warning` | the SQLSTATE of its warning, of class 01, or None | |
| `conditions`, `take_conditions()` | each condition it raised, a `Failure`; taken, so each is told once | `conditions` |

Without `conditions` a statement's conditions come as notices, with
`notices` ([Connections](21-connections.md)).

## ERRORS

| Condition | SQLCODE, SQLSTATE |
|---|---|
| The statement's failure, as the server gave it | the server's |
| `query_many`, a numbered cursor, `describe`, `describe_cursor`, query attributes, `open_scrollable` or a move other than NEXT without their capability, before anything is sent | -919, 08006 |
| Query attributes past the protocol's bounds, more than 32, a name not of 1 to 64 bytes or a value of more than 1024, nothing sent | -919, 08006 |
| A move other than NEXT of a cursor not opened scrollable, the cursor open as it was | the server's, 42000 |
| A cursor not open fetched, closed or described; one open opened again, or its statement deallocated or prepared again | the server's, 24000 |
| A statement deallocated, or of no such number | the server's, 26000 |
| A value of a type the protocol cannot carry | -301, 22000 |
| A value its field cannot hold | -301, 22003 or 22008 |
| A parameter mode of another code than 1, 2 or 4, or a position of 0, in a Prepared | -919, 08006, the connection lost |
| A reply holding a value the driver cannot take, the rest of the statement's replies read past, the connection kept | -916, TB916; past a limit, -900, 0A000 |
| A reply out of turn, or malformed | -919, 08006, the connection lost |

## EXAMPLES

```python
from turborel.client import Trust, connect

conn = connect(("127.0.0.1", 7422), "ANN", Trust())
statement = conn.prepare("VALUES 1, 2, 3")
conn.open_cursor(statement, rows=1, cursor=1)
conn.open_cursor(statement, rows=2, cursor=2)
print(conn.describe_cursor(statement, cursor=1))
print(conn.fetch(statement, cursor=1))
conn.close_cursor(statement, cursor=2)
conn.deallocate(statement)
```

```text
(Column(name=None, data_type=ExactType(precision=1, scale=0), not_null=False, declared=Declared(name='NUMERIC', written='NUMERIC(1,0)')),)
Batch(rows=[(2,), (3,)], more=False)
```

```python
from turborel.client import Orientation

steps = conn.prepare("VALUES 10, 20, 30, 40")
print(conn.open_scrollable(steps, rows=1))
print(conn.fetch_scrolled(steps, Orientation.LAST, rows=1))
print(conn.fetch_scrolled(steps, Orientation.relative(-2), rows=2))
print(conn.fetch_scrolled(steps, Orientation.absolute(9), rows=1))
conn.close_cursor(steps)
```

```text
Batch(rows=[(10,)], more=True)
Batch(rows=[(40,)], more=True)
Batch(rows=[(20,), (30,)], more=True)
Batch(rows=[], more=False)
```

```python
ran = conn.query_many("VALUES 1; VALUES 2")
print([outcome.rows for outcome in ran.outcomes], ran.failure)
print(conn.server_time)
```

```text
[[(1,)], [(2,)]] None
Timing(total=4, queued=0, locks=0)
```

## SEE ALSO

[Running Queries](../user/03-queries.md),
[Prepared Statements](../user/04-prepared-statements.md),
[Transactions](../user/05-transactions.md),
[Errors](30-errors.md).
