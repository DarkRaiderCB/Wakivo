"""Unprivileged bridge to the separately installed native confirmation client."""
import math
import select
import subprocess
import time

CLIENT = "/Library/PrivilegedHelperTools/io.wakivo.power/client"
MAX_SECONDS = 4 * 3600


def scope(policy):
    eco = policy.closed or policy.thermal or policy.eco_at or policy.eco_lid
    return int(policy.closed) | (2 if eco else 0)


class Lease:
    def __init__(self):
        self.child = None
        self.allowed = 0

    def _ready(self, active, timeout):
        deadline = time.monotonic() + timeout
        while active() and time.monotonic() < deadline:
            if select.select([self.child.stdout], [], [], 0.25)[0]:
                if self.child.stdout.readline(7) == b"ready\n":
                    return
                break
        raise OSError("Power request denied, expired or interrupted")

    def update(self, policy, effects, controller):
        permitted = scope(policy)
        if self.child and permitted != self.allowed:
            self.close()
        if not permitted:
            return
        mode = int("sleep" in effects) | (2 if "eco" in effects else 0)
        if mode & ~permitted:
            raise ValueError("Unapproved mode")
        status = controller.status()
        if not status.active:
            self.close()
            return
        if not self.child:
            duration = MAX_SECONDS if status.remaining is None else math.ceil(status.remaining)
            duration = max(1, min(duration, MAX_SECONDS))
            self.child = subprocess.Popen(
                [CLIENT, "lease", str(permitted), str(duration), str(mode)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                bufsize=0, env={"PATH": "/usr/bin:/bin"},
            )
            self.allowed = permitted
            self._ready(lambda: controller.status().active, 60)
        else:
            self.child.stdin.write(f"{mode}\n".encode())
            self._ready(lambda: controller.status().active, 30)

    def close(self):
        child, self.child = self.child, None
        if not child:
            return
        try:
            child.stdin.close()
            try:
                result = child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
                raise OSError("Client did not acknowledge release") from None
            if result != 0:
                raise OSError("Power restoration unconfirmed")
            # Older installed clients close stdout without a release marker.
            return child.stdout.readline(16) == b"native-release\n"
        finally:
            child.stdout.close()
