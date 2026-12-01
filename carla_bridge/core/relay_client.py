#!/usr/bin/env python
"""Host-side TCP client speaking to `cyber_relay.py` inside the Apollo container."""

import json
import socket
import struct
import threading

from carla_bridge.core.relay_protocol import (
    MSG_ACK,
    MSG_PING,
    MSG_PONG,
    MSG_READER_DATA,
    MSG_REGISTER_READER,
    MSG_REGISTER_WRITER,
    MSG_WRITE,
    recv_frame,
    send_frame,
)

_U32_STRUCT = struct.Struct("!I")


class RelayWriter(object):
    """CyberRT-compatible writer sending serialized protobuf bytes over TCP."""

    def __init__(self, client, writer_id, topic):
        self._client = client
        self._writer_id = writer_id
        self.name = topic

    def write(self, data):
        raw = data.SerializeToString()
        self._client.write_raw(self._writer_id, raw)
        return 0


class RelayReader(object):
    """Handle representing a subscribed topic on the CyberRT relay."""

    def __init__(self, topic, reader_id):
        self.name = topic
        self.reader_id = reader_id


class RelayCyberClient(object):
    """Thread-safe TCP relay client supporting CyberRT writers and readers."""

    def __init__(self, host, port, timeout=10.0):
        self.host = host
        self.port = int(port)
        self.timeout = float(timeout)
        self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._sock.settimeout(None)

        self._send_lock = threading.Lock()
        self._id_lock = threading.Lock()
        self._next_req_id = 1
        self._next_reader_id = 1
        self._pending_acks = {}
        self._readers = {}
        self._closed = threading.Event()
        self._pong_event = threading.Event()

        self._recv_thread = threading.Thread(target=self._recv_loop, daemon=True)
        self._recv_thread.start()

    def _alloc_req_id(self):
        with self._id_lock:
            rid = self._next_req_id
            self._next_req_id += 1
            return rid

    def _alloc_reader_id(self):
        with self._id_lock:
            rid = self._next_reader_id
            self._next_reader_id += 1
            return rid

    def _recv_loop(self):
        try:
            while not self._closed.is_set():
                msg_type, payload = recv_frame(self._sock)
                if msg_type == MSG_ACK:
                    ack = json.loads(payload.decode("utf-8"))
                    req_id = ack["req_id"]
                    pending = self._pending_acks.get(req_id)
                    if pending is not None:
                        pending["response"] = ack
                        pending["event"].set()
                elif msg_type == MSG_READER_DATA:
                    reader_id = _U32_STRUCT.unpack_from(payload, 0)[0]
                    entry = self._readers.get(reader_id)
                    if entry is not None:
                        msg_cls, callback, args = entry
                        try:
                            msg = msg_cls()
                            msg.ParseFromString(payload[_U32_STRUCT.size:])
                            if args is None:
                                callback(msg)
                            else:
                                callback(msg, args)
                        except Exception:
                            pass
                elif msg_type == MSG_PONG:
                    self._pong_event.set()
        except (ConnectionError, OSError):
            pass
        finally:
            self._closed.set()
            for pending in list(self._pending_acks.values()):
                pending["event"].set()

    def _request(self, msg_type, body_dict):
        if self._closed.is_set():
            raise ConnectionError("Relay client connection is closed")
        req_id = self._alloc_req_id()
        body_dict["req_id"] = req_id
        pending = {"event": threading.Event(), "response": None}
        self._pending_acks[req_id] = pending
        try:
            send_frame(
                self._sock,
                msg_type,
                json.dumps(body_dict).encode("utf-8"),
                lock=self._send_lock,
            )
            if not pending["event"].wait(self.timeout):
                raise TimeoutError("Timed out waiting for relay ACK on {}".format(body_dict.get("topic")))
            resp = pending["response"]
            if resp is None:
                raise ConnectionError("Relay connection closed before receiving ACK")
            if not resp.get("ok"):
                raise RuntimeError("Relay error for {}: {}".format(body_dict.get("topic"), resp.get("error")))
            return resp
        finally:
            self._pending_acks.pop(req_id, None)

    def create_writer(self, topic, data_type, qos_depth=1):
        """Register a CyberRT writer on the relay server."""
        resp = self._request(
            MSG_REGISTER_WRITER,
            {
                "topic": topic,
                "proto_module": data_type.__module__,
                "proto_class": data_type.__qualname__,
                "qos_depth": int(qos_depth),
            },
        )
        return RelayWriter(self, resp["id"], topic)

    def create_reader(self, topic, data_type, callback, args=None):
        """Register a CyberRT reader callback before activating the server subscription."""
        reader_id = self._alloc_reader_id()
        self._readers[reader_id] = (data_type, callback, args)
        try:
            self._request(
                MSG_REGISTER_READER,
                {
                    "topic": topic,
                    "proto_module": data_type.__module__,
                    "proto_class": data_type.__qualname__,
                    "reader_id": reader_id,
                },
            )
        except Exception:
            self._readers.pop(reader_id, None)
            raise
        return RelayReader(topic, reader_id)

    def write_raw(self, writer_id, raw_bytes):
        """Send serialized protobuf bytes to an already-registered writer."""
        if self._closed.is_set():
            return
        try:
            send_frame(
                self._sock,
                MSG_WRITE,
                _U32_STRUCT.pack(writer_id) + raw_bytes,
                lock=self._send_lock,
            )
        except OSError:
            self._closed.set()

    def ping(self):
        """Verify relay round-trip responsiveness."""
        self._pong_event.clear()
        send_frame(self._sock, MSG_PING, b"ping", lock=self._send_lock)
        return self._pong_event.wait(self.timeout)

    def is_connected(self):
        """Return True while the TCP relay connection remains open."""
        return not self._closed.is_set()

    def close(self):
        """Close the TCP relay socket cleanly."""
        self._closed.set()
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass
