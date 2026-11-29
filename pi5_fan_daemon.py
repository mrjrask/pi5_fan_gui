#!/usr/bin/env python3
"""
pi5-fan daemon (runs as root via systemd: pi5-fan.service)

Applies the fan mode chosen in the "Pi 5 Fan Control" desktop app:
  auto   - hand control back to the kernel, which follows the fan_temp*
           dtparams loaded from /boot/firmware/config.txt at boot
  curve  - follow the app's custom 4-step curve (live, no reboot needed)
  manual - hold one fixed speed

It also publishes live status to /run/pi5-fan/status.json and, on request
from the app, rewrites the fan_temp* dtparams in /boot/firmware/config.txt
so the kernel's own (Automatic) curve matches the app after a reboot.
"""
import glob
import json
import os
import re
import shutil
import signal
import struct
import sys
import time

ROOT = os.environ.get("PI5FAN_ROOT", "")  # path prefix, only used for testing
SETTINGS_DIR = ROOT + "/etc/pi5-fan"
SETTINGS = SETTINGS_DIR + "/settings.json"
CONFIG_REQUEST = SETTINGS_DIR + "/write-config.json"
STATUS_DIR = ROOT + "/run/pi5-fan"
STATUS = STATUS_DIR + "/status.json"
CONFIG_TXT = ROOT + "/boot/firmware/config.txt"
THERMAL = ROOT + "/sys/class/thermal/thermal_zone0"
HWMON_GLOB = ROOT + "/sys/devices/platform/cooling_fan/hwmon/hwmon*"
DT_LEVEL_GLOBS = [ROOT + "/proc/device-tree/cooling_fan/cooling-levels",
                  ROOT + "/proc/device-tree/*/cooling-levels"]
INTERVAL = float(os.environ.get("PI5FAN_INTERVAL", "2"))

DEFAULTS = {
    "mode": "auto",
    "manual_percent": 65,
    "kick_start": True,
    "curve": [
        {"temp": 55, "speed": 35, "hyst": 5},
        {"temp": 63, "speed": 55, "hyst": 5},
        {"temp": 70, "speed": 78, "hyst": 5},
        {"temp": 77, "speed": 98, "hyst": 5},
    ],
}

BLOCK_BEGIN = "# >>> pi5-fan-control (managed by the Pi 5 Fan Control app) >>>"
BLOCK_END = "# <<< pi5-fan-control <<<"
DISABLED_PREFIX = "# [disabled by pi5-fan-control] "
FAN_PARAM = re.compile(r"^fan_temp\d+(_hyst|_speed)?\s*=")


# ---------------------------------------------------------------- helpers
def pct_to_pwm(p):
    return max(0, min(255, round(float(p) * 255 / 100)))


def pwm_to_pct(v):
    return round(int(v) * 100 / 255)


def read_text(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def read_int(path, default=None):
    t = read_text(path)
    try:
        return int(t)
    except (TypeError, ValueError):
        return default


def write_text(path, value):
    try:
        with open(path, "w") as f:
            f.write(str(value))
        return True
    except OSError:
        return False


def atomic_write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def validate_curve(curve):
    """Return a clean 4-point curve or raise ValueError with a readable reason."""
    if not isinstance(curve, list) or len(curve) != 4:
        raise ValueError("curve must have exactly 4 points")
    out = []
    for i, p in enumerate(curve):
        t, s, h = int(p["temp"]), int(p["speed"]), int(p["hyst"])
        if not 30 <= t <= 85:
            raise ValueError(f"step {i + 1}: temperature must be 30-85 °C")
        if not 0 <= s <= 100:
            raise ValueError(f"step {i + 1}: speed must be 0-100 %")
        if not 1 <= h <= 15:
            raise ValueError(f"step {i + 1}: hysteresis must be 1-15 °C")
        if out and t <= out[-1]["temp"]:
            raise ValueError("temperatures must increase from step 1 to step 4")
        out.append({"temp": t, "speed": s, "hyst": h})
    return out


def curve_level(temp, curve, current):
    """Step logic with hysteresis, matching the kernel's fan_temp behaviour:
    a step turns on at its temperature and only turns off again once the
    temperature falls below (step temperature - hysteresis)."""
    target = -1
    for i, p in enumerate(curve):
        if temp >= p["temp"]:
            target = i
    if target >= current:
        return target
    level = current
    while level > target and temp < curve[level]["temp"] - curve[level]["hyst"]:
        level -= 1
    return level


# ------------------------------------------------------- config.txt editing
def render_block(curve):
    lines = [BLOCK_BEGIN, "[all]"]
    for i, p in enumerate(curve):
        lines.append(
            f"dtparam=fan_temp{i}={p['temp'] * 1000},"
            f"fan_temp{i}_hyst={p['hyst'] * 1000},"
            f"fan_temp{i}_speed={pct_to_pwm(p['speed'])}")
    lines.append(BLOCK_END)
    return lines


def rewrite_config(text, curve):
    """Disable any existing fan_temp* dtparams and append one managed block."""
    out, in_block = [], False
    for line in text.splitlines():
        s = line.strip()
        if s == BLOCK_BEGIN:
            in_block = True
            continue
        if in_block:
            if s == BLOCK_END:
                in_block = False
            continue
        if s.startswith("dtparam="):
            params = [p.strip() for p in s[len("dtparam="):].split(",")]
            keep = [p for p in params if p and not FAN_PARAM.match(p)]
            if len(keep) != len([p for p in params if p]):
                out.append(DISABLED_PREFIX + line)
                if keep:
                    out.append("dtparam=" + ",".join(keep))
                continue
        out.append(line)
    while out and not out[-1].strip():
        out.pop()
    out += [""] + render_block(curve)
    return "\n".join(out) + "\n"


def write_config_txt(curve):
    curve = validate_curve(curve)
    with open(CONFIG_TXT) as f:
        original = f.read()
    original_copy = CONFIG_TXT + ".pi5fan-original.bak"
    if not os.path.exists(original_copy):   # pristine copy, made once
        shutil.copy2(CONFIG_TXT, original_copy)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup, n = f"{CONFIG_TXT}.pi5fan-{stamp}.bak", 1
    while os.path.exists(backup):
        n += 1
        backup = f"{CONFIG_TXT}.pi5fan-{stamp}-{n}.bak"
    shutil.copy2(CONFIG_TXT, backup)
    new = rewrite_config(original, curve)
    tmp = CONFIG_TXT + ".pi5fan-tmp"
    with open(tmp, "w") as f:
        f.write(new)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, CONFIG_TXT)
    try:
        os.sync()
    except AttributeError:
        pass
    return os.path.basename(backup)


