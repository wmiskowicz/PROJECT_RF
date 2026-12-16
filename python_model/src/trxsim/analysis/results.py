"""Result objects of the analytic engine (PLAN.md §7.6).

Frozen dataclasses with ``to_dict()``. They are read by the GUI tables, the CLI JSON output,
the requirement checker (through :meth:`BudgetResults.metrics`) and the report.

Units are in the field names. Levels are differential peak voltages unless the name says
``dbm`` (50 Ω port power). Unavailable values are ``math.inf`` (e.g. the IIP3 of a chain
whose blocks are all ideal) or ``None`` (not applicable).

FROZEN after the tag ``phase2-freeze``.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass, field
from typing import Any, Literal

#: Requirement status words, identical to the ``\\req[status]`` macro of the LaTeX documents.
Status = Literal["met", "not met", "open", "waived"]
#: NF conventions of PLAN.md §7.2.
NoiseConvention = Literal["project", "ssb_folded", "dsb"]


class _Dict:
    """Mixin: ``to_dict()`` = :func:`dataclasses.asdict` (nested dataclasses and tuples)."""

    def to_dict(self) -> dict[str, Any]:
        """Plain dict (JSON-serialisable apart from ``inf``/``nan`` floats)."""
        return dataclasses.asdict(self)  # type: ignore[call-overload]


# =========================================================================================
# RX
# =========================================================================================

@dataclass(frozen=True)
class NoiseContribution(_Dict):
    """One row of the RX noise table (all densities are differential voltage densities).

    ``pin_vn_nv_rthz`` is the contribution referred to the RX input pin,
    ``sqrt(c_i) = v_i / G_before``. Shares are in % of the numerator of each convention
    (the ``dsb`` shares equal the ``ssb_folded`` shares).
    """

    block: str                    # "source", "lna", "dmix", "vga", "adc"
    gain_before_db: float         # voltage gain from the pin to the block input
    own_vn_nv_rthz: float         # block's own input-referred density
    pin_vn_nv_rthz: float         # referred to the pin
    share_project_pct: float
    share_folded_pct: float


@dataclass(frozen=True)
class NoiseBreakdown(_Dict):
    """RX noise at one VGA code, in the three conventions of PLAN.md §7.2."""

    code: int
    vga_gain_db: float
    rx_gain_db: float                          # pin → ADC input
    contributions: tuple[NoiseContribution, ...]
    s_src_v2_hz: float                         # k·T·R_s
    nf_project_db: float                       # F = (S + Σc) / S
    nf_ssb_folded_db: float                    # F = (2S + 2c_lna + c_dmix + c_vga + c_adc) / S
    nf_dsb_db: float                           # F_ssb_folded / 2
    convention: NoiseConvention                # the one used for the checks
    nf_selected_db: float
    noise_bw_hz: float                         # channel bandwidth used for the floor
    noise_floor_dbm: float                     # 10log10(kT/1mW) + 10log10(BW) + NF_selected
    sensitivity_dbm: float                     # noise floor + required SNR

    def nf_db(self, convention: NoiseConvention) -> float:
        """NF [dB] in the given convention."""
        return {"project": self.nf_project_db, "ssb_folded": self.nf_ssb_folded_db,
                "dsb": self.nf_dsb_db}[convention]


@dataclass(frozen=True)
class IpContribution(_Dict):
    """One stage of an intercept / compression cascade.

    ``local_vpk`` is the block's own point at its input (RX) or output (TX) [V pk diff];
    ``referred_vpk`` / ``referred_dbm`` are referred to the RX pin (RX) or to the antenna (TX).
    ``share_pct`` = (1/A_i²) / Σ(1/A_j²).
    """

    block: str
    local_vpk: float
    referred_vpk: float
    referred_dbm: float
    share_pct: float


@dataclass(frozen=True)
class LinearityBreakdown(_Dict):
    """RX linearity at one VGA code, referred to the pin (PLAN.md §7.3).

    Cascade (coherent worst case): ``1/A² = Σ 1/A_i²``. The ADC clipping level is shown
    separately (``adc_clip_pin_dbm``) and is not part of ``ip1db_dbm``.
    """

    code: int
    vga_gain_db: float
    iip3_dbm: float
    iip3_contributions: tuple[IpContribution, ...]
    ip1db_dbm: float
    ip1db_contributions: tuple[IpContribution, ...]
    adc_clip_pin_dbm: float      # Pin at which the ADC input reaches fs_vpp_diff/2
    iip2_dbm: float              # DMIX only, given at the RX input


@dataclass(frozen=True)
class NodeLevel(_Dict):
    """Amplitude of the wanted tone at one node, and its headroom.

    ``headroom_db`` = 20·log10(limit / vpk), where the limit is ``headroom_ref``
    (the IP1dB of the next block, the VGA OP1dB, or the ADC full scale).
    """

    node: str
    vpk: float
    vpp: float
    headroom_db: float
    headroom_ref: str


@dataclass(frozen=True)
class LevelPlanColumn(_Dict):
    """Level plan for one input power."""

    pin_dbm: float
    code: int
    vga_gain_db: float
    nodes: tuple[NodeLevel, ...]

    def node(self, name: str) -> NodeLevel:
        """Row of one node."""
        for n in self.nodes:
            if n.node == name:
                return n
        raise KeyError(name)


@dataclass(frozen=True)
class LevelPlan(_Dict):
    """RX level plan: one column per input power (PLAN.md §7.1)."""

    columns: tuple[LevelPlanColumn, ...]
    include_lpf_at_tone: bool
    tone_offset_hz: float


@dataclass(frozen=True)
class RxBudget(_Dict):
    """Complete RX budget. Scalar fields are the metrics ``rx.<name>`` of the checker."""

    pin_dbm: float                   # user input power
    code: int                        # VGA code at pin_dbm (AGC or manual or forced)
    vga_gain_db: float
    gain_db: float                   # pin → ADC at `code`
    gain_db_mincode: float
    gain_db_maxcode: float
    agc_code_pin_min: int            # AGC code at system.rx_pin_min_dbm
    agc_code_pin_max: int
    agc_error_db_worst: float        # |level at ADC / AGC target| [dB], worst of pin min/max
    snr_db: float                    # at pin_dbm, with the noise at `code`
    snr_db_at_pin_min: float         # at rx_pin_min_dbm and max gain
    nf_selected_db_maxgain: float
    iip3_dbm_mingain: float
    ip1db_dbm_mingain: float
    iip2_dbm: float
    adc_clip_pin_dbm_mingain: float
    sensitivity_dbm: float           # at max gain
    ac_fc_hz: float
    lpf_att_db_20mhz: float          # positive = attenuation
    lpf_att_db_70mhz: float
    lpf_loss_db_band_edge: float     # attenuation at the occupied band edge (9.4 MHz)
    lpf_gd_var_ns: float             # LPF group-delay variation 0 … channel_bw/2
    noise: NoiseBreakdown            # at `code`
    noise_maxgain: NoiseBreakdown
    noise_mingain: NoiseBreakdown
    linearity: LinearityBreakdown    # at `code`
    linearity_mingain: LinearityBreakdown
    level_plan: LevelPlan


# =========================================================================================
# TX
# =========================================================================================

@dataclass(frozen=True)
class TxLevelRow(_Dict):
    """TX level at one node (wanted sideband). ``dbm`` only for the 50 Ω output."""

    node: str
    gain_db: float                 # gain of the block that drives this node
    vpk: float
    dbm: float | None
    op1db_local_vpk: float | None  # OP1dB of the driving block at this node
    backoff_db: float | None       # 20log10(op1db_local / vpk)


@dataclass(frozen=True)
class StageMargin(_Dict):
    """BUD-05: compression of a pre-PA stage referred to the PA output vs. the PA OP1dB."""

    block: str
    op1db_ant_dbm: float
    margin_db: float


@dataclass(frozen=True)
class TxBudget(_Dict):
    """Complete TX budget (PLAN.md §7.4). Scalar fields are the metrics ``tx.<name>``."""

    v_dac_vpk: float
    rows: tuple[TxLevelRow, ...]
    pout_dbm: float
    pout_error_db: float             # |pout − system.tx_pout_dbm|
    op1db_dbm: float                 # chain OP1dB at the antenna
    op1db_contributions: tuple[IpContribution, ...]
    backoff_db: float                # op1db_dbm − pout_dbm
    prepa_margins: tuple[StageMargin, ...]
    prepa_margin_db_min: float
    pa_ip1db_vpk: float              # PA input amplitude at the PA P1dB
    unwanted_sideband_dbm: float
    unwanted_sideband_dbc: float
    lo_ft_dbm: float
    bpf_att_db_12g: float            # relative to f0, positive = attenuation
    bpf_att_db_18g: float
    pae_pct: float
    dac_peak_vpk: float              # V_dac · 10^(PAPR/20)
    dac_peak_headroom_db: float      # 20log10((fs_vpp/2) / dac_peak); ≥ 0 = no clipping


# =========================================================================================
# LO, power
# =========================================================================================

@dataclass(frozen=True)
class LoBudget(_Dict):
    """DCO settings (same law as wifi_controller.va) and LO phase-noise summary."""

    f_target_hz: float
    dco_code: int
    vtune_v: float
    f_res_hz: float
    vtune_in_range: bool             # 0 … 1.1 V
    f_in_tune_range: bool            # tune_min_hz … tune_max_hz
    vtune_at_tune_min_v: float       # DCO vtune needed at tune_min_hz (LO-12 range)
    vtune_at_tune_max_v: float       # DCO vtune needed at tune_max_hz
    tune_range_ok: bool              # both band edges reachable with vtune in 0 … 1.1 V
    phase_rms_rad: float             # integrated 10 kHz … 10 MHz
    phase_rms_deg: float
    evm_limit_pct: float             # ≈ φ_rms
    evm_limit_db: float


@dataclass(frozen=True)
class PowerItem(_Dict):
    """DC power of one block in one mode."""

    mode: Literal["rx", "tx"]
    block: str
    current_ma: float
    vdd_v: float
    power_mw: float


@dataclass(frozen=True)
class PowerBudget(_Dict):
    """DC power per mode (BUD-08, BUD-09)."""

    items: tuple[PowerItem, ...]
    rx_mw: float
    tx_mw: float


# =========================================================================================
# Requirements and the whole budget
# =========================================================================================

@dataclass(frozen=True)
class ReqResult(_Dict):
    """One evaluated requirement. ``margin`` is signed: positive = met."""

    id: str
    text: str
    value: float | None
    limit: float | tuple[float, float]
    op: str
    unit: str
    margin: float | None
    status: Status
    metric: str = ""
    parameter: str = ""     # short parameter name (\req second argument), e.g. "RX linearity"
    ref: str = ""           # parent requirement(s), e.g. "SYS-08"


@dataclass(frozen=True)
class BudgetResults(_Dict):
    """Everything the analytic engine computes for one parameter set."""

    rx: RxBudget
    tx: TxBudget
    lo: LoBudget
    power: PowerBudget
    warnings: tuple[str, ...] = field(default=())

    def metrics(self) -> dict[str, float]:
        """Flat dict of the scalar results, keyed ``"rx.nf_selected_db_maxgain"`` etc.

        These keys are the ``metric`` names of the requirement file (PLAN.md §9) and the
        Y choices of the sweeps. Nested result objects are flattened too
        (``"rx.noise.nf_ssb_folded_db"``, ``"rx.linearity.iip3_dbm"`` at the operating code);
        tuples (tables) are skipped. Booleans become 0/1.
        """
        out: dict[str, float] = {}

        def walk(prefix: str, obj: Any) -> None:
            for f in dataclasses.fields(obj):
                v = getattr(obj, f.name)
                key = f"{prefix}.{f.name}"
                if isinstance(v, (bool, int, float)):
                    out[key] = float(v)
                elif dataclasses.is_dataclass(v) and not isinstance(v, type):
                    walk(key, v)

        for prefix, obj in (("rx", self.rx), ("tx", self.tx), ("lo", self.lo), ("power", self.power)):
            walk(prefix, obj)
        return out
