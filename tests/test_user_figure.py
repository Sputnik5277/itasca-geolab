"""User-built figure entry.

Three layers, kept apart on purpose:
  * wiring tests: ``uf._engine`` is replaced by a recording fake (these prove server-side logic only);
  * engine-script tests: the REAL engine script text is executed against a fake ``itasca`` module, so backup /
    restore / read-back logic is exercised, not asserted by a fake that returns ``rolled_back=True``;
  * bridge-error tests: the real ``_engine`` runs against a fake bridge client that raises.
None of this proves behaviour inside the real PFC3D engine; that is covered by revision-2/evidence only.
"""
import asyncio
import ast
import json
import os
import struct
import zlib
from pathlib import Path

import pytest
from fastmcp import FastMCP

from itasca_personal import user_figure as uf

_REAL_ENGINE = uf._engine  # captured before any fixture replaces it


def _png(path: Path, w: int, h: int, shade: int = 255) -> None:
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes([shade]) * (w * 3) for _ in range(h))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def cmds_of(code):
    line = next(ln for ln in code.splitlines() if ln.startswith("CMDS = "))
    return ast.literal_eval(line[len("CMDS = "):])


def export_of(code):
    last = cmds_of(code)[-1]
    path = last.split("filename '")[1].split("'")[0]
    w, h = last.rsplit(" size ", 1)[1].split()
    return Path(path), int(w), int(h)


STATE = {"balls": 5, "walls": 1, "clumps": 0, "contacts": 4, "cycle": 0, "ball_sha256": "abc", "wall_sha256": "def"}
OKRES = {"ok": True, "pre": STATE, "loaded": STATE, "after": STATE,
         "counts": {"ball": 5, "wall": 1, "clump": 0, "contact": 4},
         "replace": {"attempted": True, "replaced": True}, "restore": {"attempted": False, "verified": False},
         "backup": {"made": True, "size": 10, "removed": True, "path": "x"}}


@pytest.fixture()
def server(monkeypatch, tmp_path):
    calls = {"engine": [], "idle": 0}
    monkeypatch.setattr(uf, "_own_product", lambda: "pfc3d")
    bdir = tmp_path / "bak"
    bdir.mkdir()
    monkeypatch.setenv(uf.BACKUP_DIR_ENV, str(bdir))
    sav = tmp_path / "model.sav"
    sav.write_bytes(b"user model")

    async def idle():
        calls["idle"] += 1
    monkeypatch.setattr("itasca_personal.gui_job._require_idle", idle)

    async def fake_engine(code):
        calls["engine"].append(code)
        out, w, h = export_of(code)
        _png(out, w, h, shade=120 if "Microsoft YaHei" in code else 250)
        return dict(OKRES)
    monkeypatch.setattr(uf, "_engine", fake_engine)
    mcp = FastMCP("t")
    uf.register(mcp, asyncio.Lock())
    mcp.calls = calls
    mcp.src = {"kind": "sav", "path": str(sav)}
    mcp.bdir = bdir
    return mcp


async def call(mcp, **args):
    result = await mcp.call_tool("itasca_user_figure", args)
    return json.loads(result.content[0].text)


CONTENT = {"items": [{"family": "ball", "color_by": "displacement"}, {"family": "wall"}], "title": "T"}


def base(server, tmp_path, **over):
    d = dict(action="render", style_id="default", model_source=server.src, content=CONTENT,
             output_path=str(tmp_path / "x.png"), size=[320, 200])
    d.update(over)
    return d


async def test_list_styles_is_read_only_and_has_two_distinct_styles(server):
    payload = await call(server, action="list_styles")
    assert payload["ok"] and server.calls["engine"] == [] and server.calls["idle"] == 0
    styles = {s["style_id"]: s for s in payload["data"]["styles"]}
    assert {"default", "paper"} <= set(styles)
    assert styles["default"]["legend_size"] != styles["paper"]["legend_size"]
    assert styles["default"]["wall_transparency"] != styles["paper"]["wall_transparency"]
    assert payload["data"]["verified_products"] == ["pfc3d", "flac3d"]


async def test_render_without_any_official_prj(server, tmp_path):
    payload = await call(server, **base(server, tmp_path, output_path=str(tmp_path / "a.png")))
    assert payload["ok"], payload
    data = payload["data"]
    assert data["official_prj_used"] is False and data["figure_kind"] == "user-built-figure"
    assert data["image"]["width"] == 320 and (tmp_path / "a.png").stat().st_size > 0
    assert not any(".prj" in c for c in server.calls["engine"]) and len(server.calls["engine"]) == 1
    assert not list(tmp_path.glob(".uf-*.png"))
    for key in ("model_replacement", "model_restore"):
        assert key in data
    assert "not_covered" in data["model_state"]["fingerprint_scope"]


