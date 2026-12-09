"""What cancels the statement a connection runs, from another thread.

[PROTOCOL Cancel 'Z'] [CLIENT Running statements]

A Cancel names the session, not a statement: the server cancels what
that session runs as it arrives. So a Cancel meant for one request must
never reach another. `Turns` sees to it. A canceller is for one request:
the one running as it is made, or else the connection's next. It sends
its Cancel only while that request runs, and the connection's next
request waits until every Cancel begun has been delivered, the server
having closed its connection; one that arrives once its request ended
finds the session idle, and cancels nothing.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING

from turborel._codec import requests
from turborel._codec.frames import HEADER_BYTES
from turborel._transport.target import open_target
from turborel._transport.timeouts import CANCEL_WITHIN

if TYPE_CHECKING:
    from collections.abc import Iterator

    from turborel._transport.target import Target


class Turns:
    """A connection's requests and the Cancels sent for them, taken in turn."""

    def __init__(self) -> None:
        """No request running, no Cancel under way."""
        self._changed = threading.Condition()
        self._running = False
        self._cancelling = 0
        self._count = 0
        """The requests begun, the one running the last."""

    @contextmanager
    def request(self) -> Iterator[None]:
        """A request's run: begun once no Cancel is under way."""
        with self._changed:
            self._changed.wait_for(lambda: self._cancelling == 0)
            self._running = True
            self._count += 1
        try:
            yield
        finally:
            with self._changed:
                self._running = False

    def meant(self) -> int:
        """The request a canceller made now is for: the one running, else the next."""
        with self._changed:
            return self._count if self._running else self._count + 1

    @contextmanager
    def cancel(self, meant: int) -> Iterator[bool]:
        """Whether to send a Cancel now: only while the request `meant` runs.

        Until it ends, no next request begins.
        """
        with self._changed:
            running = self._running and self._count == meant
            if running:
                self._cancelling += 1
        try:
            yield running
        finally:
            if running:
                with self._changed:
                    self._cancelling -= 1
                    self._changed.notify_all()


class Canceller:
    """What cancels the statement a connection runs, from another thread.

    The key is the session's secret, never shown (R-SAFE-4).
    """

    def __init__(self, target: Target, key: bytes, turns: Turns | None = None) -> None:
        """Cancel by `key` at `target`, in `turns` with the connection's requests."""
        self._target = target
        self._key = key
        self._turns = turns
        self._meant = 0 if turns is None else turns.meant()

    def __repr__(self) -> str:
        """Never the key."""
        return "Canceller(..)"

    def cancel(self, within: float = CANCEL_WITHIN) -> None:
        """Cancel, on a connection of its own, giving up after `within` seconds.

        The statement cancelled fails with SQLCODE -920, SQLSTATE TB920
        [PROTOCOL Cancel 'Z'] [CLIENT Running statements]. It is for the
        request running as the canceller was made, else the connection's
        next: nothing is sent unless that request runs, and the next one
        waits until the server has taken the Cancel, so a Cancel never
        reaches another statement.

        Raises:
            OperationalError: SQLSTATE 08006, if the server cannot be reached
                or does not close in time.
        """
        if self._turns is None:
            self._send(within)
            return
        with self._turns.cancel(self._meant) as running:
            if running:
                self._send(within)

    def _send(self, within: float) -> None:
        stream, _ = open_target(self._target, within)
        try:
            stream.set_timeout(within)
            stream.write(requests.Cancel(self._key).encode())
            stream.read_to_end(HEADER_BYTES)
        finally:
            stream.close()
