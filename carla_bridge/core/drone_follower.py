#!/usr/bin/env python
"""Lightweight AirSim MsgPack-RPC drone follower for OpenHUTB air-ground co-simulation."""

import math
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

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
        self._use_kinematics = True
        self._msgid = 0
        self._lock = threading.Lock()
        self._sock = socket.create_connection(
            (self.host, self.port), timeout=self.timeout
        )
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._unpacker = msgpack.Unpacker(raw=False, strict_map_key=False)

    def call(self, method, *args):
        """Invoke a synchronous MsgPack-RPC method [0, msgid, method, params]."""
        with self._lock:
            if self._sock is None:
                raise ConnectionError("AirSim RPC client closed")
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
        # A pose-only teleport preserves falling velocity on SimpleFlight.
        # Reset the twist as well, including when restoring the original pose.
        if self._use_kinematics:
            zero = {"x_val": 0.0, "y_val": 0.0, "z_val": 0.0}
            state = dict(
                pose_dict,
                linear_velocity=zero,
                angular_velocity=zero,
                linear_acceleration=zero,
                angular_acceleration=zero,
            )
            try:
                return self.call(
                    "simSetKinematics", state, bool(ignore_collision), str(vehicle_name)
                )
            except RuntimeError as exc:
                if (
                    "not found" not in str(exc).lower()
                    and "no func" not in str(exc).lower()
                ):
                    raise
                self._use_kinematics = False
        self.call(
            "simSetVehiclePose", pose_dict, bool(ignore_collision), str(vehicle_name)
        )

    def hold_altitude(self, z, yaw_deg, vehicle_name=""):
        """Engage SimpleFlight even when the initial horizontal error is zero."""
        yaw_mode = {"is_rate": False, "yaw_or_rate": float(yaw_deg)}
        return self.call(
            "moveByVelocityZ", 0.0, 0.0, float(z), 0.25, 0, yaw_mode, str(vehicle_name)
        )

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
        flight_interval=1,
        timeout=None,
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
        self.flight_interval = int(flight_interval)
        # Movement RPCs run off-thread. Keep the synchronous pose timeout short.
        self.timeout = (
            float(timeout)
            if timeout is not None
            else (2.0 if self.mode == "flight" else 0.5)
        )
        if not 1 <= self.port <= 65535:
            raise ValueError("AirSim port must be between 1 and 65535")
        if not all(
            math.isfinite(v)
            for v in (
                self.back_m,
                self.height_m,
                self.pitch_deg,
                self.flight_speed,
                self.timeout,
            )
        ):
            raise ValueError("Drone parameters must be finite")
        if self.height_m <= 0 or self.back_m < 0 or self.timeout <= 0:
            raise ValueError(
                "Drone height and timeout must be positive and back distance nonnegative"
            )
        if self.flight_interval < 1 or self.flight_speed <= 0:
            raise ValueError("Flight interval and speed must be positive")

        self._client = None
        self._drone_actor = None
        self._offset = None
        self._initial_pose = None
        self._closed = False
        self._last_connect_attempt = -math.inf
        self._last_warn_time = -math.inf
        self._update_count = 0

        self._executor = None
        self._flight = None

    @property
    def is_connected(self):
        return self._client is not None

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
        drones = [a for a in self.world.get_actors() if a.type_id == "airsim.drone"]
        if len(drones) != 1:
            self._warn_throttled(
                f"Expected one airsim.drone actor, found {len(drones)}. "
                "Check OpenHUTB Multirotor settings."
            )
            return None
        return drones[0]

    def connect_and_calibrate(self):
        """Calibrate once per drone. A reconnect must not change its home pose."""
        if self._closed or self.is_connected:
            return self.is_connected
        self._last_connect_attempt = time.monotonic()
        client = None
        control_requested = False
        try:
            drone = self._find_drone_actor()
            if drone is None:
                return False
            client = AirSimRpcClient(self.host, self.port, timeout=self.timeout)
            if not client.ping():
                raise RuntimeError("AirSim ping returned False")
            if self._drone_actor is None or self._drone_actor.id != drone.id:
                pose = client.get_vehicle_pose(self.vehicle_name)
                offset = self.calibrate_offset(
                    drone.get_transform().location, pose["position"]
                )
            else:
                pose, offset = self._initial_pose, self._offset
            if self.mode == "flight":
                control_requested = True
                client.enable_api_control(True, self.vehicle_name)
                if not client.arm_disarm(True, self.vehicle_name):
                    raise RuntimeError("AirSim refused to arm the drone")
                if self._executor is None:
                    self._executor = ThreadPoolExecutor(max_workers=1)
        except Exception as exc:  # pylint: disable=W0718
            if client is not None:
                if control_requested:
                    self._release_control(client)
                client.close()
            self._warn_throttled(
                f"AirSim drone connection failed ({self.host}:{self.port}): {exc}"
            )
            return False

        self._initial_pose = pose
        self._offset = offset
        self._drone_actor = drone
        self._client = client
        self._update_count = 0
        if self.log:
            ox, oy, oz = self._offset
            self.log.info(
                f"AirSim drone follower connected ({self.host}:{self.port}, "
                f"actor={drone.id} {drone.type_id}, mode={self.mode}, "
                f"back={self.back_m}m, height={self.height_m}m, "
                f"offset=({ox:.2f}, {oy:.2f}, {oz:.2f}))"
            )
        return True

    def _disconnect(self):
        if self._client is not None:
            self._client.close()
            self._client = None
        self._flight = None

    def _start_flight_command(self, tx, ty, nx, ny, nz, yaw):
        # The first teleport takes effect on the next CARLA tick. A zero-length
        # moveToPosition can finish without spinning up the rotors.
        loc = self._drone_actor.get_transform().location
        distance = math.hypot(tx - loc.x, ty - loc.y)
        if not self._update_count or distance < 0.35:
            return self._executor.submit(
                self._client.hold_altitude, nz, yaw, self.vehicle_name
            )

        # Taper speed near the target to avoid overshooting a slow or stopped car.
        speed = min(self.flight_speed, 1.5 * distance)
        return self._executor.submit(
            self._client.move_to_position,
            nx,
            ny,
            nz,
            speed,
            timeout_sec=0.25,
            yaw_deg=yaw,
            vehicle_name=self.vehicle_name,
        )

    def update(self, ego_transform, frame_id=None):  # pylint: disable=W0613
        """Track ego on each tick, with at most one in-flight movement RPC."""
        if self._closed:
            return False
        if not self.is_connected:
            if time.monotonic() - self._last_connect_attempt < 2.0:
                return False
            if not self.connect_and_calibrate():
                return False

        try:
            if self._flight is not None:
                if not self._flight.done():
                    self._update_count += 1
                    return True
                # Surface transport failures on the tick thread before reusing
                # the connection. False is normal when a short command expires
                # before the moving target is reached.
                self._flight.result()
                self._flight = None
            if not self._drone_actor.is_alive:
                raise RuntimeError("AirSim drone actor disappeared")

            tx, ty, tz, pitch, roll, yaw = self.compute_target_carla_pose(ego_transform)
            nx, ny, nz = self.carla_to_ned(tx, ty, tz, self._offset)
            if self.mode == "pose" or self._update_count == 0:
                pose = {
                    "position": {"x_val": nx, "y_val": ny, "z_val": nz},
                    "orientation": euler_to_quaternion(
                        math.radians(pitch), math.radians(roll), math.radians(yaw)
                    ),
                }
                self._client.set_vehicle_pose(pose, vehicle_name=self.vehicle_name)
            if self.mode == "flight" and self._update_count % self.flight_interval == 0:
                self._flight = self._start_flight_command(tx, ty, nx, ny, nz, yaw)
            self._update_count += 1
            return True
        except Exception as exc:  # pylint: disable=W0718
            self._warn_throttled(f"AirSim drone update error, will reconnect: {exc}")
            self._disconnect()
            return False

    def _release_control(self, client):
        for action in (client.arm_disarm, client.enable_api_control):
            try:
                action(False, self.vehicle_name)
            except Exception as exc:  # pylint: disable=W0718
                if self.log:
                    self.log.warning(f"AirSim control release failed: {exc}")

    def close(self):
        """Stop sending commands and restore the original simulated drone."""
        if self._closed:
            return
        self._closed = True
        if self._executor is not None:
            self._executor.shutdown(wait=True)
            # The last RPC may have failed after the final tick. Use a new
            # connection for disarming and restoring the saved pose in that case.
            if self._flight is not None and self._flight.exception() is not None:
                self._disconnect()
        try:
            if self._drone_actor is None or not self._drone_actor.is_alive:
                return
            # A transport failure may have occurred just before shutdown.
            if self._client is None:
                self._client = AirSimRpcClient(
                    self.host, self.port, timeout=self.timeout
                )
            if self.mode == "flight":
                self._release_control(self._client)
            self._client.set_vehicle_pose(
                self._initial_pose, vehicle_name=self.vehicle_name
            )
        except Exception as exc:  # pylint: disable=W0718
            if self.log:
                self.log.warning(f"Could not restore initial AirSim pose: {exc}")
        finally:
            self._disconnect()