async def test_engine_writes_to_staging_name_not_to_target(server, tmp_path):
    await call(server, **base(server, tmp_path, output_path=str(tmp_path / "t.png")))
    staged, _, _ = export_of(server.calls["engine"][0])
    assert staged.name.startswith(".uf-") and staged != tmp_path / "t.png"


async def test_style_changes_commands_but_not_model_or_source(server, tmp_path):
    a = await call(server, **base(server, tmp_path, output_path=str(tmp_path / "a.png")))
    b = await call(server, **base(server, tmp_path, style_id="paper", output_path=str(tmp_path / "b.png")))
    assert a["ok"] and b["ok"]
    ca, cb = a["data"]["commands_issued"], b["data"]["commands_issued"]
    assert ca != cb
    assert any("Microsoft YaHei" in c for c in cb) and not any("Microsoft YaHei" in c for c in ca)
    assert any("transparency 90" in c for c in cb) and any("transparency 50" in c for c in ca)
    assert a["data"]["model_state"]["unchanged"] and b["data"]["model_state"]["unchanged"]
    assert (tmp_path / "a.png").read_bytes() != (tmp_path / "b.png").read_bytes()


async def test_model_state_change_is_a_failure_and_publishes_nothing(server, monkeypatch, tmp_path):
    async def moving(code):
        out, _, _ = export_of(code)
        _png(out, 320, 200)
        return {**OKRES, "after": {**STATE, "wall_sha256": "zzz"}}
    monkeypatch.setattr(uf, "_engine", moving)
    payload = await call(server, **base(server, tmp_path, output_path=str(tmp_path / "m.png")))
    assert payload["ok"] is False and payload["error"]["code"] == "model_state_changed"
    assert not (tmp_path / "m.png").exists() and not list(tmp_path.glob(".uf-*.png"))


@pytest.mark.parametrize("args,code", [
    ({"style_id": "nope"}, "unknown_style"),
    ({"model_source": {"kind": "sav", "path": "C:/definitely/missing.sav"}}, "model_source_missing"),
    ({"model_source": {"kind": "prj"}}, "invalid_model_source"),
    ({"content": {"items": []}}, "invalid_content"),
    ({"content": {"items": [{"family": "fracture"}]}}, "invalid_content"),
    ({"content": {"items": [{"family": "wall", "color_by": "force"}]}}, "invalid_content"),
    ({"content": {"items": [{"family": "ball"}], "title": "a'b"}}, "invalid_content"),
    ({"output_path": "relative.png"}, "invalid_output_path"),
    ({"output_path": "C:/nonexistent-dir-xyz/a.png"}, "invalid_output_path"),
    ({"size": [10, 10]}, "invalid_size"),
    ({"model_source": {"kind": "current"}}, "current_source_unverified"),
])
async def test_bad_input_is_a_named_error_and_never_dispatches(server, tmp_path, args, code):
    payload = await call(server, **base(server, tmp_path, **args))
    assert payload["ok"] is False and payload["error"]["code"] == code
    assert payload["error"]["details"]["dispatched"] is False
    assert payload["error"]["details"]["dispatch_state"] == "not_sent"
    assert server.calls["engine"] == [] and not (tmp_path / "x.png").exists()


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), 1e12, True, "x"])
async def test_view_rejects_non_finite_and_absurd_values(server, tmp_path, bad):
    content = {**CONTENT, "view": {"eye": [1, 2, bad], "center": [0, 0, 0]}}
    payload = await call(server, **base(server, tmp_path, content=content))
    assert payload["error"]["code"] == "invalid_content" and server.calls["engine"] == []


async def test_existing_output_is_never_overwritten(server, tmp_path):
    out = tmp_path / "keep.png"
    out.write_bytes(b"mine")
    payload = await call(server, **base(server, tmp_path, output_path=str(out)))
    assert payload["error"]["code"] == "output_exists" and out.read_bytes() == b"mine"


async def test_target_appearing_while_drawing_is_not_overwritten(server, monkeypatch, tmp_path):
    out = tmp_path / "race.png"

    async def racing(code):
        staged, w, h = export_of(code)
        _png(staged, w, h)
        out.write_bytes(b"someone else")  # appears after the pre-check, before publish
        return dict(OKRES)
    monkeypatch.setattr(uf, "_engine", racing)
    payload = await call(server, **base(server, tmp_path, output_path=str(out)))
    assert payload["error"]["code"] == "output_exists" and out.read_bytes() == b"someone else"
    assert not list(tmp_path.glob(".uf-*.png"))


# ---- negative tests for unsupported products (restored) ----
@pytest.mark.parametrize("product", ["3dec", "pfc2d", "mpoint", "massflow", None])
async def test_unverified_or_unknown_product_is_refused_not_assumed(server, monkeypatch, tmp_path, product):
    monkeypatch.setattr(uf, "_own_product", lambda: product)
    payload = await call(server, **base(server, tmp_path))
    assert payload["error"]["code"] == "unsupported_product" and server.calls["engine"] == []
    assert payload["error"]["details"]["dispatched"] is False


