"""RX golden values of PLAN.md §10 (default preset). Expected values must not be edited."""

import pytest

from trxsim.analysis.agc import agc_code, vga_gain_db
from trxsim.analysis.budget import compute_budget
from trxsim.analysis.rx_cascade import rx_gain_db, rx_level_plan, rx_linearity, rx_noise
from trxsim.params import paths
from trxsim.params.io import load_default


@pytest.fixture(scope="module")
def ps():  # noqa: ANN201
    return load_default()


def _rows(nb):  # noqa: ANN001, ANN202
    return {c.block: c for c in nb.contributions}


def test_pin_referred_densities(ps) -> None:  # noqa: ANN001
    # LNA / DMIX / VGA(max) / ADC = 0.342 / 0.711 / 0.496 / 0.013 nV/√Hz [±0.003]
    r = _rows(rx_noise(ps, 28))
    assert r["source"].pin_vn_nv_rthz == pytest.approx(0.447, abs=0.002)
    assert r["lna"].pin_vn_nv_rthz == pytest.approx(0.342, abs=0.003)
    assert r["dmix"].pin_vn_nv_rthz == pytest.approx(0.711, abs=0.003)
    assert r["vga"].pin_vn_nv_rthz == pytest.approx(0.496, abs=0.003)
    assert r["adc"].pin_vn_nv_rthz == pytest.approx(0.013, abs=0.003)


def test_nf_project_max_gain(ps) -> None:  # noqa: ANN001
    nb = rx_noise(ps, 28)
    assert nb.vga_gain_db == 54.0
    assert nb.nf_project_db == pytest.approx(7.3, abs=0.05)


def test_noise_shares_project(ps) -> None:  # noqa: ANN001
    # src 19 %, LNA 11 %, DMIX 47 %, VGA 23 % [±1 %]
    r = _rows(rx_noise(ps, 28))
    assert r["source"].share_project_pct == pytest.approx(19, abs=1)
    assert r["lna"].share_project_pct == pytest.approx(11, abs=1)
    assert r["dmix"].share_project_pct == pytest.approx(47, abs=1)
    assert r["vga"].share_project_pct == pytest.approx(23, abs=1)
    assert sum(c.share_project_pct for c in r.values()) == pytest.approx(100.0)
    assert sum(c.share_folded_pct for c in r.values()) == pytest.approx(100.0)


def test_nf_ssb_folded_max_gain(ps) -> None:  # noqa: ANN001
    nb = rx_noise(ps, 28)
    assert nb.nf_ssb_folded_db == pytest.approx(8.4, abs=0.1)
    assert nb.nf_dsb_db == pytest.approx(nb.nf_ssb_folded_db - 3.0103, abs=1e-3)


def test_nf_project_code0(ps) -> None:  # noqa: ANN001
    # ≈ 27.5–28 dB [±0.7]
    nf = rx_noise(ps, 0).nf_project_db
    assert 27.5 - 0.7 <= nf <= 28.0 + 0.7


def test_noise_floor_and_snr(ps) -> None:  # noqa: ANN001
    # noise floor in 20 MHz / SNR at -82 dBm: -93.7 dBm / 11.7 dB [±0.1]
    rx = compute_budget(ps).rx
    assert rx.noise_maxgain.noise_floor_dbm == pytest.approx(-93.7, abs=0.1)
    assert rx.snr_db_at_pin_min == pytest.approx(11.7, abs=0.1)


def test_iip3_code0(ps) -> None:  # noqa: ANN001
    # -11.4 dBm [±0.1]; shares LNA 18 %, DMIX 46 %, VGA 35 % [±1 %]
    lb = rx_linearity(ps, 0)
    assert lb.iip3_dbm == pytest.approx(-11.4, abs=0.1)
    sh = {c.block: c.share_pct for c in lb.iip3_contributions}
    assert sh["lna"] == pytest.approx(18, abs=1)
    assert sh["dmix"] == pytest.approx(46, abs=1)
    assert sh["vga"] == pytest.approx(35, abs=1)


