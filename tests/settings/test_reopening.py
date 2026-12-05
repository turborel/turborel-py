"""Tests of connecting again to a server whose database is opened again (08T02)."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from typing import TYPE_CHECKING

import pytest
from tests.kit import error, ready
from tests.settings.test_connecting import read_frame

from turborel import OperationalError, aio
from turborel._settings import failover
from turborel.client import Settings

if TYPE_CHECKING:
    from collections.abc import Iterator

    from turborel._errors import Error

REOPENING = error(-919, "08T02", "the database is being opened again")


class Reopening:
    """A server over TCP refusing its first `refusals` logins with 08T02.

    Each refusal is the server's own: one Error, then the end of what it
    sends, then what the client sends read until it closes. A login after
    them is taken with Ready. Each connection's time is kept.
    """

    def __init__(self, refusals: int | None, refusal: bytes = REOPENING) -> None:
        """Listen on a port of its own; `refusals` None refuses every login.

        Each refusal is the Error `refusal`, 08T02 unless another is given.
        """
        self.refusals = refusals
        self.refusal = refusal
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.listener.settimeout(0.05)
        self.port = self.listener.getsockname()[1]
        self.times: list[float] = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._serve)
        self.thread.start()

    def _serve(self) -> None:
        while not self.stop.is_set():
            try:
                peer, _ = self.listener.accept()
            except TimeoutError:
                continue
            self.times.append(time.monotonic())
            refused = self.refusals is None or len(self.times) <= self.refusals
            with peer:
                peer.settimeout(5)
                if read_frame(peer) is None:
                    continue
                if refused:
                    peer.sendall(self.refusal)
                    peer.shutdown(socket.SHUT_WR)
                else:
                    peer.sendall(ready())
                while read_frame(peer) is not None:
                    pass

    def uri(self, timeout: int) -> str:
        """A URI of ANN at this server, of the connect timeout `timeout`."""
        return (
            f"turborel://ANN@127.0.0.1:{self.port}/"
            f"?tls_mode=disable&connect_timeout={timeout}"
        )

    def close(self) -> None:
        """Stop listening."""
        self.stop.set()
        self.thread.join(timeout=10)
        self.listener.close()


@pytest.fixture
def reopening() -> Iterator[type[Reopening]]:
    """Servers refusing for a reopen, each closed after the test."""
    made: list[Reopening] = []

    class Made(Reopening):
        def __init__(self, refusals: int | None, refusal: bytes = REOPENING) -> None:
            super().__init__(refusals, refusal)
            made.append(self)

    yield Made
    for server in made:
        server.close()


def failure(sqlstate: str) -> tuple[str, Error]:
    """A host's failure of SQLSTATE `sqlstate`."""
    return ("a", OperationalError("refused", sqlcode=-919, sqlstate=sqlstate))


def test_a_round_is_made_again_only_for_a_reopen_within_the_timeout() -> None:
    """Verifies: [CLIENT Several servers] when a round is made again, and its wait.

    Only if a host refused with 08T02, by its SQLSTATE alone, and the wait
    ends within the connect timeout; never with no timeout, never for
    another refusal. Each wait doubles, or is the round's time if longer,
    and is never under a millisecond (RULES.md D3530), so a round a coarse
    clock measured as none still waits and the waits double from there.
    """
    reopened = [failure("08004"), failure("08T02")]
    assert failover.again(reopened, 1.0, 1.0, 3.0)
    assert not failover.again(reopened, 2.0, 1.0, 3.0), "the wait ends at the timeout"
    assert not failover.again(reopened, 0.0, 0.0, None), "no bound to keep"
    for other in ("08004", "08T01", "08006"):
        assert not failover.again([failure(other)], 0.0, 0.0, 1.0), other
    assert failover.pause(0.0, 0.003) == 0.003, "the round's time first"
    assert failover.pause(0.0, 0.0) == failover.LEAST_PAUSE == 0.001, "never none"
    assert failover.pause(0.001, 0.0) == 0.002, "doubled from the least"
    assert failover.pause(0.003, 0.001) == 0.006, "then doubled"
    assert failover.pause(0.006, 0.020) == 0.020, "or the round's, if longer"


