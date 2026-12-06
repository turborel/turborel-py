"""Prepared statements and their cursors [CLIENT Prepared statements].

A statement is prepared once under the client's own number, then
executed with values for its `?` marks as many times as wanted [PROTOCOL
Prepare 'P'] [PROTOCOL Execute 'E']. A query's cursor gives its rows a
batch at a time, Suspended saying more are left [PROTOCOL Fetch 'F'], and
is closed [PROTOCOL Close 'C']; with `cursors`, several cursors of one
statement are open at once, each by a number of the program's; with
`describe`, a statement or an open cursor is described again [PROTOCOL
Describe 'Y'].
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from turborel._codec import requests
from turborel._codec.called import CalledParameter, ParameterMode
from turborel._codec.orientation import Orientation
from turborel._codec.replies import Complete, Description, Error, Prepared
from turborel._errors import Error as Failed
from turborel._session.capabilities import CURSORS, DESCRIBE, FETCH_ENDS, SCROLL
from turborel._session.ops import Send, receive
from turborel._statements.queries import Rowset, rows

if TYPE_CHECKING:
    from collections.abc import Sequence

    from turborel._codec.called import Called
    from turborel._codec.composites import Column, Parameter
    from turborel._session.ops import Steps
    from turborel._session.state import Session
    from turborel._statements.queries import Outcome

_U32_SPAN = 1 << 32


@dataclass(frozen=True, slots=True, weakref_slot=True)
class Statement:
    """A prepared statement: its number, the type each `?` takes, its columns."""

    number: int
    parameters: tuple[Parameter, ...]
    """Its input parameters, the values an execution gives, in the order of
    their `?` marks: of a CALL, not those of OUT parameters."""
    columns: tuple[Column, ...]
    """A query's columns; of a CALL, one for each `?` of an OUT or INOUT
    parameter, in the procedure's parameters' order; none of another."""
    called: Called | None = None
    """With `parameter-modes`, of a CALL of an SQL-invoked procedure: the
    procedure and each `?` with its parameter's mode and position."""

    @property
    def procedure(self) -> tuple[str, str] | None:
        """Of a CALL, the procedure's schema and specific name, where told."""
        return None if self.called is None else (self.called.schema, self.called.name)

    @property
    def marks(self) -> tuple[CalledParameter, ...]:
        """Each `?` in the order written, with its mode, position and type.

        Of a CALL, as the server told them with `parameter-modes`, OUT ones
        too; else each an input, IN, of no position [CLIENT Prepared
        statements].
        """
        if self.called is not None:
            return self.called.parameters
        return tuple(
            CalledParameter(ParameterMode.IN, None, p) for p in self.parameters
        )


@dataclass(frozen=True, slots=True)
class Batch:
    """A cursor's rows sent at once, and whether it has more."""

    rows: list[tuple[object, ...]]
    more: bool


def completion(session: Session) -> Steps[Complete]:
    """A request's Complete, or its Error raised."""
    reply = yield from receive(session)
    if isinstance(reply, Complete):
        return reply
    if isinstance(reply, Error):
        raise session.failed(reply.failure)
    raise session.lose_by("the server sent no completion")


def _prepared(session: Session) -> Steps[Statement]:
    reply = yield from receive(session)
    if isinstance(reply, Prepared):
        made = Statement(reply.statement, reply.parameters, reply.columns, reply.called)
        # Released on the server once the program holds no object of it.
        session.hold(made, made.number)
        return made
    if isinstance(reply, Error):
        raise session.failed(reply.failure)
    raise session.lose_by("the server sent no Prepared")


def prepare(session: Session, sql: str) -> Steps[Statement]:
    """`sql` prepared under the session's next number."""
    number = session.next_statement
    session.next_statement = (number + 1) % _U32_SPAN
    yield Send(requests.Prepare(number, sql).encode())
    return (yield from _prepared(session))


def _execute(
    session: Session,
    cursor: tuple[Statement, int, bool],
    values: Sequence[object],
    rows_now: int,
    *,
    scroll: bool = False,
) -> Send:
    """An Execute of the statement's cursor, ending the transaction if `ends`."""
    statement, number, ends = cursor
    sent = requests.Execute(
        statement.number,
        values,
        rows=rows_now,
        ends=ends,
        attributes=session.told.query_attributes(),
        cursor=number,
        scroll=scroll,
    )
    return Send(sent.encode())


