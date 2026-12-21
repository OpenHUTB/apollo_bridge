"""Offline regression tests for the OpenHUTB drone follower."""

import math
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import msgpack

from carla_bridge.core.drone_follower import (
    AirSimDroneFollower,
    AirSimRpcClient,
    euler_to_quaternion,
)


def transform(x=12, y=4, z=1, yaw=90):
    return SimpleNamespace(
        location=SimpleNamespace(x=x, y=y, z=z),
        rotation=SimpleNamespace(yaw=yaw),
    )


class RpcTests(unittest.TestCase):
    def setUp(self):
        with patch("socket.create_connection") as connect:
            self.sock = connect.return_value
            self.client = AirSimRpcClient()
        self.addCleanup(self.client.close)

    def test_fragmented_reply_and_unrelated_id(self):
        response = msgpack.packb([1, 0, None, False]) + msgpack.packb(
            [1, 1, None, True]
        )
        self.sock.recv.side_effect = [response[:-2], response[-2:]]
        self.assertTrue(self.client.ping())
        self.assertEqual(
            msgpack.unpackb(self.sock.sendall.call_args[0][0]), [0, 1, "ping", []]
        )

    def test_peer_closed(self):
        self.sock.recv.return_value = b""
        with self.assertRaises(ConnectionError):
            self.client.ping()

    def test_pose_clears_motion_without_changing_saved_pose(self):
        self.client.call = Mock()
        pose = {"position": {}, "orientation": {}}
        self.client.set_vehicle_pose(pose, vehicle_name="SimpleFlight")
        method, state, ignore, name = self.client.call.call_args[0]
        self.assertEqual(
            (method, ignore, name), ("simSetKinematics", True, "SimpleFlight")
        )
        for component in (
            "linear_velocity",
            "angular_velocity",
            "linear_acceleration",
            "angular_acceleration",
        ):
            self.assertEqual(state[component], dict(x_val=0, y_val=0, z_val=0))
        self.assertNotIn("linear_velocity", pose)

    def test_old_server_only_attempts_missing_method_once(self):
        self.client.call = Mock(
            side_effect=[RuntimeError("no function simSetKinematics"), None, None]
        )
        self.client.set_vehicle_pose({})
        self.client.set_vehicle_pose({})
        self.assertEqual(
            [args[0][0] for args in self.client.call.call_args_list],
            ["simSetKinematics", "simSetVehiclePose", "simSetVehiclePose"],
        )