def test_a_reopening_server_is_connected_to_once_open(
    reopening: type[Reopening],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies: [PROTOCOL Errors and notices] 08T02 passes once the database is open.

    [CLIENT Several servers] a server refusing with 08T02 three times, then
    taking the login: the round made again after each, each wait at least
    twice the one before, and the fourth login kept.
    """
    waits: list[float] = []
    pause = failover.pause

    def kept(before: float, round_took: float) -> float:
        waits.append(pause(before, round_took))
        return waits[-1]

    monkeypatch.setattr(failover, "pause", kept)
    server = reopening(3)
    conn = Settings.from_uri(server.uri(10)).connect()
    conn.close()
    assert len(server.times) == 4
    assert len(waits) == 3
    assert waits[0] > 0
    assert waits[1] >= 2 * waits[0], waits
    assert waits[2] >= 2 * waits[1], waits


def test_no_round_is_made_again_without_a_connect_timeout(
    reopening: type[Reopening],
) -> None:
    """Verifies: [CLIENT Several servers] with connect_timeout=0, one round alone.

    The server's 08T02 given as it told it, of the one host tried, once.
    """
    server = reopening(1)
    with pytest.raises(OperationalError) as refused:
        Settings.from_uri(server.uri(0)).connect()
    assert (refused.value.sqlstate, refused.value.sqlcode) == ("08T02", -919)
    assert len(server.times) == 1


def test_rounds_end_by_the_connect_timeout(reopening: type[Reopening]) -> None:
    """Verifies: [CLIENT Several servers] the rounds end within the connect timeout.

    A server refusing every login with 08T02: rounds made again while the
    wait ends within the timeout of one second, then its 08T02 given.
    """
    server = reopening(None)
    began = time.monotonic()
    with pytest.raises(OperationalError) as refused:
        Settings.from_uri(server.uri(1)).connect()
    spent = time.monotonic() - began
    assert refused.value.sqlstate == "08T02"
    assert len(server.times) > 2
    assert spent < 1.5, spent


def test_a_reopening_server_is_connected_to_for_asyncio(
    reopening: type[Reopening],
) -> None:
    """Verifies: [CLIENT Several servers] for asyncio, rounds made again on 08T02.

    Twice refused, then taken; with connect_timeout=0, one round alone.
    """
    server = reopening(2)
    once = reopening(1)

    async def main() -> None:
        conn = await aio.connect(server.uri(10))
        conn.client.close()
        with pytest.raises(OperationalError) as refused:
            await aio.connect(once.uri(0))
        assert refused.value.sqlstate == "08T02"

    asyncio.run(main())
    assert (len(server.times), len(once.times)) == (3, 1)


FULL = error(-918, "53100", "the database waits for room under STORAGE.MAX_BYTES")
"""A login refused while the database waits for room to be opened again."""


def test_a_login_refused_for_room_passes_to_the_next_host(
    reopening: type[Reopening],
) -> None:
    """Verifies: [CLIENT Several servers] 53100 at login, the next host, no round.

    Turborel's RULES.md D3641: a server refusing a login with 53100 as its
    database waits for room is passed for the next host, and no round is
    made again for it, blocking and for asyncio; alone, its refusal is
    given at once, within any connect timeout. A round made again for
    another host's 08T02 is that host's doing.
    """
    full = reopening(None, FULL)
    kept = reopening(0)
    both = (
        f"turborel://ANN@127.0.0.1:{full.port},127.0.0.1:{kept.port}/"
        "?tls_mode=disable&connect_timeout=10"
    )
    Settings.from_uri(both).connect().close()

    async def main() -> None:
        conn = await aio.connect(both)
        conn.client.close()

    asyncio.run(main())
    assert (len(full.times), len(kept.times)) == (2, 2)
    began = time.monotonic()
    with pytest.raises(OperationalError) as refused:
        Settings.from_uri(full.uri(10)).connect()
    assert time.monotonic() - began < 1
    assert (refused.value.sqlstate, len(full.times)) == ("53100", 3)
