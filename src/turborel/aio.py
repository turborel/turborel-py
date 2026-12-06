"""turborel.aio: the standard API for asyncio, its waits coroutines [DESIGN] D2.

The same objects as PEP 249's, in `turborel`: `connect`, a connection
and its cursors, the same exceptions, type objects and constructors;
each method that waits on the server is a coroutine, run by the same
requests as the blocking interface's, each step awaited, scrollable
cursors as the blocking interface's too. A connection
begins a transaction with its first statement and ends it by `commit`
or `rollback`; one closed with a transaction active rolls it back.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self

from turborel._aio.connect import connect as connect_settings
from turborel._api import calls
from turborel._api.dbapi import KEPT_STATEMENTS, STATEMENT_GONE, Statements, options_of
from turborel._api.results import ARRAYSIZE, Results, parameters_of
from turborel._api.scrolled import AsyncScrolled, forward_only
from turborel._api.types import (
    BINARY,
    DATETIME,
    NUMBER,
    ROWID,
    STRING,
    Binary,
    Date,
    DateFromTicks,
    Time,
    TimeFromTicks,
    Timestamp,
    TimestampFromTicks,
)
from turborel._errors import (
    DatabaseError,
    DataError,
    Error,
    IntegrityError,
    InterfaceError,
    InternalError,
    NotSupportedError,
    OperationalError,
    ProgrammingError,
    Warning,  # noqa: A004  # PEP 249 names it.
    misuse,
)
from turborel._pipeline.pipelines import Execute
from turborel._session.capabilities import CURSORS, SCROLL
from turborel._settings.settings import Settings
from turborel._statements.queries import Rowset

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence
    from types import TracebackType

    from turborel._aio.client import AsyncClient
    from turborel._api.calls import ParameterDescription
    from turborel._api.results import Description
    from turborel._statements.prepared import Statement
    from turborel._statements.queries import Outcome

apilevel: Final = "2.0"
"""The DB-API level the interface follows, PEP 249's 2.0."""
paramstyle: Final = "qmark"
"""Parameters are marked `?`."""
threadsafety: Final = 1
"""Tasks of one loop may share the module, not a connection."""


async def connect(dsn: str | None = None, **settings: object) -> Connection:
    """A connection, as the settings say, as `turborel.connect` makes one.

    Raises:
        OperationalError: SQLSTATE 08001, of settings that cannot be read
            or no server kept; 28000 of a user refused.
        Error: As the server refuses the login.
    """
    return Connection(
        await connect_settings(Settings.resolve(options_of(dsn, settings)))
    )


