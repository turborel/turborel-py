"""A live stress test of Cancels racing their statements' ends."""

from __future__ import annotations

import contextlib
import random
import threading
import time
from typing import TYPE_CHECKING, Final

import pytest

from turborel import Error
from turborel.client import Pool, PoolConfig, Trust, connect

if TYPE_CHECKING:
    from live import Live

    from turborel.client import Connection

SECONDS: Final = 8.0
"""How long the callers run."""
CANCELLED: Final = "TB920"
"""SQLSTATE TB920: a statement cancelled."""
ROWS: Final = 300
"""The rows of the table a cancelled caller joins to itself."""


class Race:
    """Callers sharing a pool of two connections, as long as `SECONDS`."""

    def __init__(self, live: Live) -> None:
        """A pool of two connections to `live`."""
        self.live = live
        self.pool = Pool(self.connected, PoolConfig(max=2))
        self.end = time.monotonic() + SECONDS
        self.lock = threading.Lock()
        self.innocent = 0
        """Statements of callers that never cancel."""
        self.hit = 0
        """Of them, those failed with -920."""
        self.cancelled = 0
        """Statements cancelled by their own callers."""

    def connected(self) -> Connection:
        """A connection of the pool."""
        return connect((self.live.host, self.live.port), "ANN", Trust())

    def running(self) -> bool:
        """Whether the callers run on."""
        return time.monotonic() < self.end

    def cancelling(self) -> None:
        """Run a join, cancelled after a random wait of up to 3 ms.

        It ends at times before its Cancel is sent or arrives, so the Cancel
        is late, and its connection goes back to the pool at once.
        """
        while self.running():
            with self.pool.get() as conn:
                canceller = conn.canceller()
                wait = random.uniform(0, 0.003)
                threading.Timer(wait, canceller.cancel).start()
                try:
                    conn.query("SELECT COUNT(*) FROM RACED A, RACED B")
                except Error as e:
                    if e.sqlstate != CANCELLED:
                        raise
                    with self.lock:
                        self.cancelled += 1
                if conn.in_transaction:
                    conn.query("ROLLBACK")

    def never_cancelling(self) -> None:
        """Run a join of a few milliseconds, which no one cancels."""
        while self.running():
            with self.pool.get() as conn:
                hit = False
                try:
                    conn.query("SELECT COUNT(*) FROM RACED A, RACED B")
                except Error as e:
                    if e.sqlstate != CANCELLED:
                        raise
                    hit = True
                with self.lock:
                    self.innocent += 1
                    self.hit += hit
                if conn.in_transaction:
                    conn.query("ROLLBACK")


@pytest.fixture(scope="module")
def raced(live: Live) -> Live:
    """The live server, with the table RACED of `ROWS` rows, committed."""
    setup = connect((live.host, live.port), "ANN", Trust())
    setup.query("CREATE TABLE RACED (N INTEGER)")
    insert = setup.prepare("INSERT INTO RACED VALUES (?)")
    for n in range(ROWS):
        setup.execute(insert, (n,))
    setup.query("COMMIT")
    setup.terminate()
    return live


def test_a_late_cancel_fails_no_other_statement_on_its_connection(
    raced: Live,
) -> None:
    """Verifies: [CLIENT Running statements] a Cancel reaches its own statement alone.

    One connection taken in turn by a caller that cancels its short query
    after a random wait of up to 3 ms, from a timer thread, and a caller
    running a join no one cancels, with nothing between their statements:
    a Cancel arriving once its statement ended must not fail the join.
    Without the connection holding its next request until a Cancel begun
    is delivered, some joins failed so.
    """
    conn = connect((raced.host, raced.port), "ANN", Trust())
    turn = threading.Lock()
    end = time.monotonic() + SECONDS
    joins = [0, 0]

    def cancelling() -> None:
        while time.monotonic() < end:
            with turn:
                canceller = conn.canceller()
                assert canceller is not None
                wait = random.uniform(0, 0.003)  # Not a secret.
                threading.Timer(wait, canceller.cancel).start()
                with contextlib.suppress(Error):
                    conn.query("SELECT COUNT(*) FROM RACED")

    def joining() -> None:
        while time.monotonic() < end:
            with turn:
                try:
                    conn.query("SELECT COUNT(*) FROM RACED A, RACED B")
                except Error as e:
                    if e.sqlstate != CANCELLED:
                        raise
                    joins[1] += 1
                joins[0] += 1

    callers = [threading.Thread(target=cancelling), threading.Thread(target=joining)]
    for caller in callers:
        caller.start()
    for caller in callers:
        caller.join(SECONDS + 30)
    time.sleep(0.05)
    conn.terminate()
    assert joins[0] > 0
    assert joins[1] == 0, f"{joins[1]} of {joins[0]} joins cancelled"


def test_a_late_cancel_fails_no_other_statement(raced: Live) -> None:
    """Verifies: [CLIENT Running statements] no Cancel fails another statement.

    A pool of two connections shared by callers that cancel their own
    statement after a random wait of up to 3 ms, from a timer thread, and
    callers that never cancel: a Cancel arriving as its statement ends
    must never fail the next caller's statement, so no caller that never
    cancels fails with -920, while some cancelled calls do.
    """
    race = Race(raced)
    callers = [threading.Thread(target=race.cancelling) for _ in range(2)]
    callers += [threading.Thread(target=race.never_cancelling) for _ in range(2)]
    for caller in callers:
        caller.start()
    for caller in callers:
        caller.join(SECONDS + 30)
    race.pool.close()
    assert race.innocent > 0
    assert race.hit == 0, f"{race.hit} of {race.innocent} innocent statements"
    assert race.cancelled > 0, "no Cancel reached its statement"
