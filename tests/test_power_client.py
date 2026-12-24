import io
from types import SimpleNamespace
import subprocess
import pytest

from wakivo.gui import power
from wakivo.gui.policy import Policy

ACTIVE = SimpleNamespace(status=lambda: SimpleNamespace(active=True, remaining=100000, generation=1))


class Child:
    def __init__(self, data=b"ready\nready\n"):
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO(data)
        self.killed = False

    def wait(self, timeout):
        return 0

    def kill(self):
        self.killed = True

    def communicate(self, timeout):
        self.stdin.close()
        self.stdout.close()


def test_same_policy_new_timer_requires_new_consent(monkeypatch):
    children = []
    def start(args, **kwargs):
        children.append((args, Child(b"ready\nnative-release\n")))
        return children[-1][1]
    monkeypatch.setattr(power.subprocess, "Popen", start)
    monkeypatch.setattr(power.select, "select", lambda streams, *a: (streams, [], []))
    lease = power.Lease()
    status = SimpleNamespace(active=True, remaining=20, generation=1)
    controller = SimpleNamespace(status=lambda: status)
    lease.update(Policy(closed=True), {"sleep"}, controller)
    status.generation, status.remaining = 2, 120
    lease.update(Policy(closed=True), {"sleep"}, controller)
    assert [args[3] for args, _ in children] == ["20", "120"]
    assert children[0][1].stdin.closed
    assert lease.close()


def test_pending_consent_cannot_carry_over(monkeypatch):
    child = Child()
    status = SimpleNamespace(active=True, remaining=20, generation=1)
    def start(*args, **kwargs):
        status.generation += 1
        return child
    monkeypatch.setattr(power.subprocess, "Popen", start)
    lease = power.Lease()
    with pytest.raises(power.SessionChanged):
        lease.update(Policy(closed=True), {"sleep"}, SimpleNamespace(status=lambda: status))
    assert child.killed and lease.child is None


def test_failed_native_release_is_not_success():
    lease = power.Lease()
    lease.child = Child()
    lease.child.wait = lambda timeout: 23
    with pytest.raises(power.RecoveryPending):
        lease.close()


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


@pytest.mark.parametrize("marker, expected", [
    (b"native-release\n", []), (b"ready\nnative-release\n", []), (b"", ["sleep"])
])
def test_single_sleep_decision_for_new_and_legacy_helpers(marker, expected, monkeypatch):
    from wakivo.gui import recovery
    monitor = recovery.Monitor(SimpleNamespace(_is_active=lambda: False))
    monkeypatch.setattr(monitor, "restore_user_settings", lambda: None)
    monitor.owned_sleep = True
    monitor.lease.child = Child(marker)
    calls = []
    monkeypatch.setattr(recovery.mac, "setting", lambda key: 0)
    monkeypatch.setattr(recovery.mac, "sleep_if_closed", lambda: calls.append("sleep"))
    monitor.restore()
    monitor.restore()
    assert calls == expected


def test_cancel_then_retry_without_recovery_delay(monkeypatch):
    from wakivo.gui import recovery
    cancelled = Child(b"")
    cancelled.wait = lambda timeout: 4
    children = iter([cancelled, Child()])
    monkeypatch.setattr(power.subprocess, "Popen", lambda *a, **kw: next(children))
    monkeypatch.setattr(power.select, "select", lambda streams, *a: (streams, [], []))
    events = []
    controller = SimpleNamespace(status=ACTIVE.status, stop=lambda: events.append("stop"))
    monitor = recovery.Monitor(SimpleNamespace(_controller=controller))
    monkeypatch.setattr(recovery.mac, "sample", lambda p: None)
    monkeypatch.setattr(recovery, "plan", lambda *a: (set(), False, None))
    monkeypatch.setattr(monitor, "restore_user_settings", lambda: events.append("restore"))
    policy = Policy(thermal=True)
    monitor.step(policy, True)
    assert events == ["stop", "restore"] and monitor.retry == 0
    assert cancelled.stdout.closed and cancelled.stdin.closed and monitor.lease.child is None
    monitor.lease.update(policy, set(), controller)
    monitor.lease.close()


@pytest.mark.parametrize("hours,remaining,expected", [
    (1, None, 3600), (4, None, 14400), (8, None, 28800), (12, None, 43200),
    (12, 90, 90), (8, 40000, 28800),
])
def test_configurable_approval(hours, remaining, expected, monkeypatch):
    calls = []
    def start(args, **kwargs):
        calls.append(args)
        return Child()
    monkeypatch.setattr(power.subprocess, "Popen", start)
    monkeypatch.setattr(power.select, "select", lambda streams, *a: (streams, [], []))
    controller = SimpleNamespace(status=lambda: SimpleNamespace(
        active=True, remaining=remaining, generation=1))
    lease = power.Lease()
    lease.update(Policy(approval_hours=hours), set(), controller)
    assert not calls
    lease.update(Policy(closed=True, approval_hours=hours), {"sleep"}, controller)
    assert calls == [[power.CLIENT, "lease", "3", str(expected), "1"]]
    lease.close()


@pytest.mark.parametrize("invalid", [0, -1, 13, True, 4.5, "12"])
def test_approval_requires_whole_hours(invalid):
    with pytest.raises(ValueError, match="1 to 12"):
        Policy(approval_hours=invalid)


@pytest.mark.parametrize("code, expected", [(12, power.ClientStartFailed), (23, power.RecoveryPending)])
def test_early_exit_is_not_reinterpreted_as_release_failure(monkeypatch, code, expected):
    child = Child(b"")
    child.wait = lambda timeout: code
    monkeypatch.setattr(power.subprocess, "Popen", lambda *a, **kw: child)
    monkeypatch.setattr(power.select, "select", lambda streams, *a: (streams, [], []))
    lease = power.Lease()
    with pytest.raises(expected) as caught:
        lease.update(Policy(closed=True), {"sleep"}, ACTIVE)
    if code == 12:
        assert "exit 12" in str(caught.value)
    assert lease.child is None and child.stdin.closed and child.stdout.closed
    lease.close()
