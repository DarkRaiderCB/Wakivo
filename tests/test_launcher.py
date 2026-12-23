from __future__ import annotations

import plistlib
import sys
import subprocess
from pathlib import Path

import pytest

from wakivo import gui

pytest.importorskip("PIL", reason="the GUI extra is not installed")

pytestmark = pytest.mark.skipif(
    sys.platform not in gui.SUPPORTED_PLATFORMS,
    reason="launchers are generated for macOS and Windows only",
)


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A throwaway home, so nothing lands in the real one."""
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "AppData" / "Local"))
    return tmp_path


macos_only = pytest.mark.skipif(sys.platform != "darwin", reason="macOS bundle")


@macos_only
def test_install_builds_a_launchable_bundle(home) -> None:
    from wakivo.gui.launcher import install

    (app,) = install()
    contents = app / "Contents"

    assert app == home / "Applications" / "Wakivo.app"
    assert (contents / "Info.plist").is_file()
    assert (contents / "Resources" / "Wakivo.icns").is_file()

    stub = contents / "MacOS" / "Wakivo"
    assert stub.is_file()
    # Executable, or double-clicking it does nothing at all.
    assert stub.stat().st_mode & 0o111


@macos_only
def test_the_bundle_stays_out_of_the_dock(home) -> None:
    from wakivo.gui.launcher import BUNDLE_ID, install

    (app,) = install()
    plist = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())

    # A menu bar app with a Dock icon and a ⌘-Tab entry is wrong.
    assert plist["LSUIElement"] is True
    assert plist["CFBundleIdentifier"] == BUNDLE_ID
    assert plist["CFBundleExecutable"] == "Wakivo"
    assert plist["CFBundleIconFile"] == "Wakivo"


def boot_module(app: Path) -> Path:
    minor = sys.version_info.minor
    return app / "Contents" / "lib" / f"python3.{minor}" / "site-packages" / "sitecustomize.py"


@macos_only
def test_the_bundle_executable_is_a_real_copy_of_the_interpreter(home) -> None:
    # Three constraints, each found by measurement:
    #   - a shell stub that execs Python replaces the process LaunchServices
    #     registered, and the app then silently loses the right to own a status
    #     item: created, never granted a slot, zero height, never appears
    #   - a symlink is rejected by codesign, which wants a regular file
    #   - so it has to be a copy
    from wakivo.gui.launcher import install

    (app,) = install()
    executable = app / "Contents" / "MacOS" / "Wakivo"

    assert executable.is_file()
    assert not executable.is_symlink()
    assert executable.stat().st_mode & 0o111


@macos_only
def test_launcher_has_wakivos_verified_executable_signature(home) -> None:
    from wakivo.gui.launcher import BUNDLE_ID, install

    (app,) = install()
    signature = subprocess.run(
        ["codesign", "-dvv", str(app)], capture_output=True, text=True, timeout=15
    )
    assert signature.returncode == 0
    assert f"Identifier={BUNDLE_ID}" in signature.stderr
    assert "Signature=adhoc" in signature.stderr
    # This local launcher signs its executable, not the external Python packages.
    verified = subprocess.run(
        ["codesign", "--verify", "--strict", "--ignore-resources", str(app)],
        capture_output=True, text=True, timeout=15,
    )
    assert verified.returncode == 0, verified.stderr


@macos_only
@pytest.mark.parametrize("failure_step", ["--force", "--verify"])
def test_signing_failures_are_reported(tmp_path, monkeypatch, failure_step) -> None:
    from wakivo.gui import launcher

    interpreter, executable = tmp_path / "python", tmp_path / "Wakivo"
    interpreter.write_bytes(b"interpreter")
    executable.write_bytes(b"previous executable")

    def fail(command, **kwargs):
        failed = command[1] == failure_step
        return subprocess.CompletedProcess(command, 1 if failed else 0, "", "signing refused")

    monkeypatch.setattr(launcher.subprocess, "run", fail)
    with pytest.raises(launcher.LauncherError, match="signing refused"):
        launcher._copy_signed_interpreter(interpreter, executable)
    assert executable.read_bytes() == b"previous executable"


@macos_only
def test_the_bundle_is_a_virtualenv_so_the_boot_module_is_found(home) -> None:
    # LaunchServices runs the executable with no arguments, so there is no
    # `-m wakivo.gui` to hand it. Reaching it through LSEnvironment was tried
    # and does not work on current macOS at all, so the bundle is instead built
    # as a virtualenv and sitecustomize does the work.
    from wakivo.gui.launcher import install

    (app,) = install()

    config = app / "Contents" / "MacOS" / "pyvenv.cfg"
    assert config.is_file(), "must sit beside the executable; Contents/ is ignored"
    assert "home = " in config.read_text()

    source = boot_module(app).read_text()
    assert "from wakivo.gui import _run_menu" in source

    # No environment reliance left over.
    plist = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    assert "LSEnvironment" not in plist


@macos_only
def test_the_interpreter_can_find_its_library_inside_the_bundle(home) -> None:
    # The copied binary loads its library through @executable_path/../lib.
    from wakivo.gui.launcher import install

    (app,) = install()
    dylibs = list((app / "Contents" / "lib").glob("*.dylib"))
    assert dylibs, "the copied interpreter would not start without these"


@macos_only
def test_the_boot_module_records_where_to_import_from(home) -> None:
    # The bundled interpreter is a copy of the *base* install, so it comes up
    # without the virtualenv's site-packages and has to be told where they are.
    from wakivo.gui.launcher import install

    (app,) = install()
    source = boot_module(app).read_text()

    import wakivo

    assert repr(str(Path(wakivo.__file__).resolve().parent.parent)) in source


@macos_only
def test_uninstall_removes_everything_it_made(home) -> None:
    from wakivo.gui.launcher import install, uninstall

    install()
    removed = uninstall()

    assert removed
    assert not (home / "Applications" / "Wakivo.app").exists()
    # And it is idempotent, so a second run is not an error.
    assert uninstall() == []


def test_uninstall_is_quiet_when_nothing_is_installed(home) -> None:
    from wakivo.gui.launcher import uninstall

    assert uninstall() == []


def test_the_app_icon_has_its_own_ground() -> None:
    from wakivo.gui.icon import APP_GROUND, render_app

    image = render_app(128)
    # Unlike the menu bar icon, this one sits on the user's wallpaper, so it
    # must not be transparent behind the cup.
    assert image.getpixel((64, 120))[3] == 255
    assert image.getpixel((6, 64))[:3] in (APP_GROUND[:3], (0, 0, 0))


def write_pe(path: Path, subsystem: int) -> None:
    """A PE header just complete enough for the subsystem check."""
    pe_offset = 0x80
    data = bytearray(pe_offset + 24 + 70)
    data[0x3C:0x40] = pe_offset.to_bytes(4, "little")
    data[pe_offset : pe_offset + 4] = b"PE\0\0"
    offset = pe_offset + 24 + 68
    data[offset : offset + 2] = subsystem.to_bytes(2, "little")
    path.write_bytes(bytes(data))


def test_a_console_shim_is_not_treated_as_windowless(tmp_path) -> None:
    from wakivo.gui.launcher import _is_windowless

    gui, console, junk = (tmp_path / n for n in ("g.exe", "c.exe", "j.exe"))
    write_pe(gui, 2)
    write_pe(console, 3)
    junk.write_bytes(b"not a PE file at all")

    assert _is_windowless(gui)
    assert not _is_windowless(console)
    assert not _is_windowless(junk)
    assert not _is_windowless(tmp_path / "missing.exe")


def test_windows_target_avoids_the_uv_trampolines(tmp_path, monkeypatch) -> None:
    # Under uv both the virtualenv's pythonw.exe and the wakivo-gui shim are
    # trampolines: GUI-subsystem themselves, so they look correct, but they
    # spawn the base console python.exe and Windows gives that a terminal that
    # sits behind the tray icon for as long as the app runs.
    from wakivo.gui import launcher

    base, venv = tmp_path / "base", tmp_path / "venv"
    base.mkdir()
    venv.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(sys, "executable", str(venv / "python.exe"))
    monkeypatch.setattr(sys, "base_prefix", str(base))
    monkeypatch.setattr(sys, "base_exec_prefix", str(base))

    # A trampoline beside the executable is passed over ...
    write_pe(venv / "pythonw.exe", 2)
    write_pe(venv / "wakivo-gui.exe", 2)
    write_pe(base / "pythonw.exe", 2)

    target, arguments = launcher._windows_target()
    assert target == str(base / "pythonw.exe")
    assert "wakivo-gui.exe" not in target
    # ... and the packages travel as a script argument, because a shortcut
    # cannot set PYTHONPATH.
    assert arguments.strip('"').endswith("launch.pyw")


def test_the_windows_launcher_script_restores_the_import_paths(tmp_path, monkeypatch) -> None:
    # The shortcut runs the base interpreter, which has none of the
    # virtualenv's packages on its path.
    from wakivo.gui import launcher

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path))
    monkeypatch.setattr(sys, "base_exec_prefix", str(tmp_path))
    launcher._windows_target()

    import wakivo

    source = launcher._windows_launcher_path().read_text()
    # repr, because the paths are embedded with {roots!r} -- on Windows the
    # separators come out escaped and the raw path never appears.
    assert repr(str(Path(wakivo.__file__).resolve().parent.parent)) in source
    assert "from wakivo.gui import main" in source


@pytest.mark.parametrize(
    ("version", "expected"),
    [("0.1.0a1", "0.1.0"), ("0.1.0", "0.1.0"), ("1.2.3.4", "1.2.3"), ("2.0rc1", "2.0")],
)
def test_the_bundle_version_is_one_apple_accepts(version, expected) -> None:
    # CFBundleShortVersionString allows up to three dot-separated integers, so
    # a pre-release like 0.1.0a1 cannot go in verbatim.
    from wakivo.gui.launcher import _apple_version

    assert _apple_version(version) == expected


def test_the_version_matches_what_was_installed() -> None:
    # It was hardcoded here once and drifted from pyproject on the first
    # pre-release, so `wakivo --version` reported the wrong number.
    from importlib.metadata import version as installed

    import wakivo

    assert wakivo.__version__ == installed("wakivo")


@macos_only
def test_gui_command_opens_one_cached_bundle(home, monkeypatch):
    from wakivo.gui import launcher

    opened = []
    run = subprocess.run

    def launch(args, **kwargs):
        if args[0] == "/usr/bin/open":
            opened.append(Path(args[1]))
            assert kwargs["check"] and kwargs["timeout"] > 0
            return
        return run(args, **kwargs)

    monkeypatch.setattr(launcher.subprocess, "run", launch)
    monkeypatch.setattr(gui, "_run_menu", lambda: pytest.fail("Direct launch"))
    app = home / "Applications/Wakivo.app"
    assert gui.main([]) == 0
    original = app.stat().st_ino
    assert gui.main([]) == 0
    assert app.stat().st_ino == original
    assert opened == [app, app]
    assert "_run_menu()" in boot_module(app).read_text()


@macos_only
def test_app_startup_never_relaunches_itself(home, monkeypatch):
    from wakivo.gui import launcher

    app, = launcher.install()
    monkeypatch.setattr(launcher, "launch_macos", lambda: pytest.fail("Repeated launch"))
    monkeypatch.setattr(gui, "_run_menu", lambda: 42)
    monkeypatch.setattr(sys, "executable", str(app / "Contents/MacOS/Wakivo"))
    assert gui.main([]) == 42  # 0.2.0 launcher
    source = boot_module(app).read_text()
    monkeypatch.setattr(sys, "path", sys.path.copy())
    import os
    with monkeypatch.context() as m:
        m.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(SystemExit(code)))
        with pytest.raises(SystemExit) as exit:
            exec(source, {})
        assert exit.value.code == 42


@macos_only
def test_refresh_preserves_previous_app_and_survives_failed_build(home, monkeypatch):
    from wakivo.gui import launcher

    app, = launcher.install()
    (app / "Local notes").write_text("preserve")
    monkeypatch.setattr(launcher, "__version__", "9.0.1")
    with monkeypatch.context() as m:
        def fail(path):
            raise launcher.LauncherError("failed build")
        m.setattr(launcher, "_check_bundled_interpreter", fail)
        assert gui.main([]) == 1
        assert (app / "Local notes").read_text() == "preserve"
    launcher._install_macos(reuse=True)
    assert plistlib.loads((app / "Contents/Info.plist").read_bytes())["CFBundleVersion"] == "9.0.1"
    saved, = app.parent.glob(".wakivo-previous-*/Wakivo/Local notes")
    assert saved.read_text() == "preserve"


@macos_only
def test_unknown_app_is_not_replaced_or_opened(home, monkeypatch):
    from wakivo.gui import launcher
    app = home / "Applications/Wakivo.app"
    app.mkdir(parents=True)
    (app / "notes").write_text("untouched")
    monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **kw: pytest.fail("Unexpected launch"))
    assert gui.main([]) == 1
    assert (app / "notes").read_text() == "untouched"
