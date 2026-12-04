"""A request's steps run over a blocking stream.

Each `Send` is written, each `RECEIVE` read, the frame's body bounded by
the session's longest body taken. An I/O failure loses the connection:
the request is given up and the stream closed, and the failure is given
to every call after it, as turborel-client's connection does.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, TypeVar

from turborel._errors import Error
from turborel._session.ops import Send, refused, told_its_end

if TYPE_CHECKING:
    from turborel._session.ops import Frame, Steps
    from turborel._session.state import Session
    from turborel._transport.stream import Stream

_T = TypeVar("_T")


def run(stream: Stream, session: Session, steps: Steps[_T]) -> _T:
    """What `steps` gives, run over `stream`.

    Raises:
        Error: The connection's failure, if it was lost before; the
            request's own; or an I/O failure, which loses the connection.
    """
    if session.lost is not None:
        steps.close()
        raise session.lost
    sent: Frame | None = None
    while True:
        try:
            step = steps.send(sent)
        except StopIteration as stop:
            result: _T = stop.value
            return result
        except Error:
            if session.is_lost():
                if told_its_end(session):
                    # The server's last reply read: its end read too.
                    stream.drain()
                stream.close()
            raise
        try:
            if isinstance(step, Send):
                stream.write(session.outgoing(step.data))
                sent = None
            else:
                sent = stream.read_frame(session.max_body)
        except Error as e:
            steps.close()
            told = refusal(stream, session) if isinstance(step, Send) else None
            stream.close()
            session.lose(told or e)
            raise (told or e) from e


def refusal(stream: Stream, session: Session) -> Error | None:
    """The Error the server sent before it closed, read once a write failed.

    A server ends a connection after its last reply, then reads what the
    client still sends and closes: a refusal before Hello (08004 past
    SERVER.MAX_CONNECTIONS), or the Error of a request that fails the
    connection, with requests pipelined behind it. The client whose write
    fails reads what came, to the end, and gives the last Error [PROTOCOL
    A refusal before Hello] [PROTOCOL The end of a connection].
    """
    try:
        stream.set_timeout(_ENDING_WITHIN)
    except Error:
        return None
    last: Error | None = None
    for _ in range(_FRAMES_READ):
        try:
            frame = stream.read_frame_or_end(session.max_body)
        except Error:
            break
        if frame is None:
            break
        last = refused(frame, session) or last
    return last


_ENDING_WITHIN: Final = 1.0
"""How long the frames after a failed write are read for."""
_FRAMES_READ: Final = 1024
"""The most frames read after a failed write, in search of the last Error."""