# ------------------------------------------------------------- controller
class Controller:
    def __init__(self):
        self.settings = dict(DEFAULTS)
        self.settings_mtime = None
        self.kernel_in_control = None
        self.original_policy = read_text(THERMAL + "/policy", "step_wise")
        if self.original_policy == "user_space":
            self.original_policy = "step_wise"
        self.level = -1
        self.last_pwm = None
        self.zero_rpm_ticks = 0
        self.seen_tach = False
        self.config_result = None
        self.message = ""

    # --- sysfs
    def hwmon(self):
        paths = sorted(glob.glob(HWMON_GLOB))
        return paths[0] if paths else None

    def temp_c(self):
        v = read_int(THERMAL + "/temp")
        return None if v is None else v / 1000.0

    def kernel_curve(self):
        """The curve the kernel is using now (from config.txt at boot)."""
        levels = None
        for pattern in DT_LEVEL_GLOBS:
            for path in sorted(glob.glob(pattern)):
                try:
                    raw = open(path, "rb").read()
                    levels = list(struct.unpack(">%dI" % (len(raw) // 4), raw))
                    break
                except OSError:
                    continue
            if levels:
                break
        trips = []
        for tp in sorted(glob.glob(THERMAL + "/trip_point_*_type")):
            if read_text(tp) != "active":
                continue
            base = tp[:-len("_type")]
            t = read_int(base + "_temp")
            h = read_int(base + "_hyst", 0)
            if t is not None:
                trips.append((t, h))
        trips.sort()
        speeds = (levels[1:] if levels and len(levels) > 1 else [75, 125, 175, 250])
        curve = []
        for i, (t, h) in enumerate(trips[:len(speeds)]):
            curve.append({"temp": round(t / 1000, 1), "hyst": round(h / 1000, 1),
                          "speed": pwm_to_pct(speeds[i]), "pwm": speeds[i]})
        return curve

    def set_kernel_control(self, enabled):
        if enabled == self.kernel_in_control:
            return
        if enabled:
            # Put the fan where the kernel curve says it should be, so the
            # governor doesn't inherit a stale manual speed.
            temp, kc, hw = self.temp_c(), self.kernel_curve(), self.hwmon()
            if temp is not None and kc and hw:
                lvl = curve_level(temp, kc, -1)
                write_text(hw + "/pwm1", 0 if lvl < 0 else kc[lvl]["pwm"])
            write_text(THERMAL + "/policy", self.original_policy)
            write_text(THERMAL + "/mode", "enabled")
        else:
            available = read_text(THERMAL + "/available_policies", "")
            if "user_space" in available.split():
                write_text(THERMAL + "/policy", "user_space")
            else:
                # No user_space governor: stop the kernel polling the zone.
                # The Pi firmware still throttles the CPU if it gets too hot.
                write_text(THERMAL + "/mode", "disabled")
        self.kernel_in_control = enabled

    def set_pwm(self, pwm, kick):
        hw = self.hwmon()
        if not hw:
            self.message = "Fan controller not found (is the fan plugged into the FAN header?)"
            return
        if read_int(hw + "/pwm1_enable", 1) == 0:
            write_text(hw + "/pwm1_enable", 1)
        if self.last_pwm is None:
            self.last_pwm = read_int(hw + "/pwm1", 0)
        if kick and pwm > 0 and (self.last_pwm or 0) == 0 and pwm < 153:
            write_text(hw + "/pwm1", 255)   # spin-up kick for low speeds
            time.sleep(1.0)
        if pwm != self.last_pwm:
            write_text(hw + "/pwm1", pwm)
        self.last_pwm = pwm

    # --- settings & requests
    def load_settings(self):
        try:
            mtime = os.stat(SETTINGS).st_mtime
        except OSError:
            return
        if mtime == self.settings_mtime:
            return
        self.settings_mtime = mtime
        try:
            if os.path.islink(SETTINGS):
                raise ValueError("settings file must not be a symlink")
            with open(SETTINGS) as f:
                data = json.load(f)
            s = dict(DEFAULTS)
            mode = data.get("mode", "auto")
            s["mode"] = mode if mode in ("auto", "curve", "manual") else "auto"
            s["manual_percent"] = max(0, min(100, int(data.get("manual_percent", 65))))
            s["kick_start"] = bool(data.get("kick_start", True))
            s["curve"] = validate_curve(data.get("curve", DEFAULTS["curve"]))
            if s["mode"] != self.settings.get("mode"):
                self.level = -1
            self.settings = s
            self.message = ""
        except (OSError, ValueError, KeyError, TypeError) as e:
            self.message = f"Ignoring invalid settings: {e}"

    def handle_config_request(self):
        if not os.path.exists(CONFIG_REQUEST):
            return
        req_id = None
        try:
            if os.path.islink(CONFIG_REQUEST):
                raise ValueError("request must not be a symlink")
            with open(CONFIG_REQUEST) as f:
                req = json.load(f)
            req_id = req.get("id")
            backup = write_config_txt(req["curve"])
            self.config_result = {"id": req_id, "ok": True, "backup": backup,
                                  "message": "config.txt updated. Reboot to make "
                                             "Automatic mode use this curve."}
        except Exception as e:  # report anything back to the app
            self.config_result = {"id": req_id, "ok": False,
                                  "message": f"config.txt not changed: {e}"}
        finally:
            try:
                os.unlink(CONFIG_REQUEST)
            except OSError:
                pass

    # --- main step
    def tick(self):
        self.load_settings()
        self.handle_config_request()
        s, temp = self.settings, self.temp_c()

        if s["mode"] == "auto":
            self.set_kernel_control(True)
            self.last_pwm = None
        else:
            self.set_kernel_control(False)
            if s["mode"] == "manual":
                pwm = pct_to_pwm(s["manual_percent"])
            else:
                if temp is None:
                    pwm = 255  # can't read temperature: fail safe
                else:
                    self.level = curve_level(temp, s["curve"], self.level)
                    pwm = 0 if self.level < 0 else pct_to_pwm(s["curve"][self.level]["speed"])
            self.set_pwm(pwm, s["kick_start"])

        self.write_status(temp)

    def write_status(self, temp):
        hw = self.hwmon()
        pwm = read_int(hw + "/pwm1") if hw else None
        rpm = read_int(hw + "/fan1_input") if hw else None
        if rpm:
            self.seen_tach = True
        if pwm is None:
            state = "unknown"
        elif pwm == 0:
            state = "off"
        elif rpm and rpm > 0:
            state = "spinning"
        else:
            state = "no_rpm"
        self.zero_rpm_ticks = self.zero_rpm_ticks + 1 if state == "no_rpm" else 0
        if state == "no_rpm" and self.zero_rpm_ticks < 3:
            state = "starting"
        status = {
            "time": time.time(),
            "mode": self.settings["mode"],
            "temp": temp,
            "pwm": pwm,
            "percent": None if pwm is None else pwm_to_pct(pwm),
            "rpm": rpm,
            "fan_state": state,
            "seen_tach": self.seen_tach,
            "kernel_curve": self.kernel_curve(),
            "curve_level": self.level if self.settings["mode"] == "curve" else None,
            "message": self.message,
            "config_result": self.config_result,
        }
        try:
            os.makedirs(STATUS_DIR, exist_ok=True)
            atomic_write_json(STATUS, status)
        except OSError:
            pass


def main():
    ctl = Controller()

    def stop(*_):
        ctl.set_kernel_control(True)   # never leave the fan unmanaged
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while True:
        try:
            ctl.tick()
        except Exception as e:  # keep running; fail safe to kernel control
            ctl.message = f"Error: {e}"
            ctl.set_kernel_control(True)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
