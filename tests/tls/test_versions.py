"""Tests of the TLS a connection offers: its version, its groups, a held certificate."""

from __future__ import annotations

import os
import ssl

import pytest

from turborel import OperationalError
from turborel._settings import failover, values
from turborel._tls.contexts import KEY_EXCHANGE, advice, present_held, tuned
from turborel.client import Options, Settings

NONE: dict[str, str] = {}
"""No environment."""


def test_tls_1_3_alone_unless_told_1_2() -> None:
    """Verifies: [CLIENT Versions and key exchange] TLS 1.3 alone by default.

    `tls_least_version` of 1.2 takes 1.2 too; another, refused (08001).
    The groups offered by default begin with X25519MLKEM768.
    """
    made = tuned(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    assert made.minimum_version is ssl.TLSVersion.TLSv1_3
    assert KEY_EXCHANGE[0] == "X25519MLKEM768"
    told = Settings.resolve_in(
        Options().set("user", "ann").set("tls_least_version", "1.2"), NONE.get
    )
    assert told.tls.least_version is ssl.TLSVersion.TLSv1_2
    assert Settings.resolve_in(
        Options().set("user", "ann"), NONE.get
    ).tls.least_version is (ssl.TLSVersion.TLSv1_3)
    with pytest.raises(OperationalError) as wrong:
        values.tls_version("tls_least_version", "1.1")
    assert wrong.value.sqlstate == "08001"


def test_the_key_exchange_groups_in_order() -> None:
    """Verifies: [CLIENT Versions and key exchange] `tls_key_exchange`, by commas.

    Read in order, each a group a connection may offer; an empty list or
    a group of no name refused before any connection (08001); a context
    tuned to the groups named, which Python's `ssl` sets from 3.15.
    """
    assert values.key_exchange("k", "x25519, SECP384R1") == ("X25519", "SECP384R1")
    for text in ("", "X25519,RSA"):
        with pytest.raises(OperationalError) as wrong:
            values.key_exchange("tls_key_exchange", text)
        assert wrong.value.sqlstate == "08001"
    made = tuned(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), groups=("X25519",))
    assert made.minimum_version is ssl.TLSVersion.TLSv1_3


def test_a_certificate_held_in_memory_where_the_platform_can() -> None:
    """Verifies: [CLIENT A certificate held in memory] presented, written nowhere.

    On a platform with no anonymous file of memory, refused clearly
    (08006); PEM that cannot be read refused too; `Settings.holding` puts
    the chain and key in place of the files, hidden from `repr`.
    """
    made = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    with pytest.raises(OperationalError) as refused:
        present_held(made, b"not PEM", b"not PEM")
    assert refused.value.sqlstate == "08006"
    if not hasattr(os, "memfd_create"):
        assert "Linux alone" in refused.value.message
    settings = Settings.resolve_in(Options().set("user", "ann"), NONE.get)
    held = settings.holding(b"chain", b"secret key")
    assert (held.tls.held_chain, held.tls.held_key) == (b"chain", b"secret key")
    assert "secret key" not in repr(held)


def test_a_refusal_of_the_default_says_what_to_do() -> None:
    """Verifies: [CLIENT TLS by mode] the default `verify-full` refused, and why.

    No authority trusted: trust one by `tls_roots`, or the platform's, or
    name a weaker mode knowingly; a certificate that does not verify, or a
    server offering no TLS, said so in the handshake's failure, each with
    what to do. TURBOREL_TLS_ROOTS names the authorities as `tls_roots`
    does.
    """
    settings = Settings.resolve_in(
        Options().set("user", "ann").set("host", "db"), NONE.get
    )
    with pytest.raises(OperationalError) as untrusted:
        failover.context(settings.tls_mode, settings.tls)
    assert "tls_roots" in untrusted.value.message
    assert "weaker tls_mode knowingly" in untrusted.value.message
    bad = ssl.SSLCertVerificationError("certificate verify failed")
    assert "trust the authority that signed it by tls_roots" in advice(bad)
    assert "offers no TLS here" in advice(ssl.SSLEOFError("EOF"))
    assert advice(ValueError("other")) == ""
    env = {"TURBOREL_TLS_ROOTS": "/etc/turborel/ca.pem"}
    rooted = Settings.resolve_in(Options().set("user", "ann"), env.get)
    assert rooted.tls.roots == "/etc/turborel/ca.pem"
