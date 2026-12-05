"""Tests of refusals at login: before Hello, not to be retried, a role passed over."""

from __future__ import annotations

import io
from typing import IO, TYPE_CHECKING, cast

import pytest
from tests.kit import Peer, complete, error, notice, ready

from turborel import DatabaseError, OperationalError
from turborel._auth.mechanisms import Trust
from turborel._codec.requests import CHANGE_USER
from turborel._settings import failover
from turborel.client import Connection, Settings

if TYPE_CHECKING:
    from _typeshed import ReadableBuffer, WriteableBuffer


def test_a_refusal_before_hello_gives_its_error() -> None:
    """Verifies: [PROTOCOL A refusal before Hello] one Error, the connection closed.

    The server refuses before it reads the Hello, as past
    SERVER.MAX_CONNECTIONS, with one Error and no tail, then ends what it
    sends and reads until the client closes, as the server does: the
    client gives that Error, SQLSTATE 08004.
    """
    with Peer() as peer:
        peer.reply(error(-919, "08004", "too many connections"))
        peer.close()
        with pytest.raises(OperationalError) as refused:
            Connection.open(peer.client, "ANN", Trust())
    assert (refused.value.sqlstate, refused.value.message) == (
        "08004",
        "too many connections",
    )


class Refusing(io.RawIOBase):
    """A stream whose writes fail, as to a server gone, that holds one frame."""

    def __init__(self, frame: bytes) -> None:
        """A stream holding `frame`, to be read after a write fails."""
        super().__init__()
        self._held = io.BytesIO(frame)

    def readable(self) -> bool:
        """It is read."""
        return True

    def writable(self) -> bool:
        """It is written, and every write fails."""
        return True

    def readinto(self, buffer: WriteableBuffer) -> int:
        """Bytes of the frame held."""
        data = self._held.read(len(memoryview(buffer)))
        memoryview(buffer)[: len(data)] = data
        return len(data)

    def write(self, data: ReadableBuffer) -> int:
        """Fail, as a write to a connection the server has reset."""
        del data
        raise BrokenPipeError(32, "the server closed the connection")


@pytest.mark.parametrize("sqlstate", ["08004", "08T01"])
def test_a_failed_hello_write_reads_the_server_s_error(sqlstate: str) -> None:
    """Verifies: [PROTOCOL A refusal before Hello] the Error read once a write fails.

    A Hello that cannot be written, the server having refused and closed,
    reads one frame: its Error is given, 08004 or 08T01, not the write's
    08006.
    """
    held = Refusing(error(-919, sqlstate, "refused before Hello"))
    with pytest.raises(OperationalError) as refused:
        Connection.open(cast("IO[bytes]", held), "ANN", Trust())
    assert (refused.value.sqlstate, refused.value.message) == (
        sqlstate,
        "refused before Hello",
    )


def test_a_default_role_passed_over_is_told_before_ready() -> None:
    """Verifies: [PROTOCOL Opening a connection] a Notice of 01T03 before Ready.

    The user's default role, granted no more, passed over as the session
    begins, told by a Notice of severity WARNING, which the session keeps.
    """
    with Peer() as peer:
        peer.reply(notice("01T03", "the default role R is passed over"), ready())
        conn = Connection.open(peer.client, "ANN", Trust())
        assert [n.sqlstate for n in conn.take_notices()] == ["01T03"]


