"""Tests of a commit in doubt (08007): given whole, never sent again."""

from __future__ import annotations

import pytest
from tests.kit import Peer, complete, error, ready

import turborel
from turborel import OperationalError
from turborel._codec.requests import QUERY
from turborel.client import Connection, Trust

IN_DOUBT = error(-922, "08007", "the commit is in doubt: its outcome is unknown")


def test_a_commit_in_doubt_is_given_whole_and_never_sent_again() -> None:
    """Verifies: [PROTOCOL Errors and notices] 08007, -922, given whole, no retry.

    A COMMIT answered by SQLSTATE 08007, SQLCODE -922, its outcome unknown:
    the failure given as the server told it, an OperationalError, and the
    COMMIT sent once, never again nor the transaction replayed, and the
    connection lost.
    """
    with Peer() as peer:
        peer.reply(ready())
        conn = Connection.open(peer.client, "ANN", Trust())
        peer.received()
        peer.reply(IN_DOUBT)
        peer.close()
        with pytest.raises(OperationalError) as doubt:
            conn.query("COMMIT")
        lost = conn.is_lost
        conn.close()
        peer.client.close()
        kind, body = peer.received()
        rest = peer.rest()
    assert (doubt.value.sqlstate, doubt.value.sqlcode, doubt.value.message) == (
        "08007",
        -922,
        "the commit is in doubt: its outcome is unknown",
    )
    assert lost
    assert kind == QUERY
    assert b"COMMIT" in body
    assert b"COMMIT" not in rest


def test_a_commit_in_doubt_is_given_whole_by_the_standard_api() -> None:
    """Verifies: [PROTOCOL Errors and notices] 08007 from `commit()`, sent once.

    The standard API's `commit()` of an active transaction answered by
    08007 raises its OperationalError whole, the COMMIT never sent again.
    """
    with Peer() as peer:
        peer.reply(ready())
        client = Connection.open(peer.client, "ANN", Trust())
        peer.received()
        peer.reply(complete(active=True))
        client.query("INSERT INTO T VALUES (1)")
        peer.received()
        conn = turborel.Connection(client)
        peer.reply(IN_DOUBT)
        peer.close()
        with pytest.raises(turborel.OperationalError) as doubt:
            conn.commit()
        peer.client.close()
        _, body = peer.received()
        rest = peer.rest()
    assert (doubt.value.sqlstate, doubt.value.sqlcode) == ("08007", -922)
    assert b"COMMIT" in body
    assert b"COMMIT" not in rest
