"""Parameter schema of the TRX model (PLAN.md §5, defaults from §6).

Every field is declared once with :func:`P`. The GUI form, the YAML I/O, the sweeps, the
Monte Carlo and the LaTeX export read the metadata stored in ``json_schema_extra``:

- ``unit``, ``label``, ``group`` (one of :data:`GROUPS`), ``req`` (requirement ID),
- ``min`` / ``max`` / ``step`` / ``decimals`` (GUI editor; not enforced by validation),
- ``tol_of``: this field is the tolerance of the named field (Monte Carlo),
- ``assumption``: the value is a model assumption that is not in the LaTeX documentation.

The defaults equal ``presets/latex_v0_4.yaml``. Engines read block parameters only
through :func:`effective`.

FROZEN after the tag ``phase2-freeze``: field names and units must not change.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION: int = 1

#: Property-panel groups, in display order.
GROUPS: tuple[str, ...] = ("Gain", "Noise", "Linearity", "Frequency", "Interface", "Power", "Control", "Model")


def P(
    default: Any,
    *,
    unit: str,
    label: str,
    group: str,
    req: str | None = None,
    min: float | None = None,  # noqa: A002 - name fixed by PLAN.md §5.1
    max: float | None = None,  # noqa: A002
    step: float | None = None,
    decimals: int = 3,
    tol_of: str | None = None,
    assumption: bool = False,
) -> Any:
    """Declare a parameter field with its metadata (PLAN.md §5.1)."""
    if group not in GROUPS:
        raise ValueError(f"unknown group {group!r}")
    return Field(
        default,
        json_schema_extra=dict(
            unit=unit, label=label, group=group, req=req, min=min, max=max, step=step,
            decimals=decimals, tol_of=tol_of, assumption=assumption,
        ),
    )


class _Model(BaseModel):
    """Base for all parameter models: unknown keys are an error, assignment is validated."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)


# =========================================================================================
# Common block base
# =========================================================================================

class BlockBase(_Model):
    """Switches common to every block (PLAN.md §5.2).

    ``enabled=False`` replaces the block by a wire (gain 0 dB, no noise; mixers still
    convert frequency with G_c = 1). ``ideal=True`` keeps the gain and filters but removes
    noise, nonlinearity and leakage (like a Cadence stub). With ``source="measured"`` the
    entries of ``measured`` override the budget fields of the same name.

    ``measured`` holds one value per field. Code-dependent data (e.g. VGA gain per code) is
    not representable; enter the value at the code of interest.
    """

    enabled: bool = True
    ideal: bool = False
    source: Literal["budget", "measured"] = "budget"
    measured: dict[str, float] = Field(default_factory=dict)
    notes: str = ""

    @model_validator(mode="after")
    def _check_measured_keys(self) -> "BlockBase":
        numeric = set(numeric_fields(type(self)))
        bad = sorted(set(self.measured) - numeric)
        if bad:
            raise ValueError(
                f"measured: unknown or non-numeric field(s) {bad}; allowed: {sorted(numeric)}"
            )
        return self


# =========================================================================================
# System, simulation, metadata
# =========================================================================================

class Meta(_Model):
    """Descriptive metadata of a parameter set."""

    name: str = "LaTeX requirements v0.4"
    source: str = "integrator/integrator.tex + block chapters, 2026-11-27"
    author: str = ""
    created: str = "2026-12-01"
    notes: str = "Default set. Values = block budgets."


