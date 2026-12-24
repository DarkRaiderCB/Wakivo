"""Explicit, interactive management of the optional macOS power service."""
import hashlib
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
import tempfile

from .__main__ import approval, build

SOURCE = Path(__file__).resolve().parent
FILES = ("client.m", "helper.m", "recover.m", "common.h", "settings.h", "install.sh", "stage.sh")
# Review the native sources and both scripts before updating this pin.
PIN = "133f8dd280fd47a3c725eab3e6c6e39c6ad09b4256d199a6bab3d338075ba44c"
BASE = Path("/Library/PrivilegedHelperTools/io.wakivo.power")
JOB = Path("/Library/LaunchDaemons/io.wakivo.power.plist")
ENV = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
AUTH = '''on run argv
    try
        do shell script (item 1 of argv) with administrator privileges
        return "done"
    on error number -128
        return "cancelled"
    end try
end run'''

ABSENT = "Not installed"
READY = "Installed and responding"
BUSY = "In use. Stop the session before removal."
PENDING = "Recovery pending. Wait for restoration before removal."
UNKNOWN = "Unable to verify the helper. Keep recovery files in place."


class SetupError(Exception):
    pass


class ToolsRequired(SetupError):
    pass


def tools_available():
    return all(subprocess.run(args, env=ENV, timeout=15, capture_output=True).returncode == 0
               for args in (["/usr/bin/xcode-select", "-p"],
                            ["/usr/bin/xcrun", "--find", "clang"]))


def trusted(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    return info.st_uid == 0 and kind(info.st_mode) and not info.st_mode & 0o022


UPGRADE = "Reinstall the helper to allow more than 4 hours."


# Bump with HelperRevision in client.m when installed components change.
HELPER_REVISION = 3
OUTDATED = "Helper update available"


def status(*, required_hours=4, check_update=False):
    try:
        if not os.path.lexists(BASE) and not os.path.lexists(JOB):
            return ABSENT
        if not (trusted(BASE.parent, True) and trusted(BASE, True) and trusted(JOB)
                and trusted(JOB.parent, True) and all(trusted(BASE / name) for name in
                ("client", "helper", "recover", "remove.sh", "job.plist"))):
            return UNKNOWN
        if os.path.lexists(BASE / "pending.json"):
            return PENDING
        probe = subprocess.run([BASE / "client", "status"], timeout=6, env=ENV,
                               capture_output=True)
        # Older clients report only the exit status and support four hours.
        if probe.returncode in (0, 24) and (check_update or required_hours > 4):
            fields = probe.stdout.split()
            if not fields:
                limit, revision = 14400, 0
            elif len(fields) in (1, 2) and all(x.isdigit() and len(x) <= 9 for x in fields):
                limit = int(fields[0])
                revision = int(fields[1]) if len(fields) == 2 else 0
            else:
                return UNKNOWN
            if check_update and probe.returncode == 0 and revision < HELPER_REVISION:
                return OUTDATED
            if required_hours * 3600 > limit:
                return UPGRADE
        return {0: READY, 23: PENDING, 24: BUSY}.get(probe.returncode, UNKNOWN)
    except (OSError, subprocess.SubprocessError):
        return UNKNOWN


def snapshot(folder):
    data = {name: (SOURCE / name).read_bytes() for name in FILES}
    digest = hashlib.sha256(b"".join(hashlib.sha256(v).digest() for v in data.values()))
    if digest.hexdigest() != PIN:
        raise SetupError("Helper source verification failed. Reinstall Wakivo from a trusted build.")
    for name, content in data.items():
        (folder / name).write_bytes(content)
    return data["stage.sh"].decode(), data["install.sh"]


def authorize(command):
    # Use a fixed AppleScript. Never interpolate a path into AppleScript code.
    result = subprocess.run(["/usr/bin/osascript", "-e", AUTH, shlex.join(command)],
                            text=True, capture_output=True, timeout=150, cwd="/", env=ENV)
    if result.stdout.strip() == "cancelled":
        raise SetupError("Administrator approval cancelled.")
    if result.returncode or result.stdout.strip() != "done":
        raise SetupError("Administrator operation failed. Verify the helper before retrying.")


def apply(action):
    if sys.platform != "darwin" or os.getuid() == 0 or os.getuid() != os.geteuid():
        raise SetupError("Run Wakivo as a regular macOS user.")
    uid = str(os.getuid())
    prefix = ["/usr/bin/env", "-i", "PATH=" + ENV["PATH"], "SUDO_UID=" + uid, "/bin/sh"]
    if action == "install":
        if status() != ABSENT:
            raise SetupError("Existing helper files detected. Verify before installing.")
        if not tools_available():
            raise ToolsRequired("Install Apple’s Command Line Tools, then try again.")
        with tempfile.TemporaryDirectory(prefix="wakivo-", dir="/private/tmp") as tmp:
            source = Path(tmp)
            bootstrap, installer = snapshot(source)
            kit = source / "kit"
            build(kit, source, env=ENV)
            try:
                digest = approval(kit, installer)
            except ValueError as error:
                raise SetupError(str(error)) from error
            authorize([*prefix, "-c", bootstrap, "stage", str(kit), digest])
        expected = READY
    elif action == "remove":
        if status() != READY:
            raise SetupError("Removal requires an idle, verified helper. Check recovery first.")
        authorize([*prefix, str(BASE / "remove.sh"), "remove"])
        expected = ABSENT
    else:
        raise SetupError("Unknown helper action.")
    state = status()
    if state != expected:
        raise SetupError("Could not confirm completion. " + state)
    return state