def test_mpoint_and_massflow_are_not_in_verified_products():
    assert set(uf.VERIFIED_PRODUCTS) == {"pfc3d", "flac3d"}
    listing = uf.list_styles()
    assert "mpoint" not in listing["verified_products"] and "massflow" not in listing["verified_products"]


# ---- current source / protected case ----
async def test_current_is_refused_even_when_server_and_engine_cwd_are_ordinary(server, monkeypatch, tmp_path):
    """Counter-example for the old cwd check: nothing about cwd says which model is loaded."""
    monkeypatch.chdir(tmp_path)
    payload = await call(server, **base(server, tmp_path, model_source={"kind": "current"}))
    assert payload["error"]["code"] == "current_source_unverified"
    assert payload["error"]["details"]["dispatched"] is False and server.calls["engine"] == []


def test_inside_uses_path_boundaries_not_string_prefix(tmp_path):
    root = tmp_path / "case"
    (tmp_path / "case-other").mkdir()
    (root).mkdir()
    assert uf._inside(root / "a.sav", root)
    assert not uf._inside(tmp_path / "case-other" / "a.sav", root)
    assert not uf._inside(tmp_path / "casex.sav", root)


async def test_sav_in_registered_case_dir_is_refused_using_a_temp_registry(server, monkeypatch, tmp_path):
    case_dir = tmp_path / "fake_case_work"
    case_dir.mkdir()
    sav = case_dir / "m.sav"
    sav.write_bytes(b"x")
    monkeypatch.setattr(uf, "_protected_dirs", lambda: [case_dir.resolve()])
    payload = await call(server, **base(server, tmp_path, model_source={"kind": "sav", "path": str(sav)}))
    assert payload["error"]["code"] == "protected_case_source" and server.calls["engine"] == []
    sibling = tmp_path / "fake_case_work2"
    sibling.mkdir()
    s2 = sibling / "m.sav"
    s2.write_bytes(b"x")
    ok = await call(server, **base(server, tmp_path, model_source={"kind": "sav", "path": str(s2)},
                                   output_path=str(tmp_path / "sib.png")))
    assert ok["ok"], ok


def test_protected_dirs_come_from_the_real_catalog_without_touching_disk():
    dirs = uf._protected_dirs()
    assert dirs and all(isinstance(d, Path) for d in dirs)


# ---- failure and dispatch-state reporting ----
async def test_missing_objects_and_engine_failures_are_not_empty_success(server, monkeypatch, tmp_path):
    async def empty(code):
        return {**OKRES, "missing": ["clump"], "counts": {"clump": 0}}
    monkeypatch.setattr(uf, "_engine", empty)
    p = await call(server, **base(server, tmp_path, content={"items": [{"family": "clump"}]}))
    assert p["error"]["code"] == "missing_plot_object" and p["error"]["details"]["dispatched"] is True

    async def noimage(code):
        return dict(OKRES)
    monkeypatch.setattr(uf, "_engine", noimage)
    p = await call(server, **base(server, tmp_path))
    assert p["error"]["code"] == "output_missing"

    async def unreachable(code):
        raise uf.FigureError("bridge_unreachable", "down")
    monkeypatch.setattr(uf, "_engine", unreachable)
    p = await call(server, **base(server, tmp_path))
    assert p["error"]["code"] == "bridge_unreachable" and p["error"]["details"]["dispatch_state"] == "not_sent"


async def test_wrong_size_image_is_rejected(server, monkeypatch, tmp_path):
    async def wrong(code):
        out, _, _ = export_of(code)
        _png(out, 100, 100)
        return dict(OKRES)
    monkeypatch.setattr(uf, "_engine", wrong)
    p = await call(server, **base(server, tmp_path))
    assert p["error"]["code"] == "output_size_mismatch"
    assert not list(tmp_path.glob(".uf-*.png"))


class _FakeClient:
    def __init__(self, behaviour):
        self.behaviour = behaviour

    async def execute_code(self, code, timeout_ms):
        if isinstance(self.behaviour, BaseException):
            raise self.behaviour
        return self.behaviour


def _patch_bridge(monkeypatch, behaviour, client_error=None):
    async def get_client():
        if client_error:
            raise client_error
        return _FakeClient(behaviour)
    monkeypatch.setattr("itasca_mcp.bridge.get_bridge_client", get_client)


@pytest.fixture()
def real_engine(server, monkeypatch):
    """Use the real uf._engine (the server fixture replaced it)."""
    monkeypatch.setattr(uf, "_engine", _REAL_ENGINE)
    return server