class SystemParams(_Model):
    """System-level numbers (SYS-xx, BUD-xx).

    ``f_lo_hz`` is the channel frequency of the specification (SYS-02). The engines use
    ``lo.f_hz`` (the LO block, DCO and simulator); the budget warns when the two differ.
    """

    f_lo_hz: float = P(6.0e9, unit="Hz", label="LO frequency", group="Frequency", req="SYS-02")
    channel_bw_hz: float = P(20.0e6, unit="Hz", label="Channel bandwidth", group="Frequency", req="SYS-02")
    noise_bw_lo_hz: float = P(1.0e6, unit="Hz", label="Noise integration start", group="Noise", req="DMIX-14")
    noise_bw_hi_hz: float = P(10.0e6, unit="Hz", label="Noise integration stop", group="Noise", req="DMIX-14")
    temperature_k: float = P(290.0, unit="K", label="Noise temperature", group="Noise", min=0.0)
    z0_ohm: float = P(50.0, unit="Ω", label="Port impedance", group="Interface", req="SYS-05")
    vdd_v: float = P(1.1, unit="V", label="Core supply", group="Power", req="SYS-04")
    vdd_pa_v: float = P(2.0, unit="V", label="PA supply", group="Power", req="SYS-04")
    rx_pin_min_dbm: float = P(-82.0, unit="dBm", label="RX input min", group="Gain", req="SYS-07")
    rx_pin_max_dbm: float = P(-30.0, unit="dBm", label="RX input max", group="Gain", req="SYS-07")
    rx_p1db_target_dbm: float = P(-22.0, unit="dBm", label="RX P1dB target", group="Linearity", req="BUD-02")
    tx_pout_dbm: float = P(16.0, unit="dBm", label="TX output power", group="Gain", req="SYS-08")
    tx_backoff_db: float = P(8.0, unit="dB", label="TX back-off", group="Linearity", req="SYS-08")
    papr_db: float = P(10.0, unit="dB", label="OFDM PAPR", group="Model")
    required_snr_db: float = P(9.0, unit="dB", label="SNR at sensitivity", group="Noise", assumption=True)
    noise_convention: Literal["project", "ssb_folded", "dsb"] = P(
        "project", unit="", label="NF convention for checks", group="Noise"
    )


class SimParams(_Model):
    """Simulator settings (PLAN.md §8)."""

    fs_rf_hz: float = P(48.0e9, unit="Hz", label="RF sample rate", group="Model", assumption=True)
    fs_bb_hz: float = P(240.0e6, unit="Hz", label="BB sample rate", group="Model", assumption=True)
    t_settle_s: float = P(2.0e-6, unit="s", label="Settle time", group="Model")
    t_meas_s: float = P(10.0e-6, unit="s", label="Measurement window", group="Model")
    seed: int = P(1, unit="", label="Random seed", group="Model")
    noise_enabled: bool = P(True, unit="", label="Noise", group="Model")
    flicker_enabled: bool = P(False, unit="", label="Flicker noise", group="Model")
    phase_noise_enabled: bool = P(False, unit="", label="LO phase noise", group="Model")


# =========================================================================================
# LO
# =========================================================================================

class LoParams(BlockBase):
    """Shared LO (TDD) and the DCO model of ``wifi_controller.va``.

    ``f_hz`` is the LO frequency used by every engine (authority over ``system.f_lo_hz``).
    """

    f_hz: float = P(6.0e9, unit="Hz", label="LO frequency", group="Frequency", req="LO-12")
    amp_vpp_diff: float = P(1.0, unit="Vpp", label="LO amplitude", group="Gain", req="LO-10", min=0.0, step=0.05)
    amp_min_vpp_diff: float = P(0.8, unit="Vpp", label="LO amplitude min (PVT)", group="Gain", req="BUD-07")
    amp_max_vpp_diff: float = P(1.2, unit="Vpp", label="LO amplitude max (PVT)", group="Gain", req="BUD-07")
    waveform: Literal["sine", "square_ish"] = P("sine", unit="", label="LO waveform", group="Model", assumption=True)
    sharpness: float = P(3.0, unit="", label="tanh sharpness", group="Model", assumption=True)
    pn_dbc_hz_at_1mhz: float = P(-110.0, unit="dBc/Hz", label="Phase noise @ 1 MHz", group="Noise", req="LO-22")
    pn_floor_dbc_hz: float = P(-150.0, unit="dBc/Hz", label="Phase noise floor", group="Noise", assumption=True)
    harmonic_dbc: float = P(-20.0, unit="dBc", label="Harmonic level", group="Linearity", req="LO-15")
    iq_phase_err_deg: float = P(1.0, unit="°", label="I/Q phase error", group="Model", req="LO-22")
    iq_amp_mismatch_db: float = P(0.2, unit="dB", label="I/Q amplitude mismatch", group="Model", req="LO-22")
    current_ma: float = P(13.0, unit="mA", label="Supply current", group="Power", req="LO-16")
    dco_f_max_hz: float = P(12.7e9, unit="Hz", label="DCO f_max (code 0)", group="Control")
    dco_f_step_hz: float = P(5.5e6, unit="Hz", label="DCO step per code", group="Control")
    dco_kvco_hz_per_v: float = P(100.0e6, unit="Hz/V", label="DCO K_VCO", group="Control", req="LO-13")
    dco_vtune0_v: float = P(0.55, unit="V", label="DCO vtune0", group="Control")
    dco_div: float = P(2.0, unit="", label="Divider ratio", group="Control")
    tune_min_hz: float = P(5.7e9, unit="Hz", label="Tuning range min", group="Frequency", req="LO-12")
    tune_max_hz: float = P(6.45e9, unit="Hz", label="Tuning range max", group="Frequency", req="LO-12")


