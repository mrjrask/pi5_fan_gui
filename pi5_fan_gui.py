#!/usr/bin/env python3
"""Pi 5 Fan Control - desktop app for the Raspberry Pi 5 fan header.

Talks to the pi5-fan service: writes /etc/pi5-fan/settings.json and reads
live status from /run/pi5-fan/status.json.
"""
import json
import os
import subprocess
import time
import tkinter as tk
from tkinter import messagebox

ROOT = os.environ.get("PI5FAN_ROOT", "")
SETTINGS_DIR = ROOT + "/etc/pi5-fan"
SETTINGS = SETTINGS_DIR + "/settings.json"
CONFIG_REQUEST = SETTINGS_DIR + "/write-config.json"
STATUS = ROOT + "/run/pi5-fan/status.json"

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

BG = "#121316"
CARD = "#1f2024"
BORDER = "#34363c"
ACCENT = "#1a7cf5"
TEXT = "#f2f2f4"
MUTED = "#9a9ca3"
OFF = "#5a5b60"
GOOD = "#34c759"
WARN = "#ff9f0a"
BAD = "#ff453a"
FONT = "DejaVu Sans"


def validate_curve(rows):
    out = []
    for i, (t, s, h) in enumerate(rows, 1):
        try:
            t, s, h = int(t), int(s), int(h)
        except ValueError:
            raise ValueError(f"Step {i}: use whole numbers")
        if not 30 <= t <= 85:
            raise ValueError(f"Step {i}: temperature must be 30–85 °C")
        if not 0 <= s <= 100:
            raise ValueError(f"Step {i}: speed must be 0–100 %")
        if not 1 <= h <= 15:
            raise ValueError(f"Step {i}: hysteresis must be 1–15 °C")
        if out and t <= out[-1]["temp"]:
            raise ValueError("Temperatures must increase from step 1 to 4")
        out.append({"temp": t, "speed": s, "hyst": h})
    return out


class Toggle(tk.Canvas):
    W, H = 54, 30

    def __init__(self, master, command):
        super().__init__(master, width=self.W, height=self.H, bg=CARD,
                         highlightthickness=0, bd=0, cursor="hand2")
        self.on = False
        self.bind("<Button-1>", lambda e: command())
        self._draw()

    def set(self, on):
        if on != self.on:
            self.on = on
            self._draw()

    def _draw(self):
        self.delete("all")
        w, h = self.W, self.H
        fill = ACCENT if self.on else OFF
        self.create_oval(1, 1, h - 1, h - 1, fill=fill, outline=fill)
        self.create_oval(w - h + 1, 1, w - 1, h - 1, fill=fill, outline=fill)
        self.create_rectangle(h / 2, 1, w - h / 2, h - 1, fill=fill, outline=fill)
        cx = w - h / 2 if self.on else h / 2
        r = h / 2 - 4
        self.create_oval(cx - r, h / 2 - r, cx + r, h / 2 + r, fill="#e6e6e8", outline="")


