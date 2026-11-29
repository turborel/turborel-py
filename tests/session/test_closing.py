"""Tests of a connection closed: an active transaction rolled back, then Terminate."""

from __future__ import annotations

from tests.kit import Peer, complete, error, ready, text

from turborel._auth.mechanisms import Trust
from turborel._codec.requests import QUERY, TERMINATE
from turborel.client import Connection

ACTIVE = complete(active=True)


def opened(peer: Peer) -> Connection:
    """A connection over `peer`, in a transaction once a statement ran."""
    peer.reply(ready())
    conn = Connection.open(peer.client, "ANN", Trust())
    peer.received()
    peer.reply(ACTIVE)
    conn.query("INSERT INTO T VALUES (1)")
    peer.received()
    assert conn.in_transaction
    return conn


def test_close_rolls_back_an_active_transaction_first() -> None:
    """Verifies: [CLIENT Connecting] close: ROLLBACK, then Terminate, never a commit.

    The transaction active rolled back before the session is ended, so
    SESSION.COMMIT_AT_END has nothing to commit; with none active,
    Terminate alone.
    """
    with Peer() as peer:
        conn = opened(peer)
        peer.reply(complete())
        conn.close()
        kind, body = peer.received()
        assert (kind, body[: 4 + len("ROLLBACK")]) == (QUERY, text("ROLLBACK"))
        assert peer.received() == (TERMINATE, b"")
        assert conn.is_lost
        conn.close()
    with Peer() as peer:
        peer.reply(ready())
        conn = Connection.open(peer.client, "ANN", Trust())
        peer.received()
        conn.close()
        assert peer.received() == (TERMINATE, b"")


def test_a_rollback_that_fails_sends_no_terminate() -> None:
    """Verifies: [CLIENT Connecting] a failed rollback: closed, no Terminate sent.

    Terminate is never sent with the transaction open, so the server's
    end of the session commits nothing; the failure is let go.
    """
    with Peer() as peer:
        conn = opened(peer)
        peer.reply(error(-901, "58000", "cannot roll back", active=True))
        conn.close()
        assert peer.received()[0] == QUERY
        # The client's end closed with nothing after the ROLLBACK.
        assert peer._server.recv(5) == b""  # noqa: SLF001  # The peer's end, read here.
        assert conn.is_lost
