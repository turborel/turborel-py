# Appendix B: Errors

[Contents](README.md)

A failure reaches a program as one of PEP 249's exceptions, of the
module `turborel`, chosen by its SQLSTATE's class, as this table gives.
Each carries its SQLCODE and SQLSTATE, by which a program tells one
failure from another
([Errors and Diagnostics](../user/10-errors.md)).

## By SQLSTATE class

| Class | What | Exception | Ends the connection |
|---|---|---|---|
| 07 | dynamic SQL error | `ProgrammingError` | |
| 08 | connection exception | `OperationalError` | yes, but 08003 |
| 0A | feature not supported | `NotSupportedError` | |
| 21 | cardinality violation | `ProgrammingError` | |
| 22 | data exception | `DataError` | |
| 23 | integrity constraint violation | `IntegrityError` | |
| 24 | invalid cursor state | `InternalError` | |
| 25 | invalid transaction state | `InternalError` | |
| 26 | invalid SQL statement name | `ProgrammingError` | |
| 27 | triggered data change violation | `OperationalError` | |
| 28 | invalid authorization specification | `OperationalError` | of SQLCODE -919, at login or of a user dropped |
| 2A | syntax error or access rule violation, of an older server | `ProgrammingError` | |
| 2B | dependent privilege descriptors still exist | `InternalError` | |
| 2D | invalid transaction termination | `InternalError` | |
| 2E | invalid connection name | `ProgrammingError` | |
| 34 | invalid cursor name | `ProgrammingError` | |
| 37 | syntax error or access rule violation in dynamic SQL, of an older server | `ProgrammingError` | |
| 3D | invalid catalog name | `ProgrammingError` | |
| 3F | invalid schema name | `ProgrammingError` | |
| 40 | transaction rollback | `OperationalError` | |
| 42 | syntax error or access rule violation, run or prepared | `ProgrammingError` | |
| 44 | with check option violation | `ProgrammingError` | |
| 53 | insufficient resources | `OperationalError` | |
| 54 | program limit exceeded | `OperationalError` | |
| 55 | object not in prerequisite state | `OperationalError` | |
| 57 | operator intervention | `OperationalError` | |
| 58 | system error | `OperationalError` | |
| TB | Turborel's own, TB910 apart | `OperationalError` | TBS01 and TBR04, closed by the driver |
| TB910 | an interface used wrongly | `InterfaceError` | |
| any other | | `DatabaseError` | |

A failure of the connection's stream, which the driver raises as
SQLCODE -919 and SQLSTATE 08006, ends the connection too; so does a
session the server no longer serves, as of a service before it
restarted, which it refuses with 08006.

A login the server rejects while its database is opened again in
place, as a replica's node starts, is deposed or takes over, or while a
replica's database made anew, or whose log was lost, awaits its group's
state, fails with SQLSTATE 08T02, an `OperationalError`: the
credentials were not refused, and the refusal passes once the database
is open or the state is installed. The driver
connects again on its own within `connect_timeout`
([Settings](../client/26-settings.md)), each wait twice the one before
and at least a millisecond;
with several servers the next is tried in each round, as after any
failure. A refusal of 08T01 is not to be
retried: it is given as the server told it, and no next server is
tried. A server may refuse before it reads the Hello, as past
SERVER.MAX_CONNECTIONS, with one Error, 08004, and close; the driver,
its Hello unwritten, reads that Error and gives it.

