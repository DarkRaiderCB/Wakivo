"""Measure which parts of the current launcher the executable hash covers."""
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from check import pin
from wakivo.gui import launcher


def main():
    with tempfile.TemporaryDirectory(prefix="wakivo-launcher-") as root:
        app = Path(root) / "Wakivo.app"
        with patch.object(launcher, "_app_path", return_value=app):
            launcher._install_macos()
        executable = app / "Contents/MacOS/Wakivo"
        boot, = (app / "Contents/lib").glob("python*/site-packages/sitecustomize.py")
        initial = pin(executable)
        for label in ("first", "second"):
            boot.write_text(f'print("{label}")\n')
            result = subprocess.run([executable, "-c", "pass"], capture_output=True,
                                    text=True, timeout=5, check=True)
            if result.stdout.strip() != label or pin(executable) != initial:
                raise RuntimeError("Launcher behavior changed. Review the trust model.")
            print(f"{label} startup module ran with the original executable hash")


if __name__ == "__main__":
    main()