class FollowerTests(unittest.TestCase):
    def setUp(self):
        self.world = Mock()
        self.drone = Mock(type_id="airsim.drone", id=24, is_alive=True)
        self.drone.get_transform.return_value = transform(36, -7, 38)
        self.world.get_actors.return_value = [Mock(type_id="airsim.car"), self.drone]
        self.home = {"position": dict(x_val=1, y_val=2, z_val=11)}
        patcher = patch("carla_bridge.core.drone_follower.AirSimRpcClient")
        self.factory = patcher.start()
        self.addCleanup(patcher.stop)
        self.client = self.factory.return_value
        self.client.get_vehicle_pose.return_value = self.home

    def follower(self, **kwargs):
        follower = AirSimDroneFollower(self.world, **kwargs)
        self.addCleanup(follower.close)
        return follower

    def test_world_to_ned_and_orientation(self):
        f = self.follower()
        self.assertTrue(f.update(transform()))
        self.assertEqual(f.ned_offset, (35, -9, 49))
        pose = self.client.set_vehicle_pose.call_args[0][0]
        self.assertEqual(pose["position"], dict(x_val=-23, y_val=3, z_val=38))
        self.assertAlmostEqual(pose["orientation"]["z_val"], math.sqrt(0.5))
        self.assertAlmostEqual(
            euler_to_quaternion(-math.pi / 2, 0, 0)["y_val"], -math.sqrt(0.5)
        )
        self.client.enable_api_control.assert_not_called()

    def test_missing_or_ambiguous_drone_does_not_move_another_actor(self):
        for actors in ([Mock(type_id="airsim.car")], [self.drone, self.drone]):
            self.world.get_actors.return_value = actors
            self.assertFalse(self.follower().update(transform()))
        self.factory.assert_not_called()

    def test_reconnect_preserves_home_and_calibration(self):
        f = self.follower()
        self.assertTrue(f.update(transform()))
        self.client.set_vehicle_pose.side_effect = ConnectionError()
        self.assertFalse(f.update(transform()))
        self.assertFalse(f.is_connected)
        new = Mock()
        self.factory.return_value = new
        self.assertTrue(f.connect_and_calibrate())
        self.assertTrue(f.update(transform()))
        new.get_vehicle_pose.assert_not_called()
        f.close()
        f.close()
        new.set_vehicle_pose.assert_called_with(self.home, vehicle_name="")
        new.close.assert_called_once()
        self.assertFalse(f.update(transform()))

    def test_replaced_drone_recalibrates(self):
        f = self.follower()
        f.update(transform())
        self.drone.is_alive = False
        self.assertFalse(f.update(transform()))
        replacement = Mock(type_id="airsim.drone", id=25, is_alive=True)
        replacement.get_transform.return_value = transform(4, 6, 8)
        self.world.get_actors.return_value = [replacement]
        self.assertTrue(f.connect_and_calibrate())
        self.assertEqual(f.ned_offset, (3, 4, 19))

    def test_no_dangerous_commands_on_invalid_config(self):
        for args in (
            dict(mode="invalid"),
            dict(port=0),
            dict(height_m=0),
            dict(back_m=float("nan")),
            dict(pitch_deg=float("inf")),
            dict(flight_interval=0),
            dict(flight_speed=-1),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.follower(**args)
        self.factory.assert_not_called()

    def test_arm_failure_releases_control(self):
        self.client.arm_disarm.return_value = False
        f = self.follower(mode="flight")
        self.assertFalse(f.update(transform()))
        f.close()
        self.client.enable_api_control.assert_called_with(False, "")
        self.client.set_vehicle_pose.assert_not_called()
        self.client.close.assert_called_once()

    def test_flight_holds_altitude_then_uses_newest_target(self):
        from threading import Event

        release = Event()
        self.client.hold_altitude.side_effect = lambda *args: release.wait(2)
        f = self.follower(mode="flight", flight_speed=2, vehicle_name="SimpleFlight")
        self.addCleanup(release.set)
        self.assertTrue(f.update(transform()))
        first = f._flight
        self.assertTrue(f.update(transform(x=13)))
        self.assertIs(f._flight, first)
        self.client.move_to_position.assert_not_called()
        release.set()
        first.result(timeout=1)
        self.client.hold_altitude.assert_called_once_with(38, 90, "SimpleFlight")
        self.assertTrue(f.update(transform(x=15)))
        f._flight.result(timeout=1)
        self.client.move_to_position.assert_called_once_with(
            -20, 3, 38, 2, timeout_sec=0.25, yaw_deg=90, vehicle_name="SimpleFlight"
        )
        self.client.arm_disarm.side_effect = RuntimeError("disarm failed")
        f.close()
        self.client.enable_api_control.assert_called_with(False, "SimpleFlight")
        self.client.set_vehicle_pose.assert_called_with(
            self.home, vehicle_name="SimpleFlight"
        )

    def test_flight_worker_error_reconnects_and_releases_control(self):
        f = self.follower(mode="flight")
        self.client.hold_altitude.side_effect = ConnectionError("disconnected")
        self.assertTrue(f.update(transform()))
        self.assertIsInstance(f._flight.exception(timeout=1), ConnectionError)
        self.assertFalse(f.update(transform()))
        self.assertFalse(f.is_connected)
        self.client.close.assert_called_once()
        new = Mock()
        self.factory.return_value = new
        self.assertTrue(f.connect_and_calibrate())
        self.assertTrue(f.update(transform()))
        f.close()
        new.arm_disarm.assert_called_with(False, "")
        new.enable_api_control.assert_called_with(False, "")
        new.set_vehicle_pose.assert_called_with(self.home, vehicle_name="")

    def test_shutdown_during_disconnect_restores_initial_pose(self):
        f = self.follower()
        self.assertTrue(f.update(transform()))
        self.client.set_vehicle_pose.side_effect = ConnectionError()
        self.assertFalse(f.update(transform()))
        new = Mock()
        self.factory.return_value = new
        f.close()
        new.set_vehicle_pose.assert_called_once_with(self.home, vehicle_name="")
        new.close.assert_called_once()

    def test_shutdown_after_last_flight_rpc_fails_before_next_tick(self):
        f = self.follower(mode="flight")
        self.client.hold_altitude.side_effect = ConnectionError("disconnected")
        self.assertTrue(f.update(transform()))
        self.assertIsInstance(f._flight.exception(timeout=1), ConnectionError)
        new = Mock()
        self.factory.return_value = new
        f.close()
        self.client.close.assert_called_once()
        new.arm_disarm.assert_called_once_with(False, "")
        new.enable_api_control.assert_called_once_with(False, "")
        new.set_vehicle_pose.assert_called_once_with(self.home, vehicle_name="")
        new.close.assert_called_once()
