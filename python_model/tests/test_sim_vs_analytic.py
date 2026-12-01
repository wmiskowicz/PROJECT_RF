"""Simulation vs. analytic engine (PLAN.md §10, "Simulation vs. analytic"). Noise off unless stated.

Two plan points are checked together with the cause of their deviation:

- RX gain at −60 dBm / code 20: the VGA output is 0.355 V pk, only 13 dB below its OIP3
  (1.6 V), so the VGA cubic compresses the tone by 0.44 dB. The small-signal comparison is
  made at −70 dBm (same code and offset); the −60 dBm point is compared with the analytic
  gain plus the VGA cubic describing function.
- TX Pout and OP1dB: the analytic cascade assumes one CW tone per stage. One real up-mixer
  sends two sidebands, so the DRV and PA see a two-tone signal. Pout and OP1dB are therefore
  measured with the ideal I/Q drive (``quadrature=True``, one sideband); the double-sideband
  run checks the sideband balance and the LO feedthrough. The analytic ``1/A² = Σ 1/A_i²``
  cascade is exact for cubic stages: the ±1 dB check uses the cubic PA model; the default
  Rapp PA is checked against the product of the stage curves.
"""

from __future__ import annotations

import math
import time

import numpy as np
import pytest

from trxsim import units
from trxsim.analysis.rx_cascade import rx_gain_db, rx_linearity, rx_noise
from trxsim.analysis.tx_cascade import tx_budget
from trxsim.params.io import load_default
from trxsim.params.schema import ParamSet
from trxsim.sim import measure
from trxsim.sim.engine import run_rx, run_tx, simulate_tx
from trxsim.sim.nonlinear import iip3_from_op1db, rapp, rapp_asat
from trxsim.sim.signal import RxStimulus, TxStimulus


def _quiet() -> ParamSet:
    ps = load_default()
    ps.sim.noise_enabled = False
    return ps


# --- RX ------------------------------------------------------------------------------------

def test_rx_gain_small_signal_code20() -> None:
    ps = _quiet()
    g = measure.rx_tone_gain_db(ps, -70.0, 1.0e6, code=20)
    assert g == pytest.approx(rx_gain_db(ps, 20), abs=0.2)


def test_rx_gain_plan_point_is_vga_compression() -> None:
    """−60 dBm, Δ = 1 MHz, code 20: analytic gain + VGA cubic describing function ``1 − (A_out/OIP3)²``."""
    ps = _quiet()
    g_an = rx_gain_db(ps, 20)
    a_out = float(units.dbm_to_vpk(-60.0)) * 10 ** (g_an / 20)
    df_db = 20 * math.log10(1 - (a_out / ps.rx.vga.oip3_vpk) ** 2)
    assert df_db == pytest.approx(-0.44, abs=0.01)
    g = measure.rx_tone_gain_db(ps, -60.0, 1.0e6, code=20)
    assert g == pytest.approx(g_an + df_db, abs=0.1)


def test_rx_iip3_two_tone_code0() -> None:
    ps = load_default()
    tt = measure.iip3_two_tone(ps, [-45.0, -40.0, -35.0], 3.0e6, 4.0e6, code=0)
    assert tt.used.all()
    assert tt.iip3_dbm == pytest.approx(rx_linearity(ps, 0).iip3_dbm, abs=1.0)
    assert tt.iip3_dbm == pytest.approx(-11.4, abs=0.2)


def test_rx_p1db_code0() -> None:
    ps = load_default()
    sw = measure.rx_compression_sweep(ps, np.r_[-50.0, np.arange(-26.0, -16.0, 1.0)], code=0)
    assert sw.p1db_in == pytest.approx(rx_linearity(ps, 0).ip1db_dbm, abs=1.0)


def test_rx_nf_ssb_folded_maxgain() -> None:
    """White noise only, 3 seeds; 50 µs window (statistical spread ≈ 0.12 dB rms)."""
    ps = load_default()
    nf = measure.nf_sim(ps, seeds=(1, 2, 3), t_meas_s=50e-6)
    assert nf.nf_ssb_folded_db == pytest.approx(rx_noise(ps, ps.rx.vga.code_max).nf_ssb_folded_db, abs=0.5)


# --- TX ------------------------------------------------------------------------------------

def test_tx_pout_nominal_single_sideband() -> None:
    ps = _quiet()
    sim = simulate_tx(ps, TxStimulus(kind="tone"), probes={"tx_out"}, quadrature=True)
    t = measure.tx_tones(sim)
    assert t.wanted_dbm == pytest.approx(tx_budget(ps).pout_dbm, abs=0.2)
    assert t.wanted_dbm == pytest.approx(16.0, abs=0.2)