class Connection:
    """A connection of the asyncio interface."""

    Warning = Warning
    Error = Error
    InterfaceError = InterfaceError
    DatabaseError = DatabaseError
    DataError = DataError
    OperationalError = OperationalError
    IntegrityError = IntegrityError
    InternalError = InternalError
    ProgrammingError = ProgrammingError
    NotSupportedError = NotSupportedError

    def __init__(self, client: AsyncClient) -> None:
        """The asyncio interface's connection over `client`."""
        self._client: AsyncClient | None = client
        self._statements = Statements()
        self._cursors = 0

    async def __aenter__(self) -> Self:
        """The connection."""
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Commit, or of an exception roll back; then close."""
        try:
            if kind is None:
                await self.commit()
        finally:
            await self.close()

    @property
    def client(self) -> AsyncClient:
        """The asyncio client's connection.

        Raises:
            InterfaceError: SQLSTATE TB910, once the connection is closed.
        """
        if self._client is None:
            msg = "the connection is closed"
            raise misuse(msg)
        return self._client

    @property
    def closed(self) -> bool:
        """Whether it is closed."""
        return self._client is None

    @property
    def autocommit(self) -> bool:
        """Whether each statement is its own transaction; off by default."""
        return self.client.autocommit

    @autocommit.setter
    def autocommit(self, on: bool) -> None:
        self.client.autocommit = on

    @property
    def in_transaction(self) -> bool:
        """Whether a transaction is active, as the server last said."""
        return self.client.in_transaction

    def cursor(self, *, scrollable: bool = False) -> Cursor:
        """A new cursor, forward-only unless `scrollable`, as the blocking one's."""
        client = self.client
        if not scrollable:
            return Cursor(self, client)
        number = 0
        if CURSORS in client.granted:
            self._cursors += 1
            number = self._cursors
        return Cursor(self, client, scroll=number)

    async def commit(self) -> None:
        """Commit the transaction, if one is active."""
        if self.client.in_transaction:
            await self.client.query("COMMIT")

    async def rollback(self) -> None:
        """Roll the transaction back, if one is active."""
        if self.client.in_transaction:
            await self.client.query("ROLLBACK")

    async def close(self) -> None:
        """Close it, an active transaction rolled back first; again, nothing."""
        client, self._client = self._client, None
        if client is None:
            return
        try:
            if client.in_transaction and not client.is_lost:
                await client.query("ROLLBACK")
            if not client.is_lost:
                await client.terminate()
        except Error:
            client.close()

    async def _prepared(self, sql: str) -> Statement:
        found = self._statements.get(sql)
        if found is not None:
            return found
        statement = await self.client.prepare(sql)
        dropped = self._statements.put(sql, statement)
        if dropped is not None:
            await self.client.deallocate(dropped)
        return statement

    async def _execute(self, sql: str, values: tuple[object, ...]) -> Outcome:
        statement = await self._prepared(sql)
        try:
            return await self.client.execute(statement, values)
        except ProgrammingError as e:
            if e.sqlstate != STATEMENT_GONE:
                raise
            self.client._gone(statement.number)  # noqa: SLF001  # Its own.
            self._statements.forget(sql)
            return await self.client.execute(await self._prepared(sql), values)

    async def _scrolled(
        self, sql: str, values: tuple[object, ...], number: int
    ) -> AsyncScrolled:
        statement = await self._prepared(sql)
        try:
            scrolled = AsyncScrolled(self.client, (statement, number))
            await scrolled.open(values)
        except ProgrammingError as e:
            if e.sqlstate != STATEMENT_GONE:
                raise
            self.client._gone(statement.number)  # noqa: SLF001  # Its own.
            self._statements.forget(sql)
            scrolled = AsyncScrolled(self.client, (await self._prepared(sql), number))
            await scrolled.open(values)
        return scrolled

    async def _call(
        self, sql: str, values: tuple[object, ...]
    ) -> tuple[Statement, Outcome]:
        statement = await self._prepared(sql)
        try:
            inputs = calls.inputs_of(statement, values)
            return statement, await self.client.execute(statement, inputs)
        except ProgrammingError as e:
            if e.sqlstate != STATEMENT_GONE:
                raise
            self.client._gone(statement.number)  # noqa: SLF001  # Its own.
            self._statements.forget(sql)
            statement = await self._prepared(sql)
            inputs = calls.inputs_of(statement, values)
            return statement, await self.client.execute(statement, inputs)

    async def _execute_many(
        self, sql: str, sets: Sequence[tuple[object, ...]]
    ) -> list[Outcome]:
        statement = await self._prepared(sql)
        outcomes = await self.client.pipeline(
            [Execute(statement, v) for v in sets], skip=True
        )
        for outcome in outcomes:
            if isinstance(outcome, Error):
                raise outcome
        return outcomes  # type: ignore[return-value]  # None failed, none skipped.


