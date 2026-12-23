"""Build per-user launchers for the menu app.

The macOS bundle starts a locally signed copy of the Python interpreter
and imports the installed package. The signature covers the executable
only. It does not verify the publisher or the external Python modules.
"""

from __future__ import annotations

import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .. import __version__
from . import icon as artwork

APP_NAME = "Wakivo"
BUNDLE_ID = "io.github.darkraidercb.wakivo"

ICO_SIZES = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


class LauncherError(RuntimeError):
    pass


def install() -> list[Path]:
    """Create the launcher. Returns the paths written."""
    if sys.platform == "darwin":
        return _install_macos()
    if sys.platform == "win32":
        return _install_windows()
    raise LauncherError(f"no launcher for {sys.platform!r}")


def uninstall() -> list[Path]:
    """Remove anything install() created. Returns the paths removed."""
    removed = []
    for path in _installed_paths():
        if not path.exists():
            continue
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        removed.append(path)
    return removed


# -- macOS -------------------------------------------------------------------


def _app_path() -> Path:
    return Path.home() / "Applications" / f"{APP_NAME}.app"


def _import_roots() -> list[str]:
    """Directories that must be on sys.path for the app to import.

    Recorded at install time because the bundled interpreter is reached
    through a symlink, which Python resolves back to the base install -- so it
    comes up without the virtualenv's site-packages.
    """
    import PIL
    import pystray

    import wakivo

    roots = []
    for module in (wakivo, pystray, PIL):
        root = str(Path(module.__file__).resolve().parent.parent)
        if root not in roots:
            roots.append(root)
    return roots


_BOOT_SOURCE = '''\
"""Started by the Wakivo launcher.

LaunchServices runs a bundle's executable with no arguments, so there is no
`-m wakivo.gui` to hand it. The bundle is therefore built as a virtualenv --
pyvenv.cfg beside the executable -- which puts this file on the path of that
interpreter and nothing else. Python imports sitecustomize during startup, and
that is the hook, reached before control would otherwise fall through to an
interactive prompt and exit.

Reaching it through the environment instead was tried first. LSEnvironment in
Info.plist is simply not applied on current macOS, even for a bundle
LaunchServices has never seen before.
"""

import os
import sys

for _root in {roots!r}:
    if _root not in sys.path:
        sys.path.insert(0, _root)

from wakivo.gui import _run_menu

_code = _run_menu()
# _exit rather than sys.exit: site.py runs this during startup, where a
# SystemExit is reported as a failed sitecustomize import.
os._exit(_code if isinstance(_code, int) else 0)
'''


def _current(app: Path) -> bool:
    if app.is_symlink() or not app.is_dir():
        raise LauncherError(f"Move the existing item at {app} before starting Wakivo.")
    contents = app / "Contents"
    try:
        info = plistlib.loads((contents / "Info.plist").read_bytes())
    except (OSError, plistlib.InvalidFileException) as error:
        raise LauncherError(f"Cannot identify the existing app at {app}. It was left untouched.") from error
    if not isinstance(info, dict) or info.get("CFBundleIdentifier") != BUNDLE_ID:
        raise LauncherError(f"Another app already uses {app}. It was left untouched.")
    executable = contents / "MacOS" / APP_NAME
    boot = contents / "lib" / f"python3.{sys.version_info.minor}" / "site-packages/sitecustomize.py"
    return (info.get("CFBundleVersion") == _apple_version(__version__)
            and info.get("WakivoRuntime") == _runtime()
            and info.get("CFBundleExecutable") == APP_NAME
            and boot.is_file() and boot.read_bytes() == _BOOT_SOURCE.format(roots=_import_roots()).encode()
            and executable.is_file() and not executable.is_symlink()
            and os.access(executable, os.X_OK)
            and (executable.parent / "pyvenv.cfg").is_file()
            and subprocess.run(
                ["/usr/bin/codesign", "--verify", "--strict", "--ignore-resources",
                 f'-R=identifier "{BUNDLE_ID}"', str(app)],
                timeout=15, capture_output=True,
            ).returncode == 0)


def _runtime():
    return f"{Path(sys.executable).resolve()}:{sys.version}"


