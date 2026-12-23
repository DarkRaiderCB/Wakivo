"""Run with the built wheel on disposable macOS CI. Only replace the admin prompt."""
import os
import shlex
import subprocess
import sys

from wakivo.native import setup


def admin(command):
    # CI has no interactive authorization session. Execute the same quoted
    # shell command as do shell script, and check that the AppleScript compiles.
    subprocess.run(["/usr/bin/sudo", "-n", "/bin/sh", "-c", shlex.join(command)],
                   timeout=60, check=True, capture_output=True)


def main():
    if not (sys.platform == "darwin" and os.getuid() and
            os.getenv("GITHUB_ACTIONS") == "true" and
            os.getenv("RUNNER_ENVIRONMENT") == "github-hosted" and
            os.getenv("GITHUB_EVENT_NAME") in {"push", "workflow_dispatch"}):
        raise SystemExit("Requires a GitHub-hosted macOS validation job")
    subprocess.run(["/usr/bin/osascript", "-e",
                    "on run\nreturn 1\nend run\n" +
                    setup.AUTH.replace("on run argv", "on validate(argv)").replace(
                        "end run", "end validate")], check=True, timeout=15)
    setup.authorize = admin
    assert setup.status() == setup.ABSENT
    for cycle in ("install", "reinstall"):
        assert setup.apply("install") == setup.READY
        try:
            try:
                setup.apply("install")
            except setup.SetupError:
                pass
            else:
                raise AssertionError("Existing helper replaced")
            assert setup.status() == setup.READY
        finally:
            assert setup.apply("remove") == setup.ABSENT
        print("GUI helper", cycle, "and removal verified")


if __name__ == "__main__":
    main()