def execute(
    session: Session, statement: Statement, values: Sequence[object]
) -> Steps[Outcome]:
    """The statement executed with `values`: a query's rows whole, or its completion."""
    yield _execute(session, (statement, 0, session.autocommit), values, 0)
    return (yield from execute_reply(session, statement))


def execute_reply(session: Session, statement: Statement) -> Steps[Outcome]:
    """The reply to an Execute of `statement`: a query's rows, or its completion."""
    if not statement.columns:
        return (yield from completion(session))
    found, _ = yield from rows(session)
    return Rowset(statement.columns, found)


def execute_request(
    session: Session, statement: Statement, values: Sequence[object], *, ends: bool
) -> bytes:
    """An Execute of `statement`, all its rows, ending its transaction if `ends`."""
    return _execute(session, (statement, 0, ends), values, 0).data


def open_cursor(
    session: Session,
    cursor: tuple[Statement, int],
    values: Sequence[object],
    rows_now: int,
    *,
    scroll: bool = False,
) -> Steps[Batch]:
    """A query's cursor opened, scrollable if `scroll`, its first `rows_now` rows.

    0 rows is all of them. A scrollable cursor needs `scroll`; it stays
    open past its last row, until it is closed or its transaction ends.
    """
    statement, number = cursor
    session.needs(CURSORS, ok=number == 0)
    session.needs(SCROLL, ok=not scroll)
    # Under autocommit a cursor ends its transaction as it ends, with
    # `fetch-ends`, a scrollable one at its Close alone; without, the
    # transaction is left to the program.
    ends = session.autocommit and FETCH_ENDS in session.told.granted
    sent = _execute(session, (statement, number, ends), values, rows_now, scroll=scroll)
    yield sent
    found, more = yield from rows(session)
    return Batch(found, more)


def fetch(
    session: Session,
    cursor: tuple[Statement, int],
    rows_now: int,
    to: Orientation = Orientation.NEXT,
) -> Steps[Batch]:
    """At most `rows_now` rows of an open cursor (0 for all), moved by `to` first.

    A move other than NEXT needs `scroll` and a scrollable cursor; the row
    moved to is the first given.
    """
    statement, number = cursor
    session.needs(CURSORS, ok=number == 0)
    session.needs(SCROLL, ok=to == Orientation.NEXT)
    sent = requests.Fetch(
        statement.number, rows=rows_now, cursor=number, orientation=to
    )
    yield Send(sent.encode())
    found, more = yield from rows(session)
    return Batch(found, more)


def close(session: Session, cursor: tuple[Statement, int]) -> Steps[None]:
    """An open cursor closed."""
    statement, number = cursor
    session.needs(CURSORS, ok=number == 0)
    yield Send(requests.Close(statement.number, cursor=number).encode())
    yield from completion(session)


def describe(session: Session, statement: Statement) -> Steps[Statement]:
    """A prepared statement described again: its parameters and columns."""
    session.needs(DESCRIBE)
    yield Send(requests.Describe(statement.number).encode())
    return (yield from _prepared(session))


def describe_cursor(
    session: Session, cursor: tuple[Statement, int]
) -> Steps[tuple[Column, ...]]:
    """An open cursor's columns."""
    statement, number = cursor
    session.needs(DESCRIBE)
    yield Send(requests.Describe(statement.number, cursor=number).encode())
    # Answered by a Description alone, which no rows follow.
    reply = yield from receive(session, one=True)
    if isinstance(reply, Description):
        return reply.columns
    if isinstance(reply, Error):
        raise session.failed(reply.failure)
    raise session.lose_by("the server sent no Description")


def deallocate(session: Session, statement: Statement) -> Steps[None]:
    """A prepared statement destroyed."""
    session.released(statement.number)
    yield Send(requests.Deallocate(statement.number).encode())
    yield from completion(session)


STATEMENT_GONE = "26000"
"""SQLSTATE 26000: no such prepared statement, as one a reset destroyed."""


def release_dropped(session: Session) -> Steps[None]:
    """Deallocate each statement the program let go of, before its next request.

    The server holds at most SERVER.MAX_STATEMENTS of a connection's, so a
    statement no object of which the program holds is destroyed on the
    server, a 26000 of one gone already let go.
    """
    while session.dropped and session.lost is None and not session.copying:
        number = session.dropped.pop()
        yield Send(requests.Deallocate(number).encode())
        try:
            yield from completion(session)
        except Failed as e:
            if e.sqlstate != STATEMENT_GONE:
                raise
