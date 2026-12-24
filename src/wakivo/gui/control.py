"""Local macOS menu control. Only the owner can traverse the socket directory."""
import argparse
import json
import os
import re
import socket
import sys
import threading
from concurrent.futures import Future
from urllib.request import urlopen

from .. import __version__
from ..triggers import parse_duration
from .instance import lock_path


def readable(seconds):
    hours, remainder = divmod(int(seconds), 3600)
    minutes, secs = divmod(remainder, 60)
    return " ".join(f"{n}{unit}" for n, unit in
                    ((hours, "h"), (minutes, "m"), (secs, "s")) if n)


def duration(text):
    seconds = parse_duration(re.sub(r"(?<=[dhms])\s+", "", text.strip().lower()))
    if not 1 <= seconds <= threading.TIMEOUT_MAX or not seconds.is_integer():
        raise ValueError("Choose a positive whole number of seconds within the timer range")
    return int(seconds)


def newer(tag, current):
    def version(value):
        if not re.fullmatch(r"v?\d+\.\d+\.\d+", value):
            raise ValueError("Unknown version")
        return tuple(map(int, value.lstrip("v").split(".")))
    return version(tag) > version(current)


def release_message():
    try:
        with urlopen("https://pypi.org/pypi/wakivo/json", timeout=8) as response:
            latest = json.loads(response.read(512_000))["info"]["version"]
        if newer(latest, __version__):
            return f"Wakivo {latest} is available on PyPI. You have {__version__}."
        return f"Wakivo {__version__} is up to date."
    except OSError:
        return "Could not reach PyPI. Check your connection and try again."
    except (KeyError, TypeError, ValueError):
        return "Could not compare Wakivo versions. Check pypi.org/project/wakivo/."


def endpoint():
    return lock_path().parent / "control" / "gui.sock"


def client(options):
    parser = argparse.ArgumentParser(prog="wakivo gui")
    parser.add_argument("action", choices=("start", "extend", "status", "stop"))
    parser.add_argument("duration", nargs="?")
    args = parser.parse_args(options)
    if args.action == "extend" and not args.duration:
        parser.error("extend needs a duration")
    if args.action in ("status", "stop") and args.duration:
        parser.error("unexpected duration")
    if args.duration:
        try:
            options = [args.action, str(duration(args.duration))]
        except ValueError as error:
            parser.error(str(error))
    if sys.platform != "darwin":
        parser.error("GUI control requires macOS")
    try:
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(12)
            conn.connect(str(endpoint()))
            conn.sendall((" ".join(options) + "\n").encode())
            result = conn.makefile("rb").readline(4096).decode().strip()
            if result:
                print(result)
                return int(result.startswith("Error:"))
    except OSError:
        pass
    print("wakivo: GUI unavailable. Start wakivo-gui and retry.", file=sys.stderr)
    return 1


def serve(app):
    from PyObjCTools.AppHelper import callAfter

    try:
        _serve(app, callAfter)
    except OSError:
        app.warn("CLI control unavailable")


def _serve(app, callAfter):
    path = endpoint()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.parent.lstat()
    if path.parent.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("Unsafe socket directory")
    path.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))
        server.listen(4)
        server.settimeout(1)
        while not app._stopping.is_set():
            try:
                conn, _ = server.accept()
            except TimeoutError:
                continue
            with conn:
                conn.settimeout(2)
                try:
                    line = conn.makefile("rb").readline(256)
                    if not line.endswith(b"\n"):
                        continue
                    future = Future()
                    callAfter(dispatch, app, line.decode("ascii"), future)
                    try:
                        result = future.result(timeout=9)
                    except TimeoutError:
                        future.cancel()
                        result = "Error: GUI busy"
                    conn.sendall((result + "\n").encode())
                except (UnicodeError, OSError):
                    continue
    path.unlink(missing_ok=True)


def dispatch(app, line, future):
    if not future.set_running_or_notify_cancel():
        return
    try:
        result = app.remote(line)
    except ValueError as error:
        result = f"Error: {error}"
    future.set_result(result)
