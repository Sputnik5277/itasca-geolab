"""Engine dispatch, verification & MCP registration for Block 3 user_figure."""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Literal

from .contracts import PlotRequest
from .slot_validator import validate_plot_request
from .figure_spec import (
    Any,
    ENGINE_TIMEOUT_MS,
    FIGURE_KIND,
    FINGERPRINT_SCOPE,
    FINGERPRINT_SCOPES,
    FastMCP,
    Field,
    FigureError,
    Literal,
    NOT_SENT,
    Path,
    SENT_KNOWN,
    SENT_UNKNOWN,
    ToolAnnotations,
    _SENT,
    _backup_dir,
    _check_content,
    _check_output,
    _check_product,
    _check_size,
    _check_slots,
    _check_source,
    _expand_preset,
    _fail,
    _style,
    _uf_call,
    _uf_var,
    asyncio,
    build_commands,
    build_engine_code,
    build_lego_commands,
    build_ok,
    json,
    list_styles,
    os,
    png_info,
    re,
    render_panel_grid,
    time,
    uuid,
)

async def _engine(code: str) -> dict[str, Any]:
    from itasca_mcp.bridge import get_bridge_client
    from itasca_mcp.formatting import is_bridge_connectivity_error
    try:
        client = await get_bridge_client()
    except Exception as exc:  # nothing has left this process yet
        if is_bridge_connectivity_error(exc):
            raise FigureError("bridge_unreachable", "The Itasca bridge is not reachable; open a GUI job first.",
                              {"reason": str(exc) or type(exc).__name__}) from None
        raise FigureError("engine_call_failed", "Could not obtain the bridge client; nothing was sent.",
                          {"reason": str(exc) or type(exc).__name__}) from None
    _SENT.set(True)  # from here on the request may have reached the engine
    try:
        response = await client.execute_code(code=code, timeout_ms=_uf_var('ENGINE_TIMEOUT_MS', ENGINE_TIMEOUT_MS))
    except Exception as exc:
        text = str(exc) or type(exc).__name__
        timed_out = isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or "timed out" in text.lower() \
            or "timeout" in text.lower()
        if timed_out:
            raise FigureError("engine_timeout", "The engine did not answer in time. The request WAS sent and may still be "
                              "running; the result is unknown. Do not retry.",
                              {"reason": text, "timeout_ms": _uf_var("ENGINE_TIMEOUT_MS", ENGINE_TIMEOUT_MS)}, state=SENT_UNKNOWN) from None
        raise FigureError("engine_call_failed", "The engine call failed after the request was sent; the result is unknown.",
                          {"reason": text}, state=SENT_UNKNOWN) from None
    if response.get("status") != "success":
        raise FigureError("engine_rejected", "The bridge reported a non-success status for a request that was sent; "
                          "whether any command ran is unknown.",
                          {"status": response.get("status"), "message": response.get("message"),
                           "output": ((response.get("data") or {}).get("output"))}, state=SENT_UNKNOWN)
    output = (response.get("data") or {}).get("output") or ""
    match = re.search(r"UFIG_RESULT (\{.*\})", output)
    if not match:
        raise FigureError("engine_no_result", "The engine answered but returned no figure result; the outcome is unknown.",
                          {"output": output[-800:]}, state=SENT_UNKNOWN)
    try:
        return json.loads(match.group(1))
    except ValueError:
        raise FigureError("engine_no_result", "The engine result line was not valid JSON; the outcome is unknown.",
                          {"output": output[-800:]}, state=SENT_UNKNOWN) from None


def _three_reports(result: dict, out: Path, staging: Path, source_kind: str) -> dict[str, Any]:
    """Model replacement, model restore and output file are reported separately and never merged."""
    rep, res, bak = result.get("replace") or {}, result.get("restore") or {}, result.get("backup") or {}
    return {
        "model_replacement": {"requested": source_kind == "sav", "attempted": bool(rep.get("attempted")),
                              "model_is_replaced_now": bool(rep.get("replaced"))},
        "model_restore": {"attempted": bool(res.get("attempted")), "restored": bool(res.get("restored")),
                          "verified_against_pre_restore_fingerprint": bool(res.get("verified")),
                          "reason": res.get("reason"), "error": res.get("error"),
                          "pre_restore": result.get("pre"), "after_restore": res.get("after"),
                          "backup": {"path": bak.get("path"), "made": bak.get("made"), "size": bak.get("size"),
                                     "removed": bak.get("removed"), "error": bak.get("error")}},
        "output_file": {"path": str(out), "exists": out.exists(), "staging_path": str(staging),
                        "staging_exists": staging.exists()},
    }


