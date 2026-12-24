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


@pytest.mark.skipif(setup.sys.platform != "darwin", reason="requires macOS WindowServer")
def test_confirmation_leaves_screen_during_live_session(tmp_path):
    import select
    import subprocess
    import time

    quartz = pytest.importorskip("Quartz")
    session = quartz.CGSessionCopyCurrentDictionary() or {}
    print("Window session", "console", bool(session.get(quartz.kCGSessionOnConsoleKey)),
          "locked", bool(session.get("CGSSessionScreenIsLocked")))
    from .gui_helpers import build_confirmation_probe
    probe = build_confirmation_probe(tmp_path)
    with subprocess.Popen([probe], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          bufsize=0) as child:
        def visible():
            windows = quartz.CGWindowListCopyWindowInfo(quartz.kCGWindowListOptionOnScreenOnly, 0)
            assert windows
            return any(w["kCGWindowOwnerPID"] == child.pid and w["kCGWindowBounds"]["Width"] > 100
                       for w in windows)

        def expect(line):
            assert select.select([child.stdout], [], [], 5)[0]
            assert child.stdout.readline() == line

        try:
            deadline = time.monotonic() + 60
            sampled = False
            while not visible():
                assert child.poll() is None and time.monotonic() < deadline
                if not sampled and time.monotonic() > deadline - 50:
                    sampled = True
                    trace = subprocess.run(["/usr/bin/sample", str(child.pid), "1", "50", "-file", "/dev/stdout"],
                                           capture_output=True, timeout=8)
                    for marker in (b"NSAlert", b"NSApplication", b"activateIgnoringOtherApps",
                                   b"NSImage", b"NSFont", b"NSWindow", b"NSXPCConnection",
                                   b"dispatch_semaphore_wait", b"NSWorkspace", b"NSButton",
                                   b"_LS", b"IconServices", b"NSRunningApplication", b"NSView",
                                   b"CFRunLoopRun", b"runModal", b"NSAppearance", b"CGS",
                                   b"CoreUI", b"HIToolbox", b"LaunchServices"):
                        if marker in trace.stdout:
                            print("probe stack", marker.decode())
                time.sleep(0.03)
            expect(b"ready\n")
            deadline = time.monotonic() + 1
            while visible() and time.monotonic() < deadline:
                time.sleep(0.03)
            for mode in (1, 2, 3):
                time.sleep(0.25)
                assert child.poll() is None and not visible()
                child.stdin.write(f"{mode}\n".encode())
                expect(b"ready\n")
            child.stdin.close()
            expect(b"native-release\n")
            assert child.wait(timeout=5) == 0
        finally:
            if child.poll() is None:
                child.kill()


def test_old_helper_limit_is_detected(monkeypatch):
    monkeypatch.setattr(setup.os.path, "lexists", lambda path: path == setup.BASE)
    monkeypatch.setattr(setup, "trusted", lambda *args: True)
    response = SimpleNamespace(returncode=0, stdout=b"")
    monkeypatch.setattr(setup.subprocess, "run", lambda *args, **kw: response)
    assert setup.status() == setup.READY
    assert setup.status(required_hours=8) == setup.UPGRADE
    response.stdout = b"43200\n"
    assert setup.status(required_hours=12) == setup.READY


@pytest.mark.parametrize("code,output,expected", [
    (0, b"", setup.OUTDATED), (0, b"43200\n", setup.OUTDATED),
    (0, b"43200 1\n", setup.OUTDATED), (0, b"43200 2\n", setup.OUTDATED),
    (0, b"43200 3\n", setup.READY), (0, b"43200 4\n", setup.READY),
    (0, b"unexpected", setup.UNKNOWN), (24, b"", setup.BUSY),
    (23, b"", setup.PENDING), (20, b"", setup.UNKNOWN),
])
def test_helper_update_detection(monkeypatch, code, output, expected):
    monkeypatch.setattr(setup.os.path, "lexists", lambda path: path == setup.BASE)
    monkeypatch.setattr(setup, "trusted", lambda *args: True)
    monkeypatch.setattr(setup.subprocess, "run",
                        lambda *a, **kw: SimpleNamespace(returncode=code, stdout=output))
    assert setup.status(check_update=True) == expected


@pytest.mark.parametrize("state,answers,expected", [
    (setup.OUTDATED, [0], []),
    (setup.READY, [1, 0], []),
    (setup.PENDING, [1, 0], []),
    (setup.OUTDATED, [1, 0], []),
    (setup.OUTDATED, [1, 1, 0], ["remove"]),
    (setup.OUTDATED, [1, 1, 1, 0], ["remove", "install"]),
])
def test_guided_helper_update(monkeypatch, state, answers, expected):
    actions = []
    monkeypatch.setattr(helper, "choose", lambda *args: answers.pop(0))
    monkeypatch.setattr(helper, "run", lambda operation, title: operation())
    monkeypatch.setattr(setup, "status", lambda **kw: setup.ABSENT if actions else state)
    monkeypatch.setattr(setup, "tools_available", lambda: True)
    monkeypatch.setattr(setup, "apply", lambda action: actions.append(action) or setup.READY)
    helper.offer_update(lambda: False)
    assert actions == expected and not answers
