#!/usr/bin/env python
#
# Copyright (c) 2023 synkrotron.ai
#

import argparse
import os
import re
import signal
import sys
import threading
from threading import Event, Thread

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_THIS_DIR)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import carla
import yaml
from cyber.proto.clock_pb2 import Clock

from carla_bridge.core.actor_factory import ActorFactory
from carla_bridge.core.carla_spawn_objects import CarlaSpawnObjects
from carla_bridge.core.node import CyberNode
from carla_bridge.utils.logurus import init_log


class CarlaCyberBridge(CyberNode):

    # in synchronous mode, if synchronous_mode_wait_for_vehicle_control_command is True,
    # wait for this time until a next tick is triggered.
    VEHICLE_CONTROL_TIMEOUT = 1.0

    def __init__(self, relay_host=None, relay_port=None):
        super().__init__("cyber_bridge_node", relay_host=relay_host, relay_port=relay_port)
        self.spawn_objects_node = None
        self.timestamp = None
        self._registered_actors = None
        self.on_tick_id = None
        self.synchronous_mode_update_thread = None
        self.carla_spawn_objects_thread = None
        self.clock_writer = None
        self.actor_factory = None
        self.sync_mode = None
        self.carla_settings = None
        self.shutdown = Event()
        self.carla_world = None
        self.carla_parameters = None
        self.objects_definition_file = None
        self.log = None

    def stop_node(self):
        """Stop the underlying CyberNode without conflicting with self.shutdown Event."""
        CyberNode.shutdown(self)

    def initialize_bridge(self, carla_world, params, log, objects_definition_file=None):
        """
        Initialize the bridge
        """
        self.log = log
        self.carla_parameters = params["carla"]
        self.carla_world = carla_world
        self.objects_definition_file = objects_definition_file

        self.synchronous_mode_update_thread = None
        self.shutdown.clear()

        self.carla_settings = carla_world.get_settings()
        if not self.carla_parameters["passive"]:
            # workaround: settings can only applied within non-sync mode
            if self.carla_settings.synchronous_mode:
                self.carla_settings.synchronous_mode = False
                carla_world.apply_settings(self.carla_settings)

            self.carla_settings.synchronous_mode = self.carla_parameters[
                "synchronous_mode"
            ]

            self.carla_settings.fixed_delta_seconds = self.carla_parameters[
                "fixed_delta_seconds"
            ]
            carla_world.apply_settings(self.carla_settings)

        self.sync_mode = (
            self.carla_settings.synchronous_mode
            and not self.carla_parameters["passive"]
        )

        # actor factory
        self.actor_factory = ActorFactory(self, carla_world, self.log, self.sync_mode)

        # Communication topics
        self.clock_writer = self.new_writer("/clock", Clock, 10)

        if self.sync_mode:
            self.synchronous_mode_update_thread = Thread(
                target=self._synchronous_mode_update
            )
            self.synchronous_mode_update_thread.daemon = True
            self.synchronous_mode_update_thread.start()
        self._registered_actors = []

        self.carla_spawn_objects_thread = threading.Thread(
            target=self.carla_spawn_objects
        )
        self.carla_spawn_objects_thread.daemon = True
        self.carla_spawn_objects_thread.start()
        self.spin()

    def carla_spawn_objects(self):
        self.spawn_objects_node = CarlaSpawnObjects(
            self, objects_definition_file=self.objects_definition_file
        )
        self.spawn_objects_node.spawn_objects()
        if self.ok() and not self.shutdown.is_set():
            self.spawn_objects_node.bridge_node.spin()

    def spawn_object(self, req):
        if not self.shutdown.is_set():
            id_ = self.actor_factory.spawn_actor(req)
            self._registered_actors.append(id_)
            return id_
        return None

    def destroy_object(self, id_):
        destroyed_actors = self.actor_factory.destroy_actor(id_)
        success = bool(destroyed_actors)
        for actor in destroyed_actors:
            if actor in self._registered_actors:
                self._registered_actors.remove(actor)
        return success

    def _synchronous_mode_update(self):
        """
        execution loop for synchronous mode
        """
        while not self.shutdown.is_set():
            try:
                frame = self.carla_world.tick()
                world_snapshot = self.carla_world.get_snapshot()
                self.update_clock(world_snapshot.timestamp)
                self._update(frame, world_snapshot.timestamp.elapsed_seconds)
                self.actor_factory.update_available_objects()
            except RuntimeError as exc:
                if self.shutdown.is_set():
                    break
                if self.log:
                    self.log.error(f"Synchronous update error: {exc}")
                raise

    def _update(self, frame_id, timestamp):
        """
        update all actors
        :return:
        """
        self.actor_factory.update_actor_states(frame_id, timestamp)

    def update_clock(self, carla_timestamp):
        """
        perform the update of the clock

        :param carla_timestamp: the current carla time
        :type carla_timestamp: carla.Timestamp
        :return:
        """
        if self.ok():
            self.timestamp = self.get_timestamp(
                carla_timestamp.elapsed_seconds, from_sec=True
            )
            self.clock_writer.write(
                Clock(clock=int(self.timestamp["secs"]))
            )

    def destroy(self):
        """
        Function to destroy this object.

        :return:
        """
        if self.log:
            self.log.info("Shutting down...")
        if self.shutdown:
            self.shutdown.set()
        if not self.sync_mode:
            if self.on_tick_id and self.carla_world is not None:
                try:
                    self.carla_world.remove_on_tick(self.on_tick_id)
                except Exception:  # pylint: disable=W0718
                    pass
        elif (
            self.synchronous_mode_update_thread is not None
            and self.synchronous_mode_update_thread.is_alive()
        ):
            self.synchronous_mode_update_thread.join(timeout=5.0)
        if self.log:
            self.log.info("Object update finished.")
        if self.actor_factory is not None:
            for uid in list(self._registered_actors or []):
                try:
                    self.actor_factory.destroy_actor(uid)
                except Exception:  # pylint: disable=W0718
                    pass
            try:
                self.actor_factory.update_available_objects()
            except Exception:  # pylint: disable=W0718
                pass
            try:
                self.actor_factory.clear()
            except Exception:  # pylint: disable=W0718
                pass
        super().destroy()