def _install_macos(*, reuse=False) -> list[Path]:
    app = _app_path()
    app.parent.mkdir(parents=True, exist_ok=True)
    # Serialize first launches and upgrades without holding the running
    # menu's instance lock across LaunchServices startup.
    import fcntl
    with (app.parent / ".wakivo-launch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        exists = os.path.lexists(app)
        if exists and _current(app) and reuse:
            return [app]
        with tempfile.TemporaryDirectory(dir=app.parent, prefix=".wakivo-build-") as tmp:
            staged = Path(tmp) / app.name
            try:
                _build_macos(staged)
            except subprocess.TimeoutExpired as error:
                raise LauncherError("Timed out while preparing Wakivo.app.") from error
            previous = None
            if exists:
                # Keep earlier launchers, including any local customizations,
                # out of LaunchServices discovery by dropping the .app suffix.
                previous = Path(tempfile.mkdtemp(dir=app.parent, prefix=".wakivo-previous-")) / APP_NAME
                app.rename(previous)
            try:
                staged.rename(app)
            except OSError:
                if previous is not None:
                    previous.rename(app)
                raise
    return [app]


def launch_macos():
    try:
        app, = _install_macos(reuse=True)
        subprocess.run(["/usr/bin/open", str(app)], check=True, timeout=15, capture_output=True)
    except subprocess.SubprocessError as error:
        raise LauncherError("Could not open Wakivo.app. Check the launcher and try again.") from error


def _build_macos(app: Path) -> None:
    """Build the bundle.

    Three constraints, each found the hard way, and together they leave very
    little freedom:

    1. The executable must be the interpreter, not a script that execs it.
       LaunchServices registers the process it starts here; exec'ing away
       replaces that image and the app silently loses the right to own a status
       item -- the item is created but never granted a slot, so it comes up
       zero pixels high and never appears.
    2. It must be a *regular file*, not a symlink, or codesign refuses it.
    3. And it must be signed at all, or LaunchServices refuses to launch:
       "code has no resources but signature indicates they must be present."
       Ad-hoc signing satisfies this and needs no certificate.
    """
    contents = app / "Contents"
    macos = contents / "MacOS"
    resources = contents / "Resources"
    site_packages = (
        contents / "lib" / f"python3.{sys.version_info.minor}" / "site-packages"
    )
    for directory in (macos, resources, site_packages):
        directory.mkdir(parents=True, exist_ok=True)

    interpreter = Path(sys.executable).resolve()
    executable = macos / APP_NAME
    _copy_signed_interpreter(interpreter, executable)

    # The interpreter loads its library through @executable_path/../lib, which
    # inside the bundle means Contents/lib.
    library = Path(sys.base_prefix) / "lib"
    if library.is_dir():
        for entry in library.iterdir():
            if entry.is_file() and entry.suffix == ".dylib":
                link = contents / "lib" / entry.name
                if not link.exists():
                    link.symlink_to(entry)

    # pyvenv.cfg makes the bundle a virtualenv rooted at Contents, which is
    # what puts our boot module on that interpreter's path -- and only that
    # interpreter's. It has to sit beside the executable: one level up, in
    # Contents, Python does not honour it.
    (macos / "pyvenv.cfg").write_text(
        f"home = {interpreter.parent}\n"
        "include-system-site-packages = false\n"
        f"version = {sys.version.split()[0]}\n"
    )
    (site_packages / "sitecustomize.py").write_text(
        _BOOT_SOURCE.format(roots=_import_roots())
    )

    artwork.render_app().save(resources / f"{APP_NAME}.icns", format="ICNS")

    contents.joinpath("Info.plist").write_bytes(
        plistlib.dumps(
            {
                "CFBundleName": APP_NAME,
                "WakivoRuntime": _runtime(),
                "CFBundleDisplayName": APP_NAME,
                "CFBundleIdentifier": BUNDLE_ID,
                "CFBundleExecutable": APP_NAME,
                "CFBundleIconFile": APP_NAME,
                "CFBundlePackageType": "APPL",
                "CFBundleShortVersionString": _apple_version(__version__),
                "CFBundleVersion": _apple_version(__version__),
                # The app lives in the menu bar, so keep it out of the Dock and
                # the ⌘-Tab switcher.
                "LSUIElement": True,
                "NSHighResolutionCapable": True,
            }
        )
    )

    _check_bundled_interpreter(executable)


def _apple_version(version: str) -> str:
    """Trim a Python version to what CFBundleShortVersionString allows.

    Apple wants up to three dot-separated integers, so "0.1.0a1" is not a
    legal value -- the leading numeric part is the closest honest answer.
    """
    match = re.match(r"\d+(?:\.\d+){0,2}", version)
    return match.group(0) if match else "0"


def _check_bundled_interpreter(executable: Path) -> None:
    """Fail loudly here rather than with a bundle that silently does nothing.

    Copying the interpreter assumes it finds its library through a relative
    rpath, which holds for the standalone builds uv and pyenv install. A
    framework build may not survive being copied out of its framework.
    """
    # -S skips site, and so skips the boot module we just installed -- without
    # it this check launches the app and blocks until the timeout.
    result = subprocess.run(
        [str(executable), "-S", "-c", "import sys"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise LauncherError(
            "the bundled copy of Python will not run, so this interpreter's "
            "layout cannot launch Wakivo.app. The wakivo CLI still works."
        )


def _copy_signed_interpreter(interpreter: Path, executable: Path) -> None:
    """Give the executable a local signature with Wakivo's own identity.

    Sign outside the bundle: codesign otherwise tries to seal the whole
    bundle and rejects pyvenv.cfg as unsigned code.
    """
    with tempfile.TemporaryDirectory(prefix="wakivo-sign-") as scratch:
        staged = Path(scratch) / APP_NAME
        shutil.copy2(interpreter, staged)
        staged.chmod(0o755)
        for command in (
            ["codesign", "--force", "--sign", "-", "--identifier", BUNDLE_ID, str(staged)],
            ["codesign", "--verify", "--strict", str(staged)],
        ):
            try:
                result = subprocess.run(
                    command, capture_output=True, text=True, timeout=30
                )
            except (OSError, subprocess.SubprocessError) as error:
                raise LauncherError(f"could not sign or verify the interpreter: {error}") from error
            if result.returncode != 0:
                raise LauncherError(
                    "could not sign or verify the interpreter: "
                    f"{result.stderr.strip()}"
                )
        shutil.move(staged, executable)


# -- Windows -----------------------------------------------------------------


def _programs_dir() -> Path:
    return (
        Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    )


def _shortcut_path() -> Path:
    return _programs_dir() / f"{APP_NAME}.lnk"


def _ico_path() -> Path:
    root = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(root) / "wakivo" / f"{APP_NAME}.ico"


def _install_windows() -> list[Path]:
    ico = _ico_path()
    ico.parent.mkdir(parents=True, exist_ok=True)
    artwork.render_app(256).save(ico, format="ICO", sizes=ICO_SIZES)

    target, arguments = _windows_target()
    path = _shortcut_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    _create_shortcut(path, target, arguments, ico)
    return [path]


_WINDOWS_LAUNCH_SOURCE = '''\
"""Started by the Wakivo shortcut.

The shortcut runs the *base* interpreter's pythonw, not the virtualenv's, so
this puts the virtualenv's packages back on the path. See _windows_target for
why the virtualenv's own pythonw cannot be used.
"""

import sys

for _root in {roots!r}:
    if _root not in sys.path:
        sys.path.insert(0, _root)

from wakivo.gui import main

sys.exit(main())
'''


def _windows_launcher_path() -> Path:
    return _ico_path().parent / "launch.pyw"


def _windows_target() -> tuple[str, str]:
    """Pick an interpreter that will not put a console behind the tray icon.

    Not the virtualenv's pythonw.exe, and not the wakivo-gui shim. Under uv
    both are trampolines: GUI-subsystem themselves, so they look right, but
    they spawn the base *python.exe*, which is console-subsystem, and Windows
    gives that a terminal. It stays for as long as the app runs.

    Hence the real pythonw from the base installation, with the virtualenv's
    packages handed to it through a launch script -- a shortcut cannot set
    environment variables, so the paths cannot be passed as PYTHONPATH.
    """
    launcher = _windows_launcher_path()
    launcher.parent.mkdir(parents=True, exist_ok=True)
    launcher.write_text(_WINDOWS_LAUNCH_SOURCE.format(roots=_import_roots()))
    arguments = f'"{launcher}"'

    for candidate in (
        Path(sys.base_prefix) / "pythonw.exe",
        Path(sys.base_exec_prefix) / "pythonw.exe",
        # Last resort. In a uv environment this is the trampoline described
        # above, so it is better than nothing and worse than the two above it.
        Path(sys.executable).with_name("pythonw.exe"),
    ):
        if candidate.exists() and _is_windowless(candidate):
            return str(candidate), arguments

    return str(sys.executable), arguments


_IMAGE_SUBSYSTEM_WINDOWS_GUI = 2


def _is_windowless(executable: Path) -> bool:
    """Whether a PE binary is a GUI subsystem image rather than a console one.

    The subsystem field is what decides if Windows attaches a console, and it
    sits at a fixed offset that is the same for PE32 and PE32+: the optional
    header begins 24 bytes past the PE signature, and Subsystem is 68 bytes
    into it.
    """
    try:
        with executable.open("rb") as handle:
            handle.seek(0x3C)
            pe_offset = int.from_bytes(handle.read(4), "little")
            handle.seek(pe_offset)
            if handle.read(4) != b"PE\0\0":
                return False
            handle.seek(pe_offset + 24 + 68)
            subsystem = int.from_bytes(handle.read(2), "little")
    except OSError:
        return False
    return subsystem == _IMAGE_SUBSYSTEM_WINDOWS_GUI


def _create_shortcut(path: Path, target: str, arguments: str, ico: Path) -> None:
    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut({path});"
        "$s.TargetPath = {target};"
        "$s.Arguments = {arguments};"
        "$s.IconLocation = {ico};"
        "$s.Description = 'Keep this computer awake';"
        "$s.Save()"
    ).format(
        path=_quote_ps(str(path)),
        target=_quote_ps(target),
        arguments=_quote_ps(arguments),
        ico=_quote_ps(str(ico)),
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0:
        raise LauncherError(
            f"could not create {path.name}: {result.stderr.strip() or result.returncode}"
        )


def _quote_ps(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


# -- shared ------------------------------------------------------------------


def _installed_paths() -> list[Path]:
    if sys.platform == "darwin":
        return [_app_path()]
    if sys.platform == "win32":
        return [_shortcut_path(), _ico_path().parent]
    return []
