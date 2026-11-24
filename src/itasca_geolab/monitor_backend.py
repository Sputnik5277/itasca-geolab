"""Product-agnostic monitor backend protocol and history specifications.

The kernel never branches on concrete software products. All history/table
declarations, reading, halt criteria and export operations are defined here.

Runtime Operational Boundaries:
| 操作 | 渲染中途能否做 | 原因 |
| --- | --- | --- |
| declare 新增 history | 能 | 只读观测，不改力/位移 |
| 改 stop_criterion | 能 | 只影响 halt 判断 |
| 改 plot 图元 | 仅限 plot 白名单 | RestoreOnly 只放行单条 plot 命令 |
| 改模型参数 | 不能 | 会破坏 case_render 的 state_unchanged（cycle 与 sav 哈希必须前后一致） |

Wiring status (read-only phase, plot-modularize 06 section 2):
- read_existing (``read_existing_script`` + ``validate_series`` + ``export_series_csv``)
  is the ONLY operation reachable from an MCP tool (``monitor_tools.py``).
- ``declare`` and ``stop_criterion`` are NOT wired to any MCP tool. declare changes
  the in-memory history directory; stop_criterion is solve control. Both need a
  separate authorization and verified syntax.
- ``read`` is the legacy placeholder: it returns empty lists and must never be
  treated as data. Real reads go through ``read_existing_script``.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

HISTORY_RESULT_MARKER = "HREAD_RESULT"
# Engine-side guard against an unbounded single-line reply. A safety limit, not a measured bridge limit.
HISTORY_READ_MAX_POINTS = 50_000
MAX_HISTORY_NAMES = 32
_NAME_MAX_LEN = 128
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class MonitorDataError(Exception):
    """A history request or series failed a binding check. ``code`` is the stable error code."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details or {}


class HistoryReadUnsupported(MonitorDataError):
    """A product plugin has no documented history read path; callers must fail, not fall back."""

    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__("unsupported_product", message, details)


@dataclass(frozen=True)
class HistorySpec:
    """Product-agnostic monitoring request specification."""

    name: str
    quantity: str  # stress / strain / crack_count / force / displacement / velocity
    unit: str  # Pa / - / count / N / m / m/s
    source: str  # wall_top / gauge_1 / whole_model / fracture_set
    transform: str | None = None