def _parse_args():
    parser = argparse.ArgumentParser(description="CARLA / OpenHUTB CyberRT Bridge")
    parser.add_argument(
        "--config",
        default=os.path.join(_THIS_DIR, "config", "settings.yaml"),
        help="Path to settings.yaml",
    )
    parser.add_argument("--host", default=None, help="CARLA / OpenHUTB host")
    parser.add_argument("--port", type=int, default=None, help="CARLA / OpenHUTB RPC port")
    parser.add_argument("--town", default=None, help="Target map name (e.g. Town01)")
    parser.add_argument(
        "--game-mode",
        default=None,
        help="Optional OpenHUTB GameMode alias (e.g. CARLA, VR, AIR) appended as ?GAME=<MODE>",
    )
    parser.add_argument(
        "--reload-world",
        action="store_true",
        help="Force load_world even when the current map base name already matches --town",
    )
    parser.add_argument("--objects-file", default=None, help="Path to objects.json")
    parser.add_argument(
        "--relay",
        action="store_true",
        help="Use TCP CyberRT relay instead of in-process cyber_py3",
    )
    parser.add_argument("--relay-host", default=None, help="CyberRT relay host")
    parser.add_argument("--relay-port", type=int, default=None, help="CyberRT relay port")
    return parser.parse_args()


def _normalize_town_with_game_mode(town, game_mode):
    """Normalize explicit ?GAME= query casing or append ?GAME=<MODE> for OpenHUTB."""
    if not town:
        return town
    if re.search(r"\?game=", town, flags=re.IGNORECASE):
        return re.sub(r"\?game=", "?GAME=", town, count=1, flags=re.IGNORECASE)
    if game_mode:
        mode = str(game_mode).strip().upper()
        if mode:
            return f"{town}?GAME={mode}"
    return town