# =========================================================================================
# RX blocks
# =========================================================================================

class LnaParams(BlockBase):
    """LNA (I1 → I2). Gain = V_out,diff / V_pin."""

    gain_db: float = P(15.0, unit="dB", label="Voltage gain", group="Gain", req="LNA-13", step=0.1)
    gain_tol_db: float = P(1.0, unit="dB", label="Gain tolerance", group="Gain", req="LNA-13", tol_of="gain_db")
    nf_db: float = P(2.0, unit="dB", label="Noise figure", group="Noise", req="LNA-14", step=0.1)
    iip3_dbm: float = P(-4.0, unit="dBm", label="IIP3", group="Linearity", req="LNA-15", step=0.5)
    ip1db_dbm: float = P(-14.0, unit="dBm", label="IP1dB", group="Linearity", req="LNA-15", step=0.5)
    f0_hz: float = P(6.0e9, unit="Hz", label="Centre frequency", group="Frequency", req="LNA-12")
    q_loaded: float = P(8.0, unit="", label="Tank loaded Q", group="Frequency", req="LNA-12", assumption=True)
    s11_db: float = P(-10.0, unit="dB", label="|S11|", group="Interface", req="LNA-06")
    s12_db: float = P(-30.0, unit="dB", label="|S12|", group="Interface", req="LNA-13")
    current_ma: float = P(8.0, unit="mA", label="Supply current", group="Power", req="LNA-16")


class DmixParams(BlockBase):
    """RX down-conversion mixer (I2, I3 → I4). Gain = V_BB,diff / V_RF,diff."""

    conv_gain_db: float = P(8.0, unit="dB", label="Conversion gain", group="Gain", req="DMIX-13", step=0.1)
    conv_gain_tol_db: float = P(1.0, unit="dB", label="Gain tolerance", group="Gain", req="DMIX-13", tol_of="conv_gain_db")
    vn_nv_rthz: float = P(4.0, unit="nV/√Hz", label="Input noise (SSB)", group="Noise", req="DMIX-14", step=0.1)
    flicker_corner_hz: float = P(500.0e3, unit="Hz", label="1/f corner", group="Noise", req="DMIX-14")
    iip3_vpk: float = P(0.7, unit="V pk", label="IIP3 (per tone, RF input)", group="Linearity", req="DMIX-15", step=0.05)
    iip2_dbm_at_rx_input: float = P(35.0, unit="dBm", label="IIP2 at RX input", group="Linearity", req="DMIX-15")
    bb_pole_hz: float = P(50.0e6, unit="Hz", label="BB output pole", group="Frequency", req="DMIX-12", assumption=True)
    lo_leak_vpk: float = P(3.0e-3, unit="V pk", label="LO leakage to RF input", group="Interface", req="DMIX-21")
    lo_leak_phase_deg: float = P(0.0, unit="°", label="LO leakage phase", group="Model", assumption=True)
    dc_offset_v: float = P(0.0, unit="V", label="Output DC offset", group="Interface", req="DMIX-09")
    rin_ohm: float = P(2000.0, unit="Ω", label="RF input R", group="Interface", req="DMIX-06")
    cin_f: float = P(80.0e-15, unit="F", label="RF input C", group="Interface", req="DMIX-06")
    rout_ohm: float = P(2000.0, unit="Ω", label="Output R", group="Interface", req="DMIX-11")
    lo_rin_ohm: float = P(5000.0, unit="Ω", label="LO input R", group="Interface", req="DMIX-21")
    lo_cin_f: float = P(80.0e-15, unit="F", label="LO input C", group="Interface", req="DMIX-21")
    lo_amp_sensitivity: bool = P(False, unit="", label="G_c depends on LO amplitude", group="Model", assumption=True)
    lo_v_sw_v: float = P(0.2, unit="V", label="LO switching voltage", group="Model", assumption=True)
    current_ma: float = P(6.0, unit="mA", label="Supply current", group="Power", req="DMIX-16")


