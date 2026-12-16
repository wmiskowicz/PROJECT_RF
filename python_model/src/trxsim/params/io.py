"""YAML load/save, schema-version migration and diff of parameter sets (PLAN.md §6)."""

from __future__ import annotations

import datetime as _dt
import math
import re
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from trxsim import __version__
from trxsim.params.schema import SCHEMA_VERSION, ParamSet

DEFAULT_PRESET = "latex_v0_4.yaml"


class ParamsError(ValueError):
    """A parameter file could not be read: bad YAML, unknown key or invalid value."""


# --- YAML dialect --------------------------------------------------------------------------
# PyYAML follows YAML 1.1, where "6.0e9" (no sign in the exponent) is a string. The preset
# uses that notation, so the loader also resolves YAML 1.2 floats.

class _Loader(yaml.SafeLoader):
    """Safe loader that reads ``6.0e9``, ``1e-3`` and ``.5`` as floats."""


_FLOAT_RE = re.compile(
    r"""^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+]?[0-9]+)?
        |[-+]?(?:[0-9][0-9_]*)(?:[eE][-+]?[0-9]+)
        |\.[0-9_]+(?:[eE][-+]?[0-9]+)?
        |[-+]?\.(?:inf|Inf|INF)
        |\.(?:nan|NaN|NAN))$""",
    re.X,
)
_Loader.add_implicit_resolver("tag:yaml.org,2002:float", _FLOAT_RE, list("-+0123456789."))


class _Dumper(yaml.SafeDumper):
    """Dumper that writes floats like ``6.0e9`` and keeps the key order."""


def _fmt_float(v: float) -> str:
    """Shortest round-trip text; ``6.0e9`` style for |v| >= 1e5 or |v| < 1e-3."""
    if math.isnan(v):
        return ".nan"
    if math.isinf(v):
        return ".inf" if v > 0 else "-.inf"
    if v == 0.0 or 1e-3 <= abs(v) < 1e5:
        s = repr(v)
        return s if ("." in s or "e" in s) else s + ".0"
    for prec in range(1, 18):
        text = f"{v:.{prec}e}"
        if float(text) == v:
            break
    mant, exp = text.split("e")
    mant = mant.rstrip("0")
    mant = mant + "0" if mant.endswith(".") else mant
    return f"{mant}e{int(exp)}"


def _represent_float(dumper: yaml.SafeDumper, v: float) -> yaml.ScalarNode:
    return dumper.represent_scalar("tag:yaml.org,2002:float", _fmt_float(v))


_Dumper.add_representer(float, _represent_float)
_Dumper.add_implicit_resolver("tag:yaml.org,2002:float", _FLOAT_RE, list("-+0123456789."))


# --- migration -----------------------------------------------------------------------------

def migrate(data: dict[str, Any]) -> dict[str, Any]:
    """Bring a raw YAML dict to the current ``schema_version``.

    Hook for future schema changes; version 1 is the current one, so nothing is changed.
    """
    version = data.get("schema_version", SCHEMA_VERSION)
    if not isinstance(version, int) or version > SCHEMA_VERSION:
        raise ParamsError(
            f"schema_version {version!r} is newer than this trxsim supports ({SCHEMA_VERSION})"
        )
    return data


# --- load / save ---------------------------------------------------------------------------

def _format_validation_error(err: ValidationError, origin: str) -> str:
    lines = [f"invalid parameter set ({origin}):"]
    for e in err.errors():
        path = ".".join(str(p) for p in e["loc"])
        if e["type"] == "extra_forbidden":
            lines.append(f"  {path}: unknown key")
        else:
            lines.append(f"  {path}: {e['msg']} (got {e.get('input')!r})")
    return "\n".join(lines)


def from_dict(data: dict[str, Any], origin: str = "<dict>") -> ParamSet:
    """Validate a raw dict (after migration) into a :class:`ParamSet`."""
    if not isinstance(data, dict):
        raise ParamsError(f"{origin}: the top level must be a mapping")
    try:
        return ParamSet.model_validate(migrate(data))
    except ValidationError as err:
        raise ParamsError(_format_validation_error(err, origin)) from None


def loads(text: str, origin: str = "<string>") -> ParamSet:
    """Parse YAML text into a :class:`ParamSet`."""
    try:
        data = yaml.load(text, Loader=_Loader)  # noqa: S506 - SafeLoader subclass
    except yaml.YAMLError as err:
        raise ParamsError(f"{origin}: YAML error: {err}") from None
    return from_dict(data if data is not None else {}, origin)


def load(path: str | Path) -> ParamSet:
    """Load a parameter set from a YAML file. Unknown keys raise :class:`ParamsError`."""
    p = Path(path)
    return loads(p.read_text(encoding="utf-8"), origin=str(p))


def to_dict(ps: ParamSet) -> dict[str, Any]:
    """Plain dict in schema field order (the form written to YAML)."""
    return ps.model_dump(mode="python")


def dumps(ps: ParamSet) -> str:
    """YAML text of a parameter set, with a header comment (date, app version)."""
    header = (
        f"# trxsim parameter set, saved {_dt.date.today().isoformat()} by trxsim {__version__}\n"
    )
    body = yaml.dump(
        to_dict(ps), Dumper=_Dumper, sort_keys=False, allow_unicode=True, default_flow_style=False
    )
    return header + body


