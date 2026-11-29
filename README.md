# Pi 5 Fan Control

A small desktop app for the Raspberry Pi 5 that lets you choose how the fan
on the official FAN header is controlled, and shows live temperature, fan
speed and RPM, so you can tell whether the fan is actually spinning.

| Mode | What happens |
|---|---|
| **Automatic** | The Pi controls the fan itself, using the `fan_temp*` curve loaded from `/boot/firmware/config.txt` at boot. The app shows that curve. |
| **Custom fan curve** | Four steps (temperature, speed, hysteresis), applied live with no reboot. **Save to config.txt…** writes the same curve into `config.txt`, so Automatic mode uses it after a reboot, even without the app. |
| **Manual** | A fixed speed from 0 to 100%. |

The app warns you if the fan is set to spin but reports 0 RPM, which usually
means the speed is too low for it to start. "Kick-start" briefly runs the fan
at full speed when it starts at a low speed.

## Install (on the Pi)

```bash
git clone https://github.com/mrjrask/pi5_fan_gui.git
cd pi5_fan_gui
./install.sh
```

Then open **Menu → Preferences → Pi 5 Fan Control**, or run `pi5-fan-control`.

The installer sets up:
- `pi5-fan.service`: a small root service that applies the mode you pick and
  publishes status to `/run/pi5-fan/status.json`
- `/etc/pi5-fan/settings.json`: your choices (writable by your user)
- the app, its menu entry and an icon

Settings survive reboots. To remove everything, run `./uninstall.sh`. Fan
control then returns to the kernel and `config.txt`.

## How config.txt is updated

**Save to config.txt…** makes a backup, then edits the file:

1. The very first save copies the file to `config.txt.pi5fan-original.bak`.
   Every save also makes a time-stamped `.bak`.
2. Existing `fan_temp*` dtparams are commented out with
   `# [disabled by pi5-fan-control]`. Other parameters on the same line
   (for example `i2c_arm=on`) are kept.
3. One managed block is added at the end, under `[all]`:

```ini
# >>> pi5-fan-control (managed by the Pi 5 Fan Control app) >>>
[all]
dtparam=fan_temp0=55000,fan_temp0_hyst=5000,fan_temp0_speed=89
dtparam=fan_temp1=63000,fan_temp1_hyst=5000,fan_temp1_speed=140
dtparam=fan_temp2=70000,fan_temp2_hyst=5000,fan_temp2_speed=199
dtparam=fan_temp3=77000,fan_temp3_hyst=5000,fan_temp3_speed=250
# <<< pi5-fan-control <<<
```

Temperatures are in millidegrees (55000 = 55 °C). Speed is PWM from 0 to 255
(the app's percentage × 2.55). Each step turns on at its temperature and turns
off again once the temperature falls below *temperature − hysteresis*.
Reboot for the change to apply.

## How it works

In Custom and Manual modes, the service switches the CPU thermal zone to the
`user_space` governor (or disables kernel polling if `user_space` isn't
available) and writes `pwm1` on the `cooling_fan` hwmon device itself. In
Automatic mode, and whenever the service stops, it gives control back to the
kernel, first setting the fan to the speed the kernel curve calls for.
Firmware CPU throttling at ~85 °C still applies in every mode.

## Development

```bash
pip install pytest
xvfb-run -a python -m pytest -v   # or plain `pytest` on a desktop
```

The tests build a fake Pi 5 sysfs, device tree and `config.txt` in a temp
folder (`PI5FAN_ROOT`), so they run on any Linux machine. CI runs lint
(ruff, shellcheck, desktop-file-validate) and the tests on x86 (Python 3.11
and 3.13) and on a 64-bit ARM runner.
