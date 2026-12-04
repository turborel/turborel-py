"""Live tests of the end of a connection: the server's last reply read, then the end."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from turborel import OperationalError
from turborel._codec import requests
from turborel._codec.replies import Error
from turborel._session.ops import Send, receive
from turborel.client import Offer, Tcp, Trust, connect, connect_to

if TYPE_CHECKING:
    from live import Live

    from turborel._codec.replies import Reply
    from turborel._session.ops import Steps
    from turborel._session.state import Session
    from turborel.client import Connection


def test_terminate_with_requests_pipelined_behind_it(live: Live) -> None:
    """Verifies: [PROTOCOL The end of a connection] after Terminate, the end read.

    Requests sent behind a Terminate are not read; the client reads the
    end of the stream, with no reset and no reply.
    """
    conn = connect((live.host, live.port), "ANN", Trust())
    stream = conn._stream  # noqa: SLF001  # Its frames, written here alone.
    behind = requests.Ping().encode() + requests.Query("VALUES 1", ends=True).encode()
    stream.write(requests.Terminate().encode() + behind * 8)
    assert stream.read_frame_or_end(1 << 24) is None
    conn.close()


def test_a_fatal_error_with_requests_pipelined_behind_it(live: Live) -> None:
    """Verifies: [PROTOCOL The end of a connection] a request that fails the connection.

    A Ping not granted fails it; with requests pipelined behind it, the
    server's Error is read and given, its own message, then the end, not
    a failure of the stream's.
    """
    conn = connect_to(
        Tcp(live.host, live.port), "ANN", Trust(), offer=Offer(capabilities=())
    )
    not_granted = requests.Ping().encode()
    behind = requests.Query("VALUES 1", ends=True).encode() * 16

    def failing() -> Steps[Reply]:
        yield Send(not_granted + behind)
        reply = yield from receive(session(conn))
        if isinstance(reply, Error):
            raise session(conn).failed(reply.failure)
        return reply

    with pytest.raises(OperationalError) as ended:
        run(conn, failing())
    assert ended.value.failure is not None
    assert "not granted" in ended.value.message
    assert conn.is_lost


def session(conn: Connection) -> Session:
    """The connection's session."""
    return conn._session  # noqa: SLF001  # Its session, driven here alone.


def run(conn: Connection, steps: Steps[Reply]) -> Reply:
    """`steps` run over the connection's stream."""
    return conn._run(steps)  # noqa: SLF001  # A request of the test's own.