@pytest.mark.parametrize("behaviour,code,state,retry_safe", [
    (RuntimeError("boom"), "engine_call_failed", "sent_result_unknown", False),
    (asyncio.TimeoutError(), "engine_timeout", "sent_result_unknown", False),
    (RuntimeError("request timed out"), "engine_timeout", "sent_result_unknown", False),
    ({"status": "error", "message": "no"}, "engine_rejected", "sent_result_unknown", False),
    ({"status": "success", "data": {"output": "nothing here"}}, "engine_no_result", "sent_result_unknown", False),
    ({"status": "success", "data": {"output": "UFIG_RESULT {bad"}}, "engine_no_result", "sent_result_unknown", False),
])
async def test_dispatch_state_after_send_is_never_not_sent(real_engine, monkeypatch, tmp_path, behaviour, code, state,
                                                           retry_safe):
    _patch_bridge(monkeypatch, behaviour)
    p = await call(real_engine, **base(real_engine, tmp_path))
    d = p["error"]["details"]
    assert p["error"]["code"] == code
    assert d["dispatch_state"] == state and d["dispatched"] is True and d["retry_safe"] is retry_safe
    assert "retry" not in json.dumps(d).lower().replace("do not retry", "").replace("retry_safe", "")
    assert not list(tmp_path.glob(".uf-*.png"))


async def test_timeout_message_says_do_not_retry(real_engine, monkeypatch, tmp_path):
    _patch_bridge(monkeypatch, asyncio.TimeoutError())
    p = await call(real_engine, **base(real_engine, tmp_path))
    text = json.dumps(p).lower()
    assert "do not retry" in text and "result is unknown" in text


async def test_connectivity_failure_before_send_is_not_sent(real_engine, monkeypatch, tmp_path):
    _patch_bridge(monkeypatch, None, client_error=ConnectionError("connect call failed"))
    p = await call(real_engine, **base(real_engine, tmp_path))
    assert p["error"]["code"] == "bridge_unreachable"
    assert p["error"]["details"]["dispatch_state"] == "not_sent" and p["error"]["details"]["retry_safe"] is True


async def test_unexpected_exception_after_send_is_sent_unknown(real_engine, monkeypatch, tmp_path):
    def explode(*a, **k):
        raise ValueError("post-send surprise")
    _patch_bridge(monkeypatch, {"status": "success", "data": {"output": "UFIG_RESULT " + json.dumps(OKRES)}})
    monkeypatch.setattr(uf, "png_info", explode)
    p = await call(real_engine, **base(real_engine, tmp_path))
    assert p["ok"] is False and p["error"]["details"]["dispatched"] is True
    assert p["error"]["details"]["dispatch_state"] in {"sent_result_known", "sent_result_unknown"}


async def test_unexpected_exception_before_send_is_not_sent(server, monkeypatch, tmp_path):
    def explode(*a, **k):
        raise ValueError("pre-send surprise")
    monkeypatch.setattr(uf, "build_commands", explode)
    p = await call(server, **base(server, tmp_path))
    assert p["error"]["code"] == "user_figure_internal_error"
    assert p["error"]["details"]["dispatch_state"] == "not_sent"


async def test_restore_failure_is_reported_separately_from_figure_failure(server, monkeypatch, tmp_path):
    async def bad_restore(code):
        return {**OKRES, "ok": False, "error": "RuntimeError: draw failed", "stage": "draw+rollback",
                "restore": {"attempted": True, "restored": True, "verified": False,
                            "error": "readback fingerprint differs"}}
    monkeypatch.setattr(uf, "_engine", bad_restore)
    p = await call(server, **base(server, tmp_path))
    assert p["error"]["code"] == "model_restore_failed"
    d = p["error"]["details"]
    assert d["model_restore"]["verified_against_pre_restore_fingerprint"] is False
    assert d["model_replacement"]["attempted"] is True and d["output_file"]["exists"] is False


async def test_backup_failure_never_reaches_restore_and_is_reported(server, monkeypatch, tmp_path):
    async def nobackup(code):
        return {"ok": False, "stage": "backup", "abort": "backup_failed", "pre": STATE,
                "backup": {"made": False, "size": 0, "error": "disk full"},
                "replace": {"attempted": False, "replaced": False}, "restore": {"attempted": False, "verified": False}}
    monkeypatch.setattr(uf, "_engine", nobackup)
    p = await call(server, **base(server, tmp_path))
    assert p["error"]["code"] == "backup_failed"
    assert p["error"]["details"]["model_replacement"]["attempted"] is False


async def test_backup_dir_must_exist_and_be_writable_before_anything_is_sent(server, monkeypatch, tmp_path):
    monkeypatch.setenv(uf.BACKUP_DIR_ENV, str(tmp_path / "no-such-dir"))
    p = await call(server, **base(server, tmp_path))
    assert p["error"]["code"] == "backup_dir_unavailable" and server.calls["engine"] == []
    assert p["error"]["details"]["dispatch_state"] == "not_sent"


