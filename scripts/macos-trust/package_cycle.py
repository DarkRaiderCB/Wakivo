"""Run only on disposable macOS runners. Never publish the candidate wheel."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib

from runner import check


def cycle(root):
    home = root / "home"
    home.mkdir()
    tools = root / "tools"
    commands = root / "bin"
    cli = commands / "wakivo"
    gui = commands / "wakivo-gui"
    python = tools / "wakivo/bin/python"
    app = home / "Applications/Wakivo.app"
    agent = home / "Library/LaunchAgents/io.wakivo.recovery.plist"
    data = home / "Library/Application Support/wakivo"
    service = f"gui/{os.getuid()}/io.wakivo.recovery"
    env = dict(os.environ, HOME=str(home), UV_TOOL_DIR=str(tools),
               UV_TOOL_BIN_DIR=str(commands), UV_DEFAULT_INDEX="https://pypi.org/simple")
    env.pop("PYTHONPATH", None)

    def run(*args, expected=0):
        proc = subprocess.run(args, cwd=root, env=env, timeout=120, capture_output=True, text=True)
        if proc.returncode != expected:
            raise RuntimeError(f"{Path(args[0]).name} {args[1]} returned {proc.returncode}")
        return proc.stdout.strip()

    def loaded():
        return subprocess.run(["/bin/launchctl", "print", service], timeout=5,
                              capture_output=True).returncode == 0

    def removed():
        run("uv", "tool", "uninstall", "wakivo")
        check("tool and both entry points removed",
              not any(os.path.lexists(p) for p in (cli, gui, tools / "wakivo")))

    def no_helper():
        for name in ("io.wakivo.power", "io.wakivo.power.test"):
            if any(p.exists() for p in (Path("/Library/PrivilegedHelperTools") / name,
                                        Path("/Library/LaunchDaemons") / (name + ".plist"))):
                raise RuntimeError("Unexpected privileged installation")

    no_helper()
    if loaded():
        raise RuntimeError("Unexpected existing user agent")
    run("uv", "tool", "install", "wakivo", "--python", "3.13")
    released = run(cli, "--version")
    check("PyPI CLI installed without GUI dependencies",
          released.startswith("wakivo ") and run(python, "-I", "-c",
          "import importlib.util; print(importlib.util.find_spec('pystray') is None)") == "True")
    run(cli, "--help")
    removed()

    run("uv", "tool", "install", "wakivo[gui]", "--python", "3.13")
    run(gui, "--install")
    check("PyPI GUI launcher installed", app.is_dir() and run(cli, "--version") == released)
    data.mkdir(parents=True, exist_ok=True)
    prefs = data / "settings.json"
    prefs.write_text('{"closed": false}')
    no_helper()

    # Build outside the checkout so a real upgrade can run before a release bump.
    project = root / "project"
    shutil.copytree("src/wakivo", project / "src/wakivo", ignore=shutil.ignore_patterns("__pycache__"))
    for file in ("LICENSE", "NOTICE", "README.md"):
        shutil.copyfile(file, project / file)
    config = Path("pyproject.toml").read_text()
    version = tomllib.loads(config)["project"]["version"]
    candidate = version + "+ci.1"
    (project / "pyproject.toml").write_text(config.replace(
        f'version = "{version}"', f'version = "{candidate}"', 1))
    wheels = root / "wheels"
    run("uv", "build", "--wheel", "--out-dir", wheels, project)
    run("uv", "tool", "upgrade", "wakivo", "--find-links", wheels)
    check("PyPI to candidate upgrade", run(cli, "--version") == "wakivo " + candidate
          and released != "wakivo " + candidate)
    run(python, "-I", "-m", "wakivo.native", root / "kit")
    check("upgraded tool builds native kit without installation",
          all((root / "kit" / item).is_file() for item in ("client", "helper", "recover", "install.sh")))
    no_helper()
    run(gui, "--install")
    # Check the installed bytes outside the bundle. Only the interpreter is signed.
    executable = root / "Wakivo"
    shutil.copyfile(app / "Contents/MacOS/Wakivo", executable)
    executable.chmod(0o755)
    run("/usr/bin/codesign", "--verify", "--strict",
        '-R=identifier "io.github.darkraidercb.wakivo"', executable)
    check("refreshed launcher and preserved preferences", prefs.read_text() == '{"closed": false}')
    journal = data / "pending.json"
    journal.write_text("{}")
    run(gui, "--uninstall", expected=1)
    check("pending recovery protects launcher", app.exists() and journal.read_text() == "{}")
    journal.unlink()
    try:
        run(python, "-I", "-c", "from wakivo.gui.recovery import install_agent; install_agent()")
        check("user recovery agent loaded", agent.exists() and loaded())
        run(gui, "--uninstall")
        check("launcher and recovery agent removed", not app.exists() and not agent.exists() and not loaded())
        run(gui, "--uninstall")
    finally:
        if loaded():
            run("/bin/launchctl", "bootout", service)
    removed()
    no_helper()
    check("preferences retained without privileged install", prefs.read_text() == '{"closed": false}')


if __name__ == "__main__":
    if not (sys.platform == "darwin" and os.getuid() and
            os.getenv("GITHUB_ACTIONS") == "true" and
            os.getenv("RUNNER_ENVIRONMENT") == "github-hosted" and
            os.getenv("GITHUB_REPOSITORY") == "DarkRaiderCB/Wakivo"):
        raise SystemExit("Requires a GitHub-hosted Wakivo macOS validation job")
    with tempfile.TemporaryDirectory() as folder:
        cycle(Path(folder))
