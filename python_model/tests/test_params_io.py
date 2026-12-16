"""Parameter schema, YAML I/O, diff and dotted paths (PLAN.md §5, §6, Phase 1)."""

import re
from pathlib import Path

import pytest

from trxsim.params import io, paths
from trxsim.params.schema import (
    BLOCK_PATHS,
    GROUPS,
    LnaParams,
    ParamSet,
    effective,
    effective_set,
    field_meta,
)

PRESET = Path(__file__).resolve().parents[1] / "presets" / "latex_v0_4.yaml"


def _body(p: Path) -> str:
    """File text without the header comment line (it contains the save date)."""
    return p.read_text(encoding="utf-8").split("\n", 1)[1]


def test_preset_equals_schema_defaults() -> None:
    assert io.diff(io.load(PRESET), ParamSet()) == []


def test_bundled_preset_is_the_repo_file() -> None:
    assert io.default_preset_text() == PRESET.read_text(encoding="utf-8")


def test_yaml12_floats_are_floats() -> None:
    ps = io.load_default()
    assert isinstance(ps.system.f_lo_hz, float) and ps.system.f_lo_hz == 6.0e9
    assert ps.rx.dmix.cin_f == 80.0e-15
    assert ps.sim.t_settle_s == 2.0e-6


def test_round_trip(tmp_path: Path) -> None:
    ps = io.load_default()
    ps = paths.set_value(ps, "rx.dmix.iip3_vpk", 0.65)
    ps.rx.lna.source = "measured"
    ps.rx.lna.measured = {"gain_db": 14.3}
    out = tmp_path / "a.yaml"
    io.save(ps, out)
    ps2 = io.load(out)
    assert ps2 == ps
    io.save(ps2, tmp_path / "b.yaml")
    assert _body(out) == _body(tmp_path / "b.yaml")


def test_round_trip_default_preset(tmp_path: Path) -> None:
    out = tmp_path / "d.yaml"
    io.save(io.load_default(), out)
    assert io.load(out) == io.load_default()


def test_save_format(tmp_path: Path) -> None:
    out = tmp_path / "a.yaml"
    io.save(io.load_default(), out)
    text = out.read_text(encoding="utf-8")
    assert text.startswith("# trxsim parameter set, saved ")
    assert re.search(r"^  f_lo_hz: 6\.0e9$", text, re.M)
    assert re.search(r"^    cin_f: 8\.0e-14$", text, re.M)
    # key order = schema order
    top = [ln.split(":")[0] for ln in text.splitlines() if re.match(r"^[a-z_]+:", ln)]
    assert top == ["schema_version", "meta", "system", "sim", "lo", "rx", "tx"]


def test_unknown_key_is_a_clear_error() -> None:
    text = io.default_preset_text().replace("    gain_db: 15.0", "    gainn_db: 15.0", 1)
    with pytest.raises(io.ParamsError) as e:
        io.loads(text, origin="bad.yaml")
    msg = str(e.value)
    assert "bad.yaml" in msg and "rx.lna.gainn_db: unknown key" in msg


def test_bad_value_is_a_clear_error() -> None:
    text = io.default_preset_text().replace('type: "butter"', 'type: "elliptic"')
    with pytest.raises(io.ParamsError, match=r"rx\.lpf\.type"):
        io.loads(text)


def test_bad_yaml_is_a_clear_error() -> None:
    with pytest.raises(io.ParamsError, match="YAML error"):
        io.loads("rx: [unclosed", origin="broken.yaml")


def test_newer_schema_version_rejected() -> None:
    with pytest.raises(io.ParamsError, match="schema_version"):
        io.from_dict({"schema_version": 99})


def test_measured_keys_validated() -> None:
    with pytest.raises(ValueError, match="measured"):
        LnaParams(measured={"nope": 1.0})


def test_diff() -> None:
    a = io.load_default()
    b = paths.set_value(a, "rx.lna.gain_db", 14.0)
    b = paths.set_value(b, "tx.pa.model", "cubic")
    b.rx.dmix.measured = {"iip3_vpk": 0.6}
    d = io.diff(a, b)
    assert ("rx.lna.gain_db", 15.0, 14.0) in d
    assert ("tx.pa.model", "rapp", "cubic") in d
    assert ("rx.dmix.measured.iip3_vpk", None, 0.6) in d
    assert len(d) == 3
    assert io.diff(a, a) == []


