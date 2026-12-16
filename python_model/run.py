"""Convenience launcher for trxsim, run from the python_model/ folder.

    python run.py                    # GUI with the default preset
    python run.py gui [file.yaml]    # GUI, optionally opening a parameter file
    python run.py budget [...]       # analytic budget   (= trxsim budget ...)
    python run.py sim [...]          # time-domain sim   (= trxsim sim ...)
    python run.py test [...]         # fast tests        (= pytest -q ...)
    python run.py test-all           # fast + slow tests

If started outside the project's .venv and python_model/.venv exists, the script
re-runs itself with that interpreter. It also works without ``pip install -e .``
because it puts ``src/`` on the import path.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_PY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _use_venv() -> None:
    """Re-exec with the project venv if we are not already running in it."""
    if not VENV_PY.exists() or os.environ.get("TRXSIM_RUN_NO_VENV"):
        return
    if Path(sys.prefix).resolve() == (ROOT / ".venv").resolve():
        return
    env = dict(os.environ, TRXSIM_RUN_NO_VENV="1")
    sys.exit(subprocess.call([str(VENV_PY), str(Path(__file__).resolve()), *sys.argv[1:]], env=env))


def _pytest(args: list[str]) -> int:
    return subprocess.call([sys.executable, "-m", "pytest", "-q", *args], cwd=ROOT)


def main(argv: list[str]) -> int:
    _use_venv()
    sys.path.insert(0, str(ROOT / "src"))   # relative --params/--out paths stay relative to the caller

    cmd, rest = (argv[0], argv[1:]) if argv else ("gui", [])
    if cmd in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if cmd == "gui":
        from trxsim.gui.app import main as gui_main
        return gui_main(["trxsim-gui", *rest])         # app.main expects argv[0]
    if cmd == "test":
        return _pytest(rest)
    if cmd == "test-all":
        return _pytest(rest) or _pytest(["-m", "slow", *rest])
    if cmd.endswith((".yaml", ".yml")):          # python run.py my_set.yaml → open in GUI
        from trxsim.gui.app import main as gui_main
        return gui_main(["trxsim-gui", *argv])
    from trxsim.cli import main as cli_main      # budget, sim, and any other CLI command
    return cli_main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
