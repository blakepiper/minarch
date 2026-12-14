"""Exercise the panel recovery paths without changing the real display."""
import runpy
from unittest.mock import patch

panel = runpy.run_path("bin/restore-panel")
command = panel["panel_command"]
internal = "eDP-1 connected primary 1920x1080+0+0\n"
dock = "DP-3-4-4 connected 1920x1080+0+0\n"
assert command(internal + dock) is None
assert command(dock) is None
assert command(internal + dock.replace("connected", "disconnected")) == [
    "xrandr", "--output", "DP-3-4-4", "--off", "--output", "eDP-1",
    "--preferred", "--primary", "--pos", "0x0"]

with patch("subprocess.check_output", return_value=internal), patch("subprocess.run") as run:
    run.return_value.returncode = 0
    run.return_value.stdout = ""
    panel["restore"](True)
    assert [c.args[0][0] for c in run.call_args_list] == ["xrandr", "journalctl"]
    run.return_value.stdout = "i915: Restoring old state failed"
    panel["restore"](True)
    assert [c.args[0] for c in run.call_args_list[-3:]] == [
        ["xset", "dpms", "force", "off"], ["xset", "dpms", "force", "on"], ["xset", "-dpms"]]