def test_pin_referred_iip3(ps) -> None:  # noqa: ANN001
    # DMIX / VGA(code 0): -8.1 / -6.9 dBm [±0.1]
    ref = {c.block: c.referred_dbm for c in rx_linearity(ps, 0).iip3_contributions}
    assert ref["lna"] == pytest.approx(-4.0, abs=1e-9)
    assert ref["dmix"] == pytest.approx(-8.1, abs=0.1)
    assert ref["vga"] == pytest.approx(-6.9, abs=0.1)


def test_gain_range(ps) -> None:  # noqa: ANN001
    # 21…77 dB (code 0…28) [exact]
    assert rx_gain_db(ps, 0) == 21.0
    assert rx_gain_db(ps, 28) == 77.0
    assert vga_gain_db(ps.rx.vga, 31) == 54.0  # codes 29-31 = 54 dB


def test_agc_codes(ps) -> None:  # noqa: ANN001
    # AGC code at -82 / -30 dBm: 27 / 1 [exact]
    assert agc_code(ps, -82.0) == 27
    assert agc_code(ps, -30.0) == 1


def test_agc_matches_veriloga_law(ps) -> None:  # noqa: ANN001
    """wifi_controller.va: code = clamp(floor((-28 - pin)/2 + 0.5), 0, 28)."""
    import math

    for pin in [x / 4 for x in range(-400, -40)]:
        va = min(max(math.floor((-28.0 - pin) / 2.0 + 0.5), 0), 28)
        assert abs(agc_code(ps, pin) - va) <= 1  # the target is 100 mVrms, not exactly -28 dBV
        if abs(((-28.0 - pin) / 2.0 + 0.5) % 1.0 - 0.5) > 0.05:  # away from a rounding edge
            assert agc_code(ps, pin) == va, pin


def test_level_plan(ps) -> None:  # noqa: ANN001
    # -82 dBm: lna_out / vga_in / adc_in = 0.28 / 0.71 / 283 mVpp; -30 dBm: lna_out / vga_in = 112 / 283 mVpp [±2 %]
    lp = rx_level_plan(ps, [-82.0, -30.0])
    a, b = lp.columns
    assert a.node("lna_out").vpp == pytest.approx(0.28e-3, rel=0.02)
    assert a.node("vga_in").vpp == pytest.approx(0.71e-3, rel=0.02)
    assert a.node("adc_in").vpp == pytest.approx(283e-3, rel=0.02)
    assert b.node("lna_out").vpp == pytest.approx(112e-3, rel=0.02)
    assert b.node("vga_in").vpp == pytest.approx(283e-3, rel=0.02)
    assert a.code == 27 and b.code == 1


def test_level_plan_lpf_option(ps) -> None:  # noqa: ANN001
    off = rx_level_plan(ps, [-60.0], code=20).columns[0]
    on = rx_level_plan(ps, [-60.0], code=20, include_lpf_at_tone=True, tone_offset_hz=9.4e6).columns[0]
    assert on.node("adc_in").vpp / off.node("adc_in").vpp == pytest.approx(10 ** (-0.9027 / 20), rel=1e-3)


def test_effective_measured_changes_budget(ps) -> None:  # noqa: ANN001
    p2 = paths.set_value(ps, "rx.dmix.measured.iip3_vpk", 0.5)
    p2 = paths.set_value(p2, "rx.dmix.source", "measured")
    assert rx_linearity(p2, 0).iip3_dbm < rx_linearity(ps, 0).iip3_dbm - 0.5


def test_block_switches(ps) -> None:  # noqa: ANN001
    ideal = paths.set_value(ps, "rx.dmix.ideal", True)
    nb = rx_noise(ideal, 28)
    assert _rows(nb)["dmix"].pin_vn_nv_rthz == 0.0
    assert {c.block: c.share_pct for c in rx_linearity(ideal, 0).iip3_contributions}["dmix"] == 0.0
    off = paths.set_value(ps, "rx.lna.enabled", False)
    assert rx_gain_db(off, 28) == pytest.approx(62.0)


def test_noise_conventions_selectable(ps) -> None:  # noqa: ANN001
    for conv in ("project", "ssb_folded", "dsb"):
        p2 = paths.set_value(ps, "system.noise_convention", conv)
        nb = compute_budget(p2).rx.noise_maxgain
        assert nb.nf_selected_db == nb.nf_db(conv)