def test_backup_is_in_the_controlled_dir_not_the_engine_temp_dir(tmp_path):
    bak = tmp_path / "ctl" / "b.sav"
    code = uf.build_engine_code("sav", tmp_path / "m.sav", "p", ["ball"], ["plot 'p' create"], bak)
    assert bak.as_posix() in code and "tempfile" not in code and "gettempdir" not in code


# ---- the REAL engine script, executed against a fake itasca ----
class _FakeItasca:
    """Minimal stand-in for the ``itasca`` module: a mutable 'model' dict, save/restore through real files."""

    def __init__(self, model, files, fail=None):
        self.model, self.files, self.fail, self.log = model, files, fail or {}, []
        outer = self

        class _B:
            def __init__(s, i): s.i = i
            def id(s): return s.i
            def pos(s): return (s.i, 0.0, 0.0)
            def radius(s): return 0.1
            def vel(s): return (outer.model["vel"], 0, 0)
            def force_contact(s): return (0, 0, 0)

        class _W(_B):
            pass

        class _Ball:
            def list(s): return [_B(i) for i in range(outer.model["balls"])]
            def count(s): return outer.model["balls"]

        class _Wall:
            def list(s): return [_W(i) for i in range(outer.model["walls"])]
            def count(s): return outer.model["walls"]

        class _Z:
            def __init__(s, k): s.k = k
            def count(s): return outer.model[s.k]
        self.ball, self.wall, self.clump, self.contact = _Ball(), _Wall(), _Z("clumps"), _Z("contacts")

    def cycle(self):
        return self.model["cycle"]

    def command(self, c):
        self.log.append(c)
        if c.startswith("model save"):
            if "save" in self.fail:
                raise RuntimeError("save refused")
            p = c.split("'")[1]
            Path(p).write_text(json.dumps(self.model))
        elif c.startswith("model restore"):
            p = c.split("'")[1]
            if p in self.files:  # the user's .sav
                if "restore_user" in self.fail:
                    raise RuntimeError("cannot read sav")
                self.model.clear()
                self.model.update(self.files[p])
            else:
                if "restore_bak" in self.fail:
                    raise RuntimeError("backup restore refused")
                data = json.loads(Path(p).read_text())
                if "restore_bak_wrong" in self.fail:
                    data["vel"] = data["vel"] + 1
                self.model.clear()
                self.model.update(data)
        elif c.startswith("plot ") and "export bitmap" in c:
            if "draw" in self.fail:
                raise RuntimeError("export failed")
            Path(c.split("filename '")[1].split("'")[0]).write_bytes(b"png")


def run_engine(tmp_path, source, live, user_model, fail=None, families=("ball",)):
    sav = tmp_path / "u.sav"
    sav.write_bytes(b"u")
    bak = tmp_path / "bak" / "b.sav"
    bak.parent.mkdir(exist_ok=True)
    fake = _FakeItasca(dict(live), {sav.as_posix(): dict(user_model)}, fail)
    code = uf.build_engine_code(source, sav if source == "sav" else None, "p", list(families),
                                ["plot 'p' create", f"plot 'p' export bitmap filename '{tmp_path / 's.png'}' size 10 10"],
                                bak if source == "sav" else None)
    import sys
    sys.modules["itasca"] = fake
    try:
        g = {"__name__": "__main__"}
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            exec(compile(code, "<engine>", "exec"), g)
    finally:
        sys.modules.pop("itasca", None)
    line = next(ln for ln in buf.getvalue().splitlines() if ln.startswith("UFIG_RESULT "))
    return json.loads(line[len("UFIG_RESULT "):]), fake, bak


LIVE = {"balls": 3, "walls": 1, "clumps": 0, "contacts": 0, "cycle": 7, "vel": 0.5}
USER = {"balls": 5, "walls": 1, "clumps": 0, "contacts": 2, "cycle": 0, "vel": 0.0}


def test_engine_script_sav_success_backs_up_then_restores_then_removes_backup(tmp_path):
    r, fake, bak = run_engine(tmp_path, "sav", LIVE, USER)
    assert r["ok"] and r["backup"]["made"] and r["replace"]["replaced"]
    saves = [c for c in fake.log if c.startswith("model save")]
    restores = [c for c in fake.log if c.startswith("model restore")]
    assert fake.log.index(saves[0]) < fake.log.index(restores[0])
    assert r["pre"]["balls"] == 3 and r["loaded"]["balls"] == 5
    assert r["backup"]["removed"] and not bak.exists()


def test_engine_script_aborts_without_restore_when_backup_fails(tmp_path):
    r, fake, _ = run_engine(tmp_path, "sav", LIVE, USER, fail={"save": 1})
    assert r["abort"] == "backup_failed" and not r["ok"]
    assert not any(c.startswith("model restore") for c in fake.log)
    assert fake.model == LIVE  # live model untouched
    assert r["replace"]["attempted"] is False


