"""Builds a fake Raspberry Pi 5 filesystem (sysfs, device tree, config.txt)
so the service can be tested on any Linux machine."""
import importlib
import json
import os
import struct
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

CONFIG_TXT = """\
# For more options and information see
dtparam=audio=on
dtparam=fan_temp0=55000,fan_temp0_hyst=5000,fan_temp0_speed=90
dtparam=i2c_arm=on,fan_temp1=63000,fan_temp1_speed=140
dtoverlay=vc4-kms-v3d
[cm5]
dtoverlay=dwc2,dr_mode=host
"""


class FakePi:
    def __init__(self, root):
        self.root = str(root)
        self.zone = os.path.join(self.root, "sys/class/thermal/thermal_zone0")
        self.hwmon = os.path.join(self.root, "sys/devices/platform/cooling_fan/hwmon/hwmon3")
        for d in (self.zone, self.hwmon, "etc/pi5-fan", "run/pi5-fan",
                  "boot/firmware", "proc/device-tree/cooling_fan"):
            os.makedirs(os.path.join(self.root, d), exist_ok=True)
        self.set("temp", 58000)
        self.set("policy", "step_wise")
        self.set("available_policies", "step_wise user_space")
        self.set("mode", "enabled")
        trips = [(55000, 5000), (63000, 5000), (70000, 5000), (77000, 5000)]
        for i, (t, h) in enumerate(trips):
            self.set(f"trip_point_{i}_type", "active")
            self.set(f"trip_point_{i}_temp", t)
            self.set(f"trip_point_{i}_hyst", h)
        self.set("trip_point_4_type", "critical")
        self.set("trip_point_4_temp", 110000)
        self.set("trip_point_4_hyst", 0)
        with open(os.path.join(self.root, "proc/device-tree/cooling_fan/cooling-levels"), "wb") as f:
            f.write(struct.pack(">5I", 0, 90, 140, 200, 250))
        self.fan("pwm1", 90)
        self.fan("pwm1_enable", 1)
        self.fan("fan1_input", 0)
        with open(os.path.join(self.root, "boot/firmware/config.txt"), "w") as f:
            f.write(CONFIG_TXT)
        self._bump = 0

    def set(self, name, value):
        with open(os.path.join(self.zone, name), "w") as f:
            f.write(str(value))

    def get(self, name):
        with open(os.path.join(self.zone, name)) as f:
            return f.read().strip()

    def fan(self, name, value=None):
        path = os.path.join(self.hwmon, name)
        if value is None:
            with open(path) as f:
                return int(f.read().strip())
        with open(path, "w") as f:
            f.write(str(value))

    def settings(self, d, **kw):
        s = json.loads(json.dumps(d.DEFAULTS))
        s.update(kw)
        with open(d.SETTINGS, "w") as f:
            json.dump(s, f)
        self._bump += 1  # make sure the mtime changes between writes
        t = os.stat(d.SETTINGS).st_mtime + self._bump
        os.utime(d.SETTINGS, (t, t))

    def status(self, d):
        with open(d.STATUS) as f:
            return json.load(f)

    def config(self):
        with open(os.path.join(self.root, "boot/firmware/config.txt")) as f:
            return f.read()


@pytest.fixture
def pi(tmp_path, monkeypatch):
    fake = FakePi(tmp_path)
    monkeypatch.setenv("PI5FAN_ROOT", fake.root)
    import pi5_fan_daemon
    d = importlib.reload(pi5_fan_daemon)
    monkeypatch.setattr(d.time, "sleep", lambda s: None)
    return fake, d