def test_effective() -> None:
    lna = LnaParams(measured={"gain_db": 14.2})
    assert effective(lna).gain_db == 15.0  # source = budget: measured ignored
    lna.source = "measured"
    eff = effective(lna)
    assert eff.gain_db == 14.2 and eff.nf_db == 2.0
    assert lna.gain_db == 15.0  # original unchanged
    ps = io.load_default()
    ps.rx.lna = lna
    assert effective_set(ps).rx.lna.gain_db == 14.2
    assert ps.rx.lna.gain_db == 15.0


def test_paths() -> None:
    ps = io.load_default()
    assert paths.get(ps, "rx.dmix.iip3_vpk") == 0.7
    ps2 = paths.set_value(ps, "rx.dmix.iip3_vpk", 0.5)
    assert paths.get(ps2, "rx.dmix.iip3_vpk") == 0.5
    assert paths.get(ps, "rx.dmix.iip3_vpk") == 0.7
    with pytest.raises(KeyError):
        paths.get(ps, "rx.dmix.nope")
    with pytest.raises(ValueError):
        paths.set_value(ps, "rx.lpf.order", "three")
    assert paths.meta("rx.lna.gain_db")["req"] == "LNA-13"
    nps = {p.path: p for p in paths.numeric_paths(ps)}
    assert "rx.dmix.iip3_vpk" in nps and "schema_version" not in nps
    assert "sim.noise_enabled" not in nps  # bool excluded
    assert nps["rx.lna.gain_tol_db"].tol_of == "gain_db"


def _leaf_fields(model: object, prefix: str = ""):  # noqa: ANN202
    cls = type(model)
    for name in cls.model_fields:
        v = getattr(model, name)
        if hasattr(type(v), "model_fields"):
            yield from _leaf_fields(v, prefix + name + ".")
        else:
            yield prefix + name, cls, name


def test_metadata_complete() -> None:
    skip = {"enabled", "ideal", "source", "measured", "notes", "schema_version"}
    n = 0
    for path, cls, name in _leaf_fields(ParamSet()):
        if path.startswith("meta.") or name in skip:
            continue
        m = field_meta(cls, name)
        assert m.get("group") in GROUPS, path
        assert "unit" in m and m.get("label"), path
        if m.get("tol_of"):
            assert m["tol_of"] in cls.model_fields, path
        n += 1
    assert n > 140


def test_assumption_flags_match_preset_markers() -> None:
    """Fields marked '# A' in the preset are exactly the fields with assumption=True."""
    marked: set[str] = set()
    stack: list[tuple[int, str]] = []
    for line in PRESET.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^( *)([a-z0-9_]+):(.*)$", line)
        if not m:
            continue
        indent, key, rest = len(m.group(1)), m.group(2), m.group(3)
        while stack and stack[-1][0] >= indent:
            stack.pop()
        path = ".".join([s[1] for s in stack] + [key])
        if rest.strip() == "":
            stack.append((indent, key))
        elif re.search(r"#\s*A\b|\sA\s*$", rest):
            marked.add(path)
    flagged = {
        path for path, cls, name in _leaf_fields(ParamSet())
        if field_meta(cls, name).get("assumption")
    }
    assert marked == flagged


def test_block_paths_are_blocks() -> None:
    ps = ParamSet()
    for p in BLOCK_PATHS:
        assert hasattr(paths.get(ps, p), "measured")


def test_measured_paths_and_diff_paths_resolve() -> None:
    a = io.load_default()
    b = paths.set_value(a, "rx.dmix.measured.iip3_vpk", 0.6)
    assert paths.get(b, "rx.dmix.measured.iip3_vpk") == 0.6
    assert paths.get(a, "rx.dmix.measured.iip3_vpk") is None
    for path, _, new in io.diff(a, b):
        assert paths.get(b, path) == new
    assert paths.meta("rx.dmix.measured.iip3_vpk")["unit"] == "V pk"
    c = paths.set_value(b, "rx.dmix.measured.iip3_vpk", None)
    assert c.rx.dmix.measured == {}
    with pytest.raises(KeyError):
        paths.get(a, "rx.dmix.measured.nope")


def test_effective_is_a_deep_copy() -> None:
    lna = LnaParams(measured={"gain_db": 14.0})
    eff = effective(lna)
    eff.measured["gain_db"] = 1.0
    assert lna.measured["gain_db"] == 14.0


def test_int_fields_flagged() -> None:
    nps = {p.path: p for p in paths.numeric_paths(ParamSet())}
    assert nps["rx.vga.code"].is_int and nps["sim.seed"].is_int and nps["rx.lpf.order"].is_int
    assert not nps["rx.lna.gain_db"].is_int
    assert nps["tx.dac.cm_tol_v"].tol_of == "cm_v"
    assert nps["rx.vga.step_err_db"].tol_of is None
