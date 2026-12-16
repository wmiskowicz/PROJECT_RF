"""Unit helpers and the golden unit values of PLAN.md §10."""

import math

import numpy as np
import pytest

from trxsim import units as u


def test_pin_minus82_dbm_golden() -> None:
    # PLAN §10: -82 dBm at the pin = 25.1 µV pk (50 µVpp) [±0.2 µV]
    v = u.dbm_to_vpk(-82.0)
    assert v == pytest.approx(25.1e-6, abs=0.2e-6)
    assert u.vpk_to_vpp(v) == pytest.approx(50e-6, abs=0.4e-6)


@pytest.mark.parametrize("p_dbm, v_pk", [(-30.0, 10.0e-3), (-22.0, 25.1e-3)])
def test_pin_levels_golden(p_dbm: float, v_pk: float) -> None:
    # PLAN §10: -30 / -22 dBm = 10.0 mV pk / 25.1 mV pk [±1 %]
    assert u.dbm_to_vpk(p_dbm) == pytest.approx(v_pk, rel=0.01)


def test_source_density_golden() -> None:
    # PLAN §10: 0.447 nV/√Hz [±0.002]; kTR_s = 2.0e-19 V²/Hz
    s = u.source_noise_v2_hz(290.0, 50.0)
    assert s == pytest.approx(2.0e-19, rel=0.01)
    assert u.v_to_nv(math.sqrt(s)) == pytest.approx(0.447, abs=0.002)


def test_round_trips() -> None:
    p = np.array([-82.0, -30.0, 0.0, 16.0, 24.0])
    assert np.allclose(u.vpk_to_dbm(u.dbm_to_vpk(p)), p)
    assert u.from_db20(u.db20(3.7)) == pytest.approx(3.7)
    assert u.from_db10(u.db10(3.7)) == pytest.approx(3.7)
    assert u.w_to_dbm(u.dbm_to_w(-17.0)) == pytest.approx(-17.0)
    assert u.vpk_to_vrms(u.vrms_to_vpk(0.07)) == pytest.approx(0.07)
    assert u.vpp_to_vpk(u.vpk_to_vpp(0.5)) == pytest.approx(0.5)
    assert u.v_to_nv(u.nv_to_v(4.0)) == pytest.approx(4.0)
    assert isinstance(u.db20(2.0), float)


def test_power_convention_50_ohm() -> None:
    # P = Vpk²/(2·50): 1 V pk -> 10 mW = +10 dBm
    assert u.vpk_to_dbm(1.0) == pytest.approx(10.0)
    # +16 dBm -> 2.0 V pk (I10)
    assert u.dbm_to_vpk(16.0) == pytest.approx(1.995, abs=1e-3)


def test_lna_noise_from_nf() -> None:
    # v_n² = (F-1)·kTR_s; NF 2 dB -> 0.342 nV/√Hz
    assert u.v_to_nv(math.sqrt(u.lna_vn2_from_nf(2.0))) == pytest.approx(0.342, abs=0.001)


def test_kt_dbm() -> None:
    assert u.kt_dbm_per_hz(290.0) == pytest.approx(-173.98, abs=0.01)


def test_eng() -> None:
    assert u.eng(6e9, "Hz") == "6 GHz"
    assert u.eng(80e-15, "F") == "80 fF"
    assert u.eng(0.0, "V") == "0 V"
