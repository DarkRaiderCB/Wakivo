"""Unprivileged bridge to the separately installed native confirmation client."""
import math
import select
import subprocess
import time

CLIENT = "/Library/PrivilegedHelperTools/io.wakivo.power/client"


class SessionChanged(Exception):
    """A newer menu session replaced this request during native approval."""


class ApprovalCancelled(Exception):
    """The user cancelled before the native client requested a lease."""


class ClientStartFailed(OSError):
    """The native client exited before acknowledging the session."""


class RecoveryPending(OSError):
    """The helper has not confirmed restoration or the final sleep request."""


def scope(policy):
    eco = policy.closed or policy.thermal or policy.eco_at or policy.eco_lid
    return int(policy.closed) | (2 if eco else 0)


class Lease:
    def __init__(self):
        self.child = None
        self.allowed = 0
        self.generation = None

    def _ready(self, active, timeout, *, initial=False):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not active():
                raise SessionChanged()
            if select.select([self.child.stdout], [], [], 0.25)[0]:
                reply = self.child.stdout.readline(7)
                if reply == b"ready\n":
                    return
                # Exit 4 is reserved for Cancel before the first XPC request.
                if initial and not reply:
                    result = self.child.wait(timeout=2)
                    self.child.stdin.close()
                    self.child.stdout.close()
                    self.child = None
                    if not active():
                        raise SessionChanged()
                    if result == 4:
                        raise ApprovalCancelled()
                    if result == 23:
                        raise RecoveryPending("Helper could not confirm restoration")
                    raise ClientStartFailed(f"Power request denied or interrupted (exit {result})")
                break
        raise OSError("Power request denied, expired or interrupted")

    def update(self, policy, effects, controller):
        permitted = scope(policy)
        status = controller.status()
        if self.child and (permitted != self.allowed or status.generation != self.generation):
            self.close()
            status = controller.status()
        if not permitted:
            return
        mode = int("sleep" in effects) | (2 if "eco" in effects else 0)
        if mode & ~permitted:
            raise ValueError("Unapproved mode")
        if not status.active:
            self.close()
            return

        def current():
            latest = controller.status()
            if latest.active and latest.generation != self.generation:
                raise SessionChanged()
            return latest.active

        if not self.child:
            limit = policy.approval_hours * 3600
            duration = limit if status.remaining is None else max(1, min(math.ceil(status.remaining), limit))
            self.generation = status.generation
            self.child = subprocess.Popen(
                [CLIENT, "lease", str(permitted), str(duration), str(mode)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                bufsize=0, env={"PATH": "/usr/bin:/bin"},
            )
            self.allowed = permitted
            try:
                self._ready(current, 60, initial=True)
            except SessionChanged:
                # Dismiss an obsolete consent prompt. XPC disconnect also
                # releases a grant that raced with cancellation.
                if not self.child:
                    raise
                child, self.child = self.child, None
                child.kill()
                child.communicate(timeout=5)
                raise
        else:
            self.child.stdin.write(f"{mode}\n".encode())
            self._ready(current, 30)
        if not current():
            raise SessionChanged()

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
            if result == 23:
                raise RecoveryPending("Power restoration or sleep request unconfirmed")
            if result != 0:
                raise OSError("Power restoration unconfirmed")
            # Older installed clients close stdout without a release marker.
            # One heartbeat reply may be unread if the session changed mid-refresh.
            return child.stdout.read(32).endswith(b"native-release\n")
        finally:
            child.stdout.close()
