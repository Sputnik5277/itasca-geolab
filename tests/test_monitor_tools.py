"""Tests for the read-only history read tool (monitor_tools) and its engine script.

The engine script is executed for real against a fake ``itasca`` module whose ``history.get`` mimics
the documented signature ``get(name1, name2="step") -> array of shape (N, 2)``. Nothing here starts a
GUI, opens a port or calls a real engine, so it proves the logic, not the real Itasca behaviour.
"""
from __future__ import annotations

import asyncio
import csv
import json
import math
import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
for _p in (REPO_ROOT, REPO_ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from itasca_personal import monitor_tools as mt  # noqa: E402
from itasca_personal.monitor_backend import (  # noqa: E402
    HistorySeries,
    MonitorBackend,
    MonitorDataError,
    build_history_read_script,
    check_history_names,
    export_series_csv,
    validate_series,
)
from plugins import flac3d, pfc2d, pfc3d  # noqa: E402

ROWS_A = [(0.0, 1.5), (10.0, 2.25), (20.0, 3.125)]
ROWS_B = [(0.0, 1e-17), (10.0, 123456789.123456789), (20.0, -0.1)]


class Row(list):
    pass


class FakeArray(list):
    """Minimal ndarray stand-in: rows are lists, ``shape`` is (N, 2) unless overridden."""

    def __init__(self, rows, shape=None):
        super().__init__(rows)
        self.shape = shape if shape is not None else (len(rows), 2)


class FakeHistory:
    def __init__(self, table):
        self.table, self.calls = table, []

    def get(self, name1, name2="step"):
        self.calls.append((name1, name2))
        if name1 not in self.table:
            raise RuntimeError(f"history {name1!r} not found")
        return self.table[name1]


class FakeItasca(types.ModuleType):
    def __init__(self, table, cycles=(100, 100)):
        super().__init__("itasca")
        self.history = FakeHistory(table)
        self._cycles = list(cycles)
        self.commands: list[str] = []

    def cycle(self):
        return self._cycles.pop(0) if len(self._cycles) > 1 else self._cycles[0]

    def command(self, text):  # the script must never call this
        self.commands.append(text)


def run_script(script: str, fake: FakeItasca, monkeypatch, capsys) -> dict:
    monkeypatch.setitem(sys.modules, "itasca", fake)
    exec(compile(script, "<engine-script>", "exec"), {"__name__": "__engine__"})
    out = capsys.readouterr().out
    line = [ln for ln in out.splitlines() if ln.startswith("HREAD_RESULT ")]
    assert len(line) == 1, out
    return json.loads(line[0][len("HREAD_RESULT "):])


# ---------------------------------------------------------------- engine script

def test_engine_script_reads_real_columns_and_never_issues_commands(monkeypatch, capsys):
    fake = FakeItasca({"a": FakeArray(ROWS_A), "b": FakeArray(ROWS_B)})
    result = run_script(build_history_read_script(["a", "b"]), fake, monkeypatch, capsys)
    assert result["ok"] is True and result["errors"] == []
    assert [s["name"] for s in result["series"]] == ["a", "b"]
    assert result["series"][0]["x"] == [0.0, 10.0, 20.0] and result["series"][0]["y"] == [1.5, 2.25, 3.125]
    assert fake.commands == []
    assert fake.history.calls == [("a", "step"), ("b", "step")]


def test_engine_script_uses_second_history_as_x_and_verifies_it(monkeypatch, capsys):
    table = {"y": FakeArray([(5.0, 1.0), (6.0, 2.0)]), "x": FakeArray([(5.0, 5.0), (6.0, 6.0)])}
    result = run_script(build_history_read_script(["y"], "x"), FakeItasca(table), monkeypatch, capsys)
    assert result["ok"] is True and result["series"][0]["x"] == [5.0, 6.0]
    # column 0 of y is NOT x's values -> refuse to label it x
    bad = {"y": FakeArray([(0.0, 1.0), (1.0, 2.0)]), "x": FakeArray([(0.0, 7.0), (1.0, 8.0)])}
    result = run_script(build_history_read_script(["y"], "x"), FakeItasca(bad), monkeypatch, capsys)
    assert result["ok"] is False and result["errors"][0]["code"] == "x_axis_unverified"


def test_engine_script_unknown_name_and_bad_shape_are_errors_not_empty(monkeypatch, capsys):
    fake = FakeItasca({"a": FakeArray(ROWS_A), "wide": FakeArray([(1, 2, 3)], shape=(1, 3))})
    result = run_script(build_history_read_script(["a", "ghost", "wide"]), fake, monkeypatch, capsys)
    codes = {e["name"]: e["code"] for e in result["errors"]}
    assert result["ok"] is False and codes == {"ghost": "history_unreadable", "wide": "unexpected_shape"}
    assert [s["name"] for s in result["series"]] == ["a"]


def test_engine_script_reports_cycle_before_and_after(monkeypatch, capsys):
    result = run_script(build_history_read_script(["a"]), FakeItasca({"a": FakeArray(ROWS_A)}, cycles=(7, 9)), monkeypatch, capsys)
    assert (result["cycle_before"], result["cycle_after"]) == (7, 9)


def test_engine_script_point_cap(monkeypatch, capsys):
    script = build_history_read_script(["a"], max_points=2)
    result = run_script(script, FakeItasca({"a": FakeArray(ROWS_A)}), monkeypatch, capsys)
    assert result["errors"][0]["code"] == "too_large"


def test_history_names_are_validated_before_any_script_is_built():
    for bad in ([], "a", ["a", "a"], [""], ["a\nb"], [1], ["x" * 200], ["n"] * 40):
        with pytest.raises(MonitorDataError) as exc:
            check_history_names(bad)
        assert exc.value.code == "invalid_argument"
    with pytest.raises(MonitorDataError):
        build_history_read_script(["a"], "bad\x00x")
    # quote characters stay inert: the names are embedded with repr(), not string-formatted into code
    script = build_history_read_script(["it's \"q\""])
    assert compile(script, "<s>", "exec")


# ---------------------------------------------------------------- contract

@pytest.mark.parametrize("backend", [pfc3d.PFC3D(), pfc2d.PFC2D(), flac3d.FLAC3D()])
def test_every_backend_has_a_read_path_and_states_its_evidence(backend):
    assert isinstance(backend, MonitorBackend)
    assert "itasca.history.get" in backend.history_read_evidence
    assert "HREAD_RESULT" in backend.read_existing_script(["h"])


def test_evidence_grades_are_not_inflated():
    assert pfc3d.PFC3D.history_read_evidence.startswith("measured")
    assert pfc2d.PFC2D.history_read_evidence.startswith("measured")
    assert flac3d.FLAC3D.history_read_evidence.startswith("measured")


def test_declare_and_stop_criterion_are_marked_not_wired_and_not_registered_as_tools():
    for backend in (pfc3d.PFC3D, pfc2d.PFC2D, flac3d.FLAC3D):
        assert "not wired to MCP tool in read-only phase" in backend.declare.__doc__
        assert "not wired to MCP tool in read-only phase" in backend.stop_criterion.__doc__
    from fastmcp import FastMCP
    m = FastMCP("t")
    mt.register(m)
    names = {t.name for t in asyncio.run(m.list_tools())}
    assert names == {"itasca_history_read"}
    source = (REPO_ROOT / "src" / "itasca_personal" / "monitor_tools.py").read_text(encoding="utf-8")
    assert ".declare(" not in source and ".stop_criterion(" not in source and ".command(" not in source


# ---------------------------------------------------------------- series validation (negatives)

def make_series(x, y, **kw) -> HistorySeries:
    base = dict(series_key="k", name="n", product="pfc3d", x_name="step", x_kind="step", x_unit="step",
                x_values=tuple(x), y_values=tuple(y), y_unit="Pa", unit_status="declared_by_caller", evidence="e")
    base.update(kw)
    return HistorySeries(**base)


def test_valid_series_passes():
    validate_series(make_series([0, 1, 2], [1.0, 2.0, 3.0]))


def test_negative_zero_rows_is_empty_series():
    with pytest.raises(MonitorDataError) as exc:
        validate_series(make_series([], []))
    assert exc.value.code == "empty_series"


def test_negative_x_y_length_mismatch():
    with pytest.raises(MonitorDataError) as exc:
        validate_series(make_series([0, 1, 2], [1.0, 2.0]))
    assert exc.value.code == "invalid_series" and exc.value.details["x_len"] == 3


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize("axis", ["x", "y"])
def test_negative_non_finite_values(bad, axis):
    xs, ys = [0.0, 1.0, 2.0], [1.0, 2.0, 3.0]
    (xs if axis == "x" else ys)[1] = bad
    with pytest.raises(MonitorDataError) as exc:
        validate_series(make_series(xs, ys))
    assert exc.value.code == "invalid_series" and exc.value.details["axis"] == axis


def test_negative_non_numeric_and_decreasing_step():
    with pytest.raises(MonitorDataError):
        validate_series(make_series([0, 1], ["1", 2.0]))
    with pytest.raises(MonitorDataError):
        validate_series(make_series([0, 1], [True, 2.0]))
    with pytest.raises(MonitorDataError):
        validate_series(make_series([0, 5, 3], [1.0, 2.0, 3.0]))


# ---------------------------------------------------------------- CSV round trip

def read_back(csv_path: Path) -> dict[str, list[tuple[float, float]]]:
    out: dict[str, list[tuple[float, float]]] = {}
    with open(csv_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            out.setdefault(row["series_key"], []).append((float(row["x"]), float(row["y"])))
    return out


def test_csv_and_metadata_round_trip_is_bit_exact(tmp_path):
    a = make_series([r[0] for r in ROWS_A], [r[1] for r in ROWS_A], series_key="a", name="a")
    b = make_series([r[0] for r in ROWS_B], [r[1] for r in ROWS_B], series_key="b", name="b", y_unit=None,
                    unit_status="unspecified")
    info = export_series_csv([a, b], str(tmp_path / "h.csv"), {"case": "demo"})
    back = read_back(tmp_path / "h.csv")
    assert back["a"] == ROWS_A and back["b"] == ROWS_B  # == on floats: exact restore, not approximate
    meta = json.loads((tmp_path / "h.json").read_text(encoding="utf-8"))
    assert meta["rows_total"] == 6 == info["rows_total"]
    assert {s["series_key"]: s["data_sha256"] for s in meta["series"]} == {"a": a.data_digest(), "b": b.data_digest()}
    assert meta["series"][1]["unit_status"] == "unspecified" and meta["series"][0]["y_unit"] == "Pa"
    import hashlib
    assert meta["csv_sha256"] == hashlib.sha256((tmp_path / "h.csv").read_bytes()).hexdigest()


def test_export_refuses_bad_series_and_overwrite_and_leaves_no_files(tmp_path):
    good = make_series([0, 1], [1.0, 2.0])
    for bad in (make_series([], []), make_series([0, 1], [1.0]), make_series([0, 1], [1.0, math.nan])):
        with pytest.raises(MonitorDataError):
            export_series_csv([good, bad], str(tmp_path / "x.csv"))
        assert not (tmp_path / "x.csv").exists() and not (tmp_path / "x.json").exists()
    export_series_csv([good], str(tmp_path / "y.csv"))
    with pytest.raises(MonitorDataError) as exc:
        export_series_csv([good], str(tmp_path / "y.csv"))
    assert exc.value.code == "output_exists"
    with pytest.raises(MonitorDataError):
        export_series_csv([], str(tmp_path / "z.csv"))


# ---------------------------------------------------------------- tool end to end with a fake bridge

class FakeClient:
    def __init__(self, fake: FakeItasca, monkeypatch, capsys, status="success"):
        self.fake, self.mp, self.capsys, self.status, self.sent = fake, monkeypatch, capsys, status, []

    async def execute_code(self, code, timeout_ms=None):
        self.sent.append(code)
        if self.status != "success":
            return {"status": self.status, "message": "boom", "data": {"output": "partial"}}
        self.mp.setitem(sys.modules, "itasca", self.fake)
        exec(compile(code, "<engine-script>", "exec"), {"__name__": "__engine__"})
        return {"status": "success", "data": {"output": self.capsys.readouterr().out}}


@pytest.fixture
def wired(monkeypatch, capsys, tmp_path):
    """Product = pfc3d, bridge idle, execute_code routed into a fake itasca module."""
    state = {"product": "pfc3d", "idle": True}
    monkeypatch.setattr(mt, "_own_product", lambda: state["product"])

    async def idle():
        if not state["idle"]:
            raise RuntimeError("Bridge has an active task; wait or interrupt it first")

    monkeypatch.setattr(mt, "_require_idle", idle)
    monkeypatch.setattr("itasca_personal.user_figure._protected_dirs", lambda: [])

    def install(fake, status="success"):
        client = FakeClient(fake, monkeypatch, capsys, status)

        async def get_client():
            return client

        monkeypatch.setattr("itasca_mcp.bridge.get_bridge_client", get_client)
        return client

    state["install"] = install
    return state


def call(**kw):
    return asyncio.run(mt.read_histories(**kw))


def call_tool(**kw) -> dict:
    from fastmcp import FastMCP
    m = FastMCP("t")
    mt.register(m)
    result = asyncio.run(m.call_tool("itasca_history_read", kw))
    return result.structured_content


def test_tool_reads_summarizes_and_exports(wired, tmp_path):
    fake = FakeItasca({"a": FakeArray(ROWS_A), "b": FakeArray(ROWS_B)})
    wired["install"](fake)
    out = tmp_path / "out.csv"
    r = call_tool(names=["a", "b"], y_units={"a": "Pa"}, export_path=str(out))
    assert r["ok"] is True, r
    data = r["data"]
    assert data["cycle_verified"] is True and data["product"] == "pfc3d"
    units = {s["name"]: (s["y_unit"], s["unit_status"]) for s in data["series"]}
    assert units == {"a": ("Pa", "declared_by_caller"), "b": (None, "unspecified")}
    assert read_back(out)["pfc3d:a@step"] == ROWS_A and read_back(out)["pfc3d:b@step"] == ROWS_B
    assert fake.commands == []


def err(r: dict) -> str:
    assert r["ok"] is False, r
    return r["error"]["code"]


def test_tool_negative_zero_rows(wired, tmp_path):
    wired["install"](FakeItasca({"a": FakeArray([], shape=(0, 2))}))
    out = tmp_path / "e.csv"
    r = call_tool(names=["a"], export_path=str(out))
    assert err(r) == "empty_series" and r["error"]["details"]["dispatch_state"] == "sent_result_known"
    assert not out.exists() and not out.with_suffix(".json").exists()


def test_tool_negative_unequal_lengths_from_two_histories(wired, tmp_path):
    table = {"y": FakeArray([(0.0, 1.0), (1.0, 2.0), (2.0, 3.0)]), "x": FakeArray([(0.0, 0.0), (1.0, 1.0)])}
    wired["install"](FakeItasca(table))
    r = call_tool(names=["y"], x_name="x", export_path=str(tmp_path / "u.csv"))
    assert err(r) == "x_axis_unverified"  # columns disagree with x history: refused, nothing written
    assert not (tmp_path / "u.csv").exists()


def test_tool_negative_nan_and_inf(wired, tmp_path):
    for i, bad in enumerate((math.nan, math.inf)):
        wired["install"](FakeItasca({"a": FakeArray([(0.0, 1.0), (1.0, bad)])}))
        out = tmp_path / f"n{i}.csv"
        r = call_tool(names=["a"], export_path=str(out))
        assert err(r) == "invalid_series" and not out.exists()


def test_tool_negative_unknown_history_name(wired, tmp_path):
    wired["install"](FakeItasca({"a": FakeArray(ROWS_A)}))
    out = tmp_path / "g.csv"
    r = call_tool(names=["a", "ghost"], export_path=str(out))
    assert err(r) == "history_unreadable" and r["error"]["details"]["errors"][0]["name"] == "ghost"
    assert not out.exists()


def test_tool_negative_unsupported_product_never_reaches_engine(wired, tmp_path):
    client = wired["install"](FakeItasca({"a": FakeArray(ROWS_A)}))
    for product in ("3dec", "mpoint", None):
        wired["product"] = product
        r = call_tool(names=["a"])
        assert err(r) == "unsupported_product" and r["error"]["details"]["dispatch_state"] == "not_sent"
    assert client.sent == []


def test_tool_fails_when_cycle_moves_or_engine_busy(wired):
    wired["install"](FakeItasca({"a": FakeArray(ROWS_A)}, cycles=(10, 11)))
    assert err(call_tool(names=["a"])) == "state_changed"
    wired["idle"] = False
    client = wired["install"](FakeItasca({"a": FakeArray(ROWS_A)}))
    assert err(call_tool(names=["a"])) == "engine_busy" and client.sent == []


def test_tool_engine_failures_are_reported_as_unknown_state(wired):
    wired["install"](FakeItasca({}), status="error")
    r = call_tool(names=["a"])
    assert err(r) == "engine_rejected" and r["error"]["details"]["dispatch_state"] == "sent_result_unknown"


def test_tool_argument_and_path_checks(wired, tmp_path):
    client = wired["install"](FakeItasca({"a": FakeArray(ROWS_A)}))
    (tmp_path / "taken.csv").write_text("x")
    cases = [
        ({"names": []}, "invalid_argument"),
        ({"names": ["a"], "x_unit": "m"}, "invalid_argument"),  # step axis is unitless
        ({"names": ["a"], "y_units": {"zzz": "Pa"}}, "invalid_argument"),
        ({"names": ["a"], "export_path": "relative.csv"}, "invalid_output_path"),
        ({"names": ["a"], "export_path": str(tmp_path / "a.txt")}, "invalid_output_path"),
        ({"names": ["a"], "export_path": str(tmp_path / "nodir" / "a.csv")}, "invalid_output_path"),
        ({"names": ["a"], "export_path": str(tmp_path / "taken.csv")}, "output_exists"),
    ]
    for kwargs, code in cases:
        assert err(call_tool(**kwargs)) == code, kwargs
    assert client.sent == []  # every one of these is refused before the engine is touched


def test_tool_refuses_to_write_into_a_protected_case_directory(wired, tmp_path, monkeypatch):
    monkeypatch.setattr("itasca_personal.user_figure._protected_dirs", lambda: [tmp_path])
    client = wired["install"](FakeItasca({"a": FakeArray(ROWS_A)}))
    assert err(call_tool(names=["a"], export_path=str(tmp_path / "p.csv"))) == "protected_case_dir"
    assert client.sent == []


def test_x_axis_history_is_reported_as_x_kind_and_caller_unit(wired):
    table = {"y": FakeArray([(5.0, 1.0), (6.0, 2.0)]), "x": FakeArray([(5.0, 5.0), (6.0, 6.0)])}
    wired["install"](FakeItasca(table))
    r = call_tool(names=["y"], x_name="x", x_unit="m")
    s = r["data"]["series"][0]
    assert r["ok"] and s["x_kind"] == "history:x" and s["x_unit"] == "m"


def test_engine_script_one_dimensional_array_is_unexpected_shape_not_a_crash(monkeypatch, capsys):
    flat = FakeArray([1.0, 2.0, 3.0], shape=(3,))
    result = run_script(build_history_read_script(["flat"]), FakeItasca({"flat": flat}), monkeypatch, capsys)
    assert result["ok"] is False and result["errors"][0]["code"] == "unexpected_shape"


def test_tool_rejects_an_engine_reply_with_a_missing_series(wired, monkeypatch):
    """The engine claims ok=true but returns fewer histories than were asked for."""
    reply = {"ok": True, "x_name": "step", "cycle_before": 1, "cycle_after": 1, "errors": [],
             "series": [{"name": "a", "x": [0.0, 1.0], "y": [1.0, 2.0]}]}

    class Lying:
        async def execute_code(self, code, timeout_ms=None):
            return {"status": "success", "data": {"output": "HREAD_RESULT " + json.dumps(reply)}}

    async def get_client():
        return Lying()

    monkeypatch.setattr("itasca_mcp.bridge.get_bridge_client", get_client)
    r = call_tool(names=["a", "b"])
    assert err(r) == "invalid_series" and r["error"]["details"]["requested"] == ["a", "b"]


def test_tool_rejects_garbage_engine_output(wired, monkeypatch):
    class Mute:
        async def execute_code(self, code, timeout_ms=None):
            return {"status": "success", "data": {"output": "no marker here"}}

    async def get_client():
        return Mute()

    monkeypatch.setattr("itasca_mcp.bridge.get_bridge_client", get_client)
    assert err(call_tool(names=["a"])) == "engine_no_result"
