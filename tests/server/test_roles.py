"""Live tests of the database and the role a connection names as it signs in."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

import turborel
from turborel import DatabaseError, OperationalError
from turborel.client import Offer, Rowset, Tcp, Trust, connect, connect_to

if TYPE_CHECKING:
    from live import Live

    from turborel.client import Connection


def role_of(conn: Connection) -> object:
    """The session's current role."""
    found = conn.query("VALUES CURRENT_ROLE")
    assert isinstance(found, Rowset)
    conn.query("ROLLBACK")
    return found.rows[0][0]


def test_a_role_named_as_the_session_begins(live: Live) -> None:
    """Verifies: [PROTOCOL Hello 'H'] tag 22, the role the session sets, before Ready.

    [PROTOCOL Capabilities] `role` and `database` asked for; the role set
    as SET ROLE would set it, read as an identifier; one not granted
    refuses the login, 0P000, the connection closed. [PROTOCOL Reset 'W']
    a Reset sets the role named again; [PROTOCOL ChangeUser 'U'] tag 22
    names the new session's role.
    """
    owner = connect((live.host, live.port), "ANN", Trust())
    assert {"database", "role"} <= set(owner.granted)
    roles = owner.query(
        "SELECT COUNT(*) FROM INFORMATION_SCHEMA.APPLICABLE_ROLES"
        " WHERE ROLE_NAME = 'DCLERK'"
    )
    assert isinstance(roles, Rowset)
    owner.query("ROLLBACK")
    if roles.rows == [(0,)]:
        owner.query("CREATE ROLE DCLERK")
        owner.query("GRANT DCLERK TO ANN")
        owner.query("COMMIT")
    clerk = connect_to(
        Tcp(live.host, live.port), "ANN", Trust(), offer=Offer(role="dclerk")
    )
    try:
        assert role_of(clerk) == "DCLERK"
        clerk.query("SET ROLE NONE")
        clerk.reset()
        assert role_of(clerk) == "DCLERK"
        clerk.change_user("ANN", Trust(), role="DCLERK")
        assert role_of(clerk) == "DCLERK"
        clerk.change_user("ANN", Trust())
        assert role_of(clerk) != "DCLERK"
        with pytest.raises(DatabaseError) as unknown:
            clerk.change_user("ANN", Trust(), role="NO_SUCH_ROLE")
        assert unknown.value.sqlstate == "0P000"
        assert clerk.is_lost
    finally:
        if not clerk.is_lost:
            clerk.terminate()
    with pytest.raises(DatabaseError) as refused:
        connect_to(
            Tcp(live.host, live.port), "ANN", Trust(), offer=Offer(role="NO_SUCH_ROLE")
        )
    assert refused.value.sqlstate == "0P000"
    owner.terminate()


def test_a_database_the_server_does_not_serve_is_refused(live: Live) -> None:
    """Verifies: [PROTOCOL Hello 'H'] tag 21 names the database; one not served, 08004.

    Refused before the user is proved, the connection closed; none named
    is the server's default. [CLIENT The connection URI] the path names
    the database, as the setting `database` does.
    """
    with pytest.raises(OperationalError) as refused:
        connect_to(
            Tcp(live.host, live.port),
            "ANN",
            Trust(),
            offer=Offer(database="NO_SUCH_DB"),
        )
    assert refused.value.sqlstate == "08004"
    default = connect_to(Tcp(live.host, live.port), "ANN", Trust(), offer=Offer())
    assert default.authorization == "ANN"
    default.terminate()
    with pytest.raises(OperationalError) as by_uri:
        turborel.connect(
            f"turborel://ANN@{live.host}:{live.port}/NO_SUCH_DB?tls_mode=disable"
        )
    assert by_uri.value.sqlstate == "08004"
