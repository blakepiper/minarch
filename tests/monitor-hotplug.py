#!/usr/bin/env python3
"""Exercise OXWM monitor removal on an isolated RandR display."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
for tool in ("Xvfb", "xrandr", "oxwm", "xdotool", "alacritty", "xprop"):
    if not shutil.which(tool):
        raise SystemExit(f"Missing X11 test tool: {tool}")


def eventually(check):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {check.__name__}")


with tempfile.TemporaryDirectory(prefix="minarch-monitor-") as temp:
    processes = []
    with tempfile.TemporaryFile(mode="w+") as log:
        try:
            server = subprocess.Popen(["Xvfb", "-displayfd", "1", "-screen", "0", "1600x900x24",
                                       "-nolisten", "tcp", "-noreset"], stdout=subprocess.PIPE,
                                      stderr=log, text=True)
            processes.append(server)
            display = server.stdout.readline().strip()
            assert display.isdigit(), "Xvfb did not start"
            env = dict(os.environ, DISPLAY=f":{display}", HOME=temp, XDG_CONFIG_HOME=temp)

            def run(*args, check=True):
                return subprocess.run(args, env=env, check=check, capture_output=True,
                                      text=True, timeout=5).stdout.strip()

            def start(*args):
                process = subprocess.Popen(args, env=env, stdout=log, stderr=log)
                processes.append(process)
                return process

            def open_window(title):
                start("alacritty", "-T", title, "-e", "sleep", "30")
                return eventually(lambda: run("xdotool", "search", "--name", f"^{title}$", check=False))

            def geometry(window):
                report = run("xdotool", "getwindowgeometry", "--shell", window)
                return {key: int(value) for key, value in
                        (line.split("=", 1) for line in report.splitlines())}

            run("xrandr", "--setmonitor", "DROP", "800/200x900/225+800+0", "none")
            run("xrandr", "--setmonitor", "KEEP", "800/200x900/225+0+0", "screen")
            assert run("xrandr", "--listactivemonitors").splitlines()[1].split()[1] == "DROP"
            wm = start("oxwm", "--config", str(ROOT / "config/oxwm/config.lua"))
            eventually(lambda: "window id #" in run("xprop", "-root", "_NET_SUPPORTING_WM_CHECK"))
            run("xdotool", "mousemove", "350", "100", "click", "1")
            keeper = open_window("Kept")
            eventually(lambda: 0 <= geometry(keeper)["X"] < 800)
            run("xdotool", "mousemove", "1100", "100", "click", "1", "key", "alt+2")
            other = open_window("OtherTag")
            eventually(lambda: geometry(other)["X"] >= 800)
            run("xdotool", "key", "alt+3")
            focused = open_window("FocusedDrop")
            eventually(lambda: geometry(focused)["X"] >= 800)
            run("xdotool", "key", "alt+p", "windowmove", focused, "1450", "650")

            # Remove the first monitor while keeping the root framebuffer dimensions.
            run("xrandr", "--delmonitor", "DROP")
            eventually(lambda: 0 <= geometry(focused)["X"] < 800)
            rect = geometry(focused)
            assert rect["X"] + rect["WIDTH"] <= 800, rect
            assert rect["Y"] + rect["HEIGHT"] <= 900, rect
            assert run("xdotool", "getwindowfocus") == focused
            assert geometry(other)["X"] < 0, "The other workspace became visible"
            run("xdotool", "key", "alt+2")
            eventually(lambda: 0 <= geometry(other)["X"] < 800)
            run("xdotool", "key", "alt+1")
            eventually(lambda: 0 <= geometry(keeper)["X"] < 800)
            assert wm.poll() is None
            print("PASS: first-monitor removal relocates windows, preserves tags and restores focus")
        except Exception:
            log.seek(0)
            print(log.read())
            raise
        finally:
            for process in reversed(processes):
                process.terminate()
                process.wait(timeout=5)
