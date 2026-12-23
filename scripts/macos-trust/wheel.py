"""Exercise the peer probe from a temporary wheel, never the production package."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]


def main(root):
    if sys.platform != "darwin" or os.geteuid() == 0:
        raise SystemExit("Run as an ordinary macOS user")
    for item in ("pyproject.toml", "README.md", "LICENSE", "NOTICE"):
        shutil.copyfile(PROJECT / item, root / item)
    package = root / "src/wakivo"
    for source in (PROJECT / "src/wakivo").rglob("*.py"):
        target = root / source.relative_to(PROJECT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    shutil.copyfile(HERE / "check.py", package / "trust_probe.py")
    shutil.copyfile(HERE / "ping.c", package / "ping.c")
    subprocess.run(["uv", "build", "--wheel", "--offline"], cwd=root, check=True, timeout=30)
    wheel, = (root / "dist").glob("*.whl")
    subprocess.run(
        ["uv", "run", "--offline", "--no-project", "--isolated", "--with", str(wheel),
         "python", "-I", "-m", "wakivo.trust_probe"],
        cwd=root, timeout=75, check=True,
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="wakivo-wheel-") as temp:
        main(Path(temp))
