import json
import os

import pytest

import pi5_fan_daemon as daemon


# ------------------------------------------------------------ pure logic
@pytest.mark.parametrize("pct,pwm", [(0, 0), (35, 89), (50, 128), (100, 255)])
def test_pct_to_pwm(pct, pwm):
    assert daemon.pct_to_pwm(pct) == pwm


def test_curve_level_hysteresis():
    curve = daemon.DEFAULTS["curve"]  # 55/63/70/77, hyst 5
    lvl = -1
    seen = []
    for t in (50, 56, 64, 60, 57, 51, 49):
        lvl = daemon.curve_level(t, curve, lvl)
        seen.append(lvl)
    # turns on at 55, steps up at 63, holds step 1 until <58, off below 50
    assert seen == [-1, 0, 1, 1, 0, 0, -1]


@pytest.mark.parametrize("bad", [
    [],
    [{"temp": 55, "speed": 35, "hyst": 5}] * 4,                 # not increasing
    [{"temp": 20, "speed": 35, "hyst": 5}] + daemon.DEFAULTS["curve"][1:],
    daemon.DEFAULTS["curve"][:3] + [{"temp": 80, "speed": 120, "hyst": 5}],
    daemon.DEFAULTS["curve"][:3] + [{"temp": 80, "speed": 90, "hyst": 0}],
])
def test_validate_curve_rejects(bad):
    with pytest.raises(ValueError):
        daemon.validate_curve(bad)


def test_rewrite_config_is_idempotent():
    from conftest import CONFIG_TXT
    curve = daemon.DEFAULTS["curve"]
    once = daemon.rewrite_config(CONFIG_TXT, curve)
    twice = daemon.rewrite_config(once, curve)
    assert once == twice
    assert once.count(daemon.BLOCK_BEGIN) == 1
    # other params on a shared line are kept
    assert "\ndtparam=i2c_arm=on\n" in once
    assert "dtparam=audio=on" in once
    # the managed block is global and last
    assert once.rstrip().endswith(daemon.BLOCK_END)
    assert "[all]\ndtparam=fan_temp0=55000,fan_temp0_hyst=5000,fan_temp0_speed=89" in once
    # no live fan_temp line outside the block
    live = [l for l in once.split(daemon.BLOCK_BEGIN)[0].splitlines()
            if "fan_temp" in l and not l.startswith("#")]
    assert live == []


# ------------------------------------------------------ against fake Pi
def test_auto_mode_leaves_kernel_in_charge(pi):
    fake, d = pi
    fake.settings(d, mode="auto")
    c = d.Controller()
    c.tick()
    s = fake.status(d)
    assert fake.get("policy") == "step_wise"
    assert s["mode"] == "auto"
    assert [p["temp"] for p in s["kernel_curve"]] == [55, 63, 70, 77]
    assert s["kernel_curve"][0]["pwm"] == 90


def test_manual_mode_sets_fixed_speed(pi):
    fake, d = pi
    fake.settings(d, mode="manual", manual_percent=40)
    c = d.Controller()
    c.tick()
    assert fake.get("policy") == "user_space"
    assert fake.fan("pwm1") == d.pct_to_pwm(40)


def test_curve_mode_follows_temperature(pi):
    fake, d = pi
    fake.settings(d, mode="curve")
    c = d.Controller()
    out = []
    for t in (58000, 64000, 60000, 57000, 49000):
        fake.set("temp", t)
        c.tick()
        out.append(fake.fan("pwm1"))
    assert out == [89, 140, 140, 89, 0]


def test_returning_to_auto_syncs_pwm_and_policy(pi):
    fake, d = pi
    c = d.Controller()
    fake.settings(d, mode="manual", manual_percent=100)
    c.tick()
    fake.set("temp", 66000)
    fake.settings(d, mode="auto")
    c.tick()
    assert fake.get("policy") == "step_wise"
    assert fake.fan("pwm1") == 140  # kernel step for 63-70 °C


def test_mode_disabled_fallback_without_user_space(pi):
    fake, d = pi
    fake.set("available_policies", "step_wise")
    fake.settings(d, mode="manual")
    c = d.Controller()
    c.tick()
    assert fake.get("mode") == "disabled"
    fake.settings(d, mode="auto")
    c.tick()
    assert fake.get("mode") == "enabled"


def test_stall_detection(pi):
    fake, d = pi
    fake.settings(d, mode="manual", manual_percent=30)
    c = d.Controller()
    for _ in range(3):
        c.tick()
    assert fake.status(d)["fan_state"] == "no_rpm"
    fake.fan("fan1_input", 2100)
    c.tick()
    assert fake.status(d)["fan_state"] == "spinning"


def test_invalid_settings_are_ignored(pi):
    fake, d = pi
    fake.settings(d, mode="manual", manual_percent=40)
    c = d.Controller()
    c.tick()
    fake.settings(d, mode="curve", curve=[{"temp": 1, "speed": 1, "hyst": 1}])
    c.tick()
    assert c.settings["mode"] == "manual"
    assert "invalid" in fake.status(d)["message"].lower()


def test_config_request_writes_config_and_backups(pi):
    fake, d = pi
    c = d.Controller()
    curve = [{"temp": 50, "speed": 45, "hyst": 4}, {"temp": 60, "speed": 60, "hyst": 5},
             {"temp": 68, "speed": 80, "hyst": 5}, {"temp": 75, "speed": 100, "hyst": 5}]
    for req_id in ("a", "b"):
        with open(d.CONFIG_REQUEST, "w") as f:
            json.dump({"id": req_id, "curve": curve}, f)
        c.tick()
        res = fake.status(d)["config_result"]
        assert res["ok"] and res["id"] == req_id
    assert not os.path.exists(d.CONFIG_REQUEST)
    cfg = fake.config()
    assert "dtparam=fan_temp0=50000,fan_temp0_hyst=4000,fan_temp0_speed=115" in cfg
    assert "fan_temp3_speed=255" in cfg
    fw = os.path.dirname(d.CONFIG_TXT)
    baks = [f for f in os.listdir(fw) if f.endswith(".bak")]
    assert "config.txt.pi5fan-original.bak" in baks
    assert len(baks) == 3  # original + one per save, never overwritten
    with open(os.path.join(fw, "config.txt.pi5fan-original.bak")) as f:
        assert "fan_temp0_speed=90" in f.read()


def test_bad_config_request_leaves_config_alone(pi):
    fake, d = pi
    before = fake.config()
    c = d.Controller()
    with open(d.CONFIG_REQUEST, "w") as f:
        json.dump({"id": "x", "curve": [{"temp": 50, "speed": 45, "hyst": 4}]}, f)
    c.tick()
    res = fake.status(d)["config_result"]
    assert res["ok"] is False
    assert fake.config() == before
