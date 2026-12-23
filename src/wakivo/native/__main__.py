"""Build a reviewable installation directory as a regular macOS user."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    dest = parser.parse_args().directory.resolve()
    if sys.platform != "darwin" or os.getuid() == 0:
        parser.error("Build as a regular user on macOS")
    dest.mkdir(mode=0o700)
    source = Path(__file__).resolve().parent
    for name in ("helper", "client"):
        target = dest / name
        subprocess.run([
            "/usr/bin/clang", "-O2", "-Wall", "-Werror", "-fobjc-arc", "-fblocks",
            "-framework", "AppKit", "-framework", "Security", "-framework", "IOKit",
            str(source / f"{name}.m"), "-o", str(target),
        ], check=True, timeout=60)
        subprocess.run([
            "/usr/bin/codesign", "--force", "--sign", "-", "--options", "runtime",
            "--identifier", f"io.wakivo.power.{name}", str(target),
        ], check=True, timeout=15)
    shutil.copyfile(source / "install.sh", dest / "install.sh")
    print(f"Built {dest}. Nothing installed.")


if __name__ == "__main__":
    main()
