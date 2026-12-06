"""The capabilities a client asks for, and what it offers [PROTOCOL Capabilities].

A client names the capabilities it wants in Hello, and the server grants
those it has, in Ready, in this table's order. A client never sends a
request, or a tail field, of a capability it was not granted
[CLIENT What a connection asks for].
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

from turborel._codec import tail
from turborel._codec.compress import DEFAULT_THRESHOLD
from turborel._errors import CONNECTION_FAILURE_SQLCODE, OperationalError

if TYPE_CHECKING:
    from collections.abc import Sequence

NOTICES: Final = "notices"
STATUS: Final = "status"
DIAGNOSTICS: Final = "diagnostics"
DESCRIBE: Final = "describe"
CURSORS: Final = "cursors"
PING: Final = "ping"
RESET: Final = "reset"
CHANGE_USER: Final = "change-user"
QUERY_ATTRIBUTES: Final = "query-attributes"
CONNECTION_ATTRIBUTES: Final = "connection-attributes"
MULTI_STATEMENT: Final = "multi-statement"
COMPRESSION: Final = "compression"
COMMIT_POSITION: Final = "commit-position"
COPY: Final = "copy"
ROW_COUNTS: Final = "row-counts"
GENERATED_VALUES: Final = "generated-values"
FETCH_ENDS: Final = "fetch-ends"
CONDITIONS: Final = "conditions"
DECLARED_TYPES: Final = "declared-types"
PARAMETER_MODES: Final = "parameter-modes"
DEBUGGER: Final = "debugger"
"""The routine debugger: Debug, and the Event sent unasked (an extension)."""
COLUMNS: Final = "columns"
"""CopyColumns: a copy's rows by column, as text, with `copy` (an extension)."""
DATABASE: Final = "database"
"""Says Hello may name its database, tail 21 (an extension)."""
ROLE: Final = "role"
"""Says Hello and ChangeUser may name the role set, tail 22 (an extension)."""
RANGE: Final = "range"
"""Hello's attribute `range` names a cluster's range, and the client reads a
range's bounds (an extension, Turborel's RULES.md D3610, D3619): asked by
every Hello, as a node whose range keeps bounds refuses one that does not."""
SCROLL: Final = "scroll"
"""A cursor opened scrollable, tail 23, moved by a Fetch's tail 24 (an extension)."""

ALL: Final = (
    NOTICES,
    STATUS,
    DIAGNOSTICS,
    DESCRIBE,
    CURSORS,
    PING,
    RESET,
    CHANGE_USER,
    QUERY_ATTRIBUTES,
    CONNECTION_ATTRIBUTES,
    MULTI_STATEMENT,
    COMPRESSION,
    COMMIT_POSITION,
    COPY,
    ROW_COUNTS,
    GENERATED_VALUES,
    FETCH_ENDS,
    CONDITIONS,
    DECLARED_TYPES,
    PARAMETER_MODES,
    DEBUGGER,
    COLUMNS,
    DATABASE,
    ROLE,
    SCROLL,
    RANGE,
)
"""Every capability of version 1, in the order Ready grants them."""

UNABLE_TO_CONNECT: Final = "08001"
"""SQLSTATE 08001: no connection made, as of attributes past their bounds."""

APPLICATION: Final = "application"
"""The connection attribute a program's name goes by."""


@dataclass(frozen=True, slots=True)
class Offer:
    """What a connection asks for: capabilities, attributes, a threshold.

    By default every capability but compression, no attribute, and the
    server's own threshold for compressing what the client sends.
    """

    capabilities: Sequence[str] = tuple(c for c in ALL if c != COMPRESSION)
    attributes: Sequence[tuple[str, str]] = ()
    compress_from: int = DEFAULT_THRESHOLD
    """The shortest frame, header included, sent compressed once granted."""
    database: str | None = None
    """The database to open, of those the server serves; None, its default."""
    role: str | None = None
    """The role the session sets as it signs in; None, the user's default."""

    @classmethod
    def none(cls) -> Offer:
        """An offer of no capability: the server answers in the first form."""
        return cls(capabilities=())

    def compressed(self) -> Offer:
        """This offer, asking for compression too."""
        if COMPRESSION in self.capabilities:
            return self
        return replace(self, capabilities=(*self.capabilities, COMPRESSION))

    def attribute(self, name: str, value: str) -> Offer:
        """This offer, with the connection attribute `name` of `value`."""
        return replace(self, attributes=(*self.attributes, (name, value)))

    def ranged(self, number: int) -> Offer:
        """This offer, naming the range `number` by the attribute `range`.

        It replaces any attribute of that name (Turborel's RULES.md D3610).
        """
        kept = tuple((n, v) for n, v in self.attributes if n != RANGE)
        return replace(self, attributes=(*kept, (RANGE, str(number))))

    def bounded(self) -> None:
        """Nothing, if its attributes are within the protocol's bounds.

        A connection opening with it checks this before it sends anything,
        as the server would fail the connection of its Hello (RULES.md
        D3532).

        Raises:
            OperationalError: SQLCODE -919, SQLSTATE 08001, if they are past
                them.
        """
        if not tail.bounded(self.attributes):
            raise OperationalError(
                tail.unbounded("connection"),
                sqlcode=CONNECTION_FAILURE_SQLCODE,
                sqlstate=UNABLE_TO_CONNECT,
            )
