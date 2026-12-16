"""DCO and LO golden values (PLAN.md §10) and the phase-noise integral."""

import math

import pytest

from trxsim.analysis.lo import dco_settings, lo_budget, rms_phase_error
from trxsim.params import paths
from trxsim.params.io import load_default


@pytest.fixture(scope="module")
def ps():  # noqa: ANN201
    return load_default()


def test_dco_at_6ghz(ps) -> None:  # noqa: ANN001
    # code = round((12.7e9 - 12e9)/5.5e6) = 127, vtune = 0.535 V, f_res = 6.0 GHz [±1 kHz]
    code, vtune, f_res = dco_settings(ps.lo)
    assert code == 127
    assert vtune == pytest.approx(0.535, abs=1e-6)
    assert f_res == pytest.approx(6.0e9, abs=1e3)


def test_dco_matches_veriloga_over_range(ps) -> None:  # noqa: ANN001
    lo = ps.lo
    for f in [5.7e9 + k * 7.3e6 for k in range(103)]:
        code, vtune, f_res = dco_settings(lo, f)
        x = (12.7e9 - 2.0 * f) / 5.5e6
        assert code == min(max(math.floor(x + 0.5), 0), 255)
        assert vtune == pytest.approx(0.55 + (2.0 * f - 12.7e9 + 5.5e6 * code) / 100e6, abs=1e-12)
        assert f_res == pytest.approx(f, abs=1.0)
        if f <= 12.7e9 / 2:  # below the code-0 frequency the residual is < half a step
            assert abs(vtune - 0.55) <= 5.5e6 / 2 / 100e6 + 1e-12


def test_dco_top_of_band_flagged(ps) -> None:  # noqa: ANN001
    """f_max/div = 6.35 GHz < tune_max 6.45 GHz: code clamps at 0, vtune > 1.1 V (flagged)."""
    p2 = paths.set_value(ps, "lo.f_hz", 6.45e9)
    lb = lo_budget(p2)
    assert lb.dco_code == 0 and lb.vtune_v > 1.1 and not lb.vtune_in_range


def test_vtune_out_of_range_flagged(ps) -> None:  # noqa: ANN001
    p2 = paths.set_value(ps, "lo.f_hz", 2.0e9)  # code clamps at 255 -> vtune far out of range
    assert not lo_budget(p2).vtune_in_range


def test_rms_phase_error_closed_form() -> None:
    # -110 dBc/Hz at 1 MHz, 1/f^2: 2·∫ 10/f^2 df from 10 kHz to 10 MHz
    phi = rms_phase_error(-110.0, -200.0)
    assert phi == pytest.approx(math.sqrt(2 * 10 * (1 / 10e3 - 1 / 10e6)), rel=1e-9)
    # a high floor adds floor·bandwidth
    phi2 = rms_phase_error(-110.0, -120.0)
    fc = math.sqrt(10 / 1e-12)
    assert phi2 == pytest.approx(math.sqrt(2 * (10 * (1 / 10e3 - 1 / fc) + 1e-12 * (10e6 - fc))), rel=1e-9)


def test_lo_budget(ps) -> None:  # noqa: ANN001
    lb = lo_budget(ps)
    assert lb.dco_code == 127 and lb.vtune_in_range and lb.f_in_tune_range
    assert lb.evm_limit_pct == pytest.approx(100 * lb.phase_rms_rad)
