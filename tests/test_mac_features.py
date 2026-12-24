import pytest

from wakivo.gui.control import duration, newer
from wakivo.gui.policy import Policy, Reading, plan, reconcile


def test_custom_duration_and_versions():
    assert duration("1d 2h 3m") == 93780
    for value in ("0", "-1m", "nan", "9" * 500, "1 h 2"):
        with pytest.raises(ValueError):
            duration(value)
    assert newer("v0.10.0", "0.9.9")
    assert not newer("v0.9.9", "0.9.9")


def test_policy_boundaries():
    p = Policy(closed=True, eco_lid=True, eco_at=30, stop_at=10, thermal=True)
    assert plan(p, Reading(False, 30, 0), False) == ({"sleep"}, False, None)
    for sample in (Reading(True, 90, 0), Reading(False, 29, 0)):
        assert plan(p, sample, False)[0] == {"sleep", "eco"}
    assert plan(p, Reading(False, 10, 2), False)[:2] == ({"sleep","eco"}, True)
    assert plan(p, Reading(False, 50, 1), True)[1]
    assert not plan(p, Reading(False, 50, 0), True)[1]
    for sample in (Reading(False, 9, 0), Reading(False, 80, 3)):
        effects, _, reason = plan(p, sample, False)
        assert not effects and reason


def test_journal_precedes_change_and_survives_failed_restore(tmp_path):
    path = tmp_path / "journal"
    state = {"mute": False, "screen": 0.6}
    def write(key, value):
        assert path.exists()
        if value == 0.6:
            raise OSError()
        state[key] = value
    assert not reconcile(path, {"mute": True, "screen": 0}, state.get, write)
    assert state == {"mute": True, "screen": 0}
    assert reconcile(path, {}, state.get, write)
    assert not state["mute"]
    assert not reconcile(path, {}, state.get, state.__setitem__)
    assert state["screen"] == 0.6 and not path.exists()


def test_corrupt_journal_preserved(tmp_path):
    path = tmp_path / "journal"
    path.write_text("{")
    with pytest.raises(ValueError):
        reconcile(path, {}, None, None)
    assert path.read_text() == "{"


def test_protected_apps_and_independent_profiles(monkeypatch):
    from wakivo.gui import mac
    monkeypatch.setattr(mac, "apps", lambda: [("app:1", "a"), ("app:2", "b")])
    monkeypatch.setattr(mac, "output", lambda *args:
        "Battery Power:\n lowpowermode 0\nAC Power:\n powermode 2")
    assert mac.profiles() == {"b.lowpowermode": 0, "c.powermode": 2}
    assert mac.targets({"freeze", "eco"}, Policy(freeze="a, b", protect="a")) == {
        "app:2": True
    }


def test_denied_write_never_marks_a_change_as_restored(tmp_path):
    path = tmp_path / "pending"
    assert reconcile(path, {"sleep": 1}, lambda k: 0, lambda k,v: None)
    assert not reconcile(path, {}, lambda k: 0, lambda k,v: pytest.fail())
    assert not path.exists()


def test_no_change_if_journal_unwritable(tmp_path, monkeypatch):
    from wakivo.gui import policy
    def fail(*args):
        raise OSError()
    monkeypatch.setattr(policy, "save", fail)
    assert reconcile(tmp_path / "journal", {"mute": True}, lambda k: False,
                     lambda k,v: pytest.fail())


def test_monitor_restores_after_crash(tmp_path, monkeypatch):
    pytest.importorskip("fcntl")
    from wakivo.gui import recovery as r
    from types import SimpleNamespace

    events = []
    monkeypatch.setattr(r.mac, "sleep_if_closed", lambda: events.append("sleep"))
    monkeypatch.setattr(r.mac, "targets", lambda e,p: {"sleep": 1, "mute:test": True})
    state = {"sleep": 0, "mute:test": False}
    def setting(key, value=None):
        if value is None:
            return state[key]
        assert events[0] == "installed"
        state[key] = value
    monkeypatch.setattr(r, "ROOT", tmp_path)
    monkeypatch.setattr(r, "JOURNAL", tmp_path / "pending")
    monkeypatch.setattr(r, "install_agent", lambda: events.append("installed"))
    monkeypatch.setattr(r.mac, "setting", setting)
    monkeypatch.setattr(r.mac, "sample", lambda p: Reading(True, 70, 0))
    monitor = r.Monitor(SimpleNamespace(_is_active=lambda: True, _refresh=lambda: None))
    monitor.step(Policy(mute=True), True)
    assert state == {"sleep": 1, "mute:test": True}
    r.recover()
    assert state["sleep"] == 1
    monitor.handle.close()
    r.recover()
    assert state == {"sleep": 0, "mute:test": False}
    assert not r.JOURNAL.exists()
    assert events == ["installed", "sleep"]


