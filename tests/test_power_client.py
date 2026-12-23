import io
from types import SimpleNamespace
import subprocess
import pytest

from wakivo.gui import power
from wakivo.gui.policy import Policy

ACTIVE = SimpleNamespace(status=lambda: SimpleNamespace(active=True, remaining=100000))


class Child:
    def __init__(self, data=b"ready\nready\n"):
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO(data)
        self.killed = False

    def wait(self, timeout):
        return 0

    def kill(self):
        self.killed = True


def test_native_consent_scope_and_heartbeat(monkeypatch):
    calls = []
    child = Child()
    def start(args, **kwargs):
        calls.append(args)
        return child
    monkeypatch.setattr(power.subprocess, "Popen", start)
    monkeypatch.setattr(power.select, "select", lambda streams, *a: (streams, [], []))
    lease = power.Lease()
    lease.update(Policy(), set(), ACTIVE)
    assert not calls
    lease.update(Policy(closed=True), {"sleep"}, ACTIVE)
    lease.update(Policy(closed=True), {"sleep", "eco"}, ACTIVE)
    assert calls == [[power.CLIENT, "lease", "3", "14400", "1"]]
    assert child.stdin.getvalue() == b"3\n"
    lease.close()
    assert child.stdin.closed and child.stdout.closed


def test_denied_client_has_no_password_fallback(monkeypatch):
    child = Child(b"")
    monkeypatch.setattr(power.subprocess, "Popen", lambda *a, **kw: child)
    monkeypatch.setattr(power.select, "select", lambda streams, *a: (streams, [], []))
    lease = power.Lease()
    with pytest.raises(OSError, match="denied"):
        lease.update(Policy(thermal=True), {"eco"}, ACTIVE)
    lease.close()


def test_refuse_unapproved_operation():
    with pytest.raises(ValueError):
        power.Lease().update(Policy(thermal=True), {"sleep"}, ACTIVE)


def test_stalled_client_is_reaped():
    child = Child()
    def wait(timeout):
        if not child.killed:
            raise subprocess.TimeoutExpired("client", timeout)
        return 1
    child.wait = wait
    lease = power.Lease()
    lease.child = child
    with pytest.raises(OSError):
        lease.close()
    assert child.killed and lease.child is None
