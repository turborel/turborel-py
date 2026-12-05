"""Tests of waits a signal interrupts (EINTR), made again with the time left."""

from __future__ import annotations

import signal
import socket
import sys
import threading
import time
from typing import TYPE_CHECKING

import pytest

from turborel import OperationalError
from turborel._transport.stream import Stream

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="Windows interrupts no wait by a signal"
)

EVERY = 0.05
"""How often the test's signal interrupts the wait, in seconds."""


@pytest.fixture
def interrupting() -> Iterator[list[int]]:
    """SIGALRM every `EVERY` seconds, each counted, its handler returning."""
    caught: list[int] = []
    if sys.platform == "win32":
        pytest.skip("Windows interrupts no wait by a signal")
    else:
        before = signal.signal(signal.SIGALRM, lambda n, _: caught.append(n))
        signal.setitimer(signal.ITIMER_REAL, EVERY, EVERY)
        yield caught
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)


def test_an_interrupted_read_is_made_again(interrupting: list[int]) -> None:
    """Verifies: [CLIENT Timeouts] a read a signal interrupts is made again.

    Turborel's RULES.md D1047: interrupted again and again, a read waits
    on and takes the frame that comes, no failure of the connection.
    """
    ours, theirs = socket.socketpair()
    with ours, theirs:
        stream = Stream(ours)
        stream.set_timeout(5.0)
        later = threading.Timer(0.4, theirs.sendall, (b"G" + bytes(4),))
        later.start()
        try:
            assert stream.read_frame(1 << 20) == (ord("G"), b"")
        finally:
            later.join()
    assert len(interrupting) >= 3


def test_an_interrupted_wait_keeps_the_time_left(interrupting: list[int]) -> None:
    """Verifies: [CLIENT Timeouts] a wait interrupted keeps its limit, not anew.

    Turborel's RULES.md D1471: a read bounded to half a second, a signal
    every 50 ms, fails within its limit, the time left measured from a
    monotonic clock as it began, never the whole timeout again each time.
    """
    ours, theirs = socket.socketpair()
    with ours, theirs:
        stream = Stream(ours)
        stream.set_timeout(0.5)
        began = time.monotonic()
        with pytest.raises(OperationalError) as late:
            stream.read_frame(1 << 20)
        spent = time.monotonic() - began
    assert late.value.sqlstate == "08006"
    assert 0.45 <= spent < 0.9, spent
    assert len(interrupting) >= 5
