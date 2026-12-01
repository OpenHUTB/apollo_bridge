#!/usr/bin/env python

#
# Copyright (c) 2021 Intel Corporation
#
# This work is licensed under the terms of the MIT license.
# For a copy, see <https://opensource.org/licenses/MIT>.
#
"""cyber node wrapper supporting native cyber_py3 and TCP relay modes."""

import os
import threading
import time


class CyberNode(object):
    """Cyber Node supporting in-container cyber_py3 and host TCP relay."""

    def __init__(self, name, relay_host=None, relay_port=None, **kwargs):
        self.kwargs = kwargs
        if not relay_host:
            relay_host = os.environ.get("CYBER_RELAY_HOST") or None
        if relay_port is None:
            env_port = os.environ.get("CYBER_RELAY_PORT")
            relay_port = int(env_port) if env_port else 20005

        if relay_host:
            from carla_bridge.core.relay_client import RelayCyberClient

            self._use_relay = True
            self._shutdown_event = threading.Event()
            self._relay = RelayCyberClient(relay_host, relay_port)
            self.cyber = None
            self.node = None
            self.cyber_time = None
            self.cyber_timer = None
            self.cyber_parameter = None
        else:
            from cyber_py3 import cyber, cyber_time, cyber_timer, parameter

            self._use_relay = False
            self._shutdown_event = None
            self._relay = None
            self.cyber = cyber
            self.cyber.init(name)
            self.node = self.cyber.Node(name)
            self.cyber_time = cyber_time
            self.cyber_timer = cyber_timer
            self.cyber_parameter = parameter

    def get_param(self, name, alternative_value=None):
        if self._use_relay:
            raise NotImplementedError("get_param is not supported in relay mode")
        return self.cyber_parameter.Parameter(name, alternative_value)

    def get_time(self):
        if self._use_relay:
            return time.time()
        return self.cyber_time.Time.now().to_sec()

    def new_writer(self, name, data_type, qos_depth=1):
        if self._use_relay:
            return self._relay.create_writer(name, data_type, qos_depth)
        return self.node.create_writer(name, data_type, qos_depth)

    def new_reader(self, name, data_type, callback, args=None):
        if self._use_relay:
            return self._relay.create_reader(name, data_type, callback, args)
        return self.node.create_reader(name, data_type, callback, args)

    def new_rate(self, frequency):
        if self._use_relay:
            raise NotImplementedError("new_rate is not supported in relay mode")
        return self.cyber_time.Rate(frequency)

    def new_timer(self, timer_period_sec, callback, oneshot=0):
        if self._use_relay:
            raise NotImplementedError("new_timer is not supported in relay mode")
        return self.cyber_timer.Timer(timer_period_sec * 1000, callback, oneshot)  # ms

    def new_service(
        self,
        name: object,
        req_type: object,
        res_type: object,
        callback: object,
        args: object = None,
    ) -> object:
        if self._use_relay:
            raise NotImplementedError("new_service is not supported in relay mode")
        return self.node.create_service(name, req_type, res_type, callback, args)

    def new_client(self, name, req_type, res_type):
        if self._use_relay:
            raise NotImplementedError("new_client is not supported in relay mode")
        return self.node.create_client(name, req_type, res_type)

    def call_service(self, client, req):
        if self._use_relay:
            raise NotImplementedError("call_service is not supported in relay mode")
        response = client.send_request(req)
        return response

    def spin(self):
        if self._use_relay:
            while not self._shutdown_event.is_set() and self._relay.is_connected():
                self._shutdown_event.wait(0.2)
            return
        self.node.spin()

    def destroy(self):
        if self._use_relay:
            CyberNode.shutdown(self)

    def ok(self):
        if self._use_relay:
            return not self._shutdown_event.is_set() and self._relay.is_connected()
        return not self.cyber.is_shutdown()

    def shutdown(self):
        if self._use_relay:
            self._shutdown_event.set()
            if self._relay is not None:
                self._relay.close()
            return
        self.cyber.shutdown()

    def wait_for_shutdown(self):
        if self._use_relay:
            self._shutdown_event.wait()
            return
        self.cyber.waitforshutdown()

    def get_timestamp(self, sec=0, nsec=0, from_sec=False):
        if self._use_relay:
            if from_sec:
                total = int(float(sec) * 1000000000)
            else:
                total = int(sec) * 1000000000 + int(nsec)
        else:
            if from_sec:
                total = self.cyber_time.Time(float(sec)).to_nsec()
            else:
                total = self.cyber_time.Time(sec * 1000000000 + nsec)
        secs = total / 1000000000
        nsecs = total - secs * 1000000000
        return {"secs": secs, "nsecs": nsecs}
