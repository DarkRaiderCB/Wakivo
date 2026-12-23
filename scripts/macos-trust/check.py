"""Run with uv run --no-project scripts/macos-trust/check.py on a logged-in Mac."""
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path


def run(*args, timeout=12, check=True):
    return subprocess.run(args, capture_output=True, timeout=timeout, text=True, check=check)


def pin(executable):
    details = run("/usr/bin/codesign", "-dvvv", executable).stderr
    digest = re.search(r"^CDHash=([a-f0-9]{40})$", details, re.MULTILINE)
    if not digest:
        raise RuntimeError("No CDHash")
    return 'cdhash H"' + digest[1] + '"'


def build(folder, label, *, listener=False):
    binary = folder / label
    source = Path(__file__).with_name("ping.c")
    flag = "-DLISTENER" if listener else f'-DBUILD_LABEL="{label}"'
    run("/usr/bin/clang", "-Wall", "-Werror", "-fblocks", flag, source, "-o", binary)
    identifier = "io.wakivo.test." + ("helper" if listener else "client")
    run("/usr/bin/codesign", "-f", "-s", "-", "--options", "runtime",
        "--identifier", identifier, binary)
    run("/usr/bin/codesign", "--verify", "--strict", binary)
    return binary


def probe(folder, helper, requirement, cases):
    name = "io.wakivo.test." + uuid.uuid4().hex
    domain = f"gui/{os.getuid()}"
    job = folder / (name + ".plist")
    job.write_bytes(plistlib.dumps({
        "Label": name,
        "ProgramArguments": [str(helper), name, requirement],
        "MachServices": {name: True},
    }))
    ctl = "/bin/launchctl"
    run(ctl, "bootstrap", domain, job)
    try:
        for client, expected, helper_pin in cases:
            result = run(client, name, helper_pin, timeout=5, check=False)
            print(f"{client.name}, helper pin {'correct' if helper_pin == pin(helper) else 'wrong'}: exit {result.returncode}", flush=True)
            if result.returncode not in expected:
                raise RuntimeError("Unexpected XPC response")
    finally:
        run(ctl, "bootout", domain + "/" + name)
        if run(ctl, "print", domain + "/" + name, check=False).returncode == 0:
            raise RuntimeError("Test job still registered")
        print("Job removed", flush=True)


def main(folder):
    if sys.platform != "darwin" or os.geteuid() == 0:
        raise SystemExit("Run as an ordinary macOS user")
    helper = build(folder, "listener", listener=True)
    approved = build(folder, "approved")
    other = build(folder, "different")
    copied = folder / "copy"
    shutil.copy2(approved, copied)
    if pin(approved) == pin(other) or pin(approved) != pin(copied):
        raise RuntimeError("Invalid test fixtures")
    server = pin(helper)
    print("Identifier only")
    probe(folder, helper, 'identifier "io.wakivo.test.client"', [
        (approved, {0}, server), (other, {0}, server)])
    print("Exact build")
    probe(folder, helper, pin(approved), [
        (approved, {0}, server), (other, {10, 11, 12}, server),
        (copied, {0}, server), (approved, {10}, pin(other)), (approved, {0}, server)])
    print("Updated pin")
    probe(folder, helper, pin(other), [
        (other, {0}, server), (approved, {10, 11, 12}, server), (other, {0}, server)])


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="wakivo-peer-") as temp:
        main(Path(temp))