class Slider(tk.Canvas):
    """Blue-fill slider with a round white knob, 0-100."""
    H, PAD, R = 34, 16, 13

    def __init__(self, master, variable, command):
        super().__init__(master, height=self.H, bg=CARD, highlightthickness=0,
                         bd=0, cursor="hand2")
        self.var, self.command = variable, command
        for ev in ("<Button-1>", "<B1-Motion>"):
            self.bind(ev, self._drag)
        self.bind("<Configure>", lambda e: self._draw())

    def _drag(self, e):
        w = self.winfo_width()
        pct = (e.x - self.PAD) / max(1, w - 2 * self.PAD) * 100
        self.var.set(int(round(min(100, max(0, pct)))))
        self._draw()
        self.command()

    def _draw(self):
        self.delete("all")
        w, cy = self.winfo_width(), self.H / 2
        x0, x1 = self.PAD, max(self.PAD + 1, w - self.PAD)
        x = x0 + (x1 - x0) * self.var.get() / 100
        self.create_line(x0, cy, x1, cy, fill="#4a4b50", width=8, capstyle="round")
        self.create_line(x0, cy, x, cy, fill=ACCENT, width=8, capstyle="round")
        self.create_oval(x - self.R, cy - self.R, x + self.R, cy + self.R,
                         fill="white", outline="#d0d0d4")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Pi 5 Fan Control")
        self.configure(bg=BG)
        self.geometry("470x700")
        self.minsize(420, 520)
        self.settings = self.load_settings()
        self.pending_request = None
        self.manual_job = None
        self.status = {}

        self.build_status_card()
        self.cards = {}
        self.build_mode_card("auto", "AUTOMATIC", self.build_auto_body)
        self.build_mode_card("curve", "CUSTOM FAN CURVE", self.build_curve_body)
        self.build_mode_card("manual", "MANUAL", self.build_manual_body)
        self.footer = tk.Label(self, text="", bg=BG, fg=MUTED, font=(FONT, 9),
                               wraplength=430, justify="left")
        self.footer.pack(fill="x", padx=18, pady=(2, 8))

        self.show_mode(self.settings["mode"])
        self.poll()

    # ---------------------------------------------------------- settings io
    def load_settings(self):
        s = json.loads(json.dumps(DEFAULTS))
        try:
            with open(SETTINGS) as f:
                s.update(json.load(f))
            validate_curve([(p["temp"], p["speed"], p["hyst"]) for p in s["curve"]])
        except (OSError, ValueError, KeyError, TypeError):
            s["curve"] = DEFAULTS["curve"]
        return s

    def save_settings(self):
        tmp = SETTINGS + ".gui-tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(self.settings, f, indent=2)
            os.replace(tmp, SETTINGS)
            return True
        except OSError as e:
            messagebox.showerror("Pi 5 Fan Control",
                                 f"Couldn't save settings:\n{e}\n\n"
                                 "Run install.sh again to fix permissions.")
            return False

    # ------------------------------------------------------------ layout
    def card(self):
        f = tk.Frame(self, bg=CARD, highlightbackground=BORDER,
                     highlightthickness=1, bd=0)
        f.pack(fill="x", padx=14, pady=6)
        return f

    def build_status_card(self):
        c = self.card()
        top = tk.Frame(c, bg=CARD)
        top.pack(fill="x", padx=14, pady=(12, 0))
        self.temp_lbl = tk.Label(top, text="--.-°C", bg=CARD, fg=TEXT,
                                 font=(FONT, 30, "bold"))
        self.temp_lbl.pack(side="left")
        right = tk.Frame(top, bg=CARD)
        right.pack(side="right")
        self.pct_lbl = tk.Label(right, text="Fan --%", bg=CARD, fg=TEXT,
                                font=(FONT, 15, "bold"), anchor="e")
        self.pct_lbl.pack(anchor="e")
        self.rpm_lbl = tk.Label(right, text="-- RPM", bg=CARD, fg=MUTED,
                                font=(FONT, 11), anchor="e")
        self.rpm_lbl.pack(anchor="e")
        self.state_lbl = tk.Label(c, text="Connecting to fan service…", bg=CARD,
                                  fg=MUTED, font=(FONT, 10), anchor="w",
                                  justify="left", wraplength=420)
        self.state_lbl.pack(fill="x", padx=14, pady=(4, 12))

    def build_mode_card(self, mode, title, body_builder):
        c = self.card()
        head = tk.Frame(c, bg=CARD, cursor="hand2")
        head.pack(fill="x", padx=14, pady=10)
        lbl = tk.Label(head, text=title, bg=CARD, fg=ACCENT, font=(FONT, 15),
                       cursor="hand2")
        lbl.pack(side="left")
        tog = Toggle(head, lambda m=mode: self.select_mode(m))
        tog.pack(side="right")
        for w in (head, lbl):
            w.bind("<Button-1>", lambda e, m=mode: self.select_mode(m))
        body = tk.Frame(c, bg=CARD)
        body_builder(body)
        self.cards[mode] = (tog, body)

    def build_auto_body(self, b):
        tk.Label(b, text="The Pi controls the fan itself, using the curve it loaded "
                         "from /boot/firmware/config.txt at boot:",
                 bg=CARD, fg=MUTED, font=(FONT, 10), wraplength=410,
                 justify="left").pack(anchor="w", padx=14)
        self.kcurve_lbl = tk.Label(b, text="(waiting for fan service)", bg=CARD,
                                   fg=TEXT, font=("DejaVu Sans Mono", 10),
                                   justify="left")
        self.kcurve_lbl.pack(anchor="w", padx=14, pady=(6, 12))

    def build_manual_body(self, b):
        row = tk.Frame(b, bg=CARD)
        row.pack(fill="x", padx=14)
        tk.Label(row, text="Fans", bg=CARD, fg=MUTED, font=(FONT, 13)).pack(side="left")
        self.manual_lbl = tk.Label(row, text="", bg=CARD, fg=TEXT,
                                   font=(FONT, 13, "bold"))
        self.manual_lbl.pack(side="right")
        self.manual_var = tk.IntVar(value=int(self.settings["manual_percent"]))
        Slider(b, self.manual_var, self.on_manual).pack(fill="x", padx=0, pady=(4, 12))
        self.manual_lbl.config(text=f"{self.manual_var.get()}%")

    def build_curve_body(self, b):
        self.graph = tk.Canvas(b, height=140, bg=CARD, highlightthickness=0)
        self.graph.pack(fill="x", padx=10)
        self.graph.bind("<Configure>", lambda e: self.draw_graph())

        grid = tk.Frame(b, bg=CARD)
        grid.pack(fill="x", padx=14, pady=(4, 0))
        for col, h in enumerate(("", "Temp °C", "Speed %", "Hyst °C")):
            tk.Label(grid, text=h, bg=CARD, fg=MUTED, font=(FONT, 9)).grid(
                row=0, column=col, padx=4, sticky="w")
        self.curve_vars = []
        for i, p in enumerate(self.settings["curve"]):
            tk.Label(grid, text=f"Step {i + 1}", bg=CARD, fg=TEXT,
                     font=(FONT, 10)).grid(row=i + 1, column=0, sticky="w", padx=4)
            vs = []
            for col, (key, lo, hi) in enumerate((("temp", 30, 85), ("speed", 0, 100),
                                                 ("hyst", 1, 15)), 1):
                v = tk.StringVar(value=str(p[key]))
                v.trace_add("write", lambda *_: self.draw_graph())
                tk.Spinbox(grid, from_=lo, to=hi, textvariable=v, width=5,
                           bg="#2b2c31", fg=TEXT, buttonbackground="#2b2c31",
                           insertbackground=TEXT, relief="flat",
                           font=(FONT, 11)).grid(row=i + 1, column=col, padx=4, pady=2)
                vs.append(v)
            self.curve_vars.append(vs)

        self.kick_var = tk.BooleanVar(value=bool(self.settings.get("kick_start", True)))
        tk.Checkbutton(b, text="Kick-start (full speed for 1 s when starting slowly)",
                       variable=self.kick_var, command=self.on_kick, bg=CARD, fg=TEXT,
                       selectcolor="#2b2c31", activebackground=CARD,
                       activeforeground=TEXT, highlightthickness=0,
                       font=(FONT, 9)).pack(anchor="w", padx=10, pady=(4, 0))

        btns = tk.Frame(b, bg=CARD)
        btns.pack(fill="x", padx=14, pady=(6, 4))
        self.button(btns, "Apply now", self.apply_curve, ACCENT).pack(side="left")
        self.button(btns, "Save to config.txt…", self.save_to_config,
                    "#3a3b41").pack(side="left", padx=8)
        self.curve_msg = tk.Label(b, text="", bg=CARD, fg=MUTED, font=(FONT, 9),
                                  wraplength=410, justify="left")
        self.curve_msg.pack(anchor="w", padx=14, pady=(0, 10))
        self.reboot_btn = self.button(b, "Reboot now", self.reboot, "#3a3b41")

    def button(self, parent, text, cmd, color):
        return tk.Button(parent, text=text, command=cmd, bg=color, fg="white",
                         activebackground=color, activeforeground="white",
                         relief="flat", bd=0, padx=12, pady=6,
                         highlightthickness=0, font=(FONT, 10, "bold"),
                         cursor="hand2")

    # ----------------------------------------------------------- actions
    def show_mode(self, mode):
        for m, (tog, body) in self.cards.items():
            tog.set(m == mode)
            if m == mode:
                body.pack(fill="x")
            else:
                body.pack_forget()
        self.draw_graph()

    def select_mode(self, mode):
        if mode == "curve":
            try:
                self.settings["curve"] = self.editor_curve()
            except ValueError as e:
                self.curve_msg.config(text=str(e), fg=BAD)
        if mode == "manual":
            self.settings["manual_percent"] = int(self.manual_var.get())
        self.settings["mode"] = mode
        self.show_mode(mode)
        self.save_settings()

    def editor_curve(self):
        return validate_curve([[v.get() for v in row] for row in self.curve_vars])

    def apply_curve(self):
        try:
            self.settings["curve"] = self.editor_curve()
        except ValueError as e:
            self.curve_msg.config(text=str(e), fg=BAD)
            return
        self.settings["mode"] = "curve"
        self.show_mode("curve")
        if self.save_settings():
            self.curve_msg.config(text="Applied. The fan follows this curve while "
                                       "Custom Fan Curve is on (no reboot needed).",
                                  fg=GOOD)

    def on_kick(self):
        self.settings["kick_start"] = bool(self.kick_var.get())
        self.save_settings()

    def on_manual(self, _=None):
        self.manual_lbl.config(text=f"{self.manual_var.get()}%")
        if self.manual_job:
            self.after_cancel(self.manual_job)
        self.manual_job = self.after(300, self.commit_manual)

    def commit_manual(self):
        self.manual_job = None
        self.settings["manual_percent"] = int(self.manual_var.get())
        if self.settings["mode"] == "manual":
            self.save_settings()

    def save_to_config(self):
        try:
            curve = self.editor_curve()
        except ValueError as e:
            self.curve_msg.config(text=str(e), fg=BAD)
            return
        lines = "\n".join(f"  {p['temp']}°C → {p['speed']}%  (off below "
                          f"{p['temp'] - p['hyst']}°C)" for p in curve)
        if not messagebox.askyesno(
                "Save to config.txt",
                "Write this curve to /boot/firmware/config.txt?\n\n" + lines +
                "\n\nA backup of config.txt is made first. Existing fan_temp "
                "lines are commented out. Automatic mode uses the new curve "
                "after a reboot."):
            return
        req = {"id": f"{time.time():.3f}", "curve": curve}
        try:
            tmp = CONFIG_REQUEST + ".gui-tmp"
            with open(tmp, "w") as f:
                json.dump(req, f)
            os.replace(tmp, CONFIG_REQUEST)
        except OSError as e:
            self.curve_msg.config(text=f"Couldn't send request: {e}", fg=BAD)
            return
        self.pending_request = req["id"]
        self.curve_msg.config(text="Writing config.txt…", fg=MUTED)

    def reboot(self):
        if messagebox.askyesno("Reboot", "Reboot the Raspberry Pi now?"):
            subprocess.Popen(["systemctl", "reboot"])

    # ------------------------------------------------------------ drawing
    def draw_graph(self):
        if not hasattr(self, "graph"):
            return
        g = self.graph
        g.delete("all")
        w = max(g.winfo_width(), 300)
        h = int(g["height"])
        l, r, t, btm = 34, 10, 10, 22
        tmin, tmax = 30, 85

        def X(temp):
            return l + (min(max(temp, tmin), tmax) - tmin) / (tmax - tmin) * (w - l - r)

        def Y(pct):
            return t + (1 - pct / 100) * (h - t - btm)

        for pct in (0, 50, 100):
            g.create_line(l, Y(pct), w - r, Y(pct), fill="#2c2d32")
            g.create_text(l - 6, Y(pct), text=f"{pct}%", fill=MUTED, anchor="e",
                          font=(FONT, 8))
        for temp in range(30, 86, 10):
            g.create_text(X(temp), h - 10, text=f"{temp}°", fill=MUTED, font=(FONT, 8))
        try:
            curve = self.editor_curve()
        except ValueError:
            curve = None
        if curve:
            pts = [(X(tmin), Y(0)), (X(curve[0]["temp"]), Y(0))]
            for i, p in enumerate(curve):
                pts.append((X(p["temp"]), Y(p["speed"])))
                nxt = curve[i + 1]["temp"] if i + 1 < len(curve) else tmax
                pts.append((X(nxt), Y(p["speed"])))
            g.create_line(*[c for pt in pts for c in pt], fill=ACCENT, width=2)
            for p in curve:  # hysteresis: where each step switches back off
                g.create_line(X(p["temp"] - p["hyst"]), Y(p["speed"]),
                              X(p["temp"]), Y(p["speed"]), fill=ACCENT, dash=(2, 3))
        temp = self.status.get("temp")
        if temp is not None:
            g.create_line(X(temp), t, X(temp), h - btm, fill=WARN, dash=(4, 3))
            g.create_text(X(temp) + 3, t + 2, text=f"{temp:.0f}°", fill=WARN,
                          anchor="nw", font=(FONT, 8))

    # ------------------------------------------------------------ polling
    def poll(self):
        try:
            with open(STATUS) as f:
                self.status = json.load(f)
        except (OSError, ValueError):
            self.status = {}
        fresh = self.status and time.time() - self.status.get("time", 0) < 10
        if not fresh:
            self.state_lbl.config(text="Fan service isn't running. Start it with:\n"
                                       "sudo systemctl start pi5-fan", fg=BAD)
            self.after(1000, self.poll)
            return

        s = self.status
        temp, pct, rpm = s.get("temp"), s.get("percent"), s.get("rpm")
        self.temp_lbl.config(text="--.-°C" if temp is None else f"{temp:.1f}°C",
                             fg=BAD if temp and temp >= 80 else
                             WARN if temp and temp >= 70 else TEXT)
        self.pct_lbl.config(text="Fan --%" if pct is None else f"Fan {pct}%")
        self.rpm_lbl.config(text="-- RPM" if rpm is None else f"{rpm} RPM")

        state = s.get("fan_state")
        if state == "spinning":
            txt, col = "● Fan is spinning", GOOD
        elif state == "off":
            txt, col = "○ Fan is off (temperature below the first step)", MUTED
        elif state == "starting":
            txt, col = "● Fan starting…", MUTED
        elif state == "no_rpm" and s.get("seen_tach"):
            txt, col = (f"▲ Fan is set to {pct}% but reports 0 RPM — it's probably "
                        "stalled. Raise the lowest speed."), WARN
        elif state == "no_rpm":
            txt, col = (f"▲ Fan is set to {pct}% but reports 0 RPM. It's stalled, "
                        "or this fan has no speed sensor."), WARN
        else:
            txt, col = "Fan controller not found — is the fan on the FAN header?", BAD
        if s.get("message"):
            txt += "\n" + s["message"]
        self.state_lbl.config(text=txt, fg=col)

        kc = s.get("kernel_curve") or []
        if kc:
            self.kcurve_lbl.config(text="\n".join(
                f"{p['temp']:>5g}°C → {p['speed']:>3}%   off below "
                f"{p['temp'] - p['hyst']:g}°C" for p in kc))
        else:
            self.kcurve_lbl.config(text="(couldn't read the kernel curve)")

        res = s.get("config_result")
        if self.pending_request and res and res.get("id") == self.pending_request:
            self.pending_request = None
            msg = res["message"]
            if res.get("ok"):
                msg += f"\nBackup: /boot/firmware/{res.get('backup')}"
                self.reboot_btn.pack(anchor="w", padx=14, pady=(0, 12))
            self.curve_msg.config(text=msg, fg=GOOD if res.get("ok") else BAD)

        self.footer.config(text=f"Mode: {s.get('mode')}   ·   PWM {s.get('pwm')}/255")
        self.draw_graph()
        self.after(1000, self.poll)


if __name__ == "__main__":
    App().mainloop()