def test_engine_script_rolls_back_missing_family_and_verifies_against_pre_restore_fingerprint(tmp_path):
    r, fake, bak = run_engine(tmp_path, "sav", LIVE, {**USER, "clumps": 0}, families=("clump",))
    assert r["missing"] == ["clump"]
    assert r["restore"]["attempted"] and r["restore"]["restored"] and r["restore"]["verified"]
    assert r["restore"]["after"] == r["pre"] and fake.model == LIVE
    assert not bak.exists()


def test_engine_script_rollback_that_reads_back_wrong_is_not_verified_and_keeps_backup(tmp_path):
    r, fake, bak = run_engine(tmp_path, "sav", LIVE, USER, families=("clump",), fail={"restore_bak_wrong": 1})
    assert r["restore"]["restored"] is True and r["restore"]["verified"] is False
    assert r["replace"]["replaced"] is True and r["backup"]["removed"] is False and bak.exists()


def test_engine_script_rollback_command_failure_is_reported_and_keeps_backup(tmp_path):
    r, fake, bak = run_engine(tmp_path, "sav", LIVE, USER, families=("clump",), fail={"restore_bak": 1})
    assert r["restore"]["attempted"] and not r["restore"]["restored"] and r["restore"]["error"]
    assert bak.exists() and r["replace"]["replaced"] is True


def test_engine_script_draw_failure_rolls_back_and_is_verified(tmp_path):
    r, fake, bak = run_engine(tmp_path, "sav", LIVE, USER, fail={"draw": 1})
    assert not r["ok"] and "export failed" in r["error"]
    assert r["restore"]["verified"] and fake.model == LIVE and not bak.exists()


def test_engine_script_user_sav_restore_error_after_backup_rolls_back(tmp_path):
    r, fake, bak = run_engine(tmp_path, "sav", LIVE, USER, fail={"restore_user": 1})
    assert not r["ok"] and r["restore"]["verified"] and fake.model == LIVE


def test_fingerprint_detects_velocity_wall_and_count_changes(tmp_path):
    a, _, _ = run_engine(tmp_path, "sav", LIVE, USER)
    b, _, _ = run_engine(tmp_path, "sav", LIVE, {**USER, "vel": 0.25})
    assert a["loaded"]["ball_sha256"] != b["loaded"]["ball_sha256"]
    assert a["loaded"]["wall_sha256"] != b["loaded"]["wall_sha256"]
    assert uf.FINGERPRINT_SCOPE["not_covered"]


def test_png_info_rejects_corrupt_file(tmp_path):
    good = tmp_path / "g.png"
    _png(good, 8, 8)
    assert uf.png_info(good)["width"] == 8
    bad = tmp_path / "b.png"
    bad.write_bytes(good.read_bytes()[:-20])
    with pytest.raises(uf.FigureError):
        uf.png_info(bad)


def test_generated_commands_stay_inside_the_template():
    for style in uf.STYLES.values():
        cmds = uf.build_commands(style, "p", [{"family": "ball", "color_by": "none"}], "t", None, "C:/o.png", (300, 200))
        assert all(c.startswith("plot ") for c in cmds) and cmds[-1].startswith("plot 'p' export bitmap")
        assert "plot 'p' legend active true placement left" in cmds
        assert cmds[-2] == "plot 'p' view reset"
        custom = uf.build_commands(
            style, "p", [{"family": "ball", "color_by": "none"}], "t",
            {"eye": [1, 2, 3], "center": [0, 0, 0]}, "C:/o.png", (300, 200),
        )
        assert "plot 'p' view reset" not in custom
        assert "plot 'p' view center (0,0,0)" in custom and "plot 'p' view eye (1,2,3)" in custom


def test_registered_in_real_server_without_touching_official_tools():
    from itasca_personal import server
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert "itasca_user_figure" in names and "itasca_official_plots" in names and "itasca_gui_job" in names


def test_destructive_hint_is_true():
    m = FastMCP("test")
    uf.register(m)
    tools = {t.name: t for t in asyncio.run(m.list_tools())}
    assert tools["itasca_user_figure"].annotations.destructiveHint is True


