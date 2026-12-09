"""Tests of a Cancel's timing: never sent to a statement after its own."""

from __future__ import annotations

import threading

from turborel._client.cancel import Canceller, Turns
from turborel._transport.target import Tcp


class Counting(Canceller):
    """A canceller that counts its Cancels, held until `release` is set."""

    def __init__(self, turns: Turns) -> None:
        """Cancel in `turns`."""
        super().__init__(Tcp("127.0.0.1", 1), bytes(16), turns)
        self.sent = 0
        self.sending = threading.Event()
        self.release = threading.Event()

    def _send(self, within: float) -> None:
        del within
        self.sent += 1
        self.sending.set()
        self.release.wait(5)


def test_a_cancel_reaches_only_the_request_it_was_meant_for() -> None:
    """Verifies: [CLIENT Running statements] a late Cancel cancels nothing.

    A canceller is for the request running as it is made, else the next:
    its Cancel is sent only while that request runs, never with none
    running nor as a later one runs. A Cancel begun as its request runs
    holds the connection's next request until it is delivered, so it never
    arrives as another statement runs, though the request it was meant
    for ended.
    """
    turns = Turns()
    canceller = Counting(turns)
    canceller.cancel()
    assert canceller.sent == 0, "no request ran"
    canceller.release.set()
    with turns.request():
        canceller.cancel()
    assert canceller.sent == 1
    with turns.request():
        canceller.cancel()
    assert canceller.sent == 1, "its request ended: another runs"
    late = Counting(turns)
    order: list[str] = []
    with turns.request():
        sending = threading.Thread(target=late.cancel)
        sending.start()
        assert late.sending.wait(5)
    order.append("first request ended")

    def next_request() -> None:
        with turns.request():
            order.append("next request ran")

    after = threading.Thread(target=next_request)
    after.start()
    after.join(0.2)
    assert after.is_alive(), "the next request waits for the Cancel"
    order.append("cancel delivered")
    late.release.set()
    sending.join(5)
    after.join(5)
    assert order == ["first request ended", "cancel delivered", "next request ran"]