def test_a_refusal_not_to_be_retried_ends_failover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies: [PROTOCOL A refusal not to be retried] 08T01 whole, no next host.

    Of several servers, the first refusing with 08T01 ends connecting at
    once: its failure given as the server told it, the next never tried;
    another failure tries the next as ever.
    """
    tried: list[str] = []

    def attempt(_: Settings, __: object, target: object) -> Connection:
        tried.append(str(getattr(target, "port", "")))
        sqlstate = "08T01" if getattr(target, "port", 0) == 7001 else "08006"
        raise OperationalError("held REFUSED", sqlcode=-919, sqlstate=sqlstate)

    monkeypatch.setattr(failover, "_attempt", attempt)
    settings = Settings.from_uri(
        "turborel://ANN@127.0.0.1:7001,127.0.0.1:7002/?tls_mode=disable"
    )
    with pytest.raises(OperationalError) as held:
        failover.connect(settings)
    assert (held.value.sqlstate, held.value.message, tried) == (
        "08T01",
        "held REFUSED",
        ["7001"],
    )
    tried.clear()
    second = Settings.from_uri(
        "turborel://ANN@127.0.0.1:7002,127.0.0.1:7001/?tls_mode=disable"
    )
    with pytest.raises(OperationalError):
        failover.connect(second)
    assert tried == ["7002", "7001"]


def test_a_role_for_change_user_needs_role_granted() -> None:
    """Verifies: [PROTOCOL ChangeUser 'U'] tag 22 sent only with `role` granted.

    Refused before anything is sent, SQLSTATE 08006, the connection kept.
    """
    with Peer() as peer:
        peer.reply(ready(capabilities=("change-user",)))
        conn = Connection.open(peer.client, "ANN", Trust())
        with pytest.raises(OperationalError) as refused:
            conn.change_user("BOB", Trust(), role="CLERK")
        assert refused.value.sqlstate == "08006"
        assert not conn.is_lost


@pytest.mark.parametrize(
    ("sqlcode", "sqlstate"),
    [(-104, "0P000"), (-919, "28000"), (-917, "25000")],
)
def test_a_change_user_refused_fails_the_connection(
    sqlcode: int, sqlstate: str
) -> None:
    """Verifies: [PROTOCOL ChangeUser 'U'] refused, it fails the connection.

    Whatever the refusal's SQLSTATE, 0P000 of a role not granted, class
    28 or another, the server's Error given whole, the connection lost,
    its end read, every later call raising the same failure, nothing more
    sent.
    """
    with Peer() as peer:
        peer.reply(ready(capabilities=("change-user", "role")))
        conn = Connection.open(peer.client, "ANN", Trust())
        peer.received()
        peer.reply(error(sqlcode, sqlstate, "refused"))
        peer.close()
        with pytest.raises(DatabaseError) as refused:
            conn.change_user("BOB", Trust(), role="CLERK")
        assert (refused.value.sqlstate, refused.value.sqlcode) == (sqlstate, sqlcode)
        assert conn.is_lost
        with pytest.raises(DatabaseError) as again:
            conn.query("VALUES 1")
        assert again.value is refused.value
        assert peer.received()[0] == CHANGE_USER
        assert peer.rest() == b""


def test_a_server_of_tls_alone_refuses_a_client_in_the_clear() -> None:
    """Verifies: [PROTOCOL The end of a connection] a plain client refused before Hello.

    A server that takes TCP over TLS alone sends one Error, 08004, then
    ends the connection: the client reads that Error before the end and
    gives it, the server's own message.
    """
    with Peer() as peer:
        peer.reply(
            error(-919, "08004", "this server takes TCP connections over TLS only")
        )
        peer.close()
        with pytest.raises(OperationalError) as refused:
            Connection.open(peer.client, "ANN", Trust())
    assert (refused.value.sqlstate, refused.value.message) == (
        "08004",
        "this server takes TCP connections over TLS only",
    )


def test_a_fatal_error_ends_a_pipeline_with_the_server_s_own() -> None:
    """Verifies: [PROTOCOL The end of a connection] a fatal Error, requests behind it.

    The server answers the first of three pipelined requests, fails the
    connection at the second and ends it: the run gives the server's
    Error, not a failure of the stream's, and the connection is lost.
    """
    with Peer() as peer:
        peer.reply(ready())
        conn = Connection.open(peer.client, "ANN", Trust())
        peer.reply(complete(), error(-919, "08006", "the server stops"))
        peer.close()
        pipeline = conn.pipeline()
        for _ in range(3):
            pipeline.query("DELETE FROM T")
        with pytest.raises(OperationalError) as ended:
            pipeline.run()
        assert ended.value.message == "the server stops"
        assert conn.is_lost
