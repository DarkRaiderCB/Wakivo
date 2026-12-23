"""macOS adapters. Only fixed pmset operations can cross the privilege boundary."""
import ctypes as c
import os
import platform
import re
import signal
import subprocess
import time
from functools import cache
from pathlib import Path

from .policy import Reading
from . import audio


def output(*args, timeout=5):
    return subprocess.check_output(args, text=True, timeout=timeout,
                                   stderr=subprocess.DEVNULL).strip()


def sample(p):
    from Foundation import NSProcessInfo

    battery = None
    on_battery = False
    if p.closed or p.eco_at or p.stop_at:
        text = output("/usr/bin/pmset", "-g", "batt")
        on_battery = "Battery Power" in text
        match = re.search(r"(\d+)%", text)
        if match:
            battery = int(match[1])
        elif on_battery or "AC Power" not in text:
            raise ValueError("Battery unavailable")
    lid = False
    if p.closed or p.eco_lid or p.lock or p.mute or p.dark or p.freeze:
        text = output("/usr/sbin/ioreg", "-r", "-k", "AppleClamshellState", "-d", "1")
        match = re.search(r'"AppleClamshellState" = (Yes|No)', text)
        if not match:
            raise ValueError("Lid sensor unavailable")
        lid = match[1] == "Yes"
    return Reading(lid, battery, NSProcessInfo.processInfo().thermalState(),
                   docked() if lid else False, on_battery)


def docked():
    import Quartz
    status, displays, count = Quartz.CGGetOnlineDisplayList(32, None, None)
    if status or count >= 32:
        return None
    return any(not Quartz.CGDisplayIsBuiltin(display) for display in displays)


def lock_screen():
    if private("login").SACLockScreenImmediate() != 0:
        raise OSError("Screen lock failed")


def sleep_if_closed():
    from .policy import Policy
    if sample(Policy(lock=True)).away:
        output("/usr/bin/pmset", "sleepnow")


def profiles():
    result = {}
    source = None
    for line in output("/usr/bin/pmset", "-g", "custom").splitlines():
        if line.endswith(":"):
            source = {"AC Power:": "c", "Battery Power:": "b"}.get(line.strip())
        elif source and (match := re.fullmatch(r"\s*(lowpowermode|powermode)\s+([012])", line)):
            result[f"{source}.{match[1]}"] = int(match[2])
    if not result:
        raise ValueError("Low Power Mode unavailable")
    return result


@cache
def private(name):
    return c.CDLL(f"/System/Library/PrivateFrameworks/{name}.framework/{name}")


def screen(display, value):
    if platform.mac_ver()[0].split(".")[0] not in {"26", "27"}:
        raise OSError("Display API unverified on this macOS version")
    import Quartz
    if not Quartz.CGDisplayIsBuiltin(display.value):
        raise OSError("Built-in display unavailable")
    lib = private("DisplayServices")
    if value is None:
        level = c.c_float()
        if not lib.DisplayServicesGetBrightness(display, c.byref(level)):
            if 0 <= level.value <= 1:
                return level.value
    elif not lib.DisplayServicesSetBrightness(display, c.c_float(value)):
        return
    raise OSError("Display brightness unavailable")


@cache
def keyboard():
    import objc
    private("CoreBrightness")
    client = objc.lookUpClass("KeyboardBrightnessClient")
    signatures = {
        "isKeyboardBuiltIn_": b"B@:Q",
        "brightnessForKeyboard_": b"f@:Q",
        "setBrightness_forKeyboard_": b"B@:fQ",
        "copyKeyboardBacklightIDs": b"@@:",
        "isBacklightDimmedOnKeyboard_": b"B@:Q",
    }
    for method, signature in signatures.items():
        if getattr(getattr(client, method, None), "signature", None) != signature:
            raise OSError("Keyboard API changed")
    return client.alloc().init()


