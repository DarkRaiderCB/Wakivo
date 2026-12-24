"""The local suite never requests administrator rights or starts a service."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from wakivo.gui import helper
from wakivo.native import setup


def test_wheel_sources_are_pinned(tmp_path, monkeypatch):
    bootstrap, _ = setup.snapshot(tmp_path)
    assert bootstrap == Path("scripts/macos-trust/stage.sh").read_text()
    monkeypatch.setattr(setup, "SOURCE", tmp_path)
    (tmp_path / "install.sh").write_text("changed")
    with pytest.raises(setup.SetupError, match="verification"):
        setup.snapshot(tmp_path)


@pytest.mark.parametrize("state", [setup.PENDING, setup.BUSY, setup.UNKNOWN])
def test_unsafe_state_blocks_both_actions(state, monkeypatch):
    monkeypatch.setattr(setup.sys, "platform", "darwin")
    monkeypatch.setattr(setup.os, "getuid", lambda: 501, raising=False)
    monkeypatch.setattr(setup.os, "geteuid", lambda: 501, raising=False)
    monkeypatch.setattr(setup, "status", lambda: state)
    monkeypatch.setattr(setup, "authorize", lambda command: pytest.fail("authorization"))
    for action in ("install", "remove", "invalid"):
        with pytest.raises(setup.SetupError):
            setup.apply(action)


def test_auth_cancelled_and_untrusted_path_is_data(monkeypatch):
    def fake(args, **kwargs):
        assert args[:3] == ["/usr/bin/osascript", "-e", setup.AUTH]
        assert setup.shlex.split(args[3]) == command
        return SimpleNamespace(returncode=0, stdout="cancelled\n")
    command = ["/bin/sh", "-c", "echo test", "stage", "/tmp/a ' b; $x"]
    monkeypatch.setattr(setup.subprocess, "run", fake)
    with pytest.raises(setup.SetupError, match="cancelled"):
        setup.authorize(command)


@pytest.mark.parametrize("state,answers,active,expected", [
    (setup.ABSENT, [2, 1, 0], False, ["install"]),
    (setup.READY, [1, 2, 1, 0], False, ["remove"]),
    (setup.ABSENT, [2, 0], False, []),
    (setup.READY, [0], True, []),
    (setup.PENDING, [0], False, []),
    (setup.UNKNOWN, [0], False, []),
])
def test_only_explicit_confirmation_runs_setup(monkeypatch, state, answers, active, expected):
    actions = []
    monkeypatch.setattr(helper, "choose", lambda *args: answers.pop(0))
    monkeypatch.setattr(helper, "run", lambda operation, title: operation())
    monkeypatch.setattr(setup, "status", lambda: state)
    monkeypatch.setattr(setup, "apply", lambda action: actions.append(action) or setup.READY)
    helper.manage(lambda: active)
    assert not answers and actions == expected


@pytest.mark.parametrize("choice", [0, 1])
def test_tools_require_separate_confirmation(monkeypatch, choice):
    def unavailable(action):
        raise setup.ToolsRequired()
    calls = []
    answers = iter([2, 1, choice])
    monkeypatch.setattr(helper, "choose", lambda *args: next(answers))
    monkeypatch.setattr(helper, "run", lambda operation, title: operation())
    monkeypatch.setattr(setup, "status", lambda: setup.ABSENT)
    monkeypatch.setattr(setup, "apply", unavailable)
    monkeypatch.setattr(helper.subprocess, "run", lambda args, **kwargs: calls.append(args))
    helper.manage(lambda: False)
    assert calls == ([["/usr/bin/xcode-select", "--install"]] if choice else [])


def test_changed_installer_stops_before_admin_prompt(tmp_path, monkeypatch):
    def changed(kit, source, env):
        kit.mkdir()
        for name in ("client", "helper", "recover", "install.sh"):
            (kit / name).write_text("changed")
    from contextlib import nullcontext
    monkeypatch.setattr(setup.sys, "platform", "darwin")
    monkeypatch.setattr(setup.os, "getuid", lambda: 501, raising=False)
    monkeypatch.setattr(setup.os, "geteuid", lambda: 501, raising=False)
    monkeypatch.setattr(setup.tempfile, "TemporaryDirectory", lambda **kw: nullcontext(tmp_path))
    monkeypatch.setattr(setup, "status", lambda: setup.ABSENT)
    monkeypatch.setattr(setup, "tools_available", lambda: True)
    monkeypatch.setattr(setup, "build", changed)
    monkeypatch.setattr(setup, "authorize", lambda command: pytest.fail("authorization"))
    with pytest.raises(setup.SetupError, match="changed during"):
        setup.apply("install")


@pytest.mark.skipif(setup.sys.platform != "darwin", reason="native macOS confirmation")
def test_confirmation_hidden_before_session_wait(tmp_path):
    import subprocess
    probe = tmp_path / "confirmation"
    subprocess.run([
        "/usr/bin/clang", "-Wall", "-Werror", "-fobjc-arc", "-fblocks",
        "-framework", "AppKit", "-framework", "Security",
        "tests/confirm_session.m", "-o", probe,
    ], check=True, timeout=30)
    subprocess.run([probe], check=True, timeout=5)