A login refused with 53100, as the database waits for room under its
STORAGE.MAX_BYTES, passes to the next server, and no round of the
servers is made again for it, as only an operator ends that wait; a
statement's 53100 keeps the connection. A failure of class 28 with
SQLCODE -919 ends the connection, at login and when the session's user
is dropped, 28000, as the server ends it. A statement's class 28 has
another SQLCODE and keeps the connection, as 28T02, a cluster node's
certificate bound to other ranges, and the 28000 of SET SESSION
AUTHORIZATION do; 28T02 is never retried (Turborel's RULES.md D3720).

A server answering TBS01, its database on a store a newer opener took,
or TBR04, a member removed from its replica group, serves nothing, not
even a read, until it is stopped. The driver gives that failure whole,
closes the connection without waiting for the server to end it, and
never sends to it again; with several servers, the next connection goes
to the next ([Settings](../client/26-settings.md)). A failure of class
40 rolled the transaction back, and the driver takes it as ended; TB911
undid the statement alone, the transaction going on. Neither is run
again on the driver's own, nor any other failure: TB918, TB910 to TB916
and class 25 are each given as the server sent it, the connection kept,
25007 among them, of a transaction over ranges whose branch on another
range would change both definitions and rows.

A COMMIT in doubt fails with SQLCODE -922 and SQLSTATE 08007: whether
the transaction was committed is unknown. The driver gives it as the
server told it and never retries it: it sends the COMMIT once, replays
no transaction, and tries no other server or pooled connection in its
place ([Transactions](../user/05-transactions.md)).

## Turborel's own SQLSTATEs

| SQLSTATE | SQLCODE | What |
|---|---|---|
| TB910 | -910 | an interface used wrongly |
| TB920 | -920 | a statement cancelled |
| TBR01 | -920 | a replica had not applied the commit position of REPLICATION.READ_AFTER in time |
| TBD01 | -910 | a debugger's request its target's state does not allow ([Debugging Routines](../client/31-debugging.md)) |
| 01T01 | | a notice: Reset or ChangeUser rolled back the transaction that was active |
| 01T03 | | a notice before Ready: the user's default role, granted no more, passed over |
| 08T01 | -919 | the connection refused while its database is held REFUSED: not to be retried |
| 08T02 | -919 | a login refused while the database is opened again in place, or while a replica's database made anew, or whose log was lost, awaits its group's state: connected again within the connect timeout |
| 08T03 | -919 | a login sent on, as the node does not write the range named: the node its detail names connected to at once, as far as three times |
| 08T05 | -919 | a login naming no range and no database refused by a node of several ranges with no default range, its message naming the ranges: passed for the next server |
| TBS01 | -917 | a database on a store whose directory a newer opener took, serving nothing until it is stopped: the connection closed by the driver |
| TBR04 | -917 | a member removed from its replica group, serving nothing until its server is stopped: the connection closed by the driver |
| 28T02 | -104 | a cluster node's certificate bound to other ranges: the connection kept, never retried |
| TB911 | -911 | a conflict with another transaction: the statement undone, the transaction going on |
| TB918 | -918 | a memory budget, a buffer pool, EXECUTOR.MAX_ITERATIONS or a STATEMENT LIMIT spent: the statement failed |

## Raised by the driver

| SQLSTATE | SQLCODE | Exception | When |
|---|---|---|---|
| 08006 | -919 | `OperationalError` | the server cannot be reached; a TLS handshake fails; a wait runs out; a reply is malformed, out of turn or too long; a capability not granted is needed; query attributes past their bounds |
| 08001 | -919 | `OperationalError` | connection attributes past their bounds, before anything is sent |
| TB916 | -916 | `OperationalError` | a reply holds a value the driver cannot take; the connection goes on |
| 28000 | -919 | `OperationalError` | a password, or SCRAM, would go over plain TCP |
| 22000 | -301 | `DataError` | a value of a type the protocol cannot carry |
| 22003 | -301 | `DataError` | a number its field cannot hold |
| 22008 | -301 | `DataError` | a datetime its fields cannot hold |
| 2200M | -301 | `DataError` | an XML value's nodes asked for, its text not well-formed |
| 0A000 | -900 | `NotSupportedError` | a value past the protocol's limits, sent or received |
| 22000 | -301 | `DataError` | a large object held whole freed or held as if by a locator |
| 22000 | -301 | `ImportFailure` | an import whose input cannot be read |
| TB910 | -910 | `InterfaceError` | an interface used wrongly; a request while a copy is under way |

[Errors](../client/30-errors.md) gives each at length.
