"""TLS configurations, and a TCP connection secured [CLIENT Connecting].

As turborel-client's `tls.rs`: a client's TLS trusts the authorities of
the files it is given alone, unless the platform's are asked for; it
offers TLS 1.3 alone unless told 1.2 too, the key exchange groups in
the order asked, and checks the server's certificate and name. A client
presenting a certificate, to log in by `certificate`, names a PEM file
of its chain and one of its key, or holds both in memory.

Python's `ssl` sets the groups offered from Python 3.15 (`set_groups`),
where OpenSSL has them; before it, OpenSSL's own groups are offered,
which from OpenSSL 3.5 begin with X25519MLKEM768 [CLIENT Versions and
key exchange]. The platform's authorities are
those `ssl` loads by default: the platform's store, or the files
SSL_CERT_FILE and SSL_CERT_DIR name, where either is set.
"""

from __future__ import annotations

import os
import ssl
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from turborel._auth.mechanisms import TlsChannel
from turborel._errors import OperationalError, connection_failure

if TYPE_CHECKING:
    import socket


def _unreadable(path: str, e: OSError | ssl.SSLError) -> OperationalError:
    return connection_failure(f"cannot read {path}: {e}")


GROUPS: Final = (
    "X25519MLKEM768",
    "SECP256R1MLKEM768",
    "MLKEM768",
    "MLKEM1024",
    "X25519",
    "SECP256R1",
    "SECP384R1",
)
"""The key exchange groups a connection may offer, as settings name them."""

KEY_EXCHANGE: Final = ("X25519MLKEM768", "X25519", "SECP256R1", "SECP384R1")
"""The groups offered by default, in order: a hybrid of ML-KEM first."""

_OPENSSL_GROUPS: Final = {
    "X25519MLKEM768": "X25519MLKEM768",
    "SECP256R1MLKEM768": "SecP256r1MLKEM768",
    "MLKEM768": "MLKEM768",
    "MLKEM1024": "MLKEM1024",
    "X25519": "X25519",
    "SECP256R1": "P-256",
    "SECP384R1": "P-384",
}


def tuned(
    context: ssl.SSLContext,
    least: ssl.TLSVersion = ssl.TLSVersion.TLSv1_3,
    groups: tuple[str, ...] = KEY_EXCHANGE,
) -> ssl.SSLContext:
    """`context`, taking TLS `least` and later, offering `groups` in order.

    Each group is offered where OpenSSL has it, with Python 3.15's
    `set_groups`; before it, OpenSSL's own are.

    Raises:
        OperationalError: SQLSTATE 08006, if OpenSSL has none of `groups`.
    """
    context.minimum_version = least
    set_groups = getattr(context, "set_groups", None)
    if set_groups is not None:
        try:
            set_groups(":".join("?" + _OPENSSL_GROUPS[g] for g in groups))
        except ssl.SSLError as e:
            msg = f"OpenSSL has none of the key exchange groups {','.join(groups)}: {e}"
            raise connection_failure(msg) from e
    return context


def _context() -> ssl.SSLContext:
    """A client context of TLS 1.3, checking certificates and names."""
    return tuned(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))


def _trust_file(context: ssl.SSLContext, path: str) -> None:
    before = context.cert_store_stats()["x509_ca"]
    try:
        context.load_verify_locations(cafile=path)
    except (OSError, ssl.SSLError) as e:
        raise _unreadable(path, e) from e
    if context.cert_store_stats()["x509_ca"] == before:
        msg = f"{path} holds no certificate"
        raise connection_failure(msg)


def roots(file: str | None = None, *, platform: bool = False) -> ssl.SSLContext:
    """A context trusting the authorities of `file`, the platform's, or both.

    Raises:
        OperationalError: SQLSTATE 08006, if the file cannot be read or
            holds no certificate, or nothing is trusted at all.
    """
    if file is None and not platform:
        msg = "no certificate authority is trusted: name a file, or the platform's"
        raise connection_failure(msg)
    context = _context()
    if file is not None:
        _trust_file(context, file)
    if platform:
        context.load_default_certs(ssl.Purpose.SERVER_AUTH)
    return context


def trusting(file: str) -> ssl.SSLContext:
    """A context trusting the authorities of the PEM file `file` alone."""
    return roots(file)


def presenting(file: str, chain: str, key: str) -> ssl.SSLContext:
    """A context trusting `file`'s authorities and presenting a certificate.

    Args:
        file: The PEM file of the authorities trusted.
        chain: The PEM file of the client's certificate chain.
        key: The PEM file of its private key.

    Raises:
        OperationalError: SQLSTATE 08006, if a file cannot be read.
    """
    context = trusting(file)
    present(context, chain, key)
    return context


def present(context: ssl.SSLContext, chain: str, key: str) -> None:
    """Make `context` present the certificate chain `chain` and its key `key`."""
    try:
        context.load_cert_chain(chain, key)
    except (OSError, ssl.SSLError) as e:
        raise connection_failure(f"cannot present {chain}: {e}") from e