def _resolve_relay_config(args, carla_parameters):
    relay_cfg = carla_parameters.get("cyber_relay", {}) or {}
    env_relay = os.environ.get("CARLA_BRIDGE_RELAY", "").strip().lower() in ("1", "true", "yes")
    env_host = os.environ.get("CYBER_RELAY_HOST") or None
    env_port = os.environ.get("CYBER_RELAY_PORT")
    enabled = (
        args.relay
        or env_relay
        or bool(env_host)
        or bool(args.relay_host)
        or bool(relay_cfg.get("enabled", False))
    )
    if not enabled:
        return None, None
    host = args.relay_host or env_host or relay_cfg.get("host") or "127.0.0.1"
    port = args.relay_port or (int(env_port) if env_port else None) or int(relay_cfg.get("port", 20005))
    return host, port


def main():
    """
    main function for carla simulator Cyber bridge
    maintaining the communication client and the CarlaBridge object
    """
    args = _parse_args()
    log = init_log("bridge.log")

    with open(args.config, encoding="utf-8") as f:
        parameters = yaml.safe_load(f)
    carla_parameters = parameters["carla"]
    if args.host is not None:
        carla_parameters["host"] = args.host
    if args.port is not None:
        carla_parameters["port"] = args.port
    if args.town is not None:
        carla_parameters["town"] = args.town
    game_mode = args.game_mode if args.game_mode is not None else carla_parameters.get("game_mode")
    carla_parameters["town"] = _normalize_town_with_game_mode(carla_parameters.get("town"), game_mode)

    relay_host, relay_port = _resolve_relay_config(args, carla_parameters)

    carla_client = None
    carla_world = None
    carla_bridge = None

    def _handle_signal(signum, _frame):
        log.warning(f"Received signal {signum}, initiating shutdown...")
        if carla_bridge is not None:
            if carla_bridge.shutdown:
                carla_bridge.shutdown.set()
            carla_bridge.stop_node()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    try:
        carla_bridge = CarlaCyberBridge(relay_host=relay_host, relay_port=relay_port)
        if relay_host:
            log.info(f"Connected to CyberRT relay at {relay_host}:{relay_port}")
        log.info(
            f"Trying to connect to {carla_parameters['host']}:{carla_parameters['port']}"
        )

        carla_client = carla.Client(
            host=carla_parameters["host"], port=carla_parameters["port"]
        )
        carla_client.set_timeout(carla_parameters["timeout"])

        carla_world = carla_client.get_world()
        target_town = carla_parameters["town"]
        target_map_name = target_town.split("?", 1)[0] if target_town else ""
        current_map = carla_world.get_map().name
        map_matches = bool(
            target_map_name
            and (
                current_map == target_map_name
                or current_map.endswith("/" + target_map_name)
            )
        )
        if target_town and (args.reload_world or not map_matches):
            log.info(f"Loading world '{target_town}' (current: '{current_map}')...")
            carla_client.load_world(target_town)
            carla_world = carla_client.get_world()
        else:
            log.info(
                f"Current map '{current_map}' already matches '{target_map_name}', skipping load_world."
            )

        log.info(f"Connect to {carla_parameters['host']}:{carla_parameters['port']} successfully.")

        carla_bridge.initialize_bridge(
            carla_world,
            parameters,
            log,
            objects_definition_file=args.objects_file,
        )

    except (IOError, RuntimeError) as e:
        log.error(f"Error: {e}")
    except KeyboardInterrupt as e:
        log.error(f"Error: {e}")
    except Exception as e:  # pylint: disable=W0718
        log.error(e)
    finally:
        if carla_bridge is not None:
            if carla_bridge.shutdown:
                carla_bridge.shutdown.set()
            carla_bridge.stop_node()
        log.warning("Shutting down.")
        if carla_bridge is not None:
            carla_bridge.destroy()
        if carla_world is not None:
            try:
                if carla_client is not None:
                    carla_client.set_timeout(3.0)
                settings = carla_world.get_settings()
                settings.synchronous_mode = False
                settings.fixed_delta_seconds = None
                carla_world.apply_settings(settings)
            except Exception as cleanup_err:  # pylint: disable=W0718
                log.warning(f"Failed to reset world settings on shutdown: {cleanup_err}")
        del carla_world
        del carla_client


if __name__ == "__main__":
    main()