class AcParams(BlockBase):
    """AC coupling at the VGA input (I4, VGA-03): first-order HPF, fc = 1/(2πRC)."""

    c_f: float = P(20.0e-12, unit="F", label="Series C (per side)", group="Frequency", req="VGA-03")
    r_ohm: float = P(80.0e3, unit="Ω", label="Bias R", group="Frequency", req="VGA-03")


class VgaParams(BlockBase):
    """VGA (I4 → LPF). G = gain_min_db + gain_step_db·min(code, code_max) (VGA-13)."""

    code_mode: Literal["agc", "manual"] = P("agc", unit="", label="Code mode", group="Control")
    code: int = P(27, unit="", label="Manual code", group="Control", min=0, max=31, step=1, decimals=0)
    gain_min_db: float = P(-2.0, unit="dB", label="Gain at code 0", group="Gain", req="VGA-13")
    gain_step_db: float = P(2.0, unit="dB", label="Gain step", group="Gain", req="VGA-13")
    code_max: int = P(28, unit="", label="Highest valid code", group="Control", req="VGA-13", decimals=0)
    gain_tol_db: float = P(1.0, unit="dB", label="Gain tolerance", group="Gain", req="VGA-13", tol_of="gain_min_db")
    step_err_db: float = P(0.3, unit="dB", label="Step error (per step, not cumulative)", group="Gain", req="VGA-13")
    agc_target_vrms: float = P(0.1, unit="V rms", label="AGC target at ADC", group="Control", req="BUD-03")
    vn_max_gain_nv_rthz: float = P(7.0, unit="nV/√Hz", label="Input noise @ max gain", group="Noise", req="VGA-14")
    vn_min_gain_nv_rthz: float = P(100.0, unit="nV/√Hz", label="Input noise @ min gain", group="Noise", req="VGA-14")
    flicker_corner_hz: float = P(200.0e3, unit="Hz", label="1/f corner", group="Noise", req="VGA-14")
    oip3_vpk: float = P(1.6, unit="V pk", label="OIP3 (per tone)", group="Linearity", req="VGA-15", step=0.1)
    op1db_vpk: float = P(0.5, unit="V pk", label="OP1dB", group="Linearity", req="VGA-15", step=0.05)
    vout_clip_vpk: float = P(1.0, unit="V pk", label="Output clip", group="Linearity", assumption=True)
    bw_hz: float = P(50.0e6, unit="Hz", label="Bandwidth", group="Frequency", req="VGA-12")
    rin_ohm: float = P(50.0e3, unit="Ω", label="Input R", group="Interface", req="VGA-06")
    cin_f: float = P(1.0e-12, unit="F", label="Input C", group="Interface", req="VGA-06")
    rout_ohm: float = P(200.0, unit="Ω", label="Output R", group="Interface", req="VGA-11")
    out_cm_v: float = P(0.55, unit="V", label="Output CM", group="Interface", req="VGA-09")
    offset_v: float = P(0.0, unit="V", label="Output offset", group="Interface", req="VGA-09")
    current_ma: float = P(10.0, unit="mA", label="Supply current (incl. LPF)", group="Power", req="VGA-16")


class LpfParams(BlockBase):
    """Channel LPF after the VGA (VGA-22). Passband gain 0 dB (loss is in the VGA gain)."""

    type: Literal["butter", "cheby1", "bessel"] = P("butter", unit="", label="Type", group="Frequency", req="VGA-22")
    order: int = P(3, unit="", label="Order", group="Frequency", req="VGA-22", min=1, max=8, step=1, decimals=0)
    fc_hz: float = P(12.0e6, unit="Hz", label="Corner frequency", group="Frequency", req="VGA-22")
    ripple_db: float = P(0.5, unit="dB", label="Ripple (cheby1)", group="Frequency")


class AdcParams(BlockBase):
    """ADC model of the testbench (converter table of integrator.tex)."""

    fs_hz: float = P(80.0e6, unit="Hz", label="Sample rate", group="Frequency")
    bits: int = P(10, unit="", label="Resolution", group="Model", decimals=0)
    fs_vpp_diff: float = P(1.0, unit="Vpp", label="Full scale", group="Linearity")
    enob: float = P(9.0, unit="bit", label="ENOB", group="Noise")
    vn_nv_rthz: float = P(89.0, unit="nV/√Hz", label="Input noise", group="Noise")
    r_per_side_ohm: float = P(5000.0, unit="Ω", label="R per side", group="Interface")
    c_per_side_f: float = P(1.0e-12, unit="F", label="C per side", group="Interface")
    cm_v: float = P(0.55, unit="V", label="Common mode", group="Interface")


