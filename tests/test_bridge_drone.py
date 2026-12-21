"""Bridge integration checks using the installed CARLA wheel and Apollo protos."""

import importlib.util
import sys
import unittest
from threading import Event, Lock
from types import SimpleNamespace
from unittest.mock import Mock, patch


@unittest.skipUnless(
    importlib.util.find_spec("carla") and importlib.util.find_spec("cyber"),
    "Requires the OpenHUTB wheel and Apollo's generated Python modules",
)
class BridgeDroneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import carla
        from carla_bridge import main

        cls.carla = carla
        cls.main = main

    def config(self, params, *args):
        with patch.object(sys, "argv", ["main.py", *args]):
            return self.main._resolve_drone_config(self.main._parse_args(), params)

    def test_disabled_and_cli_override(self):
        self.assertIsNone(self.config({}))
        params = {
            "drone_follow": {"enabled": True, "back_m": 3, "vehicle_name": "Drone"}
        }
        cfg = self.config(params, "--drone-back", "0", "--airsim-vehicle", "")
        self.assertEqual(cfg["back_m"], 0)
        self.assertEqual(cfg["vehicle_name"], "")
        self.assertEqual(cfg["mode"], "pose")

    def test_incompatible_modes(self):
        for cfg in (
            {"town": "Town10HD?GAME=CARLA"},
            {"passive": True},
            {"synchronous_mode": False},
        ):
            with self.subTest(cfg=cfg), self.assertRaises(ValueError):
                self.config(cfg, "--drone-follow")

    def test_drone_town_does_not_override_explicit_or_legacy_town(self):
        params = {"town": "Town01", "drone_follow": {"town": "Town10HD"}}
        args = SimpleNamespace(town=None, game_mode=None, drone_follow=False)
        self.assertEqual(self.main._resolve_town(args, params), "Town01")
        args.drone_follow = True
        self.assertEqual(self.main._resolve_town(args, params), "Town10HD")
        args.town = "Town04"
        self.assertEqual(self.main._resolve_town(args, params), "Town04")

    def test_map_names(self):
        match = self.main._map_name_matches
        self.assertTrue(match("Carla/Maps/Town10HD", "town10hd"))
        self.assertTrue(match("Town10HD", "Carla/Maps/Town10HD?GAME=AIR"))
        self.assertFalse(match("Town10HD_Opt", "Town10HD"))
        self.assertFalse(match("Other/Town10HD", "Carla/Maps/Town10HD"))
        self.assertFalse(match(None, "Town10HD"))

    def test_respawn_and_pose_lead(self):
        bridge = self.main.CarlaCyberBridge.__new__(self.main.CarlaCyberBridge)
        bridge.log = None
        bridge.drone_follower = Mock(mode="pose")
        bridge.carla_settings = SimpleNamespace(fixed_delta_seconds=0.05)
        old, new = (Mock(spec=self.main.EgoVehicle) for _ in range(2))
        old.carla_actor = Mock(is_alive=False)
        new.carla_actor = Mock(is_alive=True)
        new.carla_actor.get_transform.return_value = self.carla.Transform()
        new.carla_actor.get_velocity.return_value = self.carla.Vector3D(10, -2, 0)
        new.carla_actor.get_angular_velocity.return_value = self.carla.Vector3D(
            0, 0, 20
        )
        bridge.actor_factory = SimpleNamespace(lock=Lock(), actors={1: old, 2: new})
        bridge._update_drone_follower(17)
        old.carla_actor.get_transform.assert_not_called()
        pose, frame = bridge.drone_follower.update.call_args[0]
        self.assertEqual(frame, 17)
        self.assertAlmostEqual(pose.location.x, 0.5)
        self.assertAlmostEqual(pose.location.y, -0.1)
        self.assertAlmostEqual(pose.rotation.yaw, 1)

    def test_tick_failure_stops_spin(self):
        bridge = self.main.CarlaCyberBridge.__new__(self.main.CarlaCyberBridge)
        bridge.shutdown = Event()
        bridge.drone_follower = None
        bridge.carla_world = Mock()
        bridge.carla_world.tick.side_effect = RuntimeError("simulator stopped")
        bridge.stop_node = Mock()
        bridge._synchronous_mode_update()
        self.assertTrue(bridge.shutdown.is_set())
        self.assertIsInstance(bridge._worker_error, RuntimeError)
        bridge.stop_node.assert_called_once()

    def test_spawn_failure_stops_spin(self):
        bridge = self.main.CarlaCyberBridge.__new__(self.main.CarlaCyberBridge)
        bridge.shutdown = Event()
        bridge.stop_node = Mock()
        bridge.objects_definition_file = "missing.json"
        with patch.object(self.main, "CarlaSpawnObjects") as spawn:
            spawn.return_value.spawn_objects.side_effect = RuntimeError("missing.json")
            bridge.carla_spawn_objects()
        self.assertTrue(bridge.shutdown.is_set())
        self.assertIn("missing.json", str(bridge._worker_error))
        bridge.stop_node.assert_called_once()

    def test_drone_has_exclusive_camera_control(self):
        from carla_bridge.actor.ego_vehicle import EgoVehicle, TransformStamped

        ego = EgoVehicle.__new__(EgoVehicle)
        ego.node = Mock(drone_follower=Mock())
        ego.node.get_time.return_value = 0.0
        ego.world = Mock()
        ego.carla_actor = Mock()
        ego.carla_actor.get_control.return_value = self.carla.VehicleControl()
        ego.carla_actor.get_transform.return_value = self.carla.Transform()
        ego.get_vehicle_speed_abs = Mock(return_value=0.0)
        ego.vehicle_chassis_writer = Mock()
        ego.tf_writer = Mock()
        ego.get_tf_msg = Mock(return_value=TransformStamped())
        ego.write_localization = Mock()
        ego.send_vehicle_msgs()
        ego.world.get_spectator.assert_not_called()
        ego.vehicle_chassis_writer.write.assert_called_once()
        ego.write_localization.assert_called_once()
        ego.node.drone_follower = None
        ego.send_vehicle_msgs()
        camera = ego.world.get_spectator.return_value.set_transform.call_args[0][0]
        self.assertEqual(camera.location.x, -10)
        self.assertEqual(camera.location.z, 15)
        self.assertEqual(camera.rotation.pitch, -45)

    def test_obstacles_keep_road_vehicles_and_exclude_airsim_actor(self):
        from modules.common_msgs.perception_msgs.perception_obstacle_pb2 import (
            PerceptionObstacle,
        )
        from carla_bridge.actor.actor import Actor
        from carla_bridge.actor.vehicle import Vehicle
        from carla_bridge.sensor.object_sensor import ObjectSensor

        drone = Mock(spec=Actor)
        drone.carla_actor = Mock(type_id="airsim.drone")
        truck = Mock(spec=Vehicle)
        truck.carla_actor = Mock(type_id="vehicle.drone_support", attributes={})
        truck.get_object_info.return_value = PerceptionObstacle(id=26)
        sensor = ObjectSensor.__new__(ObjectSensor)
        sensor.parent = None
        sensor.actor_list = {24: drone, 26: truck}
        sensor.object_writer = Mock()
        sensor.update(1, 0.05)
        message = sensor.object_writer.write.call_args[0][0]
        self.assertEqual([obj.id for obj in message.perception_obstacle], [26])
