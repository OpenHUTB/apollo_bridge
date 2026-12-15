#!/usr/bin/env python
"""Lightweight AirSim MsgPack-RPC drone follower for OpenHUTB air-ground co-simulation."""

import math
import socket
import threading
import time

import msgpack


def euler_to_quaternion(pitch_rad, roll_rad, yaw_rad):
    """Convert Euler angles (radians) to AirSim Quaternionr dict (w_val, x_val, y_val, z_val)."""
    t0 = math.cos(yaw_rad * 0.5)
    t1 = math.sin(yaw_rad * 0.5)
    t2 = math.cos(roll_rad * 0.5)
    t3 = math.sin(roll_rad * 0.5)
    t4 = math.cos(pitch_rad * 0.5)
    t5 = math.sin(pitch_rad * 0.5)
    return {
        "w_val": float(t0 * t2 * t4 + t1 * t3 * t5),
        "x_val": float(t0 * t3 * t4 - t1 * t2 * t5),
        "y_val": float(t0 * t2 * t5 + t1 * t3 * t4),
        "z_val": float(t1 * t2 * t4 - t0 * t3 * t5),
    }


class AirSimRpcClient:
    """Minimal MsgPack-RPC client over TCP for AirSim port 41451 (Python 3.10 compatible)."""

    def __init__(self, host="127.0.0.1", port=41451, timeout=5.0):
        self.host = str(host)
        self.port = int(port)
        self.timeout = float(timeout)
        self._msgid = 0
        self._lock = threading.Lock()
        self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._unpacker = msgpack.Unpacker(raw=False, strict_map_key=False)

    def call(self, method, *args):
        """Invoke a synchronous MsgPack-RPC method [0, msgid, method, params]."""
        with self._lock:
            self._msgid = (self._msgid + 1) & 0x7FFFFFFF
            msgid = self._msgid
            payload = msgpack.packb([0, msgid, method, list(args)], use_bin_type=True)
            self._sock.sendall(payload)
            while True:
                for msg in self._unpacker:
                    if (
                        isinstance(msg, list)
                        and len(msg) >= 4
                        and msg[0] == 1
                        and msg[1] == msgid
                    ):
                        err, result = msg[2], msg[3]
                        if err is not None:
                            raise RuntimeError(f"AirSim RPC error in {method}: {err}")
                        return result
                chunk = self._sock.recv(65536)
                if not chunk:
                    raise ConnectionError("AirSim RPC connection closed by peer")
                self._unpacker.feed(chunk)

    def ping(self):
        return bool(self.call("ping"))

    def enable_api_control(self, enabled, vehicle_name=""):
        self.call("enableApiControl", bool(enabled), str(vehicle_name))

    def arm_disarm(self, arm, vehicle_name=""):
        return self.call("armDisarm", bool(arm), str(vehicle_name))

    def get_vehicle_pose(self, vehicle_name=""):
        return self.call("simGetVehiclePose", str(vehicle_name))

    def set_vehicle_pose(self, pose_dict, ignore_collision=True, vehicle_name=""):
        self.call("simSetVehiclePose", pose_dict, bool(ignore_collision), str(vehicle_name))

    def move_to_position(
        self,
        x,
        y,
        z,
        velocity,
        timeout_sec=1.0,
        drivetrain=0,
        yaw_deg=0.0,
        vehicle_name="",
    ):
        yaw_mode = {"is_rate": False, "yaw_or_rate": float(yaw_deg)}
        return self.call(
            "moveToPosition",
            float(x),
            float(y),
            float(z),
            float(velocity),
            float(timeout_sec),
            int(drivetrain),
            yaw_mode,
            -1.0,
            1,
            str(vehicle_name),
        )

    def close(self):
        with self._lock:
            if self._sock is not None:
                try:
                    self._sock.close()
                except Exception:  # pylint: disable=W0718
                    pass
                self._sock = None


