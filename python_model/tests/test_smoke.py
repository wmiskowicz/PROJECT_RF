"""Phase 0 smoke test: the package imports and the data packages are installed."""

from importlib.resources import files

import trxsim


def test_version() -> None:
    assert trxsim.__version__


def test_data_packages_importable() -> None:
    assert files("trxsim.presets").is_dir()
    assert files("trxsim.requirements").is_dir()


def test_all_subpackages_installed() -> None:
    """Every sub-package must be listed in pyproject.toml [tool.setuptools] packages."""
    import importlib
    import pkgutil
    from pathlib import Path

    import tomllib

    root = Path(__file__).resolve().parents[1]
    listed = set(tomllib.loads((root / "pyproject.toml").read_text())["tool"]["setuptools"]["packages"])
    found = {"trxsim"} | {
        "trxsim." + m.name for m in pkgutil.walk_packages(trxsim.__path__) if m.ispkg
    }
    assert found <= listed, f"add to pyproject.toml packages: {sorted(found - listed)}"
    for name in listed:
        importlib.import_module(name)
