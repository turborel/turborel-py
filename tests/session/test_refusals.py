"""Tests of refusals at login: before Hello, not to be retried, a role passed over."""

from __future__ import annotations

import threading

import pytest
from tests.kit import Peer, error, notice, ready

from turborel import OperationalError
from turborel._auth.mechanisms import Trust
from turborel._settings import failover
from turborel.client import Connection, Settings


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
        draining = threading.Thread(target=drained, args=(peer,))
        draining.start()
        with pytest.raises(OperationalError) as refused:
            Connection.open(peer.client, "ANN", Trust())
        draining.join(10.0)
    assert (refused.value.sqlstate, refused.value.message) == (
        "08004",
        "too many connections",
    )


def drained(peer: Peer) -> None:
    """Read what the client sends until it closes, as a refusing server does."""
    while peer._server.recv(4096):  # noqa: SLF001  # The server's end, read here.
        pass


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
    settings = Settings.from_uri("turborel://ANN@127.0.0.1:7001,127.0.0.1:7002/")
    with pytest.raises(OperationalError) as held:
        failover.connect(settings)
    assert (held.value.sqlstate, held.value.message, tried) == (
        "08T01",
        "held REFUSED",
        ["7001"],
    )
    tried.clear()
    second = Settings.from_uri("turborel://ANN@127.0.0.1:7002,127.0.0.1:7001/")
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