async def test_gui_job_user_figure_wiring_with_mocks(monkeypatch, tmp_path):
    """WIRING TEST ONLY: every engine, process and port interaction is mocked. It is not a closed-loop verification."""
    from unittest.mock import AsyncMock
    from fastmcp import Client
    from itasca_personal import gui_job

    server_mcp = FastMCP("wiring-test")
    lock = asyncio.Lock()
    gui_job.register(server_mcp, lock)
    uf.register(server_mcp, lock)
    monkeypatch.setattr(uf, "_own_product", lambda: "pfc3d")
    bdir = tmp_path / "bak"
    bdir.mkdir()
    monkeypatch.setenv(uf.BACKUP_DIR_ENV, str(bdir))
    monkeypatch.setattr(gui_job, "prepare_gui", AsyncMock(return_value={
        "product": "pfc3d", "port": 9012, "started": True, "instance": {"instance_id": "bridge-1", "pid": 456}}))
    monkeypatch.setattr(gui_job, "_same_instance", AsyncMock())
    monkeypatch.setattr(gui_job, "_require_idle", AsyncMock())
    monkeypatch.setattr(gui_job, "_run", AsyncMock(return_value=(
        "proc  x  CLOSED pid=456 forced=False\nport  9012 FREE\nSTOP_RESULT "
        '{"Product":"pfc3d","Legacy":false,"Ok":true,"Failures":[],'
        '"CloseRequests":[{"pid":456,"submitted":true,"error":null}],"At":"2026-11-12 12:00:00"}')))
    monkeypatch.setattr(gui_job, "_await_release", AsyncMock(return_value={"pid_alive": False, "port_listening": False}))

    async def execute(job, *args):
        job.state = "completed"
    monkeypatch.setattr(gui_job, "_execute", execute)

    async def fake_engine(code):
        out, w, h = export_of(code)
        _png(out, w, h, shade=200)
        return dict(OKRES)
    monkeypatch.setattr(uf, "_engine", fake_engine)

    script = tmp_path / "user_script.py"
    script.write_text("pass\n", encoding="utf-8")
    sav = tmp_path / "w.sav"
    sav.write_bytes(b"x")
    fig_out = tmp_path / "wiring.png"
    from fastmcp import Client as C
    async with C(server_mcp) as client:
        o = await client.call_tool("itasca_gui_job", {"action": "open", "work_dir": str(tmp_path)})
        job_id = o.structured_content["data"]["job_id"]
        r = await client.call_tool("itasca_gui_job", {"action": "run", "job_id": job_id, "entry_script": str(script)})
        assert r.structured_content["ok"] is True
        await asyncio.sleep(0.01)
        f = await client.call_tool("itasca_user_figure", {
            "action": "render", "style_id": "default", "model_source": {"kind": "sav", "path": str(sav)},
            "content": CONTENT, "output_path": str(fig_out), "size": [320, 200]})
        assert f.structured_content["ok"] is True and fig_out.stat().st_size > 0
        c = await client.call_tool("itasca_gui_job", {"action": "close", "job_id": job_id})
        assert c.structured_content["data"]["state"] == "closed"


def test_default_backup_dir_is_a_long_lived_runtime_path_not_a_task_workdir():
    """DEFAULT_BACKUP_DIR must survive archiving of any single task: it lives under the controlled runtime tree."""
    default = Path(uf.DEFAULT_BACKUP_DIR)
    assert default.is_absolute()
    assert default.as_posix() == "D:/CodexSidecars/itasca-mcp/runtime/backups/user_figure"
    parts = {part.lower() for part in default.parts}
    assert "work" not in parts and "plot-modularize-execution" not in parts
    assert not any(part.startswith("revision-") for part in parts)