class RxParams(_Model):
    """RX chain."""

    lna: LnaParams = Field(default_factory=LnaParams)
    dmix: DmixParams = Field(default_factory=DmixParams)
    ac: AcParams = Field(default_factory=AcParams)
    vga: VgaParams = Field(default_factory=VgaParams)
    lpf: LpfParams = Field(default_factory=LpfParams)
    adc: AdcParams = Field(default_factory=AdcParams)


# =========================================================================================
# TX blocks
# =========================================================================================

class DacParams(BlockBase):
    """DAC model of the testbench (I6)."""

    fs_hz: float = P(160.0e6, unit="Hz", label="Sample rate", group="Frequency")
    bits: int = P(10, unit="", label="Resolution", group="Model", decimals=0)
    fs_vpp_diff: float = P(1.0, unit="Vpp", label="Full scale", group="Linearity")
    level_vrms_diff: float = P(0.0707107, unit="V rms", label="Nominal level", group="Gain", req="BUD-06")
    cm_v: float = P(0.55, unit="V", label="Common mode", group="Interface")
    cm_tol_v: float = P(0.05, unit="V", label="CM tolerance", group="Interface", tol_of="cm_v")
    rs_diff_ohm: float = P(200.0, unit="Ω", label="Source R (diff.)", group="Interface")
    offset_v: float = P(0.0, unit="V", label="Output offset", group="Interface", req="UMIX-22")


class UmixParams(BlockBase):
    """TX up-conversion mixer (I6, I7 → BPF). Gain per wanted sideband (UMIX-13)."""

    conv_gain_db: float = P(0.0, unit="dB", label="Conversion gain (per sideband)", group="Gain", req="UMIX-13", step=0.1)
    conv_gain_tol_db: float = P(1.5, unit="dB", label="Gain tolerance", group="Gain", req="UMIX-13", tol_of="conv_gain_db")
    op1db_vpk: float = P(0.4, unit="V pk", label="OP1dB", group="Linearity", req="UMIX-15", step=0.05)
    lo_ft_dbc: float = P(-30.0, unit="dBc", label="LO feedthrough", group="Linearity", req="UMIX-22")
    rin_ohm: float = P(10.0e3, unit="Ω", label="Input R", group="Interface", req="UMIX-06")
    cin_f: float = P(1.0e-12, unit="F", label="Input C", group="Interface", req="UMIX-06")
    current_ma: float = P(6.0, unit="mA", label="Supply current", group="Power", req="UMIX-16")


class BpfParams(BlockBase):
    """UMIX tank / BPF (UMIX-12): RLC bandpass, order 2 or 4."""

    f0_hz: float = P(6.0e9, unit="Hz", label="Centre frequency", group="Frequency", req="UMIX-12")
    q_loaded: float = P(7.0, unit="", label="Loaded Q", group="Frequency", req="UMIX-12")
    order: int = P(2, unit="", label="Order (2 or 4)", group="Frequency", min=2, max=4, step=2, decimals=0)
    loss_db: float = P(0.0, unit="dB", label="Insertion loss", group="Gain", assumption=True)

    @field_validator("order")
    @classmethod
    def _order_2_or_4(cls, v: int) -> int:
        if v not in (2, 4):
            raise ValueError("BPF order must be 2 or 4")
        return v


class DrvParams(BlockBase):
    """Driver amplifier (I8 → I9)."""

    gain_db: float = P(14.0, unit="dB", label="Voltage gain", group="Gain", req="DRV-13", step=0.1)
    gain_tol_db: float = P(1.5, unit="dB", label="Gain tolerance", group="Gain", req="DRV-13", tol_of="gain_db")
    op1db_vpk: float = P(1.6, unit="V pk", label="OP1dB", group="Linearity", req="DRV-15", step=0.05)
    f0_hz: float = P(6.0e9, unit="Hz", label="Centre frequency", group="Frequency", req="DRV-12")
    q_loaded: float = P(6.0, unit="", label="Loaded Q", group="Frequency", assumption=True)
    rin_ohm: float = P(1000.0, unit="Ω", label="Input R", group="Interface", req="DRV-06")
    cin_f: float = P(150.0e-15, unit="F", label="Input C", group="Interface", req="DRV-06")
    current_ma: float = P(25.0, unit="mA", label="Supply current", group="Power", req="DRV-16")


