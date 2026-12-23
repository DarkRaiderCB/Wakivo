import subprocess
from types import SimpleNamespace

import pytest

from wakivo.gui import mac, power, recovery
from wakivo.gui.policy import Policy, Reading, plan, reconcile, save


def test_closed_defaults_and_unreadable_battery():
    p = Policy(closed=True)
    assert plan(p, Reading(False, 39, 0), False)[0] == {"sleep", "eco"}
    assert plan(p, Reading(False, 9, 0), False)[2]
    assert plan(p, Reading(False, 90, 3), False)[2]
    assert plan(p, Reading(False, 90, 2), False)[1]
    assert not plan(Policy(), Reading(True, 5, 3), False)[0]


def test_docked_and_unknown_display_do_not_trigger_actions():
    p = Policy(mute=True, lock=True)
    for docked in (True, None):
        assert not plan(p, Reading(True, 80, 0, docked), False)[0]


def test_lock_failure_is_visible(monkeypatch):
    monkeypatch.setattr(mac, "private", lambda _: SimpleNamespace(SACLockScreenImmediate=lambda: 1))
    with pytest.raises(OSError):
        mac.lock_screen()


@pytest.mark.parametrize("lid,docked,expected", [
    (False, False, False), (True, True, False), (True, None, False), (True, False, True),
])
def test_recheck_before_sleep(lid, docked, expected, monkeypatch):
    calls = []
    monkeypatch.setattr(mac, "sample", lambda p: Reading(lid, 75, 0, docked))
    monkeypatch.setattr(mac, "output", lambda *args: calls.append(args))
    mac.sleep_if_closed()
    assert calls == ([("/usr/bin/pmset", "sleepnow")] if expected else [])


def test_after_failed_authorization_do_not_request_sleep(tmp_path, monkeypatch):
    pytest.importorskip("fcntl")
    monkeypatch.setattr(recovery, "ROOT", tmp_path)
    monkeypatch.setattr(recovery, "JOURNAL", tmp_path / "journal")
    monkeypatch.setattr(mac, "setting", lambda k: 0)
    monkeypatch.setattr(mac, "sleep_if_closed", lambda: pytest.fail("never acquired"))
    save(recovery.JOURNAL, {"sleep": [0, 1]})
    with recovery.acquire() as handle:
        recovery.restore_pending(handle, lambda: False)
    assert not recovery.JOURNAL.exists()


def test_device_change_never_unmutes_new_output(tmp_path, monkeypatch):
    state = {"mute:headphones": False, "mute:speakers": True}
    path = tmp_path / "journal"
    monkeypatch.setattr(mac.audio, "writable_output", lambda: "headphones")
    desired = mac.targets({"mute"}, Policy(mute=True))
    assert not reconcile(path, desired, state.__getitem__, state.__setitem__)
    assert state.pop("mute:headphones")
    assert reconcile(path, {}, state.__getitem__, state.__setitem__)
    assert path.exists() and state["mute:speakers"]
    state["mute:headphones"] = True
    assert not reconcile(path, {}, state.__getitem__, state.__setitem__)
    assert state == {"mute:headphones": False, "mute:speakers": True}


def test_reused_pid_protected_apps_and_preexisting_stops(monkeypatch):
    monkeypatch.setattr(mac, "apps", lambda: [
        ("app:123:42:new:demo", "demo"),
        ("app:124:45:new:docker", "com.docker.docker"),
        ("app:125:47:new:ide", "com.jetbrains.idea"),
    ])
    monkeypatch.setattr(mac.os, "kill", lambda *a: pytest.fail("unexpected signal"))
    assert not mac.process("app:123:42:old:demo", False)
    p = Policy(freeze="demo,com.docker.docker,com.jetbrains.idea")
    assert mac.targets({"freeze"}, p) == {"app:123:42:new:demo": True}


def test_power_on_ac_does_not_use_charge_floors():
    assert plan(Policy(closed=True), Reading(False, 2, 0, False, False), False) == (
        {"sleep"}, False, None)


def test_unreadable_battery_fails_closed(monkeypatch):
    monkeypatch.setattr(mac, "output", lambda *a: "Now drawing from 'Battery Power'")
    pytest.importorskip("Foundation")
    with pytest.raises(ValueError, match="Battery unavailable"):
        mac.sample(Policy(closed=True))


def test_lid_event_callback_wakes_worker():
    import threading
    from wakivo.gui.lid import Observer
    changed = threading.Event()
    observer = Observer(changed)
    observer.callback(None, 0, 0, None)
    assert changed.is_set()
