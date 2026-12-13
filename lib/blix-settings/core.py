"""Runtime controls; Minarch supplies defaults, services own their device state."""
import fcntl
from collections import Counter
from contextlib import closing
import fnmatch
import hashlib
import json
import math
import os
from pathlib import Path
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time


class SettingsError(Exception):
    pass


TOOLS = {name: name for name in (
    "xrandr", "xinput", "xset", "xrdb", "pactl", "paplay", "parec", "brightnessctl",
    "gammastep", "systemctl", "notify-send", "minarch-monitor-brightness",
)}
TOOLS["connectionEditor"] = "nm-connection-editor"

def command(name, *args, timeout=12):
    try:
        result = subprocess.run([TOOLS[name], *map(str, args)], capture_output=True,
                                text=True, timeout=timeout, env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SettingsError(f"Could not run {name}: {error}") from error
    if result.returncode:
        raise SettingsError(result.stderr.strip() or f"{name} could not complete the change.")
    return result.stdout


def launch(name):
    try:
        subprocess.Popen([TOOLS[name]])
    except (KeyError, OSError) as error:
        raise SettingsError(f"Could not open {name}: {error}") from error


def config_root():
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "blix"


def runtime_root():
    base = Path(os.environ.get("XDG_RUNTIME_DIR", tempfile.gettempdir()))
    root = base / f"blix-settings-{os.getuid()}"
    root.mkdir(mode=0o700, exist_ok=True)
    if root.stat().st_uid != os.getuid() or root.is_symlink():
        raise SettingsError("The settings runtime directory is not owned by this user.")
    root.chmod(0o700)
    return root


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return {} if default is None else default
    except (OSError, ValueError) as error:
        raise SettingsError(f"Could not read {Path(path).name}: {error}") from error


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


class Preferences:
    def __init__(self, path=None):
        self.path = Path(path) if path else config_root() / "settings.json"

    def read(self):
        value = read_json(self.path)
        if not isinstance(value, dict) or value.get("version", 1) != 1:
            raise SettingsError("The saved settings format is not supported.")
        return value

    def update(self, key, value):
        self._update(key, lambda _: value)

    def update_input_device(self, device, values, legacy_key=None):
        def update(saved):
            devices = dict(saved or {})
            if legacy_key:
                devices.pop(legacy_key, None)
            if values is None:
                devices.pop(device, None)
            else:
                devices[device] = values
            return devices or None
        self._update("input_devices", update)

    def _update(self, key, change):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.path.parent / ".settings.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = self.read()
            value = change(state.get(key))
            if value is None:
                state.pop(key, None)
            else:
                state[key] = value
            state["version"] = 1
            atomic_json(self.path, state)


def defaults(path=None):
    configured = read_json(path or os.environ.get("BLIX_SETTINGS_DEFAULTS", config_root() / "defaults.json"))
    if not configured:
        xdg = config_root().parent
        return {
            "capabilities": {
                "hasBacklight": any(Path("/sys/class/backlight").glob("*/brightness")),
                "hasMonitorBrightness": os.environ.get("MINARCH_BRIGHTNESS") == "ddc",
            },
            "lockCommand": "minarch-lock",
            "shortcutsFile": str(xdg / "oxwm/config.lua"),
        }
    return configured


def nightlight_settings(preferences=None):
    value = (preferences or Preferences()).read().get("nightlight", {"enabled": False, "intensity": 50})
    if (not isinstance(value, dict) or not isinstance(value.get("enabled"), bool)
            or type(value.get("intensity")) is not int or not 0 <= value["intensity"] <= 100):
        raise SettingsError("The saved night light setting is invalid.")
    return value


def run_nightlight():
    value = nightlight_settings()
    if value["enabled"]:
        temperature = 6500 - value["intensity"] * 40
        command("gammastep", "-m", "randr", "-P", "-O", temperature)
    else:
        command("gammastep", "-m", "randr", "-x")


def set_nightlight(enabled, intensity, preferences=None):
    if not isinstance(enabled, bool) or type(intensity) is not int or not 0 <= intensity <= 100:
        raise SettingsError("Choose a night light intensity between 0 and 100.")
    preferences = preferences or Preferences()
    previous = nightlight_settings(preferences)
    preferences.update("nightlight", {"enabled": enabled, "intensity": intensity})
    try:
        command("systemctl", "--user", "reload-or-restart", "minarch-nightlight.service")
    except SettingsError:
        preferences.update("nightlight", previous)
        try:
            command("systemctl", "--user", "reload-or-restart", "minarch-nightlight.service")
        except SettingsError:
            pass
        raise


def restore_nightlight_after_layout_change():
    try:
        if nightlight_settings()["enabled"]:
            command("systemctl", "--user", "reload", "minarch-nightlight.service")
    except SettingsError as error:
        print(error, file=sys.stderr)


def transparency_enabled(preferences=None):
    enabled = (preferences or Preferences()).read().get("transparency", False)
    if not isinstance(enabled, bool):
        raise SettingsError("The saved window transparency setting is invalid.")
    return enabled


def prepare_picom_configuration(enabled=None):
    if enabled is None:
        enabled = transparency_enabled()
    if not isinstance(enabled, bool):
        raise SettingsError("Window transparency must be on or off.")
    text = (config_root().parent / "picom/picom.conf").read_text()
    marker = "# @minarch-opacity-override@"
    if text.count(marker) != 1:
        raise SettingsError("The compositor configuration has no transparency override slot.")
    rule = "{ opacity = 1.0; opacity-override = true; }"
    if enabled:
        text = text.replace(rule + " " + marker, "")
    path = runtime_root() / "picom.conf"
    fd, temporary = tempfile.mkstemp(prefix=".picom.conf.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return path


def set_transparency(enabled, preferences=None):
    if not isinstance(enabled, bool):
        raise SettingsError("Window transparency must be on or off.")
    preferences = preferences or Preferences()
    previous = transparency_enabled(preferences)
    prepare_picom_configuration(enabled)
    try:
        # ExecStartPre reads the saved preference when restarting Picom.
        preferences.update("transparency", True if enabled else None)
        command("systemctl", "--user", "restart", "minarch-picom.service")
    except (SettingsError, OSError):
        preferences.update("transparency", True if previous else None)
        prepare_picom_configuration(previous)
        try:
            command("systemctl", "--user", "restart", "minarch-picom.service")
        except SettingsError:
            pass
        raise


def parse_outputs(query):
    """Parse XRandR's mode table and transform, excluding property/EDID text."""
    outputs, current = [], None
    lines = query.splitlines()
    for index, line in enumerate(lines):
        match = re.match(r"^(\S+) (connected|disconnected)\b(.*)", line)
        if match:
            name, status, tail = match.groups()
            geometry = re.search(r"(\d+)x(\d+)([+-]\d+)([+-]\d+)", tail)
            rotation = re.search(r"\b(normal|left|right|inverted)\s+\(", tail)
            current = {"name": name, "connected": status == "connected", "enabled": bool(geometry),
                       "primary": bool(re.search(r"\bprimary\b", tail)), "modes": {},
                       "mode": None, "rate": None, "rotation": rotation.group(1) if rotation else "normal",
                       "x": int(geometry[3]) if geometry else 0, "y": int(geometry[4]) if geometry else 0,
                       "scale": 1.0, "transform": "1,0,0,0,1,0,0,0,1", "preferred": None}
            outputs.append(current)
        elif current and re.match(r"^\s+Transform:", line):
            matrix = line.split(":", 1)[1].split() + lines[index + 1].split() + lines[index + 2].split()
            if len(matrix) == 9:
                try:
                    values = list(map(float, matrix))
                    current["transform"] = ",".join(matrix)
                    if values[0] > 0:
                        current["scale"] = round(1 / values[0], 3)
                except ValueError:
                    pass
        elif current:
            mode = re.match(r"^\s+(\d+x\d+)\s+([\d.+*\s]+)$", line)
            if mode:
                rates = []
                for token in mode[2].split():
                    numeric = token.rstrip("*+")
                    if re.fullmatch(r"\d+(?:\.\d+)?", numeric):
                        rates.append(numeric)
                        if "*" in token:
                            current["mode"], current["rate"] = mode[1], numeric
                        if "+" in token:
                            current["preferred"] = mode[1]
                if rates:
                    current["modes"][mode[1]] = rates
    return outputs


def outputs(current=False):
    # The regular table includes all refresh rates; verbose output has transforms.
    query = ("--current",) if current else ("--query",)
    result = parse_outputs(command("xrandr", *query))
    verbose = ("--current", "--verbose") if current else ("--verbose",)
    transforms = {item["name"]: item for item in parse_outputs(command("xrandr", *verbose))}
    for item in result:
        other = transforms.get(item["name"], {})
        item["transform"] = other.get("transform", item["transform"])
        item["scale"] = other.get("scale", 1.0)
    return result


def display_state(backlight=True):
    state = {"outputs": outputs(current=True), "brightness": None, "brightness_error": None,
             "transparency": transparency_enabled()}
    resources = command("xrdb", "-query")
    dpi = re.search(r"^Xft\.dpi:\s*([\d.]+)\s*$", resources, re.M)
    state["dpi"] = float(dpi[1]) if dpi else None
    if backlight:
        try:
            state["brightness"] = brightness()
        except SettingsError as error:
            state["brightness_error"] = str(error)
    return state


def session_state():
    query = command("xset", "q")
    keyboard = re.search(r"auto repeat delay:\s*(\d+)\s+repeat rate:\s*(\d+)", query)
    off = re.search(r"Standby:\s*\d+\s+Suspend:\s*\d+\s+Off:\s*(\d+)", query)
    if not keyboard:
        raise SettingsError("Could not read the X11 keyboard repeat settings.")
    return {"keyboard": {"delay": int(keyboard[1]), "rate": int(keyboard[2])},
            "blank_seconds": int(off[1]) if off and "DPMS is Enabled" in query else 0}


def input_state():
    return {"devices": input_devices(), "keyboard": session_state()["keyboard"]}


def power_state():
    state = {"batteries": batteries(), "blank_seconds": session_state()["blank_seconds"]}
    try:
        state["power_profiles"] = power_profiles()
    except SettingsError:
        state["power_profiles"] = {"available": False}
    return state


POWER_PROFILES = {
    "performance": ("Performance", "Maximum performance and turbo boost."),
    "balanced": ("Balanced", "Balance performance and battery life, with turbo available."),
    "power-saver": ("Power Saver", "Favor battery life and quieter operation; turbo is disabled."),
}
POWER_PROFILES_BUS = "org.freedesktop.UPower.PowerProfiles"
POWER_PROFILES_PATH = "/org/freedesktop/UPower/PowerProfiles"


def power_profile_call(method, *args):
    # Each worker owns its connection; never share the GTK radio adapters' bus.
    import dbus
    try:
        with closing(dbus.SystemBus(private=True)) as bus:
            proxy = bus.get_object(POWER_PROFILES_BUS, POWER_PROFILES_PATH, introspect=False)
            properties = dbus.Interface(proxy, "org.freedesktop.DBus.Properties")
            signature = "ssv" if method == "Set" else "s"
            return getattr(properties, method)(POWER_PROFILES_BUS, *args, signature=signature, timeout=4)
    except dbus.DBusException as error:
        raise SettingsError(f"Power mode control is unavailable: {error.get_dbus_message()}") from error


def power_profiles():
    properties = power_profile_call("GetAll")
    available = [str(item["Profile"]) for item in properties.get("Profiles", [])]
    active = str(properties.get("ActiveProfile", ""))
    if active not in POWER_PROFILES or active not in available:
        raise SettingsError("The power service reported an unknown mode.")
    return {"available": True, "active": active,
            "profiles": [profile for profile in POWER_PROFILES if profile in available]}


def set_power_profile(profile, preferences=None, persist=True):
    if not isinstance(profile, str) or profile not in POWER_PROFILES:
        raise SettingsError("Choose Performance, Balanced or Power Saver.")
    if profile not in power_profiles()["profiles"]:
        raise SettingsError("This power mode is not available on this device.")
    power_profile_call("Set", "ActiveProfile", profile)
    # tlp-pd acknowledges the request before its detached TLP process applies it.
    # Save only after the daemon confirms the new active profile.
    deadline = time.monotonic() + 8
    while power_profiles()["active"] != profile:
        if time.monotonic() >= deadline:
            raise SettingsError("The power service did not confirm the selected mode. Try again.")
        time.sleep(0.1)
    if persist:
        (preferences or Preferences()).update("power_mode", profile)


def mode_size(mode, rotation="normal", scale=1):
    width, height = map(int, mode.split("x"))
    if rotation in ("left", "right"):
        width, height = height, width
    return max(1, round(width / scale)), max(1, round(height / scale))


def preferred_mode(output, wanted=None):
    modes = output["modes"]
    if not modes:
        raise SettingsError(f"{output['name']} has no advertised display modes.")
    return wanted if wanted in modes else output.get("preferred") or next(iter(modes))


def choose_rate(output, mode, wanted=None):
    rates = output["modes"][mode]
    return wanted if wanted in rates else max(rates, key=float)


def default_display(available, display=None):
    display = display or {
        "layout": os.environ.get("BLIX_DISPLAY_LAYOUT", "extend"),
        "primaryOutput": os.environ.get("BLIX_PRIMARY_OUTPUT", ""),
        "primaryRotation": os.environ.get("BLIX_PRIMARY_ROTATION", "normal"),
        "externalOutput": os.environ.get("BLIX_EXTERNAL_OUTPUT", ""),
        "additionalExternalOutputs": os.environ.get("BLIX_ADDITIONAL_EXTERNAL_OUTPUTS", "").split(),
        "mirrorMode": os.environ.get("BLIX_MIRROR_MODE", "1920x1080"),
        "mirrorRate": os.environ.get("BLIX_MIRROR_RATE") or None,
        "primaryScaleFrom": os.environ.get("BLIX_PRIMARY_SCALE_FROM") or None,
    }
    connected = [item for item in available if item["connected"] and item["modes"]]
    if not connected:
        raise SettingsError("No connected displays were found.")
    primary = next((item for item in connected if item["name"] == display.get("primaryOutput")), connected[0])
    connected = [primary] + [item for item in connected if item is not primary]
    patterns = [display.get("externalOutput") or ""] + display.get("additionalExternalOutputs", [])
    mirrored = display.get("layout") == "mirror" and (
        not display.get("primaryOutput") or primary["name"] == display["primaryOutput"]
    ) and any(
        item != primary and any(fnmatch.fnmatchcase(item["name"], pattern) for pattern in patterns) for item in connected)
    selected = connected if not mirrored else [primary] + [item for item in connected if item != primary and
        any(fnmatch.fnmatchcase(item["name"], pattern) for pattern in patterns)]
    common = set.intersection(*(set(item["modes"]) for item in selected)) if mirrored else set()
    mirror_mode = display.get("mirrorMode")
    if mirrored and mirror_mode not in common:
        if not common:
            raise SettingsError("The displays have no common resolution for mirroring.")
        mirror_mode = max(common, key=lambda mode: math.prod(map(int, mode.split("x"))))
    plan, x = [], 0
    for item in connected:
        enabled = item in selected
        mode = preferred_mode(item, mirror_mode if mirrored else None)
        rotation = display.get("primaryRotation", "normal") if item == primary else "normal"
        scale = 1.5
        if item == primary and not mirrored and display.get("primaryScaleFrom"):
            logical_width = int(display["primaryScaleFrom"].split("x")[0])
            scale = mode_size(mode, rotation)[0] / logical_width
        if not mirrored and rotation == "normal" and item["name"].startswith("eDP-"):
            width, height = mode_size(mode)
            logical_width, logical_height = mode_size(mode, scale=scale)
            panel_mode = f"{logical_width}x{logical_height}"
            # Keep the same desktop geometry while letting the panel scale.
            if panel_mode in item["modes"] and width * logical_height == height * logical_width:
                mode, scale = panel_mode, 1.0
        plan.append({"name": item["name"], "enabled": enabled, "primary": item == primary,
                     "mode": mode, "rate": choose_rate(item, mode, display.get("mirrorRate") if mirrored else None),
                     "rotation": rotation, "scale": scale, "x": 0 if mirrored else x, "y": 0})
        if enabled and not mirrored:
            x += mode_size(mode, rotation, scale)[0]
    return {"layout": "mirror" if mirrored else "extend", "outputs": plan}


def mirror_geometry(active):
    """Compare desktop rectangles after scaling and rotation, not panel modes."""
    if len(active) < 2 or any(not item.get("mode") for item in active):
        return None
    rectangles = {(item["x"], item["y"], *mode_size(item["mode"], item["rotation"], item["scale"]))
                  for item in active}
    if len(rectangles) == 1:
        _, _, width, height = rectangles.pop()
        return f"{width}x{height}"
    return None


def validate_display(plan, available):
    if not isinstance(plan, dict) or plan.get("layout") not in ("mirror", "extend"):
        raise SettingsError("Choose a valid display layout.")
    actual = {item["name"]: item for item in available if item["connected"]}
    enabled, names = [], set()
    for item in plan.get("outputs", []):
        name = item.get("name")
        if name in names or name not in actual:
            raise SettingsError("The connected displays changed. Refresh and try again.")
        names.add(name)
        if not item.get("enabled"):
            continue
        if item.get("mode") not in actual[name]["modes"]:
            raise SettingsError(f"{name} does not advertise this resolution.")
        if str(item.get("rate")) not in actual[name]["modes"][item["mode"]]:
            raise SettingsError(f"{name} does not advertise this refresh rate at the selected resolution.")
        if item.get("rotation") not in ("normal", "left", "right", "inverted"):
            raise SettingsError("Choose a valid display rotation.")
        if not isinstance(item.get("scale"), (int, float)) or not 0.5 <= item["scale"] <= 4:
            raise SettingsError("Display scale must be between 50% and 400%.")
        if any(not isinstance(item.get(axis), int) or not 0 <= item[axis] <= 16384 for axis in ("x", "y")):
            raise SettingsError("Display positions must be between 0 and 16384 pixels.")
        enabled.append(item)
    if not enabled or sum(bool(item.get("primary")) for item in enabled) != 1:
        raise SettingsError("Enable at least one display and choose one enabled primary display.")
    if plan["layout"] == "mirror" and not plan.get("mirror_size") and len({item["mode"] for item in enabled}) != 1:
        if not mirror_geometry(enabled):
            raise SettingsError("Mirrored displays must share a scaled desktop size.")
    return plan


def display_args(plan, snapshot=False, available=()):
    # A disconnected connector can still have a CRTC and occupy desktop space.
    args = [arg for item in available if not item["connected"] and item.get("enabled")
            for arg in ("--output", item["name"], "--off")]
    for item in plan["outputs"]:
        args += ["--output", item["name"]]
        if not item["enabled"]:
            args += ["--off"]
            continue
        args += ["--mode", item["mode"], "--rate", str(item["rate"]), "--rotate", item["rotation"]]
        if snapshot:
            args += ["--transform", item.get("transform", "1,0,0,0,1,0,0,0,1")]
        elif plan.get("mirror_size"):
            size = plan["mirror_size"]
            if size == item["mode"]:
                args += ["--transform", "none"]
            else:
                args += ["--scale-from", size]
        elif item["scale"] == 1:
            args += ["--transform", "none"]
        else:
            # RandR applies the transform in mode coordinates before rotation.
            width, height = mode_size(item["mode"], scale=item["scale"])
            args += ["--scale-from", f"{width}x{height}"]
        x, y = (0, 0) if plan.get("layout") == "mirror" else (item["x"], item["y"])
        args += ["--pos", f"{x}x{y}"]
        if item["primary"]:
            args += ["--primary"]
    return args


def snapshot_display(available):
    plan = {"layout": "extend", "outputs": [dict(item) for item in available if item["connected"]]}
    active = [item for item in plan["outputs"] if item["enabled"]]
    if active and not any(item["primary"] for item in active):
        active[0]["primary"] = True
    return plan


def apply_display_layout(plan, args):
    if not plan.get("mirror_size") and (plan["layout"] != "mirror" or all(
        item["scale"] == 1 for item in plan["outputs"] if item["enabled"]
    )):
        try:
            command("xrandr", *args)
            return
        except SettingsError as error:
            if "BadMatch" not in str(error) or "RRSetScreenSize" not in str(error):
                raise

    # Keep room for the old scanout and the new native modes while switching.
    # For scaled mirrors, reserve this space before XRandR tries to shrink it.
    if plan.get("mirror_size"):
        command("xrandr", "--fb", plan["mirror_size"], *args)
        return
    width, height = map(int, current_framebuffer().split("x"))
    for item in plan["outputs"]:
        if not item["enabled"]:
            continue
        x, y = (0, 0) if plan["layout"] == "mirror" else (item["x"], item["y"])
        native = mode_size(item["mode"], item["rotation"])
        scaled = mode_size(item["mode"], item["rotation"], item["scale"])
        width = max(width, x + max(native[0], scaled[0]))
        height = max(height, y + max(native[1], scaled[1]))
    command("xrandr", "--fb", f"{width}x{height}", *args)


def current_framebuffer():
    match = re.search(r"^Screen .*?\bcurrent (\d+) x (\d+)", command("xrandr", "--current"))
    if not match:
        raise SettingsError("Could not read the current XRandR framebuffer size.")
    return "x".join(match.groups())


def restore_display(snapshot, framebuffer):
    available = outputs()
    names = {item["name"] for item in available if item["connected"]}
    restored = {"layout": "extend", "outputs": [item for item in snapshot["outputs"] if item["name"] in names]}
    active = [item for item in restored["outputs"] if item["enabled"] and item["mode"]]
    if not active:
        command("xrandr", *display_args(default_display(available), available=available))
        return
    if not any(item["primary"] for item in active):
        active[0]["primary"] = True
    args = display_args(restored, snapshot=True, available=available)
    try:
        command("xrandr", "--fb", framebuffer, *args)
    except SettingsError as error:
        if "BadMatch" not in str(error) or "RRSetScreenSize" not in str(error):
            raise
        # Active scanouts can block a shrink even when their transforms fit.
        disable = [arg for item in available if item["enabled"]
                   for arg in ("--output", item["name"], "--off")]
        command("xrandr", "--fb", current_framebuffer(), *disable)
        try:
            command("xrandr", "--fb", framebuffer, *args)
        except SettingsError:
            apply_display_layout(restored, args)


def preview_display(request, input_stream=sys.stdin, output_stream=sys.stdout, seconds=15):
    """Separate watchdog: a dead GUI closes stdin and triggers immediate rollback."""
    root = runtime_root()
    marker = root / "display-preview.json"
    with (root / "display.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise SettingsError("Another display change is awaiting confirmation.") from error
        available = outputs()
        plan = validate_display(request["plan"], available)
        previous = snapshot_display(available)
        framebuffer = current_framebuffer()
        def interrupted(*_):
            raise SettingsError("The display preview was interrupted.")
        signal.signal(signal.SIGTERM, interrupted)
        signal.signal(signal.SIGINT, interrupted)
        atomic_json(marker, {"pid": os.getpid(), "expires": time.time() + seconds + 15})
        kept = False
        try:
            apply_display_layout(plan, display_args(plan, available=available))
            restore_nightlight_after_layout_change()
            deadline = time.monotonic() + seconds
            print(json.dumps({"ready": True, "seconds": seconds}), file=output_stream, flush=True)
            ready, _, _ = select.select([input_stream], [], [], max(0, deadline - time.monotonic()))
            answer = input_stream.readline().strip() if ready else "revert"
            if answer == "keep" and time.monotonic() <= deadline:
                Preferences().update("display", None if request.get("restore") else plan)
                kept = True
                (root / "display-cache.json").unlink(missing_ok=True)
        finally:
            try:
                if not kept:
                    restore_display(previous, framebuffer)
                    restore_nightlight_after_layout_change()
            finally:
                marker.unlink(missing_ok=True)
        print(json.dumps({"kept": kept}), file=output_stream, flush=True)


def native_mirror(plan, active, available, zoom):
    by_name = {item["name"]: item for item in available}
    external = next((item for item in active if not item["name"].startswith(("eDP-", "LVDS-", "DSI-"))), None)
    if external is None or len(active) < 2:
        return False

    target = preferred_mode(by_name[external["name"]])
    width, height = mode_size(target)
    modes = {}
    for item in active:
        output = by_name[item["name"]]
        matching = [mode for mode in output["modes"]
                    if (size := mode_size(mode))[0] * height == size[1] * width]
        if not matching:
            return False
        modes[item["name"]] = target if target in matching else max(matching, key=lambda mode: math.prod(mode_size(mode)))

    for item in active:
        mode = modes[item["name"]]
        output = by_name[item["name"]]
        item.update(mode=mode, rate=choose_rate(output, mode), rotation="normal",
                    primary=item is external, x=0, y=0)
    logical_width, logical_height = mode_size(target, scale=zoom)
    plan["mirror_size"] = f"{logical_width}x{logical_height}"
    return True


def saved_display(available, saved):
    """Keep per-connector choices; new dock connectors get advertised defaults."""
    # Seed connector defaults without requiring the hardware profile's mirror modes.
    base = default_display(available, {"layout": "extend"})
    by_name = {item["name"]: item for item in saved.get("outputs", [])}
    if saved.get("layout") not in ("mirror", "extend"):
        raise SettingsError("The saved display layout is invalid.")
    base["layout"] = saved["layout"]
    new_outputs = []
    for item in base["outputs"]:
        actual = next(output for output in available if output["name"] == item["name"])
        remembered = by_name.get(item["name"])
        if remembered:
            item.update({key: remembered[key] for key in ("enabled", "primary", "rotation", "scale", "x", "y")})
            item["mode"] = preferred_mode(actual, remembered.get("mode"))
            item["rate"] = choose_rate(actual, item["mode"], remembered.get("rate"))
        else:
            item.update(enabled=True, primary=False)
            new_outputs.append(item)
    right = max((item["x"] + mode_size(item["mode"], item["rotation"], item["scale"])[0]
                 for item in base["outputs"] if item["enabled"] and item["name"] in by_name), default=0)
    for item in new_outputs:
        item.update(x=right, y=0)
        right += mode_size(item["mode"], item["rotation"], item["scale"])[0]
    active = [item for item in base["outputs"] if item["enabled"]]
    if not active:
        base["outputs"][0]["enabled"] = True
        active = [base["outputs"][0]]
    primary = next((item for item in active if item["primary"]), active[0])
    for item in base["outputs"]:
        item["primary"] = item is primary
    if base["layout"] == "mirror":
        zoom = saved.get("mirror_zoom", 1)
        if saved.get("mirror_external_native") and native_mirror(base, active, available, zoom):
            return validate_display(base, available)
        if mirror_geometry(active) and len({item["mode"] for item in active}) > 1:
            return validate_display(base, available)
        common = set.intersection(*(set(next(output for output in available if output["name"] == item["name"])["modes"]) for item in active))
        if not common:
            raise SettingsError("The connected displays have no common mirror resolution.")
        mode = primary["mode"] if primary["mode"] in common else max(common, key=lambda name: math.prod(map(int, name.split("x"))))
        for item in active:
            actual = next(output for output in available if output["name"] == item["name"])
            item.update(mode=mode, rate=choose_rate(actual, mode, item["rate"]), x=0, y=0)
    return validate_display(base, available)


def apply_saved_display(fresh_session=False):
    root = runtime_root()
    with (root / "display.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 3
        return _apply_saved_display(root, fresh_session)


def _apply_saved_display(root, fresh_session):
    marker = read_json(root / "display-preview.json")
    if marker and marker.get("expires", 0) > time.time():
        try:
            os.kill(int(marker["pid"]), 0)
            return 3
        except (ProcessLookupError, ValueError, KeyError):
            marker = {}
    saved = Preferences().read().get("display")
    cache = root / "display-cache.json"
    if fresh_session:
        cache.unlink(missing_ok=True)
    available = outputs()
    if not any(item["connected"] and item["modes"] for item in available):
        return 2
    if saved:
        plan = saved_display(available, saved)
    else:
        plan = validate_display(default_display(available, defaults().get("display")), available)
    modes = {item["name"]: item["modes"] for item in available if item["connected"]}
    fingerprint = hashlib.sha256(json.dumps([plan, modes, os.environ.get("DISPLAY")],
                                           sort_keys=True).encode()).hexdigest()
    stale = any(not item["connected"] and item.get("enabled") for item in available)
    connected = {item["name"] for item in available if item["connected"]}
    cached = read_json(cache)
    previous = set(cached.get("connected", []))
    missing = {item["name"] for item in (saved or {}).get("outputs", []) if item["enabled"]} - connected
    removing = stale or connected < previous
    if not stale and cached.get("fingerprint") == fingerprint:
        return 0
    preserve_transform = False
    if removing and not saved:
        live = snapshot_display(available)
        if any(item["enabled"] for item in live["outputs"]):
            try:
                plan = validate_display(live, available)
                preserve_transform = True
            except SettingsError:
                pass  # An output can lose its advertised mode before being disabled.
    if (removing or missing) and plan["layout"] == "extend":
        active = [item for item in plan["outputs"] if item["enabled"]]
        left = min(item["x"] for item in active)
        top = min(item["y"] for item in active)
        for item in active:
            item["x"] -= left
            item["y"] -= top
    if plan["layout"] == "mirror" and not removing and not missing:
        # Preserve the existing dock-link recovery policy on a new topology.
        # The fingerprint prevents resetting again for duplicate notifications.
        active_outputs = {item["name"] for item in available if item["enabled"]}
        for item in plan["outputs"]:
            if not item["enabled"]:
                continue
            if plan.get("mirror_size"):
                reset = not item["name"].startswith(("eDP-", "LVDS-", "DSI-"))
            else:
                reset = not item["primary"]
            if reset:
                if item["name"] in active_outputs:
                    command("xrandr", "--fb", current_framebuffer(), "--output", item["name"], "--off")
                try:
                    command("xrandr", "--output", item["name"], "--set", "max bpc", 8)
                except SettingsError:
                    pass  # Older connectors may not expose this link property.
    args = display_args(plan, snapshot=preserve_transform, available=available)
    try:
        if preserve_transform:
            command("xrandr", *args)
        else:
            apply_display_layout(plan, args)
    except SettingsError:
        # Dock bandwidth can reject an advertised maximum. Let XRandR choose
        # timings independently at each output's requested resolution.
        retry, index = [], 0
        while index < len(args):
            if args[index] == "--rate":
                index += 2
            else:
                retry.append(args[index])
                index += 1
        if preserve_transform:
            command("xrandr", *retry)
        else:
            apply_display_layout(plan, retry)
    if stale:
        applied = outputs()
        expected = {item["name"] for item in plan["outputs"] if item["enabled"]}
        actual = {item["name"] for item in applied if item["enabled"]}
        primary = next(item["name"] for item in plan["outputs"] if item["primary"])
        if actual != expected or not any(item["name"] == primary and item["connected"] and item["primary"]
                                         for item in applied):
            raise SettingsError("X11 did not finish applying the display layout.")
    atomic_json(cache, {"fingerprint": fingerprint, "connected": sorted(connected)})
    return 0


def input_identity(node, xid):
    # Kernel event numbers and X IDs can change on every reconnect.
    event = Path(node.strip('"')).name
    if re.fullmatch(r"event[0-9]+", event):
        device = Path("/sys/class/input") / event / "device"
        for field in ("uniq", "phys"):
            try:
                value = (device / field).read_text().strip()
            except OSError:
                continue
            if value:
                return f"{field}:{value}"
        return f"node:{event}"
    return f"xid:{xid}"


def input_devices():
    devices = []
    for line in command("xinput", "--list", "--short").splitlines():
        match = re.search(r"(.+?)\s+id=(\d+).*slave\s+pointer", line)
        if not match:
            continue
        name = match[1].strip(" ⎜⎡⎣↳\t")
        properties = command("xinput", "list-props", match[2])
        props = {}
        for row in properties.splitlines():
            prop = re.match(r"\s+(.+?) \(\d+\):\s*(.*)", row)
            if prop:
                props[prop[1]] = prop[2]
        if "libinput Accel Speed" not in props:
            continue
        # A tablet or pointing stick is not an ordinary mouse. Do not offer
        # scrolling overrides that bypass Blix's device-specific Xorg rules.
        touchpad = "libinput Tapping Enabled" in props
        natural = "libinput Natural Scrolling Enabled" in props and (touchpad or
            not any(word in name.lower() for word in ("trackpoint", "pointing stick", "tablet", "stylus")))
        product = props.get("Device Product ID", name)
        legacy = f"{name}|{product}"
        identity = input_identity(props.get("Device Node", ""), match[2])
        devices.append({"id": match[2], "name": name, "legacy_key": legacy,
                        "key": f"{legacy}|{identity}", "touchpad": touchpad,
                        "speed": float(props["libinput Accel Speed"].split(",")[0]),
                        "natural": props.get("libinput Natural Scrolling Enabled", "0") == "1" if natural else None,
                        "tapping": props.get("libinput Tapping Enabled") == "1" if touchpad else None})
    models = Counter(device["legacy_key"] for device in devices)
    identities = Counter(device["key"] for device in devices)
    for device in devices:
        if identities[device["key"]] > 1:
            device["key"] += f'|xid:{device["id"]}'
        if models[device["legacy_key"]] > 1:
            device["name"] += f' (ID {device["id"]})'
    return devices


def set_input(device, values):
    allowed = {"speed": ("libinput Accel Speed", lambda value: isinstance(value, (float, int)) and -1 <= value <= 1),
               "natural": ("libinput Natural Scrolling Enabled", lambda value: isinstance(value, bool)),
               "tapping": ("libinput Tapping Enabled", lambda value: isinstance(value, bool))}
    for key, value in values.items():
        if key not in allowed or not allowed[key][1](value):
            raise SettingsError("The saved pointing-device setting is invalid.")
    for key, value in values.items():
        if key != "speed" and device.get(key) is None:
            continue
        command("xinput", "set-prop", device["id"], allowed[key][0], int(value) if isinstance(value, bool) else value)


def apply_input_preferences():
    saved = Preferences().read().get("input_devices", {})
    if not saved:
        return
    devices = input_devices()
    models = Counter(device["legacy_key"] for device in devices)
    for device in devices:
        key = device["key"]
        legacy = device["legacy_key"]
        if key not in saved and legacy in saved and models[legacy] == 1:
            key = legacy
        if key in saved:
            set_input(device, saved[key])


MAX_DPMS_SECONDS = 65535


def set_screen_off_delay(seconds, run=command):
    if type(seconds) is not int or not 0 <= seconds <= MAX_DPMS_SECONDS:
        raise SettingsError("The screen-off timer is outside the X11 range.")
    run("xset", "+dpms")
    run("xset", "dpms", 0, 0, seconds)


def apply_session_preferences():
    saved = Preferences().read()
    keyboard = saved.get("keyboard")
    if keyboard:
        delay, rate = keyboard.get("delay"), keyboard.get("rate")
        if not isinstance(delay, int) or not 0 <= delay <= 65535 or not isinstance(rate, int) or not 1 <= rate <= 1000:
            raise SettingsError("The saved keyboard repeat setting is invalid.")
        command("xset", "r", "rate", delay, rate)
    blank = saved.get("blank_seconds")
    if blank is not None:
        if not isinstance(blank, int) or not 0 <= blank <= 86400:
            raise SettingsError("The saved screen-off timer is invalid.")
        # Older releases accepted delays up to 24 hours.
        set_screen_off_delay(min(blank, MAX_DPMS_SECONDS), run=command)
    apply_input_preferences()

    profile = saved.get("power_mode")
    if profile is not None:
        try:
            set_power_profile(profile, persist=False)
        except SettingsError as error:
            # A temporarily unavailable power service must not prevent login.
            print(error, file=sys.stderr)


def audio_state():
    def devices(kind):
        result = []
        for item in json.loads(command("pactl", "--format=json", "list", kind)):
            if kind == "sources" and (item.get("name", "").endswith(".monitor") or
                                     item.get("properties", {}).get("device.class") == "monitor"):
                continue
            volumes = [channel["value"] for channel in item.get("volume", {}).values()]
            result.append({"name": item["name"], "description": item.get("description", item["name"]),
                           "volume": round(sum(volumes) / len(volumes) / 65536 * 100) if volumes else 0,
                           "mute": item.get("mute", False)})
        return result
    return {"sinks": devices("sinks"), "sources": devices("sources"),
            "sink": command("pactl", "get-default-sink").strip(),
            "source": command("pactl", "get-default-source").strip()}


def brightness():
    if os.environ.get("MINARCH_BRIGHTNESS") == "ddc":
        value = command("minarch-monitor-brightness").strip()
        return int(value[:-1]) if re.fullmatch(r"[0-9]{1,3}%", value) else None
    result = command("brightnessctl", "--class=backlight", "--machine-readable").strip().split(",")
    return int(result[3].rstrip("%")) if len(result) >= 4 else None


def set_brightness(value):
    if os.environ.get("MINARCH_BRIGHTNESS") == "ddc":
        command("minarch-monitor-brightness", value)
    else:
        command("brightnessctl", "--class=backlight", "--min-value=1", "set", f"{value}%")


def batteries():
    result = []
    for path in Path("/sys/class/power_supply").glob("*"):
        def read(name):
            try:
                return (path / name).read_text().strip()
            except OSError:
                return ""
        if read("type") != "Battery" or read("scope") == "Device":
            continue
        result.append({"name": path.name, "capacity": read("capacity"), "status": read("status"),
                       "charge_limit": read("charge_control_end_threshold")})
    return result


def system_info():
    info = {}
    for line in Path("/etc/os-release").read_text().splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            info[key] = value.strip('"')
    memory = re.search(r"MemTotal:\s+(\d+)", Path("/proc/meminfo").read_text())
    cpu = re.search(r"(?:model name|Hardware)\s*:\s*(.+)", Path("/proc/cpuinfo").read_text())
    disk = shutil.disk_usage("/")
    return [("System", info.get("PRETTY_NAME", "Linux")), ("Device", os.uname().nodename),
            ("Kernel", os.uname().release), ("Processor", cpu[1] if cpu else os.uname().machine),
            ("Memory", f"{int(memory[1]) / 1024 ** 2:.1f} GiB" if memory else "Unknown"),
            ("Storage available", f"{disk.free / 1024 ** 3:.1f} / {disk.total / 1024 ** 3:.1f} GiB"),
            ("Blix Settings", "0.1.0")]


def shortcut_reference(path=None):
    """Read the declarative Lua bindings without evaluating any Lua code."""
    candidate = Path(path) if path else config_root().parent / "oxwm/config.lua"
    try:
        source = candidate.read_text()
    except OSError:
        checkout_config = Path(__file__).resolve().parents[2] / "config/oxwm/config.lua"
        try:
            source = checkout_config.read_text()
        except OSError:
            return []
    mod = re.search(r'local mod = "([^"]+)"', source)
    mod = mod[1] if mod else "Mod4"
    modifiers = {"Mod4": "Super", "Mod1": "Alt", "Control": "Ctrl", "Shift": "Shift"}
    actions = {
        "client.toggle_floating": "Toggle floating", "client.toggle_fullscreen": "Toggle fullscreen",
        "client.kill": "Close window", "tag.view_previous": "Previous workspace",
        "tag.view": "Switch workspace", "tag.move_to": "Move window to workspace",
        "layout.cycle": "Cycle layouts", "quit": "Log out", "spawn_terminal": "Terminal",
        "set_master_factor": "Adjust layout split", "inc_num_master": "Change master window count",
    }
    launchers = {"dmenu_run": "Run command", "rofi": "Search applications", "firefox": "Firefox",
                 "thunar": "File manager", "xfe": "File manager",
                 "blix-settings": "Blix Settings", "minarch-lock": "Lock screen", "clipboard-history": "Clipboard history",
                 "control-menu": "Session controls", "minarch-brightness": "Adjust brightness"}
    special = {"XF86AudioRaiseVolume": "Volume up", "XF86AudioLowerVolume": "Volume down",
               "XF86AudioMute": "Mute output", "XF86AudioMicMute": "Mute microphone",
               "XF86AudioPlay": "Play / pause", "XF86AudioNext": "Next track", "XF86AudioPrev": "Previous track",
               "XF86MonBrightnessUp": "Brightness up", "XF86MonBrightnessDown": "Brightness down"}
    result = []
    def append(mods, key, action):
        prefixes = []
        for item in mods.split(","):
            item = item.strip().strip('"')
            if item:
                prefixes.append(modifiers.get(mod if item == "mod" else item, item))
        binding = " + ".join([*prefixes, key])
        name = re.search(r"oxwm\.([\w.]+)\(", action)
        name = name[1] if name else ""
        title = special.get(key, actions.get(name, "Custom action"))
        launched = re.search(r'oxwm\.spawn\("([^"]+)"\)', action)
        if launched and key not in special:
            try:
                argv = shlex.split(launched[1])
            except ValueError:
                argv = []
            if argv and argv[0] == "minarch-notify-failure":
                argv = argv[2:]
            command_name = Path(argv[0]).name.strip("@") if argv else ""
            if command_name:
                title = launchers.get(command_name, command_name.replace("-", " ").title())
            if command_name == "screenshot-region":
                title = "Full screenshot" if "--full" in launched[1] else "Window screenshot" if "--window" in launched[1] else "Region screenshot"
        if name == "layout.set":
            layout = re.search(r'layout\.set\("([^"]+)"\)', action)
            title = f"{layout[1].capitalize()} layout" if layout else "Change layout"
        if name in ("client.focus_stack", "client.move_stack", "monitor.focus", "monitor.tag"):
            direction = "previous" if "-1" in action else "next"
            title = {"client.focus_stack": f"Focus {direction} window", "client.move_stack": f"Move window in stack ({direction})",
                     "monitor.focus": f"Focus {direction} monitor", "monitor.tag": f"Move to {direction} monitor"}[name]
        result.append((binding, title))
    for match in re.finditer(r'oxwm\.key\.bind\(\{([^}]*)\}, "([^"]+)", (.+)\)', source):
        append(*match.groups())
    numbers = re.search(r"for i = (\d+), (\d+) do\n(.*?)\nend", source, re.S)
    if numbers:
        for match in re.finditer(r"oxwm\.key\.bind\(\{([^}]*)\}, tostring\(i\), (.+)\)", numbers[3]):
            append(match[1], f"{numbers[1]}–{numbers[2]}", match[2])
    for loop in re.finditer(r"for _, key in ipairs\(\{([^}]*)\}\) do\n(.*?)\nend", source, re.S):
        keys = " / ".join(re.findall(r'"([^"]+)"', loop[1]))
        for match in re.finditer(r"oxwm\.key\.bind\(\{([^}]*)\}, key, (.+)\)", loop[2]):
            append(match[1], keys, match[2])
    return result
