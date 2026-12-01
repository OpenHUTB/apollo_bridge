#!/usr/bin/env python
"""Container-side CyberRT TCP relay for bridging external Python runtimes."""

import argparse
import importlib
import json
import os
import signal
import socket
import struct
import sys
import threading

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_THIS_DIR)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from cyber_py3 import cyber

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


class _RawBytesMessage(object):
    """Minimal protobuf-compatible wrapper exposing pre-serialized bytes."""

    __slots__ = ("_raw",)

    def __init__(self, raw):
        self._raw = raw

    def SerializeToString(self):
        return self._raw


def _resolve_proto_class(proto_module, proto_class):
    """Import `proto_module` and resolve nested attribute path `proto_class`."""
    obj = importlib.import_module(proto_module)
    for attr in proto_class.split("."):
        obj = getattr(obj, attr)
    return obj


class CyberRelayServer(object):
    """Persistent CyberRT node forwarding topics over a localhost TCP stream."""

    def __init__(self, host, port, node_name):
        self.host = host
        self.port = port
        self.node_name = node_name
        self.stop_event = threading.Event()
        self.node = None
        self.server_sock = None

        self.topic_writers = {}
        self.topic_readers = {}
        self.registry_lock = threading.Lock()
        self.reader_state_lock = threading.Lock()

    def _get_or_create_writer(self, topic, proto_module, proto_class, qos_depth):
        with self.registry_lock:
            writer = self.topic_writers.get(topic)
            if writer is None:
                msg_cls = _resolve_proto_class(proto_module, proto_class)
                writer = self.node.create_writer(topic, msg_cls, int(qos_depth))
                if writer is None:
                    raise RuntimeError("create_writer returned None for {}".format(topic))
                self.topic_writers[topic] = writer
                print("[cyber_relay] Registered writer: {} ({}.{})".format(
                    topic, proto_module, proto_class), flush=True)
            return writer

    def _bind_reader(self, topic, proto_module, proto_class, conn, send_lock, reader_id):
        with self.registry_lock:
            entry = self.topic_readers.get(topic)
            if entry is None:
                msg_cls = _resolve_proto_class(proto_module, proto_class)
                state = {"conn": conn, "lock": send_lock, "reader_id": reader_id}

                def _on_msg(msg, topic_name=topic, target_state=state):
                    with self.reader_state_lock:
                        c = target_state["conn"]
                        lck = target_state["lock"]
                        rid = target_state["reader_id"]
                    if c is None or rid is None:
                        return
                    try:
                        raw = msg.SerializeToString()
                        payload = _U32_STRUCT.pack(rid) + raw
                        send_frame(c, MSG_READER_DATA, payload, lock=lck)
                    except Exception:
                        pass

                reader = self.node.create_reader(topic, msg_cls, _on_msg)
                if reader is None:
                    raise RuntimeError("create_reader returned None for {}".format(topic))
                entry = {"reader": reader, "state": state}
                self.topic_readers[topic] = entry
                print("[cyber_relay] Registered reader: {} ({}.{})".format(
                    topic, proto_module, proto_class), flush=True)
            else:
                with self.reader_state_lock:
                    entry["state"]["conn"] = conn
                    entry["state"]["lock"] = send_lock
                    entry["state"]["reader_id"] = reader_id
                print("[cyber_relay] Rebound reader: {} -> id={}".format(
                    topic, reader_id), flush=True)

    def _unbind_connection(self, conn):
        with self.reader_state_lock:
            for entry in self.topic_readers.values():
                state = entry["state"]
                if state["conn"] is conn:
                    state["conn"] = None
                    state["lock"] = None
                    state["reader_id"] = None

    def _send_ack(self, conn, send_lock, req_id, ok, assigned_id=0, error=""):
        body = json.dumps({
            "req_id": req_id,
            "ok": bool(ok),
            "id": int(assigned_id),
            "error": str(error),
        }).encode("utf-8")
        send_frame(conn, MSG_ACK, body, lock=send_lock)

    def _handle_client(self, conn, addr):
        print("[cyber_relay] Client connected from {}:{}".format(addr[0], addr[1]), flush=True)
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.settimeout(0.5)
        send_lock = threading.Lock()
        client_writers = {}
        next_writer_id = 1

        try:
            while not self.stop_event.is_set() and not cyber.is_shutdown():
                try:
                    msg_type, payload = recv_frame(conn)
                except socket.timeout:
                    continue

                if msg_type == MSG_WRITE:
                    writer_id = _U32_STRUCT.unpack_from(payload, 0)[0]
                    writer = client_writers.get(writer_id)
                    if writer is not None:
                        writer.write(_RawBytesMessage(payload[_U32_STRUCT.size:]))
                elif msg_type == MSG_REGISTER_WRITER:
                    req = json.loads(payload.decode("utf-8"))
                    req_id = req["req_id"]
                    try:
                        writer = self._get_or_create_writer(
                            req["topic"],
                            req["proto_module"],
                            req["proto_class"],
                            req.get("qos_depth", 1),
                        )
                        wid = next_writer_id
                        next_writer_id += 1
                        client_writers[wid] = writer
                        self._send_ack(conn, send_lock, req_id, True, assigned_id=wid)
                    except Exception as exc:
                        self._send_ack(conn, send_lock, req_id, False, error=exc)
                elif msg_type == MSG_REGISTER_READER:
                    req = json.loads(payload.decode("utf-8"))
                    req_id = req["req_id"]
                    rid = int(req["reader_id"])
                    try:
                        self._bind_reader(
                            req["topic"],
                            req["proto_module"],
                            req["proto_class"],
                            conn,
                            send_lock,
                            rid,
                        )
                        self._send_ack(conn, send_lock, req_id, True, assigned_id=rid)
                    except Exception as exc:
                        self._send_ack(conn, send_lock, req_id, False, error=exc)
                elif msg_type == MSG_PING:
                    send_frame(conn, MSG_PONG, payload, lock=send_lock)
        except (ConnectionError, OSError):
            pass
        finally:
            self._unbind_connection(conn)
            try:
                conn.close()
            except OSError:
                pass
            print("[cyber_relay] Client disconnected from {}:{}".format(addr[0], addr[1]), flush=True)

    def serve(self):
        cyber.init(self.node_name)
        self.node = cyber.Node(self.node_name)

        self.server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server_sock.bind((self.host, self.port))
        self.server_sock.listen(4)
        self.server_sock.settimeout(0.5)
        print("[cyber_relay] Listening on {}:{} (node={})".format(
            self.host, self.port, self.node_name), flush=True)

        try:
            while not self.stop_event.is_set() and not cyber.is_shutdown():
                try:
                    conn, addr = self.server_sock.accept()
                except socket.timeout:
                    continue
                self._handle_client(conn, addr)
        finally:
            self.stop()

    def stop(self):
        self.stop_event.set()
        if self.server_sock is not None:
            try:
                self.server_sock.close()
            except OSError:
                pass
            self.server_sock = None
        if not cyber.is_shutdown():
            cyber.shutdown()


def main():
    parser = argparse.ArgumentParser(description="CyberRT TCP Relay Server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=20005, help="Bind port (default: 20005)")
    parser.add_argument("--node-name", default="cyber_bridge_node", help="CyberRT node name")
    args = parser.parse_args()

    server = CyberRelayServer(args.host, args.port, args.node_name)

    def _on_signal(_signum, _frame):
        server.stop_event.set()

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)
    server.serve()


if __name__ == "__main__":
    main()
