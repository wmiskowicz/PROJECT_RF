"""TX and power golden values of PLAN.md §10 (default preset). Expected values must not be edited."""

import math

import pytest

from trxsim.analysis.tx_cascade import image_rejection_db, power_budget, tx_budget
from trxsim.params import paths
from trxsim.params.io import load_default


@pytest.fixture(scope="module")
def ps():  # noqa: ANN201
    return load_default()


def test_pout_nominal(ps) -> None:  # noqa: ANN001
    # TX Pout at the nominal DAC level: +16.0 dBm (V_out = 1.995 V pk) [±0.05]
    tx = tx_budget(ps)
    assert tx.pout_dbm == pytest.approx(16.0, abs=0.05)
    assert tx.rows[-1].vpk == pytest.approx(1.995, abs=0.0115)  # ±0.05 dB


def test_pa_input_at_p1db(ps) -> None:  # noqa: ANN001
    # PA input at the PA P1dB: 1.41 V pk diff. [±0.02]
    assert tx_budget(ps).pa_ip1db_vpk == pytest.approx(1.41, abs=0.02)


def test_power(ps) -> None:  # noqa: ANN001
    # RX / TX: 40.7 mW / 398.4 mW [±0.1]
    pw = power_budget(ps)
    assert pw.rx_mw == pytest.approx(40.7, abs=0.1)
    assert pw.tx_mw == pytest.approx(398.4, abs=0.1)


def test_pae(ps) -> None:  # noqa: ANN001
    # PAE = 40 mW / 350 mW = 11.4 % [±0.1]
    assert tx_budget(ps).pae_pct == pytest.approx(11.4, abs=0.1)


def test_op1db_cascade_formula(ps) -> None:  # noqa: ANN001
    tx = tx_budget(ps)
    g_drv, g_pa = 10 ** (14 / 20), 10 ** (12 / 20)
    a = [0.4 * g_drv * g_pa, 1.6 * g_pa, math.sqrt(2 * 50 * 10 ** (24 / 10) * 1e-3)]
    a_tot = 1 / math.sqrt(sum(1 / x**2 for x in a))
    assert tx.op1db_dbm == pytest.approx(10 * math.log10(a_tot**2 / 100 / 1e-3), abs=1e-9)
    assert tx.backoff_db == pytest.approx(tx.op1db_dbm - tx.pout_dbm)
    m = {s.block: s.margin_db for s in tx.prepa_margins}
    assert m["drv"] == pytest.approx(10 * math.log10((1.6 * g_pa) ** 2 / 100 / 1e-3) - 24.0)
    assert tx.prepa_margin_db_min == min(m.values())


def test_spurs(ps) -> None:  # noqa: ANN001
    tx = tx_budget(ps)
    assert tx.unwanted_sideband_dbm == tx.pout_dbm
    assert tx.lo_ft_dbm == pytest.approx(tx.pout_dbm - 30.0)


def test_dac_peak(ps) -> None:  # noqa: ANN001
    tx = tx_budget(ps)
    assert tx.dac_peak_vpk == pytest.approx(0.07 * math.sqrt(2) * 10 ** 0.5)
    assert tx.dac_peak_headroom_db > 0


def test_switches(ps) -> None:  # noqa: ANN001
    ideal = paths.set_value(ps, "tx.drv.ideal", True)
    assert {c.block: c.share_pct for c in tx_budget(ideal).op1db_contributions}["drv"] == 0.0
    off = paths.set_value(ps, "tx.pa.enabled", False)
    assert tx_budget(off).pout_dbm == pytest.approx(tx_budget(ps).pout_dbm - 12.0)


def test_image_rejection() -> None:
    assert image_rejection_db(0.0, 0.0) == math.inf
    # 0.2 dB / 1 deg -> ~ 36.6 dB
    assert image_rejection_db(0.2, 1.0) == pytest.approx(36.6, abs=0.3)
