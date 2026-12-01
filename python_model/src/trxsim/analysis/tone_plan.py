"""Two-tone product map and collision check (PLAN.md §7.5, F8).

RX: tones at LO + Δ1, LO + Δ2 are down-converted to Δ1, Δ2. The BB products are listed and
checked:

- a **collision** when two products are closer than ``2·bin`` (``bin = 1/t_meas``);
- a product (other than DC) below the AC-coupling corner;
- a fundamental outside the LPF passband (above ``fc``).

Recommended pair: Δ1 = 3 MHz, Δ2 = 4 MHz (IM3 at 2 / 5 MHz, IM2 at 1 / 7 MHz, HD2 at
6 / 8 MHz: no collisions). Bad example: Δ1 = 1, Δ2 = 2 MHz (IM2 at 1 MHz lands on Δ1).
"""

from __future__ import annotations

from dataclasses import dataclass

from trxsim.analysis import filters
from trxsim.params.schema import ParamSet, effective_set

DEFAULT_PAIR_HZ: tuple[float, float] = (3.0e6, 4.0e6)
BAD_EXAMPLE_PAIR_HZ: tuple[float, float] = (1.0e6, 2.0e6)


@dataclass(frozen=True)
class Product:
    """One spectral line: name (e.g. ``"IM3 2Δ1−Δ2"``), frequency, kind and domain."""

    name: str
    f_hz: float
    kind: str        # fund, im2, im3, hd2, hd3, dc, image, lo, sideband
    domain: str      # bb or rf


@dataclass(frozen=True)
class Flag:
    """A problem found by the checker."""

    kind: str        # collision, below_ac, outside_lpf
    products: tuple[str, ...]
    message: str


@dataclass(frozen=True)
class TonePlan:
    """Products, flags and the bin width used."""

    products: tuple[Product, ...]
    flags: tuple[Flag, ...]
    bin_hz: float

    @property
    def ok(self) -> bool:
        """True when nothing is flagged."""
        return not self.flags


def _collisions(prods: list[Product], min_sep: float) -> list[Flag]:
    out = []
    for i, a in enumerate(prods):
        for b in prods[i + 1:]:
            if a.domain == b.domain and abs(a.f_hz - b.f_hz) < min_sep:
                out.append(Flag("collision", (a.name, b.name),
                                f"{a.name} ({a.f_hz / 1e6:g} MHz) and {b.name} ({b.f_hz / 1e6:g} MHz) "
                                f"are closer than {min_sep / 1e3:g} kHz"))
    return out


def rx_tone_plan(ps: ParamSet, d1_hz: float, d2_hz: float, t_meas_s: float | None = None) -> TonePlan:
    """Product map of an RX two-tone test at LO + Δ1, LO + Δ2 (all at BB after the mixer).

    Lists fundamentals, IM2 (|Δ2−Δ1|, Δ1+Δ2), IM3 (|2Δ1−Δ2|, |2Δ2−Δ1|), HD2, HD3, DC and the
    RF image frequencies LO − Δ (a single real mixer folds them onto Δ).
    """
    eff = effective_set(ps)
    t = eff.sim.t_meas_s if t_meas_s is None else t_meas_s
    bin_hz = 1.0 / t
    f_lo = eff.lo.f_hz
    d1, d2 = float(d1_hz), float(d2_hz)
    bb = [
        Product("Δ1", abs(d1), "fund", "bb"),
        Product("Δ2", abs(d2), "fund", "bb"),
        Product("IM2 Δ2−Δ1", abs(d2 - d1), "im2", "bb"),
        Product("IM2 Δ1+Δ2", abs(d1 + d2), "im2", "bb"),
        Product("IM3 2Δ1−Δ2", abs(2 * d1 - d2), "im3", "bb"),
        Product("IM3 2Δ2−Δ1", abs(2 * d2 - d1), "im3", "bb"),
        Product("HD2 2Δ1", abs(2 * d1), "hd2", "bb"),
        Product("HD2 2Δ2", abs(2 * d2), "hd2", "bb"),
        Product("HD3 3Δ1", abs(3 * d1), "hd3", "bb"),
        Product("HD3 3Δ2", abs(3 * d2), "hd3", "bb"),
        Product("DC", 0.0, "dc", "bb"),
    ]
    rf = [
        Product("image of Δ1", f_lo - d1, "image", "rf"),
        Product("image of Δ2", f_lo - d2, "image", "rf"),
    ]
    flags = _collisions(bb, 2.0 * bin_hz)
    fc_ac = filters.ac_fc_hz(eff.rx.ac)
    for p in bb:
        if p.kind != "dc" and p.f_hz < fc_ac:
            flags.append(Flag("below_ac", (p.name,),
                              f"{p.name} ({p.f_hz / 1e3:g} kHz) is below the AC-coupling corner "
                              f"({fc_ac / 1e3:.1f} kHz)"))
    if eff.rx.lpf.enabled:
        for p in bb:
            if p.kind == "fund" and p.f_hz > eff.rx.lpf.fc_hz:
                flags.append(Flag("outside_lpf", (p.name,),
                                  f"{p.name} ({p.f_hz / 1e6:g} MHz) is above the LPF corner "
                                  f"({eff.rx.lpf.fc_hz / 1e6:g} MHz)"))
    return TonePlan(products=tuple(bb + rf), flags=tuple(flags), bin_hz=bin_hz)


def tx_tone_plan(ps: ParamSet, f1_hz: float, f2_hz: float, t_meas_s: float | None = None) -> TonePlan:
    """Product map of a TX two-tone test with BB tones f1, f2 (RF lines around the LO).

    Lists both sidebands of each tone (no I/Q), IM3 and BB-IM2/HD2 sidebands, LO feedthrough
    and the LO harmonics 2·LO and 3·LO. Collisions use the same ``2·bin`` rule.
    """
    eff = effective_set(ps)
    t = eff.sim.t_meas_s if t_meas_s is None else t_meas_s
    bin_hz = 1.0 / t
    lo = eff.lo.f_hz
    f1, f2 = abs(float(f1_hz)), abs(float(f2_hz))
    im_a, im_b = abs(2 * f1 - f2), abs(2 * f2 - f1)
    rf = [
        Product("LO+f1", lo + f1, "sideband", "rf"), Product("LO−f1", lo - f1, "sideband", "rf"),
        Product("LO+f2", lo + f2, "sideband", "rf"), Product("LO−f2", lo - f2, "sideband", "rf"),
        Product("LO+(2f1−f2)", lo + im_a, "im3", "rf"), Product("LO−(2f1−f2)", lo - im_a, "im3", "rf"),
        Product("LO+(2f2−f1)", lo + im_b, "im3", "rf"), Product("LO−(2f2−f1)", lo - im_b, "im3", "rf"),
        Product("LO+|f2−f1|", lo + abs(f2 - f1), "im2", "rf"), Product("LO−|f2−f1|", lo - abs(f2 - f1), "im2", "rf"),
        Product("LO+2f1", lo + 2 * f1, "hd2", "rf"), Product("LO−2f1", lo - 2 * f1, "hd2", "rf"),
        Product("LO+2f2", lo + 2 * f2, "hd2", "rf"), Product("LO−2f2", lo - 2 * f2, "hd2", "rf"),
        Product("LO feedthrough", lo, "lo", "rf"),
        Product("2·LO", 2 * lo, "lo", "rf"), Product("3·LO", 3 * lo, "lo", "rf"),
    ]
    return TonePlan(products=tuple(rf), flags=tuple(_collisions(rf, 2.0 * bin_hz)), bin_hz=bin_hz)
