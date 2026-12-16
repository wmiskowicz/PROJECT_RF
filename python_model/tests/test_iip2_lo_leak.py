"""Analytic IIP2 with the DMIX LO-leak IM2 term (owner decision 2026-12-01, BUD-04)."""
from __future__ import annotations

import math

import pytest

from trxsim import units
from trxsim.analysis.rx_cascade import rx_linearity
from trxsim.params.io import load_default


@pytest.fixture()
def ps():  # noqa: ANN201
    return load_default()


def _expected(ps, phase_deg: float) -> float:  # noqa: ANN001
    """Independent recomputation from the preset numbers."""
    d, lna = ps.rx.dmix, ps.rx.lna
    a2 = math.sqrt(2 * ps.system.z0_ohm * 1e-3 * 10 ** (d.iip2_dbm_at_rx_input / 10))
    a2 *= 10 ** (lna.gain_db / 20)
    k_mm = 1 / a2
    k_leak = 4 * d.lo_leak_vpk / d.iip3_vpk ** 2
    return d.iip2_dbm_at_rx_input + 20 * math.log10(
        k_mm / abs(k_mm - k_leak * math.cos(math.radians(phase_deg))))


def test_no_leak_gives_given_iip2(ps) -> None:  # noqa: ANN001
    ps.rx.dmix.lo_leak_vpk = 0.0
    assert rx_linearity(ps, 0).iip2_dbm == pytest.approx(ps.rx.dmix.iip2_dbm_at_rx_input)


@pytest.mark.parametrize(("phase", "approx_dbm"), [(0.0, 31.8), (180.0, 24.2)])
def test_leak_lowers_iip2(ps, phase: float, approx_dbm: float) -> None:  # noqa: ANN001
    # approx_dbm: the plan-reviewer's independent estimate from the simulator (±0.2 dB).
    ps.rx.dmix.lo_leak_phase_deg = phase
    got = rx_linearity(ps, 0).iip2_dbm
    assert got == pytest.approx(_expected(ps, phase), abs=1e-9)
    assert got == pytest.approx(approx_dbm, abs=0.2)


def test_quadrature_leak_has_no_effect(ps) -> None:  # noqa: ANN001
    ps.rx.dmix.lo_leak_phase_deg = 90.0
    assert rx_linearity(ps, 0).iip2_dbm == pytest.approx(ps.rx.dmix.iip2_dbm_at_rx_input, abs=1e-6)


def test_units_helper_agrees(ps) -> None:  # noqa: ANN001
    assert float(units.dbm_to_vpk(35.0, 50.0)) == pytest.approx(math.sqrt(2 * 50 * 1e-3 * 10 ** 3.5))
