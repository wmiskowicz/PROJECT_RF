"""Tone-plan checker (PLAN.md §7.5)."""

import pytest

from trxsim.analysis.tone_plan import BAD_EXAMPLE_PAIR_HZ, DEFAULT_PAIR_HZ, rx_tone_plan, tx_tone_plan
from trxsim.params.io import load_default


@pytest.fixture(scope="module")
def ps():  # noqa: ANN201
    return load_default()


def test_default_pair_has_no_collisions(ps) -> None:  # noqa: ANN001
    tp = rx_tone_plan(ps, *DEFAULT_PAIR_HZ)
    assert tp.ok, [f.message for f in tp.flags]
    f = {p.name: p.f_hz for p in tp.products}
    assert (f["IM3 2Δ1−Δ2"], f["IM3 2Δ2−Δ1"]) == (2e6, 5e6)
    assert (f["IM2 Δ2−Δ1"], f["IM2 Δ1+Δ2"]) == (1e6, 7e6)
    assert (f["HD2 2Δ1"], f["HD2 2Δ2"]) == (6e6, 8e6)
    assert tp.bin_hz == pytest.approx(100e3)


def test_bad_example_im2_on_d1(ps) -> None:  # noqa: ANN001
    tp = rx_tone_plan(ps, *BAD_EXAMPLE_PAIR_HZ)
    assert not tp.ok
    assert any(f.kind == "collision" and set(f.products) == {"Δ1", "IM2 Δ2−Δ1"} for f in tp.flags)


def test_below_ac_and_outside_lpf(ps) -> None:  # noqa: ANN001
    tp = rx_tone_plan(ps, 50e3, 15e6)
    kinds = {f.kind for f in tp.flags}
    assert "below_ac" in kinds and "outside_lpf" in kinds


def test_close_tones_collide(ps) -> None:  # noqa: ANN001
    tp = rx_tone_plan(ps, 3.0e6, 3.15e6)  # 150 kHz < 2 bins
    assert any(f.kind == "collision" and set(f.products) == {"Δ1", "Δ2"} for f in tp.flags)


def test_tx_plan(ps) -> None:  # noqa: ANN001
    tp = tx_tone_plan(ps, *DEFAULT_PAIR_HZ)
    names = {p.name for p in tp.products}
    assert {"LO+f1", "LO−f1", "LO+|f2−f1|", "LO+2f1", "LO feedthrough", "2·LO"} <= names
    assert tp.ok, [f.message for f in tp.flags]


def test_tx_plan_collision(ps) -> None:  # noqa: ANN001
    # BB 1 / 1.5 MHz: IM3 2f2−f1 = 2 MHz lands on HD2 2f1 = 2 MHz
    tp = tx_tone_plan(ps, 1e6, 1.5e6)
    assert any({"LO+(2f2−f1)", "LO+2f1"} == set(f.products) for f in tp.flags)
