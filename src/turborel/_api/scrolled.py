"""A standard API cursor's query held open on the server, scrollable [DESIGN] D2.

A cursor made by `cursor(scrollable=True)` runs a query by opening its
cursor scrollable on the server, granted `scroll` (an extension, RULES.md
D3533), and keeps no more of its rows than it was given. `fetchone`,
`fetchmany` and `fetchall` move it NEXT. PEP 249's `scroll(value, mode)`
moves it to a row by ABSOLUTE, `value` counted from the row the next
fetch would give, with `mode='relative'`, or from the first, with
`mode='absolute'`; that row is fetched, kept for the next fetch, and
`rownumber` is its index. A move off either end raises IndexError, and
the cursor stays open, at no row.

`Place` keeps where the cursor is and the rows given it and not yet
fetched, for the blocking `Scrolled` and the asyncio `AsyncScrolled`
alike, which differ only in how they wait on the server.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from turborel._codec.orientation import Orientation
from turborel._errors import Error, NotSupportedError, misuse

if TYPE_CHECKING:
    from turborel._aio.client import AsyncClient
    from turborel._client.connection import Connection as Client
    from turborel._statements.prepared import Statement

RELATIVE: Final = "relative"
"""PEP 249's mode of a move from the row the next fetch would give."""
ABSOLUTE: Final = "absolute"
"""PEP 249's mode of a move to a row counted from the first."""
NOT_OPEN: Final = "24000"
"""SQLSTATE 24000: a cursor not open, as after its transaction ended."""

Rows = list[tuple[object, ...]]


def target_of(at: int | None, value: int, mode: str) -> int:
    """The index a move of `value` by `mode` goes to, from `at`.

    Raises:
        InterfaceError: SQLSTATE TB910, of a mode PEP 249 has not, or of a
            relative move from no row.
    """
    if mode == ABSOLUTE:
        return value
    if mode != RELATIVE:
        msg = f"a cursor scrolls by mode 'relative' or 'absolute', not {mode!r}"
        raise misuse(msg)
    if at is None:
        msg = "the cursor is at no row, so it scrolls by mode 'absolute' alone"
        raise misuse(msg)
    return at + value


class Place:
    """Where a scrollable cursor is, and the rows given it not yet fetched."""

    def __init__(self, first: Rows) -> None:
        """At the first row, `first` the rows its opening gave."""
        self.kept = list(first)
        self.at: int | None = 0
        """The index of the row the next fetch gives; None, at no row."""

    def from_kept(self, size: int | None) -> Rows | None:
        """The next `size` rows, if the rows kept hold them all; else None."""
        if size is None or size > len(self.kept):
            return None
        size = max(size, 0)
        taken, self.kept = self.kept[:size], self.kept[size:]
        return self.gave(taken)

    def wanted(self, size: int | None) -> int:
        """The rows to fetch past those kept, for `size`; 0 for all."""
        return 0 if size is None else size - len(self.kept)

    def fetched(self, more: Rows) -> Rows:
        """The rows kept, then `more`, fetched past them."""
        taken, self.kept = [*self.kept, *more], []
        return self.gave(taken)

    def gave(self, taken: Rows) -> Rows:
        """`taken`, the cursor's place moved past them."""
        if self.at is not None:
            self.at += len(taken)
        return taken

    def to(self, value: int, mode: str) -> tuple[int, Orientation]:
        """The row a move goes to, and the orientation that moves there.

        Raises:
            IndexError: Of a row before the first, nothing sent.
            InterfaceError: SQLSTATE TB910, of a mode PEP 249 has not.
        """
        target = target_of(self.at, value, mode)
        if target < 0:
            msg = f"the cursor has no row {target}: rows count from 0"
            raise IndexError(msg)
        return target, Orientation.absolute(target + 1)

    def moved(self, target: int, found: Rows) -> None:
        """At row `target`, `found` the rows the move gave.

        Raises:
            IndexError: Of no row there, the cursor left at no row.
        """
        if not found:
            self.kept, self.at = [], None
            msg = f"the cursor has no row {target}"
            raise IndexError(msg)
        self.kept, self.at = list(found), target