class AirSimDroneFollower:
    """Tracks the Apollo ego vehicle using OpenHUTB's built-in AirSim multirotor."""

    def __init__(
        self,
        world,
        log=None,
        host="127.0.0.1",
        port=41451,
        vehicle_name="",
        mode="pose",
        back_m=10.0,
        height_m=10.0,
        pitch_deg=0.0,
        flight_speed=15.0,
        flight_interval=5,
        timeout=5.0,
    ):
        self.world = world
        self.log = log
        self.host = str(host)
        self.port = int(port)
        self.vehicle_name = str(vehicle_name or "")
        self.mode = str(mode or "pose").strip().lower()
        if self.mode not in ("pose", "flight"):
            raise ValueError(f"Unsupported drone follow mode: {self.mode}")
        self.back_m = float(back_m)
        self.height_m = float(height_m)
        self.pitch_deg = float(pitch_deg)
        self.flight_speed = float(flight_speed)
        self.flight_interval = max(1, int(flight_interval))
        self.timeout = float(timeout)

        self._client = None
        self._drone_actor = None
        self._offset = None
        self._initial_pose = None
        self._connected = False
        self._closed = False
        self._last_connect_attempt = 0.0
        self._last_warn_time = 0.0
        self._update_count = 0

        # Background single-slot worker for non-blocking flight-mode commands
        self._flight_lock = threading.Lock()
        self._flight_event = threading.Event()
        self._flight_target = None
        self._flight_thread = None

    @property
    def is_connected(self):
        return self._connected

    @property
    def drone_actor(self):
        return self._drone_actor

    @property
    def ned_offset(self):
        return self._offset

    def _warn_throttled(self, msg, interval=5.0):
        now = time.monotonic()
        if now - self._last_warn_time >= interval:
            self._last_warn_time = now
            if self.log:
                self.log.warning(msg)

    @staticmethod
    def calibrate_offset(carla_location, airsim_position):
        """Return (ox, oy, oz) mapping p_carla = offset + diag(1, 1, -1) @ p_ned."""
        return (
            float(carla_location.x) - float(airsim_position["x_val"]),
            float(carla_location.y) - float(airsim_position["y_val"]),
            float(carla_location.z) + float(airsim_position["z_val"]),
        )

    @staticmethod
    def carla_to_ned(x, y, z, offset):
        """Convert CARLA world coordinates (m) into AirSim NED coordinates (m)."""
        ox, oy, oz = offset
        return (
            float(x) - float(ox),
            float(y) - float(oy),
            -(float(z) - float(oz)),
        )

    def compute_target_carla_pose(self, ego_transform):
        """Compute desired CARLA (x, y, z, pitch_deg, roll_deg, yaw_deg) behind & above ego."""
        loc = ego_transform.location
        yaw_deg = float(ego_transform.rotation.yaw)
        yaw_rad = math.radians(yaw_deg)
        tx = float(loc.x) - self.back_m * math.cos(yaw_rad)
        ty = float(loc.y) - self.back_m * math.sin(yaw_rad)
        tz = float(loc.z) + self.height_m
        return tx, ty, tz, self.pitch_deg, 0.0, yaw_deg

    def _find_drone_actor(self):
        for actor in self.world.get_actors():
            tid = actor.type_id.lower()
            if "drone" in tid or "airsim" in tid:
                return actor
        return None

    def connect_and_calibrate(self):
        """Connect to AirSim RPC, locate airsim.drone actor, and calibrate NED offset."""
        if self._closed:
            return False
        drone_actor = self._find_drone_actor()
        if drone_actor is None:
            self._warn_throttled(
                "No airsim.drone actor found in CARLA world; ensure OpenHUTB SimMode is Multirotor."
            )
            return False

        client = None
        try:
            client = AirSimRpcClient(self.host, self.port, timeout=self.timeout)
            if not client.ping():
                raise RuntimeError("AirSim ping returned False")
            initial_pose = client.get_vehicle_pose(self.vehicle_name)
            if self.mode == "flight":
                client.enable_api_control(True, self.vehicle_name)
                client.arm_disarm(True, self.vehicle_name)
            drone_loc = drone_actor.get_transform().location
            offset = self.calibrate_offset(drone_loc, initial_pose["position"])
        except Exception as exc:  # pylint: disable=W0718
            if client is not None:
                client.close()
            self._warn_throttled(f"AirSim drone connection failed ({self.host}:{self.port}): {exc}")
            return False

        self._client = client
        self._drone_actor = drone_actor
        self._initial_pose = initial_pose
        self._offset = offset
        self._connected = True
        self._update_count = 0

        if self.mode == "flight" and self._flight_thread is None:
            self._flight_thread = threading.Thread(
                target=self._flight_worker, daemon=True
            )
            self._flight_thread.start()

        if self.log:
            self.log.info(
                f"AirSim drone follower connected ({self.host}:{self.port}, "
                f"actor={drone_actor.id} {drone_actor.type_id}, mode={self.mode}, "
                f"back={self.back_m}m, height={self.height_m}m, "
                f"offset=({offset[0]:.2f}, {offset[1]:.2f}, {offset[2]:.2f}))"
            )
        return True

    def _flight_worker(self):
        while not self._closed:
            self._flight_event.wait(timeout=0.5)
            if self._closed:
                break
            self._flight_event.clear()
            with self._flight_lock:
                target = self._flight_target
                self._flight_target = None
            if target is None or self._client is None:
                continue
            nx, ny, nz, yaw_deg = target
            try:
                self._client.move_to_position(
                    nx,
                    ny,
                    nz,
                    self.flight_speed,
                    timeout_sec=1.0,
                    drivetrain=0,
                    yaw_deg=yaw_deg,
                    vehicle_name=self.vehicle_name,
                )
            except Exception as exc:  # pylint: disable=W0718
                self._warn_throttled(f"AirSim flight moveToPosition failed: {exc}")

    def update(self, ego_transform, frame_id=None):  # pylint: disable=W0613
        """Update the AirSim drone pose to track the ego vehicle."""
        if self._closed:
            return False
        if not self._connected:
            now = time.monotonic()
            if now - self._last_connect_attempt < 2.0:
                return False
            self._last_connect_attempt = now
            if not self.connect_and_calibrate():
                return False

        tx, ty, tz, pitch_deg, roll_deg, yaw_deg = self.compute_target_carla_pose(ego_transform)
        nx, ny, nz = self.carla_to_ned(tx, ty, tz, self._offset)

        try:
            if self.mode == "pose" or self._update_count == 0:
                pose_dict = {
                    "position": {"x_val": nx, "y_val": ny, "z_val": nz},
                    "orientation": euler_to_quaternion(
                        math.radians(pitch_deg),
                        math.radians(roll_deg),
                        math.radians(yaw_deg),
                    ),
                }
                self._client.set_vehicle_pose(
                    pose_dict, ignore_collision=True, vehicle_name=self.vehicle_name
                )
            elif self._update_count % self.flight_interval == 0:
                with self._flight_lock:
                    self._flight_target = (nx, ny, nz, yaw_deg)
                self._flight_event.set()
            self._update_count += 1
            return True
        except Exception as exc:  # pylint: disable=W0718
            self._warn_throttled(f"AirSim drone update error, will reconnect: {exc}")
            self._connected = False
            if self._client is not None:
                self._client.close()
                self._client = None
            return False

    def close(self):
        """Release AirSim control best-effort and close RPC socket."""
        self._closed = True
        self._flight_event.set()
        if self._flight_thread is not None and self._flight_thread.is_alive():
            self._flight_thread.join(timeout=1.5)
        if self._client is not None:
            try:
                if self.mode == "flight":
                    self._client.arm_disarm(False, self.vehicle_name)
                    self._client.enable_api_control(False, self.vehicle_name)
                if self._initial_pose is not None:
                    self._client.set_vehicle_pose(
                        self._initial_pose, ignore_collision=True, vehicle_name=self.vehicle_name
                    )
            except Exception:  # pylint: disable=W0718
                pass
            self._client.close()
            self._client = None
        self._connected = False
