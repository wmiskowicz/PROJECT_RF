"""Phase 0 smoke test: the package imports and the data packages are installed."""

from importlib.resources import files

import trxsim


def test_version() -> None:
    assert trxsim.__version__


def test_data_packages_importable() -> None:
    assert files("trxsim.presets").is_dir()
    assert files("trxsim.requirements").is_dir()