class Cursor:
    """A cursor of the asyncio interface: a statement run, its rows fetched in order."""

    def __init__(
        self, connection: Connection, client: AsyncClient, scroll: int | None = None
    ) -> None:
        """A cursor of `connection`, over its `client`; scrollable, of a number."""
        self.connection = connection
        self._client: AsyncClient | None = client
        self._results = Results()
        self.arraysize = ARRAYSIZE
        self._scroll = scroll
        """The number of its scrollable cursor on the server; None, forward-only."""
        self._scrolled: AsyncScrolled | None = None

    async def __aenter__(self) -> Self:
        """The cursor."""
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close it."""
        await self.close()

    async def __aiter__(self) -> AsyncIterator[tuple[object, ...]]:
        """Its rows, from the next."""
        while (row := await self.fetchone()) is not None:
            yield row

    @property
    def description(self) -> tuple[Description, ...] | None:
        """The last query's columns, seven items each; None of another statement."""
        return self._results.description

    @property
    def parameters(self) -> tuple[ParameterDescription, ...] | None:
        """Each `?` of the last `callproc`, its mode, position and type; else None."""
        return self._results.parameters

    @property
    def rowcount(self) -> int:
        """The rows the last statement gave or changed; -1 if not told."""
        return self._results.rowcount

    @property
    def warning(self) -> str | None:
        """The SQLSTATE of the last statement's warning, if it warned."""
        return self._open().warning

    @property
    def last_generated(self) -> tuple[str, ...]:
        """The identity values the last INSERT generated."""
        return self._open().last_generated

    def _open(self) -> AsyncClient:
        if self._client is None or self.connection.closed:
            msg = "the cursor is closed"
            raise misuse(msg)
        return self._client

    async def execute(
        self, operation: str, parameters: Sequence[object] | None = None
    ) -> Self:
        """Run `operation`, each `?` of it a value of `parameters`, in order."""
        client = self._open()
        values = parameters_of(parameters)
        await self._unscroll()
        if self._scroll is not None and SCROLL in client.granted:
            statement = await self.connection._prepared(operation)  # noqa: SLF001
            if statement.columns:
                self._scrolled = await self.connection._scrolled(  # noqa: SLF001
                    operation, values or (), self._scroll
                )
                self._results.take(Rowset(statement.columns, []))
                self._results.rowcount = -1
                return self
        if not values:
            outcome = await client.query(operation)
        else:
            outcome = await self.connection._execute(operation, values)  # noqa: SLF001
        self._results.take(outcome)
        return self

    async def callproc(
        self, procname: str, parameters: Sequence[object] | None = None
    ) -> tuple[object, ...]:
        """Call `procname` with a value for each argument, as the blocking cursor's."""
        self._open()
        await self._unscroll()
        values = parameters_of(parameters) or ()
        sql = calls.call_text(procname, len(values))
        statement, outcome = await self.connection._call(sql, values)  # noqa: SLF001
        self._results.take(outcome)
        self._results.parameters = calls.described(statement)
        return calls.returned(statement, values, outcome)

    async def executemany(
        self, operation: str, seq_of_parameters: Sequence[Sequence[object]]
    ) -> Self:
        """Run `operation` for each set of values, one pipeline, to a failure."""
        self._open()
        await self._unscroll()
        sets = [parameters_of(p) or () for p in seq_of_parameters]
        if not sets:
            self._results.counted([])
            return self
        self._results.counted(await self.connection._execute_many(operation, sets))  # noqa: SLF001
        return self

    async def _unscroll(self) -> None:
        """Close its scrollable cursor on the server, if one is open."""
        scrolled, self._scrolled = self._scrolled, None
        if scrolled is not None:
            await scrolled.close()

    @property
    def rownumber(self) -> int | None:
        """The index of the row the next fetch gives, from 0; None if unknown."""
        if self._scrolled is not None:
            return self._scrolled.at
        return self._results.at if self._results.queried else None

    async def scroll(self, value: int, mode: str = "relative") -> None:
        """Move to a row, as the blocking cursor's `scroll` moves.

        Raises:
            NotSupportedError: SQLSTATE 0A000, of a forward-only cursor.
            IndexError: Of a row before the first or after the last.
            InterfaceError: SQLSTATE TB910, of a closed cursor, no query, or
                a mode PEP 249 has not.
            Error: The server's failure, or the connection's.
        """
        self._open()
        if self._scroll is None:
            raise forward_only()
        if self._scrolled is not None:
            await self._scrolled.scroll(value, mode)
        else:
            self._results.scroll(value, mode)

    async def fetchone(self) -> tuple[object, ...] | None:
        """The next row, or None at the end."""
        self._open()
        if self._scrolled is not None:
            found = await self._scrolled.fetch(1)
            return found[0] if found else None
        return self._results.fetchone()

    async def fetchmany(self, size: int | None = None) -> list[tuple[object, ...]]:
        """The next `size` rows, `arraysize` by default."""
        self._open()
        wanted = self.arraysize if size is None else size
        if self._scrolled is not None:
            return await self._scrolled.fetch(wanted)
        return self._results.fetch(wanted)

    async def fetchall(self) -> list[tuple[object, ...]]:
        """The rest of the rows."""
        self._open()
        if self._scrolled is not None:
            return await self._scrolled.fetch(None)
        return self._results.fetch(None)

    def setinputsizes(self, sizes: object) -> None:
        """Nothing: the server gives each parameter's type."""

    def setoutputsize(self, size: int, column: int | None = None) -> None:
        """Nothing: every value is read whole."""

    async def close(self) -> None:
        """Close it, and its scrollable cursor on the server; again, nothing."""
        if self._client is not None and not self.connection.closed:
            await self._unscroll()
        self._client, self._scrolled = None, None
        self._results = Results()


__all__ = [
    "BINARY",
    "DATETIME",
    "KEPT_STATEMENTS",
    "NUMBER",
    "ROWID",
    "STRING",
    "Binary",
    "Connection",
    "Cursor",
    "DataError",
    "DatabaseError",
    "Date",
    "DateFromTicks",
    "Error",
    "IntegrityError",
    "InterfaceError",
    "InternalError",
    "NotSupportedError",
    "OperationalError",
    "ProgrammingError",
    "Time",
    "TimeFromTicks",
    "Timestamp",
    "TimestampFromTicks",
    "Warning",
    "apilevel",
    "connect",
    "paramstyle",
    "threadsafety",
]