def test_unconfirmed_pause_requires_inspection(tmp_path):
    from wakivo.gui.policy import save
    journal = tmp_path / "pending"
    save(journal, {"app:123": [False, None]})
    assert reconcile(journal, {}, lambda k: True, lambda *args: pytest.fail())
    assert journal.exists()
    assert not reconcile(journal, {}, lambda k: False, lambda *args: pytest.fail())


def test_reopen_restores_only_our_apps(tmp_path):
    journal = tmp_path / "pending"
    state = {"app:1": True, "app:2": False}
    assert not reconcile(journal, dict.fromkeys(state, True), state.get, state.__setitem__)
    assert all(state.values())
    assert not reconcile(journal, {}, state.get, state.__setitem__)
    assert state == {"app:1": True, "app:2": False}


def test_release_check_handles_newer_and_offline(monkeypatch):
    from io import BytesIO
    from wakivo.gui import control

    monkeypatch.setattr(control, "__version__", "1.0.2")
    def published(url, timeout):
        assert url == "https://pypi.org/pypi/wakivo/json"
        assert timeout == 8
        return BytesIO(b'{"info":{"version":"1.0.10"}}')

    monkeypatch.setattr(control, "urlopen", published)
    assert "1.0.10 is available on PyPI" in control.release_message()
    for installed in ("1.0.10", "1.1.0"):
        monkeypatch.setattr(control, "__version__", installed)
        assert "up to date" in control.release_message()

    for payload in (b"invalid", b"{}", b'{"info":{"version":null}}'):
        monkeypatch.setattr(control, "urlopen", lambda *a, **kw: BytesIO(payload))
        assert "Could not compare" in control.release_message()

    def offline(*args, **kwargs):
        raise TimeoutError()

    monkeypatch.setattr(control, "urlopen", offline)
    assert "Could not reach PyPI" in control.release_message()


