"""Where a Fetch moves a scrollable cursor first [PROTOCOL Fetch 'F'].

With `scroll` granted, a Fetch's tail field 24 holds an orientation: a
byte, 1 PRIOR, 2 FIRST, 3 LAST, 4 ABSOLUTE and 5 RELATIVE, and of
ABSOLUTE and RELATIVE an `i64 as u64` J after it (an extension, RULES.md
D3533). A Fetch without it moves NEXT.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Final

from turborel._errors import misuse

NEXT: Final = 0
"""NEXT, which no byte stands for: a Fetch of NEXT writes no orientation."""
PRIOR: Final = 1
FIRST: Final = 2
LAST: Final = 3
ABSOLUTE: Final = 4
RELATIVE: Final = 5
_I64_MIN: Final = -(1 << 63)
_I64_MAX: Final = (1 << 63) - 1


@dataclass(frozen=True, slots=True)
class Orientation:
    """Where a scrollable cursor moves before a Fetch sends rows.

    `Orientation.NEXT`, `PRIOR`, `FIRST` and `LAST`, and
    `Orientation.absolute(j)` and `Orientation.relative(j)`. ABSOLUTE J
    moves to the Jth row, from the last if J is negative; RELATIVE J moves
    J rows on, or back if J is negative. The row moved to is the first a
    Fetch sends.
    """

    kind: int
    j: int = 0

    NEXT: ClassVar[Orientation]
    PRIOR: ClassVar[Orientation]
    FIRST: ClassVar[Orientation]
    LAST: ClassVar[Orientation]

    @classmethod
    def absolute(cls, j: int) -> Orientation:
        """To the `j`th row, from the last if `j` is negative.

        Raises:
            InterfaceError: SQLSTATE TB910, of a `j` past an `i64`.
        """
        return cls(ABSOLUTE, _within(j))

    @classmethod
    def relative(cls, j: int) -> Orientation:
        """`j` rows on, or back if `j` is negative.

        Raises:
            InterfaceError: SQLSTATE TB910, of a `j` past an `i64`.
        """
        return cls(RELATIVE, _within(j))

    @property
    def counted(self) -> bool:
        """Whether a J follows its byte: of ABSOLUTE and RELATIVE."""
        return self.kind in (ABSOLUTE, RELATIVE)


def _within(j: int) -> int:
    if not _I64_MIN <= j <= _I64_MAX:
        msg = f"a cursor moves by an i64, and {j} is past one"
        raise misuse(msg)
    return j


Orientation.NEXT = Orientation(NEXT)
Orientation.PRIOR = Orientation(PRIOR)
Orientation.FIRST = Orientation(FIRST)
Orientation.LAST = Orientation(LAST)
