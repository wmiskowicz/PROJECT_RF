"""Filter golden values of PLAN.md §10 and filter helpers."""

import numpy as np
import pytest
from scipy import signal

from trxsim.analysis import filters
from trxsim.params.io import load_default
from trxsim.params.schema import LpfParams


@pytest.fixture(scope="module")
def ps():  # noqa: ANN201
    return load_default()


def test_lpf_butter3_golden(ps) -> None:  # noqa: ANN001
    # -0.9 dB @ 9.4 MHz, -13.5 dB @ 20 MHz, -46 dB @ 70 MHz [±0.1]
    m = filters.lpf_mag_db(ps.rx.lpf, [9.4e6, 20e6, 70e6])
    assert m[0] == pytest.approx(-0.9, abs=0.1)
    assert m[1] == pytest.approx(-13.5, abs=0.1)
    assert m[2] == pytest.approx(-46.0, abs=0.1)
    assert filters.lpf_mag_db(ps.rx.lpf, [12e6])[0] == pytest.approx(-3.0103, abs=1e-3)


def test_ac_coupling_fc(ps) -> None:  # noqa: ANN001
    # 99.5 kHz [±0.5]
    assert filters.ac_fc_hz(ps.rx.ac) == pytest.approx(99.5e3, abs=0.5e3)
    assert filters.ac_mag_db(ps.rx.ac, [filters.ac_fc_hz(ps.rx.ac)])[0] == pytest.approx(-3.0103, abs=1e-3)


def test_bpf_q7_golden(ps) -> None:  # noqa: ANN001
    # Q = 7 at 12 / 18 GHz: >= 20 dB (20.5) / >= 25 dB (25.4) [±0.2]
    assert filters.bpf_attenuation_db(ps.tx.bpf, 12e9) == pytest.approx(20.5, abs=0.2)
    assert filters.bpf_attenuation_db(ps.tx.bpf, 18e9) == pytest.approx(25.4, abs=0.2)


def test_bpf_closed_form_equals_zpk() -> None:
    f = np.array([1e9, 5.9e9, 6e9, 6.1e9, 12e9, 18e9])
    for order in (2, 4):
        zpk = filters.rlc_bandpass_zpk(6e9, 7.0, order)
        assert np.allclose(filters.mag_db(zpk, f), filters.rlc_bandpass_mag_db(6e9, 7.0, order, f), atol=1e-9)
    assert filters.rlc_bandpass_mag_db(6e9, 7.0, 2, [6e9])[0] == pytest.approx(0.0, abs=1e-12)


def test_group_delay_matches_numeric() -> None:
    p = LpfParams()
    zpk = filters.lpf_zpk(p)
    f = np.linspace(0.1e6, 10e6, 200)
    w = 2 * np.pi * f
    _, h = signal.freqs_zpk(*zpk, worN=w)
    num = -np.gradient(np.unwrap(np.angle(h)), w)
    assert np.allclose(filters.group_delay(zpk, f), num, rtol=1e-3)


def test_gd_variation_reasonable(ps) -> None:  # noqa: ANN001
    v = filters.lpf_gd_variation_s(ps.rx.lpf, 10e6)
    assert 0 < v < 50e-9


@pytest.mark.parametrize("ftype", ["butter", "cheby1", "bessel"])
def test_lpf_types_dc_gain_0db(ftype: str) -> None:
    p = LpfParams(type=ftype)
    assert filters.lpf_mag_db(p, [1.0])[0] == pytest.approx(0.0, abs=1e-6)


def test_disabled_filters_are_flat(ps) -> None:  # noqa: ANN001
    lpf = ps.rx.lpf.model_copy(update={"enabled": False})
    assert np.all(filters.lpf_mag_db(lpf, [1e6, 70e6]) == 0.0)
