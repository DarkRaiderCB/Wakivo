"""Exercise a system LaunchDaemon on disposable GitHub runners only."""
import json
import os
import plistlib
import pwd
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

LABEL = "io.wakivo.power.test"
BASE = Path("/Library/PrivilegedHelperTools") / LABEL
PLIST = Path("/Library/LaunchDaemons") / (LABEL + ".plist")
DOMAIN = "system/" + LABEL
INITIAL = {"sleep": 0, "b.lowpowermode": 0, "c.powermode": 2}
USER = "_www"
CTL = "/bin/launchctl"


def sudo(*args, check=True):
    return subprocess.run(["/usr/bin/sudo", "-n", *args], timeout=20,
                          check=check, stdout=subprocess.PIPE, text=True)


def install(source, destination, mode="755"):
    sudo("/usr/bin/install", "-o", "root", "-g", "wheel", "-m", mode, source, destination)


def check(label, condition):
    if not condition:
        raise RuntimeError(label)
    print("PASS", label, flush=True)


def client(*args, name="client", user=USER):
    return ["/usr/bin/sudo", "-n", "-u", user, BASE / name, *args]


def expect(code, *args, **options):
    actual = subprocess.run(client(*args, **options), timeout=15).returncode
    if actual != code:
        raise RuntimeError(f"{args[0]} expected {code}, got {actual}")


