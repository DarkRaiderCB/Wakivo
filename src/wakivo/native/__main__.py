"""Build a reviewable installation directory as a regular macOS user."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys


def approval(directory, installer=None):
    manifest = bytearray()
    for name in ("client", "helper", "recover", "install.sh"):
        data = (directory / name).read_bytes()
        if name == "install.sh" and installer is not None and data != installer:
            raise ValueError("Installer changed during the build. Setup stopped.")
        digest = hashlib.sha256(data).hexdigest()
        manifest.extend(f"{digest}  {name}\n".encode("ascii"))
    return hashlib.sha256(manifest).hexdigest()


def build(dest, source, env=None):
    if sys.platform != "darwin" or os.getuid() == 0:
        raise RuntimeError("Build as a regular user on macOS")
    dest.mkdir(mode=0o700)
    for name in ("helper", "client", "recover"):
        target = dest / name
        subprocess.run([
            "/usr/bin/clang", "-O2", "-Wall", "-Werror", "-fobjc-arc", "-fblocks",
            "-framework", "AppKit", "-framework", "Security", "-framework", "IOKit",
            "-framework", "CoreGraphics",
            str(source / f"{name}.m"), "-o", str(target),
        ], check=True, env=env, cwd=source, timeout=60)
        subprocess.run([
            "/usr/bin/codesign", "--force", "--sign", "-", "--options", "runtime",
            "--identifier", f"io.wakivo.power.{name}", str(target),
        ], check=True, env=env, cwd=source, timeout=15)
    shutil.copyfile(source / "install.sh", dest / "install.sh")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    dest = parser.parse_args().directory.resolve()
    if sys.platform != "darwin" or os.getuid() == 0:
        parser.error("Build as a regular user on macOS")
    build(dest, Path(__file__).resolve().parent)
    print(f"Built {dest}. Nothing installed.")
    print("Review the kit and retain this SHA-256 separately before approval.")
    print(approval(dest))


if __name__ == "__main__":
    main()
