"""A connection's core: its stream, its session, and the requests of no statement.

[CLIENT Connecting] [CLIENT What the server tells] [CLIENT Controlling the
session]
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar

from turborel._client.cancel import Canceller, Turns
from turborel._codec import requests
from turborel._copy import copying
from turborel._errors import Error, connection_failure
from turborel._session import ops
from turborel._session.runner import run
from turborel._session.state import Session
from turborel._statements import prepared, queries
from turborel._transport.timeouts import TERMINATE_WITHIN

if TYPE_CHECKING:
    from collections.abc import Callable

    from turborel._auth.mechanisms import Mechanism
    from turborel._codec.failures import Notice
    from turborel._session.capabilities import Offer
    from turborel._session.ops import Steps
    from turborel._transport.stream import Stream
    from turborel._transport.target import Target

_T = TypeVar("_T")


class Core:
    """A connection's stream and session, and what needs no statement."""

    def __init__(self, stream: Stream, target: Target | None, *, bounded: bool) -> None:
        """Hold `stream`, reached at `target`; use the connect functions instead."""
        self._stream = stream
        self._target = target
        self._bounded = bounded
        self._read_timeout: float | None = None
        self._session = Session()
        self._turns = Turns()

    def __repr__(self) -> str:
        """Its target and user, never its key."""
        return f"Connection({self._target!r}, {self._session.authorization!r})"

    def _run(self, steps: Steps[_T]) -> _T:
        """What the request `steps` gives, run over the stream.

        The statements the program let go of are deallocated first.
        """
        with self._turns.request():
            if self._session.dropped:
                release = prepared.release_dropped(self._session)
                run(self._stream, self._session, release)
            return run(self._stream, self._session, steps)

    def _gone(self, number: int) -> None:
        """The statement `number` gone from the server, never deallocated."""
        self._session.released(number)

    def _log_in(self, user: str, mechanism: Mechanism, offer: Offer) -> None:
        try:
            run(
                self._stream,
                self._session,
                ops.login(self._session, user, mechanism, offer),
            )
        except BaseException:
            self._stream.close()
            raise

    @property
    def authorization(self) -> str:
        """The session's authorization identifier, as Ready told it."""
        return self._session.authorization

    @property
    def server(self) -> str:
        """The server's product, as `turborel 0.1.0`."""
        return self._session.server

    @property
    def target(self) -> Target | None:
        """Where the connection reached its server, if a connect function made it."""
        return self._target

    @property
    def granted(self) -> tuple[str, ...]:
        """The capabilities the server granted, in Ready's order."""
        return self._session.told.granted

    @property
    def in_transaction(self) -> bool:
        """Whether the session's transaction is active, as the server last said."""
        return self._session.active

    @property
    def is_lost(self) -> bool:
        """Whether the connection is lost: every call then gives its failure."""
        return self._session.lost is not None

    @property
    def read_timeout(self) -> float | None:
        """The read timeout, in seconds; None for no limit."""
        return self._read_timeout

    def set_read_timeout(self, within: float | None) -> None:
        """Bound each read and write from now on to `within` seconds.

        Raises:
            OperationalError: SQLSTATE 08006, of a stream given to `open`,
                which its maker bounds.
        """
        if not self._bounded:
            msg = "a stream given to open is bounded by its maker"
            raise connection_failure(msg)
        self._stream.set_timeout(within)
        self._read_timeout = within

    def set_max_body(self, most: int) -> None:
        """Take replies of at most `most` bytes of body; a longer one loses it."""
        self._session.max_body = most

    def setting(self, name: str) -> str | None:
        """A session setting as the server last told it, with no round trip."""
        return self._session.told.settings.get(name)

    def settings(self) -> dict[str, str]:
        """Every session setting the server told, as it last told them."""
        return dict(self._session.told.settings)

    def set_notice_handler(self, handler: Callable[[Notice], None] | None) -> None:
        """Hand each notice to `handler` as it comes; None to keep the last 64."""
        self._session.told.handler = handler

    def take_notices(self) -> list[Notice]:
        """The notices kept, taken."""
        taken = list(self._session.told.notices)
        self._session.told.notices.clear()
        return taken

    def canceller(self) -> Canceller | None:
        """What cancels this connection's statements, if it knows its target."""
        if self._target is None or self._session.key is None:
            return None
        return Canceller(self._target, self._session.key, self._turns)

    def ping(self) -> None:
        """Whether the server and the connection are alive, with no statement run.

        Raises:
            Error: If `ping` was not granted, or the connection is lost.
        """
        self._run(ops.ping(self._session))

    def reset(self) -> None:
        """Put the session back as it was at login, its user kept.

        Its transaction is rolled back, its prepared statements, cursors,
        temporary tables and settings gone.

        Raises:
            Error: If `reset` was not granted, or the connection is lost.
        """
        self._run(ops.reset(self._session))

    def change_user(
        self, user: str, mechanism: Mechanism, role: str | None = None
    ) -> None:
        """Authenticate the connection again as `user`, whose new session it is.

        The new session begins with the new user's default role, or with
        `role`, which needs `role` granted; a Reset after sets it again.

        Raises:
            Error: If `change-user` (or `role`) was not granted, or the login
                fails, a role not granted among its causes (SQLSTATE 0P000),
                which fails the connection.
        """
        steps = ops.change_user(self._session, user, mechanism, role)
        self._run(steps)

    @property
    def autocommit(self) -> bool:
        """Whether each statement is its own transaction."""
        return self._session.autocommit

    @autocommit.setter
    def autocommit(self, on: bool) -> None:
        self._session.autocommit = on

    def terminate(self) -> None:
        """End the session, its transaction as SESSION.COMMIT_AT_END says.

        On a stream that bounds itself it waits for the server to close at
        most the read timeout, else 60 seconds; on a stream given to
        `open`, as its maker set it. A Notice or Status before an Error is
        read past [PROTOCOL Terminate 'X'] [CLIENT Connecting].

        Raises:
            Error: The failure of the commit the end made, or the connection's.
        """
        session = self._session
        if session.lost is not None:
            raise session.lost
        try:
            self._stream.write(requests.Terminate().encode())
            if self._bounded:
                self._stream.set_timeout(self._read_timeout or TERMINATE_WITHIN)
            while (
                frame := self._stream.read_frame_or_end(session.max_body)
            ) is not None:
                ops.terminated(session, frame)
        finally:
            self._stream.close()
            session.lose_by("the session was terminated")

    def close(self) -> None:
        """Close the connection, an active transaction rolled back first.

        A copy under way is abandoned and an active transaction rolled
        back; then Terminate is sent, with no wait for the server's close,
        so the session ends with nothing to commit, whatever
        SESSION.COMMIT_AT_END says [CLIENT Connecting]. If the rollback
        fails, as on a connection already broken, no Terminate is sent:
        the connection is closed all the same, the failure let go.
        """
        session = self._session
        if session.lost is None:
            try:
                if session.copying:
                    session.copying = False
                    run(self._stream, session, copying.end(session, abandon=True))
                if session.active:
                    run(self._stream, session, queries.query(session, "ROLLBACK"))
                self._stream.write(requests.Terminate().encode())
            except Error:
                # Given up: a rollback that failed leaves nothing to send,
                # and Terminate is never sent with the transaction open.
                pass
        self._stream.close()
        if session.lost is None:
            session.lose_by("the connection was closed")