def test_heat_and_battery_stop_before_mutations(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from wakivo.gui import recovery as r
    stopped = []
    monkeypatch.setattr(r, "JOURNAL", tmp_path / "journal")
    monitor = r.Monitor(SimpleNamespace(
        _controller=SimpleNamespace(stop=lambda: stopped.append("stop")),
        warn=stopped.append,
    ))
    for reading in (Reading(True, 50, 3), Reading(True, 4, 1)):
        monkeypatch.setattr(r.mac, "sample", lambda p: reading)
        monitor.step(Policy(closed=True, stop_at=5, thermal=True), True)
    assert stopped == ["stop", "Critical temperature", "stop", "Low battery"]


def test_confirmed_restore_respects_manual_changes(tmp_path):
    path = tmp_path / "pending"
    state = {"screen": 0.7}
    assert not reconcile(path, {"screen": 0}, state.get, state.__setitem__)
    state["screen"] = 0.3
    assert not reconcile(path, {}, state.get, state.__setitem__)
    assert state["screen"] == 0.3


@pytest.mark.parametrize("results, success", [
    ([113, 0, 0, 0, 113, 0], True),   # unloaded and confirmed absent
    ([113, 0, 113, 0], True),          # already unloaded
    ([113, 0, 0, 1], False),          # bootout refused
    ([113, 0, 0, 0, 0], False),       # job still loaded
    ([113, 0, 0, 0, 5], False),       # print error, not "missing"
    ([113, 0, 0, 0, 113, 1], False),  # domain vanished
])
def test_uninstall_verifies_agent_removal(tmp_path, monkeypatch, results, success):
    import subprocess
    from wakivo.gui import recovery as r
    agent = tmp_path / "agent.plist"
    agent.write_bytes(b"preserve")
    monkeypatch.setattr(r, "AGENT", agent)
    monkeypatch.setattr(r, "JOURNAL", tmp_path / "pending")
    monkeypatch.setattr(r.os, "getuid", lambda: 501, raising=False)
    codes = iter(results)
    monkeypatch.setattr(r.subprocess, "run", lambda args, **kwargs:
                        subprocess.CompletedProcess(args, next(codes)))
    if success:
        r.remove_agent()
        assert not agent.exists()
    else:
        with pytest.raises(OSError):
            r.remove_agent()
        assert agent.read_bytes() == b"preserve"
    assert list(codes) == []


def test_agent_bootstrap_in_isolated_home(tmp_path, monkeypatch):
    import os
    import plistlib
    import subprocess
    import sys
    from wakivo.gui import recovery as r

    if sys.platform != "darwin":
        pytest.skip("macOS agent")
    agent = tmp_path / "agent.plist"
    calls = []
    with monkeypatch.context() as m:
        m.setattr(r, "AGENT", agent)
        m.setattr(r.mac, "output", lambda *args: calls.append(args))
        m.setattr(r.subprocess, "run", lambda *args, **kwargs:
                  subprocess.CompletedProcess(args, 1))
        r.install_agent()
    assert calls == [("/bin/launchctl", "bootstrap", f"gui/{os.getuid()}", str(agent))]
    job = plistlib.loads(agent.read_bytes())
    assert job["StartInterval"] == 60
    result = subprocess.run(job["ProgramArguments"], env={"HOME": str(tmp_path)},
                            cwd=tmp_path, timeout=10)
    assert result.returncode == 0


def test_lid_cycle_locks_once_and_restores_devices(tmp_path, monkeypatch):
    pytest.importorskip("fcntl")
    from types import SimpleNamespace
    from wakivo.gui import recovery as r

    state = {"screen:1": 0.8, "keys:2": 0.4, "mute:test": False}
    locks = []
    def setting(key, value=None):
        assert not key.startswith(("screen:", "keys:"))
        if value is None:
            return state[key]
        state[key] = value
    def targets(effects, p):
        return {"mute:test": True} if "mute" in effects else {}
    readings = iter([False, True, True, False])
    monkeypatch.setattr(r, "ROOT", tmp_path)
    monkeypatch.setattr(r, "JOURNAL", tmp_path / "pending")
    monkeypatch.setattr(r, "install_agent", lambda: None)
    monkeypatch.setattr(r.mac, "setting", setting)
    monkeypatch.setattr(r.mac, "targets", targets)
    monkeypatch.setattr(r.mac, "private", lambda _: SimpleNamespace(
        SACLockScreenImmediate=lambda: locks.append(True) or 0))
    monkeypatch.setattr(r.mac, "sample", lambda p: Reading(next(readings), 95, 0))
    monitor = r.Monitor(SimpleNamespace(_is_active=lambda: True, _refresh=lambda: None))
    p = Policy.from_saved({"mute": True, "dark": True, "lock": True})
    assert "dark" not in vars(p)
    assert plan(p, Reading(True, 95, 0), False)[0] == {"lock", "mute"}
    monitor.step(p, True)
    state["screen:1"] = 0.2
    monitor.step(p, True)
    monitor.step(p, True)
    assert locks == [True]
    assert state == {"screen:1": 0.2, "keys:2": 0.4, "mute:test": True}
    monitor.step(p, True)
    assert state == {"screen:1": 0.2, "keys:2": 0.4, "mute:test": False}
    monitor.restore()


@pytest.mark.parametrize("current,expected", [(0, 0.8), (0.3, 0.3)])
def test_legacy_brightness_recovery_respects_later_adjustments(tmp_path, current, expected):
    from wakivo.gui.policy import save

    journal = tmp_path / "pending.json"
    save(journal, {"screen:1": [0.8, 0], "keys:2": [0.4, 0]})
    levels = {"screen:1": current, "keys:2": current}
    assert not reconcile(journal, {}, levels.__getitem__, levels.__setitem__)
    assert levels == {"screen:1": expected, "keys:2": current or 0.4}
    assert not journal.exists()
