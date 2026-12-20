"""Double-click launcher for an existing Windows development environment."""

import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
python = root / "venv" / "Scripts" / "pythonw.exe"
if not python.is_file():
    python = Path(sys.executable)
subprocess.Popen([str(python), "-m", "milo.desktop"], cwd=root)
