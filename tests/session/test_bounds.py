"""Tests of attributes kept within the protocol's bounds (RULES.md D3532)."""

from __future__ import annotations

import asyncio

import pytest
from tests.kit import Peer, ready

from turborel import OperationalError
from turborel._aio import connect as aio_connect
from turborel._auth.mechanisms import Trust
from turborel._settings import failover
from turborel.client import Connection, Offer, Settings

PAST: tuple[tuple[str, str], ...] = (
    ("", "a name of no bytes"),
    ("n" * 65, "a name of 65 bytes"),
    ("v", "x" * 1025),
)
"""Attributes each past a bound: a name of 1 to 64 bytes, a value of at most 1024."""


@pytest.mark.parametrize(
    "attributes",
    [[attribute] for attribute in PAST] + [[(f"a{n}", "") for n in range(33)]],
)
def test_connection_attributes_past_their_bounds_send_nothing(
    attributes: list[tuple[str, str]],
) -> None:
    """Verifies: [CLIENT What a connection asks for] attributes within bounds.

    At most 32 attributes, a name of 1 to 64 bytes, a value of at most
    1024: past them, opening a connection fails with SQLSTATE 08001 before
    anything is sent, as the server would fail its Hello.
    """
    with Peer() as peer:
        offer = Offer(attributes=attributes)
        with pytest.raises(OperationalError) as refused:
            Connection.open(peer.client, "ANN", Trust(), offer=offer)
        peer.close()
        assert peer.rest() == b""
    assert (refused.value.sqlstate, refused.value.sqlcode) == ("08001", -919)
    assert "past their bounds" in refused.value.message


def test_an_application_name_past_a_value_s_bound_connects_nowhere(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies: [CLIENT Connecting by settings] application_name within 1024 bytes.

    An `application_name` longer than an attribute's value may be, 1024
    bytes, refuses the connection with SQLSTATE 08001 before any server is
    tried, blocking and for asyncio; one of 1024 bytes is tried.
    """
    tried: list[object] = []

    def attempt(_: Settings, __: object, target: object) -> Connection:
        tried.append(target)
        msg = "unreachable"
        raise OperationalError(msg, sqlcode=-919, sqlstate="08006")

    monkeypatch.setattr(failover, "_attempt", attempt)
    uri = "turborel://ANN@127.0.0.1:7001/?tls_mode=disable&application_name="
    for connect in (
        failover.connect,
        lambda s: asyncio.run(aio_connect.connect(s)),
    ):
        with pytest.raises(OperationalError) as refused:
            connect(Settings.from_uri(uri + "x" * 1025))
        assert refused.value.sqlstate == "08001"
    assert tried == []
    with pytest.raises(OperationalError) as unreached:
        failover.connect(Settings.from_uri(uri + "x" * 1024))
    assert unreached.value.sqlstate == "08006"
    assert len(tried) == 1


def test_query_attributes_past_their_bounds_send_nothing() -> None:
    """Verifies: [CLIENT Running statements] query attributes within bounds.

    `set_query_attributes` past the bounds fails with SQLSTATE 08006,
    nothing sent and the attributes before it kept, the connection kept.
    """
    with Peer() as peer:
        peer.reply(ready(capabilities=("query-attributes",)))
        conn = Connection.open(peer.client, "ANN", Trust())
        peer.received()
        conn.set_query_attributes([("k", "v")])
        for attribute in PAST:
            with pytest.raises(OperationalError) as refused:
                conn.set_query_attributes([attribute])
            assert refused.value.sqlstate == "08006"
        with pytest.raises(OperationalError):
            conn.set_query_attributes([(f"a{n}", "") for n in range(33)])
        conn.set_query_attributes([(f"a{n}", "") for n in range(32)])
        assert not conn.is_lost