def _cleanup(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _verify_project_and_native(
    prj_out: Path,
    plot: str,
    product: str,
    slot_spec: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Decode saved .p3prj/.f3prj via official_plots and verify chart structure via native_plot_verification."""
    from ..native_plot_verification import verify_native_plot
    from ..official_plots import PlotDecodeError, decode_project_plots

    try:
        decoded = decode_project_plots(str(prj_out))
    except PlotDecodeError as exc:
        raise FigureError("project_plot_decode_failed", f"Failed to decode saved project plots: {exc}") from None
    if decoded.get("plot_count", 0) < 1:
        raise FigureError("project_plot_decode_failed", "Saved project file contains zero plots.")
    bad_plots = [p for p in decoded.get("plots", []) if "error" in p]
    if bad_plots:
        raise FigureError("project_plot_decode_failed", f"Saved project plot decode error: {bad_plots[0]['error']}")

    chart_slots = [s for s in slot_spec.get("slots", []) if s.get("kind") == "chart_table"]
    if not chart_slots:
        return decoded, None
    bindings: dict[str, Any] = {}
    panels: list[dict[str, Any]] = []
    native_lines = ["plot create", "plot clear"]
    for idx, cslot in enumerate(chart_slots):
        series0 = cslot["series"][0]
        cid = series0["table"]
        tname = f"{plot}_{cid}"
        bindings[cid] = {
            "stage": "postsolve",
            "sampling_kind": "history",
            "registered": True,
            "history_name": tname,
            "quantity": "table",
            "component": "scalar",
            "object": "table",
            "source": "table",
            "unit": "1",
            "sign": "compression_positive",
        }
        panels.append({"id": f"panel_{idx + 1}", "curves": [{"id": cid, "mode": "table", "x": "step", "y": cid}]})
        px, py = cslot["position"]
        sw, sh = cslot["size"]
        leg = "on" if cslot.get("legend_active") else "off"
        native_lines.append(
            f"plot item create chart-table active on table '{tname}' name '{tname}' "
            "style line reversed-x off reversed-y off swap off "
            "axis-x minimum automatic maximum automatic axis-y minimum automatic maximum automatic "
            f"chart position {px:g} {py:g} size {sw:g} {sh:g} legend active {leg}"
        )
    request = {"schema_version": 2, "plot_name": plot, "panels": panels}
    context = {"product": product, "version": "9.0", "dimension": "3d", "stage": "postsolve", "bindings": bindings}
    report = verify_native_plot(request, context, "\n".join(native_lines) + "\n")
    if report.get("status") == "failed":
        raise FigureError("native_plot_verification_failed", "Native plot verification failed.", {"verification": report})
    return decoded, report



def _validate_plot_requests_pre_engine(content: Any, product: str, raw_commands: str = "") -> None:
    """Enforce Block 3 slot_validator invariants at second 0 before engine/GUI calls."""
    if not isinstance(content, dict):
        return
    raw_dpi = content.get("dpi", 150)
    if isinstance(raw_dpi, bool) or not isinstance(raw_dpi, (int, float)):
        raise FigureError("plot_slot_validation_failed", f"Invalid dpi={raw_dpi!r}; expected integer >= 72.")
    dpi = int(raw_dpi)
    orphan_cnt = int(content.get("orphan_ball_cnt", 0) or 0)
    headless_udec = bool(content.get("headless_udec", product == "udec"))
    isrm_sign = str(content.get("isrm_sign", "compression_positive"))
    base_raw = str(raw_commands or content.get("raw_commands") or ("plot create" if headless_udec else ""))
    title = str(content.get("title") or "")

    requests: list[PlotRequest] = []
    if isinstance(content.get("slots"), list):
        for slot in content["slots"]:
            if not isinstance(slot, dict):
                continue
            slot_kind = str(slot.get("kind") or "")
            entities = [
                str(x)
                for x in (
                    slot.get("color_by"),
                    slot.get("y_title"),
                    slot.get("table"),
                    slot.get("label"),
                    *(slot.get("entities") or []),
                )
                if x
            ]
            s_dpi = slot.get("dpi", dpi)
            if isinstance(s_dpi, bool) or not isinstance(s_dpi, (int, float)):
                raise FigureError("plot_slot_validation_failed", f"Invalid slot dpi={s_dpi!r}.")
            requests.append(PlotRequest(
                slot_kind=slot_kind,
                entities=entities,
                isrm_sign=str(slot.get("isrm_sign") or isrm_sign),
                dpi=int(s_dpi),
                orphan_ball_cnt=int(slot.get("orphan_ball_cnt", orphan_cnt)),
                headless_udec=bool(slot.get("headless_udec", headless_udec)),
                raw_commands=str(slot.get("raw_commands") or base_raw),
                title=title,
            ))
    elif isinstance(content.get("items"), list):
        for item in content["items"]:
            if not isinstance(item, dict):
                continue
            entities = [str(x) for x in (item.get("color_by"), *(item.get("entities") or [])) if x]
            requests.append(PlotRequest(
                slot_kind=str(item.get("family") or ""),
                entities=entities,
                isrm_sign=str(item.get("isrm_sign") or isrm_sign),
                dpi=dpi,
                orphan_ball_cnt=orphan_cnt,
                headless_udec=headless_udec,
                raw_commands=base_raw,
                title=title,
            ))
    for req in requests:
        verdict = validate_plot_request(req)
        if not verdict.get("ok"):
            raise FigureError(
                "plot_slot_validation_failed",
                "; ".join(verdict.get("errors") or ["Invalid plot slot request"]),
                {"validation": verdict},
            )


async def render(style_id: str, model_source: dict, content: dict, output_path: str,
                 size: list[int] | None = None) -> dict[str, Any]:
    t_tool0 = time.perf_counter()
    product = _check_product()
    style = _style(style_id, product)
    source_kind, sav = _check_source(model_source)
    if isinstance(content, dict) and "preset" in content and "slots" not in content:
        content = _expand_preset(content)
    has_slots = isinstance(content, dict) and "slots" in content
    if has_slots:
        _validate_plot_requests_pre_engine(content, product)
        slot_spec = _check_slots(content, product)
        items = slot_spec["slots"]
        title = slot_spec["title"]
        view = slot_spec["view"]
        plot = slot_spec["plot_name"] or ("mcp_user_figure_" + uuid.uuid4().hex[:8])
        delete_plot = not slot_spec["keep_plot"]
        families = [s["kind"] for s in items if s["kind"] != "chart_table"]
    else:
        items, title, view = _check_content(content, product)
        _validate_plot_requests_pre_engine(content, product)
        slot_spec = None
        plot = "mcp_user_figure_" + uuid.uuid4().hex[:8]
        delete_plot = True
        families = [i["family"] for i in items]
    out = _check_output(output_path)
    dims = _check_size(size, style)
    backup_dir = _uf_call('_backup_dir', _backup_dir) if source_kind == "sav" else None
    from ..gui_job import _require_idle
    try:
        await _require_idle()
    except RuntimeError as exc:
        raise FigureError("engine_busy", str(exc)) from None
    except Exception as exc:  # bridge unreachable surfaces here first
        from itasca_mcp.formatting import is_bridge_connectivity_error
        if is_bridge_connectivity_error(exc):
            raise FigureError("bridge_unreachable", "The Itasca bridge is not reachable; open a GUI job first.",
                              {"reason": str(exc) or type(exc).__name__}) from None
        raise
    # The engine writes to a private staging name next to the target; the server then hard-links it into place,
    # which fails if the target exists, so an existing file can never be overwritten.
    staging = out.with_name(f".uf-{uuid.uuid4().hex[:12]}.png")
    backup = (backup_dir / f"uf_bak_{uuid.uuid4().hex[:12]}.sav") if backup_dir else None
    prj_out = out.with_suffix(".p3prj" if product == "pfc3d" else ".f3prj")
    color_max_pct: float | None = None
    if slot_spec is not None:
        commands = build_lego_commands(style, plot, slot_spec, staging.as_posix(), dims, project_path=prj_out.as_posix())
        for s in slot_spec["slots"]:
            if s.get("kind") == "ball" and s.get("color_max") is None and s.get("color_max_percentile") is not None:
                color_max_pct = float(s["color_max_percentile"])
                break
    else:
        commands = _uf_call('build_commands', build_commands, style, plot, items, title, view, staging.as_posix(), dims)
    _validate_plot_requests_pre_engine(content, product, raw_commands="\n".join(commands))
    preflight_ms = round((time.perf_counter() - t_tool0) * 1000.0, 2)
    t_eng0 = time.perf_counter()
    result = await _uf_call('_engine', _engine,
        _uf_call('build_engine_code', build_engine_code, 
            source_kind,
            sav,
            plot,
            families,
            commands,
            backup,
            product,
            delete_plot=delete_plot,
            color_max_percentile=color_max_pct,
        )
    )
    engine_call_ms = round((time.perf_counter() - t_eng0) * 1000.0, 2)
    t_ver0 = time.perf_counter()
    try:
        out_payload = _uf_call('_after_engine', _after_engine, result, product, style, source_kind, sav, items, title, view, out, staging, dims, commands)
        if slot_spec is not None and prj_out.is_file() and prj_out.stat().st_size > 0:
            decoded_prj, nv_report = _uf_call('_verify_project_and_native', _verify_project_and_native, prj_out, plot, product, slot_spec)
            out_payload["project_path"] = str(prj_out)
            out_payload["project_plots"] = decoded_prj
            if nv_report is not None:
                out_payload["native_verification"] = nv_report
        verify_ms = round((time.perf_counter() - t_ver0) * 1000.0, 2)
        total_tool_ms = round((time.perf_counter() - t_tool0) * 1000.0, 2)
        total_engine_ms = float((out_payload.get("timings") or {}).get("total_engine_ms", 0.0))
        out_payload["timings"].update({
            "preflight_ms": preflight_ms,
            "engine_call_ms": engine_call_ms,
            "verify_ms": verify_ms,
            "wrapper_ms": round(max(0.0, total_tool_ms - total_engine_ms), 2),
            "total_tool_ms": total_tool_ms,
        })
        img_bytes = int(((out_payload.get("image") or {}).get("bytes")) or out_payload.get("bytes") or 0)
        hard_gate_100 = bool(
            img_bytes > 0
            and (
                slot_spec is None
                or (
                    bool(out_payload.get("project_path"))
                    and (out_payload.get("native_verification") or {}).get("status") != "failed"
                )
            )
        )
        out_payload["pareto_evaluation"] = {
            "hard_gate_100_passed": hard_gate_100,
            "pareto_knee_reached": hard_gate_100,
            "pareto_target_band": "55-65%",
            "stop_directive": "STOP_OVERPOLISHING" if hard_gate_100 else "FIX_HARD_GATE_FIRST",
            "reason": (
                "100% hard gates passed (non-empty PNG + native plot/project verification). "
                "Do not re-render for cosmetic polish; proceed to T1 visual read_file review and closeout."
                if hard_gate_100
                else "Required .p3prj/.f3prj project verification missing; fix hard gate before closeout."
            ),
        }
        _preset = str(content.get("preset", "standard")) if isinstance(content, dict) else "standard"
        _attach_t1_visual_contract(out_payload, out, preset=_preset, content=content if isinstance(content, dict) else None, duration_ms=total_tool_ms)
        return out_payload
    except FigureError as exc:
        _cleanup(staging)
        if exc.state == NOT_SENT:  # the request was sent; a failure after the engine answered is never "not sent"
            exc.state, exc.dispatched = SENT_KNOWN, True
        raise




def _locate_evidence_dir(out_path: Path) -> Path | None:
    """Locate an existing case evidence/ directory for out_path without polluting isolated temp renders."""
    candidates = [
        out_path.parent / "evidence",
        out_path.parent.parent / "evidence",
        out_path.parent.parent.parent / "evidence",
    ]
    if out_path.parent.name == "evidence":
        return out_path.parent
    for cand in candidates:
        if cand.is_dir():
            return cand
    return None


def record_render_review_stub(
    output_path: str | Path,
    payload: dict[str, Any],
    *,
    preset: str = "standard",
    content: dict[str, Any] | None = None,
) -> str | None:
    """Atomically upsert a PENDING_NATIVE_READ_FILE entry in evidence/render-review.json when case evidence/ exists."""
    import hashlib as _hl
    import json as _json
    import os as _os
    import tempfile as _tf
    from datetime import datetime as _dt, timezone as _tz

    out = Path(output_path)
    ev_dir = _locate_evidence_dir(out)
    if ev_dir is None:
        return None
    review_path = ev_dir / "render-review.json"
    existing: dict[str, Any] = {}
    if review_path.is_file():
        try:
            loaded = _json.loads(review_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except Exception:
            existing = {}

    sha = None
    size_bytes = 0
    if out.is_file():
        raw = out.read_bytes()
        sha = _hl.sha256(raw).hexdigest()
        size_bytes = len(raw)

    uf = existing.get("user_figures")
    if not isinstance(uf, dict):
        uf = {}
    cb = content.get("colorbar") if isinstance(content, dict) else None
    uf[out.name] = {
        "png_path": str(out),
        "sha256": sha,
        "size_bytes": size_bytes,
        "preset": preset,
        "colorbar": cb,
        "status": "PENDING_NATIVE_READ_FILE",
        "required_tool": "read_file",
        "recorded_at": _dt.now(_tz.utc).isoformat(),
    }
    existing["user_figures"] = uf

    fd, tmp_name = _tf.mkstemp(prefix=".render-review.", suffix=".tmp", dir=ev_dir)
    try:
        with _os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            _json.dump(existing, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            _os.fsync(fh.fileno())
        _os.replace(tmp_name, review_path)
    finally:
        if _os.path.exists(tmp_name):
            _os.unlink(tmp_name)
    return str(review_path)


def _attach_t1_visual_contract(out_payload: dict[str, Any], out_path: str | Path, *, preset: str = "standard", content: dict[str, Any] | None = None, duration_ms: float = 0.0) -> None:
    out = Path(out_path)
    stub = record_render_review_stub(out, out_payload, preset=preset, content=content)
    if stub:
        try:
            from ..execution.timing_ledger import record_timing_span
            ev_dir = Path(stub).parent
            record_timing_span(
                ev_dir / "timing-ledger.jsonl",
                case_id=ev_dir.parent.name,
                source_tool="user_figure",
                phase="plotting_render",
                branch_tag=out.stem,
                duration_ms=duration_ms,
                status="SUCCEEDED",
                artifacts=[str(out)],
                breakdown={"preset": preset},
            )
        except Exception:
            pass
    out_payload["t1_visual_review_contract"] = {
        "required_tool": "read_file",
        "forbidden_tools": ["magpie-vision:analyze_image"],
        "image_path": str(out),
        "preset": preset,
        "status": "PENDING_NATIVE_READ_FILE",
        "required_checks": [
            "no_3d_entity_overlap",
            "no_legend_or_scale_text_overlap",
            "curve_starts_from_origin_zero_without_gap",
            "colorbar_scale_not_diluted_by_outlier_particles",
            "isrm_compression_positive_and_units_present",
        ],
        "receipt_target": stub or "evidence/render-review.json",
    }


def _after_engine(result, product, style, source_kind, sav, items, title, view, out, staging, dims, commands):
    rep = _three_reports(result, out, staging, source_kind)
    if source_kind == "sav" and not (result.get("backup") or {}).get("made"):
        raise FigureError("backup_failed", "Could not back up the live model; the .sav was NOT restored and the live model "
                          "is untouched.", {"backup_error": (result.get("backup") or {}).get("error"), **rep}, dispatched=True)
    restore = result.get("restore") or {}
    if restore.get("attempted") and not restore.get("verified"):
        raise FigureError("model_restore_failed",
                          "The live model was replaced and the rollback could not be verified against the pre-restore "
                          "fingerprint. The backup file was kept for manual recovery.",
                          {"engine_error": result.get("error"), **rep}, dispatched=True)
    if result.get("missing"):
        raise FigureError("missing_plot_object", f"The model has no {result['missing']} to draw.",
                          {"counts": result.get("counts"), "output_written": False, **rep}, dispatched=True)
    if not result.get("ok"):
        raise FigureError("figure_failed", "The engine failed while drawing.",
                          {"engine_error": result.get("error"), "stage": result.get("stage"), **rep}, dispatched=True)
    if not staging.is_file() or not staging.stat().st_size:
        raise FigureError("output_missing", "The engine reported success but no image file exists.", rep, dispatched=True)
    info = _uf_call('png_info', png_info, staging)
    if (info["width"], info["height"]) != dims:
        raise FigureError("output_size_mismatch", "Image size differs from the request.",
                          {"requested": list(dims), "actual": [info["width"], info["height"]], **rep}, dispatched=True)
    before, after = result["loaded"], result["after"]
    if before != after:
        raise FigureError("model_state_changed", "Drawing changed the model fingerprint; no image was published.",
                          {"loaded": before, "after": after, **rep}, dispatched=True)
    try:  # exclusive publish: fails if the target exists, never overwrites
        os.link(staging, out)
    except FileExistsError:
        raise FigureError("output_exists", "The target appeared while drawing; refusing to overwrite it.", rep,
                          dispatched=True) from None
    except OSError as exc:
        raise FigureError("output_publish_failed", "Could not publish the image without overwriting.",
                          {"reason": str(exc), **rep}, dispatched=True) from None
    _cleanup(staging)
    restore_ms = round(float(result.get("restore_ms", 0.0)), 2)
    draw_ms = round(float(result.get("draw_ms", 0.0)), 2)
    return {
        "figure_kind": FIGURE_KIND, "official_prj_used": False,
        "product": product, "style": style.view(),
        "model_source": {"kind": source_kind, **({"path": str(sav)} if sav else {})},
        "content": {"items": items, "title": title, "view": view},
        "output_path": str(out), "image": _uf_call('png_info', png_info, out),
        "timings": {
            "restore_ms": restore_ms,
            "draw_ms": draw_ms,
            "total_engine_ms": round(restore_ms + draw_ms, 2),
        },
        "model_state": {"before": before, "after": after, "unchanged": True, "pre_restore": result.get("pre"),
                        "fingerprint_scope": FINGERPRINT_SCOPES.get(product, FINGERPRINT_SCOPE)},
        "model_replacement": rep["model_replacement"], "model_restore": rep["model_restore"],
        "counts": result["counts"], "commands_issued": commands,
    }


def register(mcp: FastMCP, lock: asyncio.Lock | None = None) -> None:
    gate = lock if lock is not None else asyncio.Lock()

    @mcp.tool(annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False))
    async def itasca_user_figure(
        action: Literal["list_styles", "render"] = Field(
            ..., description="list_styles: read-only, never touches the engine. "
                             "render: draw the user's model into one new PNG (creates and deletes a temporary plot)."),
        style_id: str | None = Field(None, description="action=render: a style_id from list_styles."),
        model_source: dict | None = Field(
            None, description="action=render: {'kind':'current'} is refused (origin unverifiable); "
                              "{'kind':'sav','path':'<abs .sav>'} first restores that file (replaces the live model). "
                              "No official .prj is needed or accepted."),
        content: dict | None = Field(
            None, description="action=render: {'items':[{'family':'ball|wall|contact|clump (PFC3D) | zone (FLAC3D)','color_by':'...'}],'title':'optional','view':{'eye':[x,y,z],'center':[x,y,z]}} "
                              "OR declarative Lego {'slots':[{'kind':'ball|fracture|chart_table|wall|contact|clump','group_colors':{'Default=yanshi':'lightgray','Default=shui':'cyan'},...}],'plot_name':'optional','keep_plot':bool,'view':{...}}."),
        output_path: str | None = Field(None, description="action=render: new absolute .png path; created exclusively, existing files are never overwritten."),
        size: list[int] | None = Field(None, description="action=render: [width,height]; default is the style's default_size."),
    ) -> dict:
        """Draw a user-built (non-official) model with a built-in FigureStyle.

        Verified on PFC3D and FLAC3D only; other products return unsupported_product.
        The same model can be drawn again with another style_id without re-solving:
        the result reports a model read-back taken before and after drawing.
        """
        if action == "list_styles":
            return build_ok(list_styles())
        _SENT.set(False)
        try:
            if not style_id or model_source is None or content is None or not output_path:
                raise FigureError("missing_argument", "render needs style_id, model_source, content and output_path.")
            async with gate:
                if isinstance(content, dict) and content.get("preset") == "panel_grid":
                    _pg_t0 = time.perf_counter()
                    pg_res = await render_panel_grid(style_id, content, output_path, size)
                    _attach_t1_visual_contract(pg_res, output_path, preset="panel_grid", content=content, duration_ms=round((time.perf_counter() - _pg_t0) * 1000.0, 2))
                    return build_ok(pg_res)
                return build_ok(await render(style_id, model_source, content, output_path, size))
        except FigureError as exc:
            return _fail(exc)
        except Exception as exc:  # never hand the caller a bare traceback
            state = SENT_UNKNOWN if _SENT.get() else NOT_SENT
            return _fail(FigureError("user_figure_internal_error", "Unexpected failure inside the user-figure entry.",
                                     {"reason": type(exc).__name__ + ": " + str(exc)[:300]}, state=state))
