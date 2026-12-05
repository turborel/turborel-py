"""What the driver's tests share: a server's frames, and a peer to send them.

A `Peer` is the server's end of a socket pair: a test queues the frames
the server sends before the client reads them, and reads back what the
client sent, with no network (R-TEST-5, R-TEST-7). It ends a connection
as the server does: its side shut down, what the client still sends
read for a second, then the socket closed.
"""

from __future__ import annotations

import contextlib
import socket
import struct
import threading
from typing import Self

from turborel._codec.fields import Writer
from turborel._codec.frames import decode_header, encode_header


def u32(n: int) -> bytes:
    """A `u32`, little-endian."""
    return struct.pack("<I", n)


def u64(n: int) -> bytes:
    """A `u64`, little-endian."""
    return struct.pack("<Q", n)


def text(s: str) -> bytes:
    """A string: its length, then its UTF-8."""
    return u32(len(s.encode())) + s.encode()


def frame(kind: str, body: bytes = b"") -> bytes:
    """A frame of the kind `kind`, one letter, whose body is `body`."""
    return encode_header(ord(kind), len(body)) + body


def ready(
    user: str = "ANN",
    capabilities: tuple[str, ...] = (),
    server: str = "turborel 0.1.0",
    key: bytes = bytes(range(16)),
) -> bytes:
    """A Ready of `user`, granting `capabilities`."""
    w = Writer()
    w.string(user)
    w.raw(key)
    w.strings(capabilities)
    w.string(server)
    return frame("R", w.data())


def status(name: str, value: str) -> bytes:
    """A Status of `name`."""
    return frame("T", text(name) + text(value))


def notice(sqlstate: str, message: str) -> bytes:
    """A Notice, with no diagnostics."""
    return frame("N", text(sqlstate) + text(message))


def failure(
    sqlcode: int, sqlstate: str, message: str, *, active: bool = False
) -> bytes:
    """A failure's body, uncited and unplaced."""
    signed = struct.pack("<i", sqlcode)
    return signed + text(sqlstate) + text(message) + bytes([0, 0, 1 if active else 0])


def error(sqlcode: int, sqlstate: str, message: str, *, active: bool = False) -> bytes:
    """An Error of `sqlcode` and `sqlstate`."""
    return frame("E", failure(sqlcode, sqlstate, message, active=active))


def complete(
    sqlstate: str = "00000", *, active: bool = False, tail: bytes = b""
) -> bytes:
    """A Complete of `sqlstate`, its tail as given."""
    sqlcode = 100 if sqlstate == "02000" else 0
    return frame(
        "K", u32(sqlcode) + text(sqlstate) + bytes([1 if active else 0]) + tail
    )


def description(*names: str) -> bytes:
    """A Description of nullable BOOLEAN columns of `names`."""
    body = u32(len(names))
    for name in names:
        body += b"\x01" + text(name) + bytes([14]) + b"\x00"
    return frame("D", body)


def rows(*values: tuple[bool, ...]) -> bytes:
    """A Rows reply of rows of truth values."""
    body = u32(len(values))
    for row in values:
        body += u32(len(row)) + b"".join(bytes([14, 1 if v else 0]) for v in row)
    return frame("B", body)


ENDING_OCTETS = 64 * 1024
"""The most a server reads of what its client sends as a connection ends."""
ENDING_WITHIN = 1.0
"""How long it reads it for."""


class Peer:
    """The server's end of a socket pair, the client's end given to the driver."""

    def __init__(self) -> None:
        """A connected pair; the client's end in `client`.

        Each end waits at most 10 seconds, so a test whose peer sends too
        little fails rather than hangs.
        """
        self.client, self._server = socket.socketpair()
        self._server.settimeout(5)
        self.client.settimeout(10)
        self._ending: threading.Thread | None = None
        self._heard = bytearray()
        self._told = threading.Condition()
        self._ended = False

    def reply(self, *frames: bytes) -> None:
        """Queue `frames`, as the server sends them."""
        self._server.sendall(b"".join(frames))

    def close(self) -> None:
        """End the connection as the server does after its last reply.

        Its side shut down, so the client reads the end; what the client
        still sends read, until it closes, 64 KiB are read or a second
        passes, and kept for `received`; then the socket closed [PROTOCOL
        The end of a connection].
        """
        # A client that closed first, as one refusing before it sends, has
        # left nothing to shut down.
        with contextlib.suppress(OSError):
            self._server.shutdown(socket.SHUT_WR)
        self._ending = threading.Thread(target=self._drain, daemon=True)
        self._ending.start()

    def _drain(self) -> None:
        """Read what the client still sends, then close: the third and fourth steps."""
        self._server.settimeout(ENDING_WITHIN)
        try:
            while len(self._heard) < ENDING_OCTETS:
                part = self._server.recv(ENDING_OCTETS - len(self._heard))
                if not part:
                    break
                with self._told:
                    self._heard += part
                    self._told.notify_all()
        except OSError:
            pass
        finally:
            self._server.close()
            with self._told:
                self._ended = True
                self._told.notify_all()

    def received(self) -> tuple[int, bytes]:
        """The next frame the client sent: its kind and body."""
        kind, length = decode_header(self._read(5), 1 << 24)
        return kind, self._read(length)

    def rest(self) -> bytes:
        """All the client sent past what `received` gave, once it closed."""
        with self._told:
            self._told.wait_for(lambda: self._ended, 10)
            data = bytes(self._heard)
            self._heard.clear()
            return data

    def _read(self, count: int) -> bytes:
        if self._ending is not None:
            return self._heard_read(count)
        data = b""
        while len(data) < count:
            part = self._server.recv(count - len(data))
            if not part:
                break
            data += part
        return data

    def _heard_read(self, count: int) -> bytes:
        """`count` bytes of what was read as the connection ended."""
        with self._told:
            self._told.wait_for(lambda: len(self._heard) >= count or self._ended, 10)
            data = bytes(self._heard[:count])
            del self._heard[:count]
            return data

    def __enter__(self) -> Self:
        """It."""
        return self

    def __exit__(self, *_: object) -> None:
        """Both ends closed."""
        self.client.close()
        if self._ending is not None:
            self._ending.join(10)
        self._server.close()