def save(ps: ParamSet, path: str | Path) -> None:
    """Write a parameter set to YAML (keys in schema order, floats like ``6.0e9``)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(dumps(ps), encoding="utf-8", newline="\n")


def default_preset_text(name: str = DEFAULT_PRESET) -> str:
    """Text of a bundled preset (package data ``trxsim.presets``)."""
    return files("trxsim.presets").joinpath(name).read_text(encoding="utf-8")


def load_default(name: str = DEFAULT_PRESET) -> ParamSet:
    """"Reset to LaTeX defaults": load the bundled ``presets/latex_v0_4.yaml``."""
    return loads(default_preset_text(name), origin=f"trxsim.presets/{name}")


# --- diff ----------------------------------------------------------------------------------

def flatten(data: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Flatten a nested dict to ``{"rx.lna.gain_db": 15.0, ...}`` (dict leaves recurse)."""
    out: dict[str, Any] = {}
    for k, v in data.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and v:
            out.update(flatten(v, key + "."))
        else:
            out[key] = v
    return out


def diff(a: ParamSet, b: ParamSet) -> list[tuple[str, Any, Any]]:
    """List of ``(path, value_in_a, value_in_b)`` for every leaf that differs.

    Entries of the ``measured`` dicts appear as ``rx.lna.measured.gain_db``; a missing
    entry is reported as ``None``. ``meta`` is compared too.
    """
    fa, fb = flatten(to_dict(a)), flatten(to_dict(b))
    out = []
    for key in list(fa) + [k for k in fb if k not in fa]:
        va, vb = fa.get(key), fb.get(key)
        if va != vb and not (va in (None, {}) and vb in (None, {})):
            out.append((key, va, vb))
    return out


# --- CSV import of measured values (Phase 5) ----------------------------------------------

def import_measured_csv(ps: ParamSet, source: str | Path | None = None, set_source: bool = True,
                        text: str | None = None) -> tuple[ParamSet, list[str]]:
    """Read measured block values from a CSV and return ``(new_set, messages)``.

    Rows are ``path,value[,unit]`` (a header row and ``#`` comments are skipped). ``path`` is a
    block field (``rx.lna.gain_db``) or its measured entry (``rx.lna.measured.gain_db``); the
    value goes into the block's ``measured`` dict. ``;`` as the separator and a decimal comma
    (``14,2``) are accepted (Excel with a Polish locale). When a unit is given it must equal
    the field unit, otherwise the row is skipped. With ``set_source`` every block that
    received a value is switched to ``source = "measured"``. Bad rows are reported in the
    messages and skipped; the input set is not changed. ``source`` is a file path (a missing
    file raises ``FileNotFoundError``); pass CSV content as ``text=`` instead. Tab-separated
    files are accepted too; non-finite values (``nan``, ``inf``) are rejected.
    """
    import csv
    import io as _io

    from trxsim.params import paths

    if text is None:
        if source is None:
            raise ValueError("give a CSV file path or text=")
        p = Path(source)
        if not p.is_file():
            raise FileNotFoundError(f"CSV file not found: {p}")
        text = p.read_text(encoding="utf-8-sig")
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        return ps.model_copy(deep=True), ["no data rows"]
    first = lines[0]
    delim = "\t" if "\t" in first else (";" if (";" in first and "," not in first.split(";")[0]) else ",")
    out, msgs, touched = ps.model_copy(deep=True), [], set()
    for n, row in enumerate(csv.reader(_io.StringIO("\n".join(lines)), delimiter=delim), start=1):
        row = [c.strip() for c in row]
        if len(row) < 2 or not row[0]:
            msgs.append(f"row {n}: expected path,value[,unit]")
            continue
        path, sval = row[0], row[1].replace(",", ".") if delim in (";", "\t") else row[1]
        if n == 1 and path.lower() in ("path", "parameter", "name"):
            continue
        meas_path = path if ".measured." in path else (path.rsplit(".", 1)[0] + ".measured." + path.rsplit(".", 1)[-1]
                                                       if "." in path else path)
        try:
            value = float(sval)
        except ValueError:
            msgs.append(f"row {n}: {path}: value {row[1]!r} is not a number")
            continue
        if not math.isfinite(value):
            msgs.append(f"row {n}: {path}: value {row[1]!r} is not finite")
            continue
        try:
            unit = paths.meta(meas_path).get("unit", "")
        except (KeyError, AttributeError) as e:
            msgs.append(f"row {n}: unknown parameter {path!r} ({e})")
            continue
        if len(row) > 2 and row[2] and row[2].replace(" ", "") != unit.replace(" ", ""):
            msgs.append(f"row {n}: {path}: unit {row[2]!r} does not match the field unit {unit!r}")
            continue
        try:
            out = paths.set_value(out, meas_path, value)
        except (KeyError, ValueError) as e:
            msgs.append(f"row {n}: {path}: {e}")
            continue
        touched.add(meas_path.split(".measured.")[0])
    if set_source:
        for blk in sorted(touched):
            out = paths.set_value(out, f"{blk}.source", "measured")
    msgs.insert(0, f"imported values for {len(touched)} block(s): {', '.join(sorted(touched)) or '-'}")
    return out, msgs