class PaParams(BlockBase):
    """Power amplifier (I9 → I10). Gain = V_out,pk(50 Ω SE) / V_in,pk,diff (PA-13)."""

    gain_db: float = P(12.0, unit="dB", label="Voltage gain", group="Gain", req="PA-13", step=0.1)
    gain_tol_db: float = P(1.5, unit="dB", label="Gain tolerance", group="Gain", req="PA-13", tol_of="gain_db")
    op1db_dbm: float = P(24.0, unit="dBm", label="OP1dB", group="Linearity", req="PA-15", step=0.5)
    model: Literal["rapp", "cubic"] = P("rapp", unit="", label="AM/AM model", group="Model")
    rapp_p: float = P(2.0, unit="", label="Rapp smoothness p", group="Model", assumption=True)
    am_pm_deg_at_p1db: float = P(0.0, unit="°", label="AM/PM at P1dB", group="Model", assumption=True)
    hd2_dbc_at_nominal: float = P(-40.0, unit="dBc", label="HD2 at nominal", group="Linearity", assumption=True)
    out_f0_hz: float = P(6.0e9, unit="Hz", label="Output network f0", group="Frequency")
    out_q_loaded: float = P(5.0, unit="", label="Output network Q", group="Frequency", assumption=True)
    s22_db: float = P(-10.0, unit="dB", label="|S22|", group="Interface", req="PA-11")
    current_ma: float = P(175.0, unit="mA", label="Supply current (VDD_PA)", group="Power", req="PA-16")


class TxParams(_Model):
    """TX chain."""

    dac: DacParams = Field(default_factory=DacParams)
    umix: UmixParams = Field(default_factory=UmixParams)
    bpf: BpfParams = Field(default_factory=BpfParams)
    drv: DrvParams = Field(default_factory=DrvParams)
    pa: PaParams = Field(default_factory=PaParams)


# =========================================================================================
# Top level
# =========================================================================================

class ParamSet(_Model):
    """A complete parameter set (one YAML file)."""

    schema_version: int = SCHEMA_VERSION
    meta: Meta = Field(default_factory=Meta)
    system: SystemParams = Field(default_factory=SystemParams)
    sim: SimParams = Field(default_factory=SimParams)
    lo: LoParams = Field(default_factory=LoParams)
    rx: RxParams = Field(default_factory=RxParams)
    tx: TxParams = Field(default_factory=TxParams)


#: Dotted path of every block, in signal-flow order (used by the GUI and by effective_set).
BLOCK_PATHS: tuple[str, ...] = (
    "lo", "rx.lna", "rx.dmix", "rx.ac", "rx.vga", "rx.lpf", "rx.adc",
    "tx.dac", "tx.umix", "tx.bpf", "tx.drv", "tx.pa",
)


# =========================================================================================
# Helpers
# =========================================================================================

def field_meta(model: type[BaseModel], name: str) -> dict[str, Any]:
    """Metadata dict of a field declared with :func:`P` (empty dict for other fields)."""
    extra = model.model_fields[name].json_schema_extra
    return dict(extra) if isinstance(extra, dict) else {}


def numeric_fields(model: type[BaseModel]) -> list[str]:
    """Names of the float/int fields of a model (bool excluded), in declaration order."""
    out = []
    for name, f in model.model_fields.items():
        if f.annotation in (float, int) and name not in BlockBase.model_fields:
            out.append(name)
    return out


def effective(block: BlockBase) -> BlockBase:
    """Return a copy of ``block`` where the ``measured`` values override the budget fields.

    The override applies only when ``block.source == "measured"``; otherwise an unchanged
    copy is returned. Engines read block parameters only through this function.
    """
    if block.source != "measured" or not block.measured:
        return block.model_copy(deep=True)
    data = block.model_dump()
    data.update(block.measured)
    return type(block).model_validate(data)


def effective_set(ps: ParamSet) -> ParamSet:
    """Apply :func:`effective` to every block of a parameter set."""
    out = ps.model_copy(deep=True)
    for path in BLOCK_PATHS:
        parts = path.split(".")
        parent = out
        for p in parts[:-1]:
            parent = getattr(parent, p)
        blk = getattr(parent, parts[-1])
        if blk.source == "measured" and blk.measured:
            setattr(parent, parts[-1], effective(blk))
    return out