def presenting_held(file: str, chain: bytes, key: bytes) -> ssl.SSLContext:
    """A context trusting `file`'s authorities, presenting a certificate held in memory.

    Args:
        file: The PEM file of the authorities trusted.
        chain: The client's certificate chain, PEM.
        key: Its private key, PEM.

    Raises:
        OperationalError: SQLSTATE 08006, if the file cannot be read, or the
            platform cannot present a certificate held in memory.
    """
    context = trusting(file)
    present_held(context, chain, key)
    return context


def present_held(context: ssl.SSLContext, chain: bytes, key: bytes) -> None:
    """Make `context` present `chain` and `key`, PEM held in memory, written nowhere.

    `ssl` loads a certificate from a file alone, so each is put in an
    anonymous file of memory, Linux's `memfd_create`, read and closed; a
    platform without one refuses.

    Raises:
        OperationalError: SQLSTATE 08006, on a platform with no anonymous
            file of memory, or of PEM that cannot be read.
    """
    memfd_create = getattr(os, "memfd_create", None)
    if memfd_create is None:
        msg = (
            "a certificate held in memory is presented on Linux alone, where"
            " an anonymous file of memory holds it: name its files instead"
        )
        raise connection_failure(msg)
    cloexec = getattr(os, "MFD_CLOEXEC", 0)
    held = [memfd_create("turborel-tls", cloexec) for _ in range(2)]
    try:
        for fd, pem in zip(held, (chain, key), strict=True):
            os.write(fd, pem)
        context.load_cert_chain(f"/proc/self/fd/{held[0]}", f"/proc/self/fd/{held[1]}")
    except (OSError, ssl.SSLError) as e:
        msg = f"cannot present the certificate held in memory: {e}"
        raise connection_failure(msg) from e
    finally:
        for fd in held:
            os.close(fd)


@dataclass(frozen=True, slots=True)
class Secured:
    """A TCP connection secured, and what its TLS offers SCRAM to bind."""

    socket: ssl.SSLSocket
    channel: TlsChannel


def secure(tcp: socket.socket, server_name: str, context: ssl.SSLContext) -> Secured:
    """TLS begun on `tcp`, its handshake done, the server's certificate kept.

    The server tells TLS from the protocol by the first byte, 22, so TLS
    begins on the same port [PROTOCOL The Native Protocol].

    Raises:
        OperationalError: SQLSTATE 08006, if the handshake fails.
    """
    try:
        secured = context.wrap_socket(tcp, server_hostname=server_name)
    except (OSError, ssl.SSLError, ValueError) as e:
        tcp.close()
        raise connection_failure(f"the TLS handshake failed: {e}{advice(e)}") from e
    return Secured(secured, channel(secured))


def advice(e: Exception) -> str:
    """What a client whose handshake failed by `e` may do, as the settings name it.

    So the first connection the default of `verify-full` refuses says how
    to go on: a certificate refused is trusted by naming its authority, or
    a weaker mode chosen knowingly; a server that answers with no TLS, or
    ends the handshake unanswered, is reached over plain TCP only by a mode
    chosen knowingly [CLIENT TLS by mode].
    """
    if isinstance(e, ssl.SSLCertVerificationError):
        return (
            "; the server's certificate does not verify: trust the authority that"
            " signed it by tls_roots, or choose a weaker tls_mode knowingly, as"
            " require, which encrypts without verifying"
        )
    unanswered = isinstance(
        e,
        ssl.SSLEOFError
        | ssl.SSLZeroReturnError
        | ConnectionResetError
        | ConnectionAbortedError,
    )
    if unanswered or (isinstance(e, ssl.SSLError) and "WRONG_VERSION_NUMBER" in str(e)):
        return (
            "; the server offers no TLS here: offer it by the server's SERVER.TLS,"
            " or connect over plain TCP knowingly, by tls_mode disable or prefer"
        )
    return ""


def untrusted(mode: str) -> OperationalError:
    """The refusal of a verifying mode with no authority trusted, and what to do."""
    msg = (
        f"no certificate authority is trusted, and tls_mode {mode} verifies the"
        " server's certificate: name the PEM file of the authority that signed it"
        " by tls_roots, or trust the platform's by tls_system_roots, or choose a"
        " weaker tls_mode knowingly, as require, which encrypts without verifying,"
        " or disable, which is plain TCP"
    )
    return connection_failure(msg)


def channel(secured: ssl.SSLSocket) -> TlsChannel:
    """What the TLS connection `secured` offers SCRAM to bind.

    The server's certificate, of which `tls-server-end-point` is made;
    `ssl` exports no keying material, so no `tls-exporter` (RULES.md D1).
    """
    return TlsChannel(certificate=secured.getpeercert(binary_form=True))