def brightness_samples():
    import Quartz
    samples = {}
    status, displays, _ = Quartz.CGGetOnlineDisplayList(32, None, None)
    if not status:
        for display in displays:
            if Quartz.CGDisplayIsBuiltin(display) and not Quartz.CGDisplayIsAsleep(display):
                key = f"screen:{display}"
                try:
                    samples[key] = setting(key)
                except (AttributeError, OSError):
                    pass
    try:
        client = keyboard()
        for device in client.copyKeyboardBacklightIDs() or ():
            if client.isKeyboardBuiltIn_(device) and not client.isBacklightDimmedOnKeyboard_(device):
                key = f"keys:{device}"
                samples[key] = setting(key)
    except Exception:
        # No compatible backlight. Leave any display sample usable.
        pass
    return samples


@cache
def boot_id():
    identity = output("/usr/sbin/sysctl", "-n", "kern.bootsessionuuid")
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", identity):
        raise OSError("Boot identity unavailable")
    return identity


def protected(bundle):
    return bundle.lower().startswith((
        "com.apple.", "org.python.", "com.wakivo.", "io.wakivo.",
        "com.docker.", "com.jetbrains.", "com.microsoft.vscode",
        "com.openai.", "com.anthropic.", "com.googlecode.iterm2",
        "dev.warp.", "com.mitchellh.ghostty", "com.1password.",
    ))


def identifiers(text):
    return {part.strip() for part in text.split(",") if part.strip()}


def apps():
    from AppKit import NSWorkspace

    for app in NSWorkspace.sharedWorkspace().runningApplications():
        pid = app.processIdentifier()
        bundle = app.bundleIdentifier()
        if (pid <= 1 or pid == os.getpid() or app.activationPolicy() != 0
                or not bundle or not app.launchDate() or not app.bundleURL()
                or not app.bundleURL().path().startswith(("/Applications/", str(Path.home() / "Applications") + "/"))
                or protected(bundle)):
            continue
        yield f"app:{pid}:{app.launchDate().timeIntervalSince1970():.6f}:{boot_id()}:{bundle}", bundle


def process(key, value):
    if len(key.split(":", 4)) != 5:
        raise OSError("Legacy pause record requires manual inspection")
    if key not in dict(apps()):
        if value is True:
            raise ValueError("Application exited")
        return False
    pid = int(key.split(":")[1])
    fields = output("/bin/ps", "-o", "uid=,state=", "-p", str(pid)).split()
    if int(fields[0]) != os.getuid():
        raise PermissionError()
    stopped = fields[1].startswith("T")
    if value is None:
        return stopped
    if stopped and value:
        raise ValueError("Already paused")
    if stopped != value:
        if key not in dict(apps()):
            raise ValueError("Application changed")
        os.kill(pid, signal.SIGSTOP if value else signal.SIGCONT)
        time.sleep(0.05)


def setting(key, value=None):
    if key.startswith("app:") and (value is None or type(value) is bool):
        return process(key, value)
    if key.startswith("mute:"):
        return audio.mute(key.partition(":")[2], value)
    if key == "mute":
        raise OSError("Legacy audio entry requires manual inspection")
    if value is not None and type(value) not in (int, float):
        raise ValueError("Invalid setting")
    if value is None or 0 <= value <= 1:
        if key.startswith("screen:"):
            return screen(c.c_uint32(int(key.split(":")[1])), value)
        if key.startswith("keys:"):
            device = int(key.split(":")[1])
            if not keyboard().isKeyboardBuiltIn_(device):
                raise OSError("Built-in keyboard unavailable")
            if value is None:
                level = keyboard().brightnessForKeyboard_(device)
                if not 0 <= level <= 1:
                    raise OSError()
                return level
            if not keyboard().setBrightness_forKeyboard_(value, device):
                raise OSError()
            return
    if key == "sleep":
        if value is None:
            text = output("/usr/bin/pmset", "-g")
            return int(re.search(r"SleepDisabled\s+([01])", text)[1])
    elif re.fullmatch(r"[bc]\.(lowpowermode|powermode)", key):
        if value is None:
            return profiles()[key]
    else:
        raise ValueError("Unknown setting")
    raise OSError("Legacy power journal requires manual recovery")


def targets(effects, policy):
    desired = {}
    if "mute" in effects:
        try:
            desired["mute:" + audio.writable_output()] = True
        except OSError:
            pass
    if "freeze" in effects:
        selected = identifiers(policy.freeze) - identifiers(policy.protect)
        desired.update({key: True for key, bundle in apps() if bundle in selected and not protected(bundle)})
    return desired