def _stage_values(ps: ParamSet) -> dict[str, float]:
    """Gains and intercepts of the TX stage models, read from the parameter set."""
    tx, z0 = ps.tx, ps.system.z0_ohm
    gc = float(units.from_db20(tx.umix.conv_gain_db))
    gd = float(units.from_db20(tx.drv.gain_db))
    return dict(
        gc=gc, l_bpf=float(units.from_db20(-tx.bpf.loss_db)), gd=gd,
        gp=float(units.from_db20(tx.pa.gain_db)),
        iip3_umix=iip3_from_op1db(tx.umix.op1db_vpk, gc), iip3_drv=iip3_from_op1db(tx.drv.op1db_vpk, gd),
        asat=rapp_asat(float(units.dbm_to_vpk(tx.pa.op1db_dbm, z0)), tx.pa.rapp_p), p=tx.pa.rapp_p,
        v_nom=float(units.vrms_to_vpk(tx.dac.level_vrms_diff)), z0=z0,
    )


def _dsb_pout_model_dbm(ps: ParamSet, a_bb: float) -> float:
    """Per-sideband Pout of the real (double-sideband) chain from the stage models.

    UMIX: CW cubic on the baseband tone, ``A(1 − (A/A_iip3)²)·G_c`` (each sideband). DRV: two
    equal tones, cubic describing function ``1 − 3(b/A_iip3)²``. PA: Rapp on the two-tone
    envelope ``2c·|cos θ|``; per-tone output = ``mean(G(2c|cos θ|)·2c·cos²θ)``.
    """
    v = _stage_values(ps)
    b = v["gc"] * a_bb * (1 - (a_bb / v["iip3_umix"]) ** 2) * v["l_bpf"]
    c = v["gd"] * b * (1 - 3 * (b / v["iip3_drv"]) ** 2)
    th = np.linspace(0.0, 2 * np.pi, 4096, endpoint=False)
    x = 2 * c * np.cos(th)
    out = float(np.mean(rapp(x, v["gp"], v["asat"], v["p"]) * np.cos(th)))
    return float(units.vpk_to_dbm(out, v["z0"]))


def test_tx_dsb_sidebands_and_lo_feedthrough() -> None:
    ps = _quiet()
    t = measure.tx_tones(run_tx(ps, TxStimulus(kind="tone"), probes={"tx_out"}))
    assert abs(t.unwanted_dbm - t.wanted_dbm) <= 0.5
    assert t.lo_ft_dbc == pytest.approx(ps.tx.umix.lo_ft_dbc, abs=1.0)
    # two sidebands load the DRV and PA: the wanted sideband follows the two-tone stage models
    assert t.wanted_dbm == pytest.approx(_dsb_pout_model_dbm(ps, _stage_values(ps)["v_nom"]), abs=0.1)


def _tx_amps() -> np.ndarray:
    return 0.1 * 10 ** (np.r_[-20.0, np.arange(3.0, 12.5, 0.5)] / 20)


def test_tx_op1db_cubic_pa_vs_analytic() -> None:
    ps = load_default()
    ps.tx.pa.model = "cubic"
    sw = measure.tx_compression_sweep(ps, _tx_amps(), quadrature=True)
    assert sw.p1db_out == pytest.approx(tx_budget(ps).op1db_dbm, abs=1.0)


def test_tx_compression_rapp_pa_matches_stage_curves() -> None:
    """Default Rapp PA, I/Q drive: the swept chain equals the product of the stage curves (UMIX and
    DRV cubic describing functions, PA Rapp) within 0.1 dB, and the analytic OP1dB is conservative."""
    ps = load_default()
    amps = _tx_amps()
    sw = measure.tx_compression_sweep(ps, amps, quadrature=True)
    v = _stage_values(ps)
    y1 = v["gc"] * amps * (1 - (amps / v["iip3_umix"]) ** 2) * v["l_bpf"]
    y2 = v["gd"] * y1 * (1 - (y1 / v["iip3_drv"]) ** 2)
    y3 = rapp(y2, v["gp"], v["asat"], v["p"])
    model_dbm = np.asarray(units.vpk_to_dbm(y3, v["z0"]))
    assert sw.y == pytest.approx(model_dbm, abs=0.1)
    assert sw.p1db_out >= tx_budget(ps).op1db_dbm


# --- runtime -------------------------------------------------------------------------------

@pytest.mark.slow
def test_runtime_rx_tone_default() -> None:
    ps = load_default()
    run_rx(ps, RxStimulus())                     # warm-up (imports, FFT plans)
    t = time.perf_counter()
    sim = run_rx(ps, RxStimulus())
    dt = time.perf_counter() - t
    assert len(sim.signals) == 8
    assert dt < 2.0


@pytest.mark.slow
def test_runtime_tx_tone_default() -> None:
    ps = load_default()
    t = time.perf_counter()
    run_tx(ps, TxStimulus())
    assert time.perf_counter() - t < 3.0


@pytest.mark.slow
def test_rx_nf_long_window() -> None:
    """Longer window (100 µs × 3 seeds): spread ≈ 0.08 dB."""
    ps = load_default()
    nf = measure.nf_sim(ps, seeds=(1, 2, 3), t_meas_s=100e-6)
    assert nf.nf_ssb_folded_db == pytest.approx(rx_noise(ps, ps.rx.vga.code_max).nf_ssb_folded_db, abs=0.3)