@dataclass(frozen=True)
class HistorySeries:
    """One real history series read from the engine, with its horizontal axis and units.

    ``list[float]`` loses the x axis and units (06 section 3); this keeps both.
    Units are physical semantics: the engine does not report them through the
    documented history API, so they are only ever what the caller declared
    (``unit_status``), never inferred.
    """

    series_key: str
    name: str
    product: str
    x_name: str
    x_kind: str  # "step" (engine step counter) or "history:<name>"
    x_unit: str | None
    x_values: tuple[float, ...]
    y_values: tuple[float, ...]
    y_unit: str | None
    unit_status: str  # "declared_by_caller" | "unspecified"
    evidence: str  # how the read path was established for this product
    cycle_before: int | None = None
    cycle_after: int | None = None

    def data_digest(self) -> str:
        """SHA-256 over the exact (repr) values, so CSV round-trips can be compared to it."""
        text = "\n".join(f"{x!r},{y!r}" for x, y in zip(self.x_values, self.y_values))
        return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _is_real(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_series(series: HistorySeries) -> None:
    """Fail-closed binding checks from 06 section 3. Raises MonitorDataError."""
    base = {"series_key": series.series_key, "name": series.name}
    nx, ny = len(series.x_values), len(series.y_values)
    if nx == 0 and ny == 0:
        raise MonitorDataError("empty_series", f"History {series.name!r} has 0 rows; an empty series is never exported.", base)
    if nx != ny:
        raise MonitorDataError("invalid_series", f"History {series.name!r}: x has {nx} values but y has {ny}.",
                               {**base, "x_len": nx, "y_len": ny})
    for axis, values in (("x", series.x_values), ("y", series.y_values)):
        bad_type = [i for i, v in enumerate(values) if not _is_real(v)]
        if bad_type:
            raise MonitorDataError("invalid_series", f"History {series.name!r}: {axis} holds non-numeric values.",
                                   {**base, "axis": axis, "first_bad_index": bad_type[0], "count": len(bad_type)})
        bad = [i for i, v in enumerate(values) if not math.isfinite(v)]
        if bad:
            nan = sum(1 for i in bad if math.isnan(values[i]))
            raise MonitorDataError("invalid_series", f"History {series.name!r}: {axis} holds NaN/Inf values.",
                                   {**base, "axis": axis, "first_bad_index": bad[0], "nan_count": nan,
                                    "inf_count": len(bad) - nan})
    if series.x_kind == "step":
        xs = series.x_values
        for i in range(1, len(xs)):
            if xs[i] < xs[i - 1]:
                raise MonitorDataError("invalid_series", f"History {series.name!r}: step axis decreases at row {i}.",
                                       {**base, "axis": "x", "first_bad_index": i})


def check_history_names(names: Any, x_name: Any = "step") -> list[str]:
    """Validate the requested names. Returns a clean list or raises MonitorDataError('invalid_argument')."""
    if not isinstance(names, (list, tuple)) or not names:
        raise MonitorDataError("invalid_argument", "names must be a non-empty list of history names.")
    if len(names) > MAX_HISTORY_NAMES:
        raise MonitorDataError("invalid_argument", f"At most {MAX_HISTORY_NAMES} histories per call.", {"given": len(names)})
    for label, value in [("names[%d]" % i, n) for i, n in enumerate(names)] + [("x_name", x_name)]:
        if not isinstance(value, str) or not value.strip() or len(value) > _NAME_MAX_LEN or _CONTROL.search(value):
            raise MonitorDataError("invalid_argument",
                                   f"{label} must be a non-empty string up to {_NAME_MAX_LEN} chars without control characters.")
    seen: set[str] = set()
    for n in names:
        if n in seen:
            raise MonitorDataError("invalid_argument", f"History name {n!r} is listed twice.", {"name": n})
        seen.add(n)
    return list(names)


# Engine-side script body. It is sent as text after a header defining NAMES, X_NAME, MAX_POINTS and
# is never imported in the server process; tests exec it against a fake ``itasca`` module.
# It only calls itasca.history.get and itasca.cycle: no command(), no cycle/solve, no model change.
# Documented signature: itasca.history.get(name1, name2="step") -> Numpy array. Column layout (N, 2)
# with column 0 = x (name2) and column 1 = y (name1) is checked here at run time, not assumed.
HISTORY_READ_SCRIPT_BODY = r'''
import json
import itasca


class _Fail(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code


def _cycle():
    try:
        return int(itasca.cycle())
    except Exception:
        return None


def _rows(arr):
    n = len(arr)
    if n == 0:
        return []
    shape = getattr(arr, "shape", None)
    if shape is not None and (len(shape) != 2 or shape[1] != 2):
        raise _Fail("unexpected_shape", "history.get returned shape %r, expected (N, 2)" % (tuple(shape),))
    out = []
    for i in range(n):
        row = arr[i]
        if len(row) != 2:
            raise _Fail("unexpected_shape", "history.get row %d has %d columns, expected 2" % (i, len(row)))
        out.append((float(row[0]), float(row[1])))
    return out


def _get(name):
    if X_NAME == "step":
        return itasca.history.get(name)
    return itasca.history.get(name, X_NAME)


result = {"ok": False, "x_name": X_NAME, "cycle_before": _cycle(), "cycle_after": None, "series": [], "errors": []}
try:
    x_ref = None
    if X_NAME != "step":
        try:
            x_ref = [r[1] for r in _rows(itasca.history.get(X_NAME))]
        except _Fail as exc:
            result["errors"].append({"name": X_NAME, "code": exc.code, "message": str(exc)})
        except Exception as exc:
            result["errors"].append({"name": X_NAME, "code": "history_unreadable", "type": type(exc).__name__,
                                     "message": str(exc)[:300]})
    total = 0
    for name in NAMES:
        try:
            rows = _rows(_get(name))
            total += len(rows)
            if total > MAX_POINTS:
                raise _Fail("too_large", "more than %d points requested in one call" % MAX_POINTS)
            xs = [r[0] for r in rows]
            if X_NAME != "step" and rows:
                if x_ref is None:
                    raise _Fail("x_axis_unverified", "history %r could not be read, so column 0 cannot be verified as x" % X_NAME)
                if xs != x_ref:
                    raise _Fail("x_axis_unverified", "column 0 does not equal the values of history %r; refusing to label it x" % X_NAME)
            result["series"].append({"name": name, "x": xs, "y": [r[1] for r in rows]})
        except _Fail as exc:
            result["errors"].append({"name": name, "code": exc.code, "message": str(exc)})
        except Exception as exc:
            result["errors"].append({"name": name, "code": "history_unreadable", "type": type(exc).__name__,
                                     "message": str(exc)[:300]})
    result["cycle_after"] = _cycle()
    result["ok"] = not result["errors"]
except Exception as exc:
    result["errors"].append({"name": None, "code": "engine_script_error", "type": type(exc).__name__,
                             "message": str(exc)[:300]})
print("HREAD_RESULT " + json.dumps(result))
'''


def build_history_read_script(names: Sequence[str], x_name: str = "step",
                              max_points: int = HISTORY_READ_MAX_POINTS) -> str:
    """Engine script text that reads existing histories and prints one ``HREAD_RESULT {json}`` line."""
    clean = check_history_names(list(names), x_name)
    header = f"NAMES = {clean!r}\nX_NAME = {x_name!r}\nMAX_POINTS = {int(max_points)!r}\n"
    return header + HISTORY_READ_SCRIPT_BODY


def export_series_csv(series: Sequence[HistorySeries], path: str, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """Write validated series as one long-form CSV (series_key,index,x,y) plus a ``.json`` companion.

    Long form keeps every series' own x axis and never truncates to the shortest column. Values are
    written with ``repr`` so a read-back restores identical floats. Neither file may already exist.
    Every series is re-validated here, so an empty or non-finite series cannot reach disk.
    """
    if not series:
        raise MonitorDataError("empty_series", "Nothing to export.")
    for s in series:
        validate_series(s)
    csv_path = Path(path)
    meta_path = csv_path.with_suffix(".json")
    for p in (csv_path, meta_path):
        if p.exists() or p.is_symlink():
            raise MonitorDataError("output_exists", "Refusing to overwrite an existing file.", {"path": str(p)})
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    rows_total = 0
    try:
        with open(csv_path, "x", newline="", encoding="utf-8") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(["series_key", "index", "x", "y"])
            for s in series:
                for i, (x, y) in enumerate(zip(s.x_values, s.y_values)):
                    writer.writerow([s.series_key, i, repr(float(x)), repr(float(y))])
                    rows_total += 1
        csv_sha = hashlib.sha256(csv_path.read_bytes()).hexdigest()
        document = {
            "schema": "history_series/1",
            "csv_file": csv_path.name,
            "csv_sha256": csv_sha,
            "rows_total": rows_total,
            "float_format": "repr (round-trip exact)",
            "series": [{
                "series_key": s.series_key, "name": s.name, "product": s.product,
                "x_name": s.x_name, "x_kind": s.x_kind, "x_unit": s.x_unit,
                "y_unit": s.y_unit, "unit_status": s.unit_status, "evidence": s.evidence,
                "rows": len(s.y_values), "data_sha256": s.data_digest(),
                "cycle_before": s.cycle_before, "cycle_after": s.cycle_after,
            } for s in series],
            "meta": meta or {},
        }
        with open(meta_path, "x", encoding="utf-8") as f:
            json.dump(document, f, indent=2, ensure_ascii=False)
    except BaseException:
        for p in (csv_path, meta_path):  # never leave a half-written pair behind
            try:
                p.unlink()
            except OSError:
                pass
        raise
    return {"csv_path": str(csv_path), "meta_path": str(meta_path), "csv_sha256": csv_sha, "rows_total": rows_total}


@runtime_checkable
class MonitorBackend(Protocol):
    """One engine's monitoring capabilities. The kernel never branches on product."""

    name: str
    history_read_evidence: str  # how this product's history read path was established

    def declare(self, engine: Any, specs: list[HistorySpec]) -> list[str]:
        """Declare monitoring histories in the engine without altering physical state.

        not wired to MCP tool in read-only phase (changes the in-memory history directory).
        """
        ...

    def read(self, engine: Any, ids: list[str]) -> dict[str, list[float]]:
        """Legacy placeholder: returns empty lists, never data. Use ``read_existing_script``."""
        ...

    def read_existing_script(self, names: list[str], x_name: str = "step") -> str:
        """Engine script that reads EXISTING histories and prints ``HREAD_RESULT {json}``.

        Must raise HistoryReadUnsupported when the product has no documented read path.
        """
        ...

    def stop_criterion(self, kind: str, **params: Any) -> str:
        """Construct a halt condition string for model solving.

        not wired to MCP tool in read-only phase (solve control).
        """
        ...

    def export_csv(self, data: dict[str, list[float]], path: str, meta: dict[str, Any]) -> None:
        """Export time-series curves to CSV with metadata companion."""
        ...
