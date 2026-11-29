"""Smoke test: the app starts, reads status, and saves each mode.
Needs a display (CI runs it under xvfb); skipped otherwise."""
import json
import os

import pytest

tk = pytest.importorskip("tkinter")


@pytest.fixture
def app(pi, monkeypatch):
    fake, d = pi
    if not os.environ.get("DISPLAY"):
        pytest.skip("no display")
    import importlib
    import pi5_fan_gui
    g = importlib.reload(pi5_fan_gui)
    fake.settings(d, mode="auto")
    d.Controller().tick()  # write a status file for the app to read
    a = g.App()
    a.update()
    yield fake, d, a
    a.destroy()


def test_modes_are_saved(app):
    fake, d, a = app
    for mode in ("curve", "manual", "auto"):
        a.select_mode(mode)
        a.update()
        with open(d.SETTINGS) as f:
            assert json.load(f)["mode"] == mode


def test_status_is_displayed(app):
    fake, d, a = app
    a.poll()
    assert a.temp_lbl.cget("text") == "58.0°C"


def test_invalid_curve_is_not_applied(app):
    fake, d, a = app
    a.curve_vars[1][0].set("40")  # step 2 below step 1
    a.apply_curve()
    assert "increase" in a.curve_msg.cget("text")
