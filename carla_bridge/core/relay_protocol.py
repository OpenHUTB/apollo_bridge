#!/usr/bin/env python
"""Lightweight TCP binary framing protocol for the CyberRT relay."""

import socket
import struct

MSG_REGISTER_WRITER = 1
MSG_REGISTER_READER = 2
MSG_WRITE = 3
MSG_READER_DATA = 4
MSG_PING = 5
MSG_ACK = 0x81
MSG_PONG = 0x82

HEADER_STRUCT = struct.Struct("!BI")


def send_frame(sock, msg_type, payload=b"", lock=None):
    """Pack and send one length-prefixed relay frame."""
    if payload is None:
        payload = b""
    frame = HEADER_STRUCT.pack(msg_type, len(payload)) + payload
    if lock is not None:
        with lock:
            sock.sendall(frame)
    else:
        sock.sendall(frame)


def recv_exact(sock, size):
    """Read exactly `size` bytes from `sock`, raising ConnectionError on EOF."""
    if size == 0:
        return b""
    chunks = []
    remaining = size
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise ConnectionError("Relay socket closed while reading frame")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks) if len(chunks) > 1 else chunks[0]


def recv_frame(sock):
    """Receive one `(msg_type, payload)` frame from `sock`."""
    header = recv_exact(sock, HEADER_STRUCT.size)
    msg_type, length = HEADER_STRUCT.unpack(header)
    payload = recv_exact(sock, length) if length > 0 else b""
    return msg_type, payload
