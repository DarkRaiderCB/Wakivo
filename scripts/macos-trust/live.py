"""Exercise the real settings backend only on disposable GitHub macOS hosts."""
import json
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
        if source == "c" and (timer := re.fullmatch(r"displaysleep\s+(\d{1,4})", line)):
            state["c.displaysleep"] = int(timer[1])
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
    original = snapshot()
    print("BASELINE", sorted(original.items()), flush=True)
    timer = "sleep" not in original
    if timer:
        print("UNSUPPORTED missing SleepDisabled, skipping production modes")
        if original.get("c.displaysleep") != 0:
            raise RuntimeError("No safe display timer baseline")
        print("LIVE AC displaysleep 0 to 60 minutes", flush=True)
    if Path("/dev/console").stat().st_uid != os.getuid():
        raise RuntimeError("UNSUPPORTED no console ownership")
    if BASE.exists() or PLIST.exists() or sudo(CTL, "print", DOMAIN, check=False).returncode == 0:
        raise RuntimeError("Refusing existing job")
    subprocess.run(["sh", "scripts/macos-trust/build.sh", folder, "timer" if timer else "live"], check=True, timeout=60)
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
        exercised = False
        for mode in ([1] if timer else [1, 2]):
            after = original.copy()
            if timer:
                after["c.displaysleep"] = 60
            elif mode == 1:
                after["sleep"] = 1
            else:
                for key in original:
                    if key.endswith("powermode"):
                        after[key] = 1
            if after == original:
                print("UNSUPPORTED no change available for mode", mode, flush=True)
                continue
            for scenario in ("stop", "client crash", "daemon crash", "invalid input"):
                exercise(mode, original, after, scenario)
            exercised = True
        check("live power change exercised", exercised)
        if timer:
            sudo("/usr/bin/touch", BASE / "fail-after-write")
            result = subprocess.run([BASE / "client", "lease", "1", "45", "1"],
                                    input=b"x\n", timeout=25)
            check("live write verified before injected error",
                  result.returncode == 23 and (BASE / "verified-write").exists())
            check("live failed transaction restored",
                  not JOURNAL.exists() and snapshot() == original)
            # Leave a journal and a real changed timer with no usable daemon,
            # client or Python tool. Only the emergency binary can restore it.
            sudo(CTL, "bootout", DOMAIN)
            check("emergency fixture offline", sudo(CTL, "print", DOMAIN, check=False).returncode != 0)
            sudo("/bin/rm", BASE / "client", BASE / "helper", BASE / "fail-after-write",
                 BASE / "verified-write")
            install(plist, BASE / "job.plist", "644")
            rescue = BASE / "recover"
            install(folder / "recover", rescue, "500")
            fixture = folder / "original.json"
            fixture.write_text('{"sleep":0,"b.lowpowermode":0}')
            install(fixture, JOURNAL, "600")
            sudo(PMSET, "-c", "displaysleep", "60")
            sudo(rescue, "--status")
            check("emergency status leaves timer and journal intact",
                  snapshot() == after and JOURNAL.exists())
            check("emergency partial recovery retains unavailable profile",
                  sudo(rescue, "--restore-and-remove", check=False).returncode == 1
                  and snapshot() == original and rescue.exists() and PLIST.exists()
                  and json.loads(sudo("/bin/cat", JOURNAL).stdout) == {"b.lowpowermode": 0})
            # The timer backend has no battery profile. Replace the synthetic
            # fixture with a second recorded timer change to exercise retry.
            fixture.write_text('{"sleep":0}')
            install(fixture, JOURNAL, "600")
            sudo(PMSET, "-c", "displaysleep", "60")
            check("emergency retry starts with changed timer", snapshot() == after)
            sudo(rescue, "--restore-and-remove")
            check("emergency recovery without client or daemon",
                  snapshot() == original and not BASE.exists() and not PLIST.exists())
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
