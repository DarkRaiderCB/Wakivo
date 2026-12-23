"""Exercise the real settings backend only on disposable GitHub macOS hosts."""
import os
import plistlib
import re
import select
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from runner import BASE, CTL, DOMAIN, LABEL, PLIST, check, install, sudo

PMSET = "/usr/bin/pmset"
JOURNAL = BASE / "pending.json"


def snapshot():
    def read(*args):
        return subprocess.run([PMSET, "-g", *args], capture_output=True, text=True,
                              timeout=8, check=True).stdout

    state = {}
    match = re.search(r"^\s*SleepDisabled\s+([01])\s*$", read(), re.M)
    if match:
        state["sleep"] = int(match[1])
    source = None
    for line in read("custom").splitlines():
        line = line.strip()
        if line.endswith(":"):
            source = {"AC Power:": "c", "Battery Power:": "b"}.get(line)
        match = re.fullmatch(r"(lowpowermode|powermode)\s+([012])", line)
        if source and match:
            state[source + "." + match[1]] = int(match[2])
    return state


def restore(original):
    # Independent fallback. A fallback write never counts as successful recovery.
    current = snapshot()
    for key, value in original.items():
        if current.get(key) != value:
            args = ["-a", "disablesleep"] if key == "sleep" else ["-" + key[0], key[2:]]
            print("FALLBACK", key, flush=True)
            sudo(PMSET, *args, str(value), check=False)
    check("final pmset baseline", snapshot() == original)


def exercise(mode, before, after, scenario):
    command = [BASE / "client", "lease", str(mode), "45", str(mode)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            if not select.select([proc.stdout], [], [], 15)[0]:
                raise RuntimeError("Lease timeout")
            if proc.stdout.readline() != b"ready\n":
                raise RuntimeError(f"Lease refused {proc.wait(timeout=5)}")
            check(f"live {mode} {scenario} applied", snapshot() == after and JOURNAL.exists())
            if scenario == "stop":
                proc.communicate(b"x\n", timeout=15)
                check("normal stop acknowledged", proc.returncode == 0)
            elif scenario == "daemon crash":
                sudo(CTL, "kill", "SIGKILL", DOMAIN)
            elif scenario == "client crash":
                proc.kill()
                proc.wait(timeout=5)
            else:
                proc.communicate(b"!\n", timeout=10)
                check("invalid input rejected", proc.returncode == 5)
            deadline = time.monotonic() + 25
            while JOURNAL.exists() and time.monotonic() < deadline:
                time.sleep(0.25)
            check(f"live {mode} {scenario} restored", not JOURNAL.exists() and snapshot() == before)
            subprocess.run([BASE / "client", "status"], check=True, timeout=15)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


def main(folder):
    for flag in ("", "custom", "live", "cap"):
        for privileged in (False, True):
            args = [PMSET, "-g"] + ([flag] if flag else [])
            result = (sudo(*args, check=False) if privileged else
                      subprocess.run(args, capture_output=True, text=True, timeout=8))
            fields = re.findall(r"(?im)^\s*(SleepDisabled|disablesleep|sleep|displaysleep|lowpowermode|powermode|AC Power|Battery Power)\b[ :\t=]*(\d{0,4})", result.stdout)
            print("REPORT", flag or "summary", int(privileged), result.returncode, len(result.stdout), fields)
    original = snapshot()
    print("BASELINE", sorted(original.items()), flush=True)
    if "sleep" not in original:
        print("UNSUPPORTED missing SleepDisabled")
        return
    if Path("/dev/console").stat().st_uid != os.getuid():
        print("UNSUPPORTED no console ownership")
        return
    if BASE.exists() or PLIST.exists() or sudo(CTL, "print", DOMAIN, check=False).returncode == 0:
        raise RuntimeError("Refusing existing job")
    subprocess.run(["sh", "scripts/macos-trust/build.sh", folder, "live"], check=True, timeout=60)
    plist = folder / "job.plist"
    plist.write_bytes(plistlib.dumps({
        "Label": LABEL, "ProgramArguments": [str(BASE / "helper"), str(os.getuid())],
        "MachServices": {LABEL: True}, "KeepAlive": True, "ThrottleInterval": 2,
    }))
    sudo("/bin/mkdir", "-p", BASE.parent)
    sudo("/bin/mkdir", BASE)
    try:
        for item in ("helper", "client"):
            install(folder / item, BASE / item)
        install(plist, PLIST, "644")
        sudo(CTL, "bootstrap", "system", PLIST)
        subprocess.run([BASE / "client", "status"], check=True, timeout=15)
        for mode in (1, 2):
            after = {k: 1 if (k == "sleep") == (mode == 1) else v for k, v in original.items()}
            if after == original:
                print("UNSUPPORTED no change available for mode", mode, flush=True)
                continue
            for scenario in ("stop", "client crash", "daemon crash", "invalid input"):
                exercise(mode, original, after, scenario)
    finally:
        sudo(CTL, "bootout", DOMAIN, check=False)
        check("live daemon unloaded", sudo(CTL, "print", DOMAIN, check=False).returncode != 0)
        restore(original)
        sudo("/bin/rm", "-f", PLIST)
        sudo("/bin/rm", "-rf", BASE)
        check("live files removed", not PLIST.exists() and not BASE.exists())


if __name__ == "__main__":
    if not (sys.platform == "darwin" and os.getuid() and
            os.getenv("GITHUB_ACTIONS") == "true" and
            os.getenv("RUNNER_ENVIRONMENT") == "github-hosted" and
            os.getenv("GITHUB_REPOSITORY") == "DarkRaiderCB/Wakivo" and
            os.getenv("GITHUB_EVENT_NAME") in {"push", "workflow_dispatch"}):
        raise SystemExit("Requires a GitHub-hosted Wakivo macOS validation job")
    with tempfile.TemporaryDirectory() as temp:
        main(Path(temp))