def wait_for_state(expected, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        raw = sudo("/bin/cat", BASE / "simulated.json").stdout
        if json.loads(raw) == expected:
            return
        time.sleep(0.25)
    raise RuntimeError("Power state did not converge")


def trace():
    events = sudo("/bin/cat", BASE / "trace", check=False).stdout
    return re.findall(r"^stage (starting|listening|peer|rejected|message|reply)$", events, re.M)


def wrong_build(name):
    # Some versions of XPC silently drop a request failing the peer requirement.
    # Only accept a timeout if the listener saw that connection, never received
    # the message and still serves an approved client on both sides of the test.
    expect(0, "status")
    before = trace()
    result = subprocess.run(client("lease", "3", "60", "3", name=name),
                            input=b"", timeout=15)
    after = trace()[len(before):]
    check(f"wrong build exit {result.returncode}, no delivery",
          result.returncode in (10, 14) and after == ["peer"])
    wait_for_state(INITIAL)
    expect(0, "status")


def exercise():
    expect(0, "status")
    expect(20, "status", user="daemon")
    expect(20, "status", name="copy")
    wrong_build("different")
    expect(21, "start")
    expect(21, "unknown")
    expect(0, "status")
    check("approved caller, wrong UID, copy, wrong build, invalid operations", True)
    expect(0, "protocol-check")
    wait_for_state(INITIAL)
    check("typed messages, duration limits and fixed approval scope",
          not (BASE / "pending.json").exists())
    with subprocess.Popen(client("lease", "3", "60", "3"), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as proc:
        try:
            wait_for_state(dict.fromkeys(INITIAL, 1))
            expect(24, "status")
            expect(22, "lease", "1", "5", "1")
            expect(22, "stop")
            expect(24, "status")
            wait_for_state(dict.fromkeys(INITIAL, 1))
            check("non-owner cannot stop a live session", True)
            for path in (BASE, BASE / "client", BASE / "helper", BASE / "lock",
                         BASE / "pending.json", PLIST):
                check(f"client cannot write {path.name}",
                      sudo("-u", USER, "/bin/test", "-w", path, check=False).returncode == 1)
            check("journal is private",
                  sudo("-u", USER, "/bin/test", "-r", BASE / "pending.json",
                       check=False).returncode == 1)
            proc.stdin.write("1\n")
            proc.stdin.flush()
            wait_for_state(dict(INITIAL, sleep=1))
            proc.communicate("x\n", timeout=10)
            check("lease, exclusivity, mode change and stop", proc.returncode == 0)
        finally:
            if proc.poll() is None:
                proc.stdin.close()
                proc.wait(timeout=15)
    wait_for_state(INITIAL)
    with subprocess.Popen(client("lease", "1", "90", "1"), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as proc:
        wait_for_state(dict(INITIAL, sleep=1))
        # Invalid input terminates the client without a stop message.
        proc.communicate("!\n", timeout=10)
        check("abrupt client exit", proc.returncode == 5)
        wait_for_state(INITIAL, timeout=6)
    with subprocess.Popen(client("lease", "1", "2", "1"), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as proc:
        wait_for_state(dict(INITIAL, sleep=1))
        wait_for_state(INITIAL)
        check("expired lease", proc.communicate("x\n", timeout=10)[0].startswith("ready"))
    with subprocess.Popen(client("lease", "1", "90", "1"), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as proc:
        wait_for_state(dict(INITIAL, sleep=1))
        wait_for_state(INITIAL, timeout=20)
        check("missed heartbeat releases the hold", proc.poll() is None)
        proc.communicate("x\n", timeout=10)
    with subprocess.Popen(client("lease", "3", "90", "3"), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as proc:
        wait_for_state(dict.fromkeys(INITIAL, 1))
        sudo(CTL, "kill", "SIGKILL", DOMAIN)
        wait_for_state(INITIAL)
        proc.communicate("x\n", timeout=15)
    expect(0, "status")
    check("daemon crash recovery", not (BASE / "pending.json").exists())


def journal_failures(folder):
    journal = BASE / "pending.json"
    fixture = folder / "journal"
    for kind, payload in (("truncated", "{"), ("wrong shape", "[]"),
                          ("unknown field", '{"unknown":0}'), ("out of range", '{"sleep":7}')):
        sudo(CTL, "bootout", DOMAIN)
        fixture.write_text(payload)
        install(fixture, journal, "600")
        sudo(CTL, "bootstrap", "system", PLIST)
        expect(23, "status")
        expect(23, "lease", "1", "60", "1")
        wait_for_state(INITIAL)
        check(f"{kind} journal preserved and session refused",
              sudo("/bin/cat", journal).stdout == payload)
        # Remove only the known dummy fixture, then let the recovery timer retry.
        sudo("/bin/rm", journal)
        deadline = time.monotonic() + 8
        while True:
            result = subprocess.run(client("status"), timeout=10).returncode
            if result == 0:
                break
            if result != 23 or time.monotonic() >= deadline:
                raise RuntimeError("Recovery remained blocked after fixture removal")
            time.sleep(0.25)


def manual_change(folder):
    fixture = folder / "manual"
    with subprocess.Popen(client("lease", "3", "60", "3"), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as proc:
        wait_for_state(dict.fromkeys(INITIAL, 1))
        fixture.write_text(json.dumps({"sleep": 1, "b.lowpowermode": 1, "c.powermode": 0}))
        install(fixture, BASE / "simulated.json", "600")
        proc.communicate("x\n", timeout=10)
        check("release after manual change", proc.returncode == 0)
    wait_for_state(INITIAL | {"c.powermode": 0})
    check("preserved manual setting", not (BASE / "pending.json").exists())
    install(folder / "initial", BASE / "simulated.json", "600")


def disconnected_profile(folder):
    # Disconnect a profile while in Low Power Mode. The missing profile
    # must stay journaled without blocking the higher-priority sleep restore.
    fixture = folder / "changed"
    with subprocess.Popen(client("lease", "3", "90", "3"), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as proc:
        wait_for_state(dict.fromkeys(INITIAL, 1))
        fixture.write_text(json.dumps({"sleep": 1, "c.powermode": 1}))
        install(fixture, BASE / "simulated.json", "600")
        proc.communicate("x\n", timeout=15)
        check("incomplete restoration reported", proc.returncode == 23)
    wait_for_state({"sleep": 0, "c.powermode": 2})
    expect(23, "status")
    fixture.write_text(json.dumps(INITIAL | {"b.lowpowermode": 1}))
    install(fixture, BASE / "simulated.json", "600")
    wait_for_state(INITIAL)
    expect(0, "status")
    check("retried disconnected profile", not (BASE / "pending.json").exists())


def production_status(folder):
    """Exercise the real wheel and installer, without requesting any power changes."""
    base = BASE.with_name("io.wakivo.power")
    job = PLIST.with_name("io.wakivo.power.plist")
    if base.exists() or job.exists():
        raise RuntimeError("Unexpected existing installation")
    kit = folder / "kit"
    subprocess.run(["uv", "build", "--wheel", "--out-dir", folder], check=True, timeout=90)
    wheel, = folder.glob("*.whl")
    subprocess.run(["uv", "run", "--no-project", "--isolated", "--with", str(wheel),
                    "--python", "3.13", "python", "-I", "-m", "wakivo.native", kit],
                   check=True, timeout=90)
    installer = kit / "install.sh"
    # A missing second file exercises cleanup after staging the first binary.
    (kit / "helper").rename(kit / "withheld")
    try:
        failed = sudo("/bin/sh", installer, "install", check=False)
        check("partial kit rolled back", failed.returncode != 0 and
              not base.exists() and not job.exists())
    finally:
        (kit / "withheld").rename(kit / "helper")
    sudo("/bin/sh", installer, "install")
    try:
        check("existing installation protected",
              sudo("/bin/sh", installer, "install", check=False).returncode != 0)
        subprocess.run([base / "client", "status"], check=True, timeout=20)
        check("production service rejects another account",
              sudo("-u", USER, base / "client", "status", check=False).returncode == 20)
        check("production service remained idle", not (base / "pending.json").exists())
    finally:
        sudo("/bin/sh", installer, "remove")
    check("wheel installer removed production job", not base.exists() and not job.exists()
          and sudo(CTL, "print", "system/io.wakivo.power", check=False).returncode != 0)


def main(folder):
    uid = pwd.getpwnam(USER).pw_uid
    check("non-root test account", uid > 0 and uid != os.getuid())
    if BASE.exists() or PLIST.exists():
        raise RuntimeError("Refusing to replace existing files")
    test = folder / "test"
    prod = folder / "prod"
    for path, flags in ((test, ["ci"]), (prod, []), (folder / "other", ["other"])):
        subprocess.run(["sh", "scripts/macos-trust/build.sh", path, *flags],
                       check=True, timeout=60)
    plist = folder / "job.plist"
    plist.write_bytes(plistlib.dumps({
        "Label": LABEL, "ProgramArguments": [str(BASE / "helper"), str(uid)],
        "StandardErrorPath": str(BASE / "trace"),
        "MachServices": {LABEL: True}, "KeepAlive": True, "ThrottleInterval": 2,
    }))
    state = folder / "initial"
    state.write_text(json.dumps(INITIAL))
    sudo("/bin/mkdir", "-p", BASE)
    try:
        for item in ("helper", "client"):
            install(test / item, BASE / item)
        install(test / "client", BASE / "copy")
        install(folder / "other" / "client", BASE / "different")
        install(state, BASE / "simulated.json", "600")
        install(plist, PLIST, "644")
        sudo(CTL, "bootstrap", "system", PLIST)
        check("system daemon has root-owned files",
              all(path.stat().st_uid == 0 and not path.stat().st_mode & 0o022
                  for path in (PLIST, BASE, BASE / "client", BASE / "helper")))
        try:
            exercise()
            journal_failures(folder)
            manual_change(folder)
            disconnected_profile(folder)
            for version in ("other", "test"):
                sudo(CTL, "bootout", DOMAIN)
                install(folder / version / "client", BASE / "client")
                sudo(CTL, "bootstrap", "system", PLIST)
                expect(0, "status")
                check(f"client upgrade or rollback to {version}", True)
        except Exception:
            info = sudo(CTL, "print", DOMAIN, check=False).stdout
            print(re.findall(r"(?:state|last exit code|runs|last terminating signal) = [a-zA-Z0-9 ]+", info)[:6])
            events = sudo("/bin/cat", BASE / "trace", check=False).stdout
            print(re.findall(r"^stage (starting|listening|peer|rejected|message|reply)$", events, re.M)[-20:])
            raise
    finally:
        sudo(CTL, "bootout", DOMAIN, check=False)
        check("daemon unloaded", sudo(CTL, "print", DOMAIN, check=False).returncode != 0)
        sudo("/bin/rm", "-f", PLIST)
        sudo("/bin/rm", "-rf", BASE)
        check("test files removed", not BASE.exists() and not PLIST.exists())


if __name__ == "__main__":
    if not (sys.platform == "darwin" and os.getuid() and
            os.getenv("GITHUB_ACTIONS") == "true" and
            os.getenv("RUNNER_ENVIRONMENT") == "github-hosted" and
            os.getenv("GITHUB_EVENT_NAME") in {"push", "workflow_dispatch"}):
        raise SystemExit("Requires a GitHub-hosted macOS validation job")
    with tempfile.TemporaryDirectory() as temp:
        main(Path(temp))
        production_status(Path(temp))