def test_default_backup_dir_is_used_when_env_is_unset(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.delenv(uf.BACKUP_DIR_ENV, raising=False)
    monkeypatch.setattr(uf, "DEFAULT_BACKUP_DIR", str(tmp_path))
    seen["dir"] = uf._backup_dir()
    assert seen["dir"] == tmp_path.resolve()
    monkeypatch.setenv(uf.BACKUP_DIR_ENV, str(tmp_path / "other"))
    (tmp_path / "other").mkdir()
    assert uf._backup_dir() == (tmp_path / "other").resolve()


# ---- FLAC3D: the same real engine script against a fake FLAC3D-shaped ``itasca`` ----
class _FakeFlac3d:
    def __init__(self, model, files, fail=None):
        self.model, self.files, self.fail, self.log = model, files, fail or {}, []
        outer = self

        class _Tens:
            def __init__(s, v): s.v = v
            def xx(s): return s.v
            yy = zz = xy = xz = yz = xx

        class _Zone:
            def __init__(s, i): s.i = i
            def id(s): return s.i
            def pos(s): return (s.i, 0.0, 0.0)
            def stress(s): return _Tens(outer.model["szz"])

        class _Gp:
            def __init__(s, i): s.i = i
            def id(s): return s.i
            def pos(s): return (s.i, 0.0, 0.0)
            def vel(s): return (0.0, 0.0, outer.model["vz"])
            def disp(s): return (0.0, 0.0, 0.0)

        class _ZoneMod:
            def list(s): return [_Zone(i) for i in range(outer.model["zones"])]
            def count(s): return outer.model["zones"]

        class _GpMod:
            def list(s): return [_Gp(i) for i in range(outer.model["gps"])]
            def count(s): return outer.model["gps"]

        class _Struct:
            def count(s): return outer.model["structs"]
        self.zone, self.gridpoint, self.structure = _ZoneMod(), _GpMod(), _Struct()

    def cycle(self):
        return self.model["cycle"]

    command = _FakeItasca.command


def run_flac3d_engine(tmp_path, live, user_model, fail=None, families=("zone",)):
    sav = tmp_path / "u.sav"
    sav.write_bytes(b"u")
    bak = tmp_path / "bak" / "b.sav"
    bak.parent.mkdir(exist_ok=True)
    fake = _FakeFlac3d(dict(live), {sav.as_posix(): dict(user_model)}, fail)
    code = uf.build_engine_code("sav", sav, "p", list(families),
                                ["plot 'p' create", f"plot 'p' export bitmap filename '{tmp_path / 's.png'}' size 10 10"],
                                bak, "flac3d")
    import sys, io, contextlib
    sys.modules["itasca"] = fake
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            exec(compile(code, "<engine>", "exec"), {"__name__": "__main__"})
    finally:
        sys.modules.pop("itasca", None)
    line = next(ln for ln in buf.getvalue().splitlines() if ln.startswith("UFIG_RESULT "))
    return json.loads(line[len("UFIG_RESULT "):]), fake, bak


F_LIVE = {"zones": 4, "gps": 9, "structs": 0, "cycle": 3, "szz": -1.0, "vz": 0.5}
F_USER = {"zones": 8, "gps": 27, "structs": 0, "cycle": 10, "szz": -2.0, "vz": 0.0}


def test_flac3d_header_carries_product_and_pfc3d_is_default():
    assert "PRODUCT = 'flac3d'" in uf.build_engine_code("current", None, "p", ["zone"], [], None, "flac3d")
    assert "PRODUCT = 'pfc3d'" in uf.build_engine_code("current", None, "p", ["ball"], [])


def test_flac3d_engine_fingerprint_counts_and_success(tmp_path):
    r, _fake, bak = run_flac3d_engine(tmp_path, F_LIVE, F_USER)
    assert r["ok"] and r["counts"] == {"zone": 8, "gridpoint": 27, "structure": 0}
    assert r["pre"]["zones"] == 4 and r["loaded"]["zones"] == 8 and r["loaded"]["cycle"] == 10
    assert r["loaded"] == r["after"] and r["backup"]["removed"] and not bak.exists()
    assert set(r["loaded"]) == {"zones", "gridpoints", "structures", "cycle", "zone_sha256", "gp_sha256"}


def test_flac3d_engine_fingerprint_detects_stress_and_velocity_changes(tmp_path):
    a, _, _ = run_flac3d_engine(tmp_path, F_LIVE, F_USER)
    b, _, _ = run_flac3d_engine(tmp_path, F_LIVE, {**F_USER, "szz": -2.5})
    c, _, _ = run_flac3d_engine(tmp_path, F_LIVE, {**F_USER, "vz": 0.25})
    assert a["loaded"]["zone_sha256"] != b["loaded"]["zone_sha256"]
    assert a["loaded"]["gp_sha256"] != c["loaded"]["gp_sha256"]


def test_flac3d_engine_missing_zone_rolls_back_and_verifies(tmp_path):
    r, fake, bak = run_flac3d_engine(tmp_path, F_LIVE, {**F_USER, "zones": 0})
    assert r["missing"] == ["zone"] and not r["ok"]
    assert r["restore"]["verified"] and r["restore"]["after"] == r["pre"] and fake.model == F_LIVE
    assert not bak.exists()


def test_flac3d_engine_draw_failure_rolls_back_and_is_verified(tmp_path):
    r, fake, bak = run_flac3d_engine(tmp_path, F_LIVE, F_USER, fail={"draw": 1})
    assert not r["ok"] and r["restore"]["verified"] and fake.model == F_LIVE and not bak.exists()


def test_flac3d_zone_commands_use_only_measured_clauses():
    style = uf.STYLES["paper"]
    cmds = uf.build_commands(style, "p", [{"family": "zone", "color_by": "stress-zz"}], "T", None, "C:/o.png", (300, 200))
    assert "plot 'p' item create zone" in cmds and "plot 'p' item modify 1 contour stress-zz" in cmds
    assert cmds[-2] == "plot 'p' view reset"
    assert not any("transparency" in c or "color-by" in c for c in cmds)
    assert all(c.startswith("plot ") for c in cmds)


def test_flac3d_fingerprint_scope_is_product_specific():
    assert "zone: id, pos, stress (6 components)" in uf.FINGERPRINT_SCOPES["flac3d"]["hashed_full_precision"]
    assert uf.FINGERPRINT_SCOPES["pfc3d"] is uf.FINGERPRINT_SCOPE