def forward_only() -> NotSupportedError:
    """The refusal of `scroll` of a forward-only cursor: -900, 0A000."""
    msg = "the cursor is forward-only: make it by cursor(scrollable=True)"
    return NotSupportedError(msg, sqlcode=-900, sqlstate="0A000")


def closed_quietly(e: Error) -> None:
    """Nothing, if `e` says the cursor was closed already; else `e` raised."""
    if e.sqlstate != NOT_OPEN:
        raise e


class Scrolled:
    """A query's cursor open scrollable on the server, for the blocking API."""

    def __init__(
        self,
        client: Client,
        cursor: tuple[Statement, int],
        values: tuple[object, ...],
    ) -> None:
        """The cursor `cursor` opened with `values`, its first row taken.

        Raises:
            Error: The query's failure, or the connection's.
        """
        self._client = client
        self._statement, self._number = cursor
        first = client.open_scrollable(self._statement, values, 1, self._number)
        self.place = Place(first.rows)

    @property
    def at(self) -> int | None:
        """The index of the row the next fetch gives; None, at no row."""
        return self.place.at

    def fetch(self, size: int | None) -> Rows:
        """The next `size` rows, all the rest if None, moving NEXT."""
        kept = self.place.from_kept(size)
        if kept is not None:
            return kept
        wanted = self.place.wanted(size)
        more = self._client.fetch(self._statement, wanted, self._number)
        return self.place.fetched(more.rows)

    def scroll(self, value: int, mode: str) -> None:
        """Move to the row `value` by `mode` names, that row kept for the next fetch.

        Raises:
            IndexError: Of a row before the first or after the last, the
                cursor left open at no row.
            InterfaceError: SQLSTATE TB910, of a mode PEP 249 has not.
        """
        target, to = self.place.to(value, mode)
        moved = self._client.fetch_scrolled(self._statement, to, 1, self._number)
        self.place.moved(target, moved.rows)

    def close(self) -> None:
        """Close it on the server, unless the connection or its transaction ended it."""
        if self._client.is_lost:
            return
        try:
            self._client.close_cursor(self._statement, self._number)
        except Error as e:
            closed_quietly(e)


class AsyncScrolled:
    """A query's cursor open scrollable on the server, for asyncio."""

    def __init__(self, client: AsyncClient, cursor: tuple[Statement, int]) -> None:
        """The cursor `cursor`, to be opened by `open`."""
        self._client = client
        self._statement, self._number = cursor
        self.place = Place([])

    @property
    def at(self) -> int | None:
        """The index of the row the next fetch gives; None, at no row."""
        return self.place.at

    async def open(self, values: tuple[object, ...]) -> None:
        """Open it with `values`, its first row taken.

        Raises:
            Error: The query's failure, or the connection's.
        """
        statement, number = self._statement, self._number
        first = await self._client.open_scrollable(statement, values, 1, number)
        self.place = Place(first.rows)

    async def fetch(self, size: int | None) -> Rows:
        """The next `size` rows, all the rest if None, moving NEXT."""
        kept = self.place.from_kept(size)
        if kept is not None:
            return kept
        wanted = self.place.wanted(size)
        more = await self._client.fetch(self._statement, wanted, self._number)
        return self.place.fetched(more.rows)

    async def scroll(self, value: int, mode: str) -> None:
        """Move as `Scrolled.scroll` moves."""
        target, to = self.place.to(value, mode)
        statement, number = self._statement, self._number
        moved = await self._client.fetch_scrolled(statement, to, 1, number)
        self.place.moved(target, moved.rows)

    async def close(self) -> None:
        """Close it as `Scrolled.close` closes it."""
        if self._client.is_lost:
            return
        try:
            await self._client.close_cursor(self._statement, self._number)
        except Error as e:
            closed_quietly(e)
