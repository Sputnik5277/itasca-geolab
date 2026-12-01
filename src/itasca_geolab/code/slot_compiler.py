"""M3 Deterministic Five-Slot + Hook-Probe Compiler with 100% Line Attribution & Mandatory Gate (B1)."""
from __future__ import annotations

import datetime
import hashlib
import re
from pathlib import Path
from typing import Any, Sequence

from ..bricks.theory_oracle import check_phase_plan_requirements
from ..core.io_guards import atomic_write_json, canonical_sha256, sha256_bytes
from ..monitor.hook_probes import (
    CRACK_INDEX_ALIGNMENT,
    HookProbeSpec,
    check_m3_m4_script_guards,
    guard_and_prepare_probes,
    resolve_probes_from_handoff,
)
from .pfc_script_hygiene import normalize_p3dat_crlf, write_p3dat_crlf
from .rea151_linter import find_rea151_violations
from .s3_plugins import (
    S3PluginSpec,
    extract_handoff_s3_bindings,
    resolve_and_validate_s3_plugins,
)
from .case_strategy_router import route_case_strategy
from .constitutive_router import select_pfc_constitutive_and_s3
from .slot_backbone_enhancements import (
    apply_track_b_param_enhancements,
    build_pfc_s4_bts_loading_strips,
    build_pfc_s5_two_stage_axial,
)
from .slot_backbone import (
    FIVE_BACKBONE_SLOTS,
    derive_backbone_computed_params,
    get_backbone,
)
from .slot_backbone_specs import _pfc_s2_flatjoint

_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_PROGRAM_CALL_RE = re.compile(r"^\s*program\s+call\b", re.IGNORECASE)


class SlotCompileError(ValueError):
    """Raised when parameter binding, gate verification, or assembly fails."""


def _render_lines_strict(lines: Sequence[str], params: dict[str, Any], *, brick_id: str) -> list[str]:
    missing: list[str] = []
    for ln in lines:
        for key in _PLACEHOLDER_RE.findall(ln):
            if key not in params or params[key] is None:
                missing.append(key)
    if missing:
        uniq = sorted(set(missing))
        raise SlotCompileError(f"{brick_id}: missing required parameters: {uniq}")

    out: list[str] = []
    for ln in lines:
        rendered = ln.format(**params)
        out.append(rendered)
        if _PROGRAM_CALL_RE.match(rendered):
            out.append("; [hygiene] CRLF padding line 1 after program call (#48)")
            out.append("; [hygiene] CRLF padding line 2 after program call (#48)")
    return out


def locate_error_line(assembly_manifest: dict[str, Any], line_no: int) -> dict[str, Any] | None:
    """Reverse-lookup 1-based script line number back to exact brick_id, slot, eq_ids, and selection_reason."""
    for span in assembly_manifest.get("spans") or []:
        if int(span["line_start"]) <= int(line_no) <= int(span["line_end"]):
            body_start = int(span["body_start"])
            return {
                "line": int(line_no),
                "slot": span["slot"],
                "brick_id": span["brick_id"],
                "eq_ids": list(span.get("eq_ids") or []),
                "selection_reason": span.get("selection_reason", ""),
                "sha256": span["sha256"],
                "local_line": max(1, int(line_no) - body_start + 1),
            }
    return None


def compile_five_slot_script(
    *,
    engine: str,
    loading_mode: str,
    params: dict[str, Any] | None = None,
    s3_plugins: Sequence[str] = (),
    probe_ids: Sequence[str] = (),
    handoff: dict[str, Any] | None = None,
    theory_spec: dict[str, Any] | None = None,
    case_id: str = "",
    case_dir: str | Path | None = None,
    script_filename: str | None = None,
    custom_plugins: Sequence[S3PluginSpec] = (),
    custom_probes: Sequence[HookProbeSpec] = (),
    extra_required_phases: Sequence[str] = (),
    constitutive_model: str | None = None,
    auto_route_physics: bool = True,
) -> dict[str, Any]:
    """Deterministically compile 5-slot backbone + S3 plugins + M4 probes -> native script + manifests."""
    eng = (engine or "").strip().lower()
    mode = (loading_mode or "").strip().lower()
    backbone = get_backbone(eng, mode)

    # 1. Merge parameters (backbone defaults -> M2 handoff bindings -> explicit caller params)
    merged_params = dict(backbone.default_params)
    handoff_s3 = extract_handoff_s3_bindings(handoff, theory_spec=theory_spec)
    merged_params.update(handoff_s3["param_overrides"])

    routing = select_pfc_constitutive_and_s3(
        engine=eng,
        loading_mode=mode,
        params=params,
        theory_spec=theory_spec,
        handoff=handoff,
        explicit_s3_plugins=s3_plugins,
        constitutive_model=constitutive_model,
        auto_route=auto_route_physics,
    )
    strategy_plan = route_case_strategy(
        engine=eng,
        loading_mode=mode,
        params=params,
        theory_spec=theory_spec,
        handoff=handoff,
        explicit_s3_plugins=s3_plugins,
        constitutive_model=constitutive_model,
    )
    eff_slots = dict(backbone.slots)
    if eng == "pfc3d" and routing["matrix_model"] == "flatjoint":
        eff_slots["S2_constitutive"] = _pfc_s2_flatjoint(
            f"{backbone.backbone_id}-FJ-S2",
            delete_vessel=(mode in ("ucs", "bts")),
        )
    if eng == "pfc3d" and strategy_plan["selected_track"] == "track_b":
        merged_params = apply_track_b_param_enhancements(merged_params, strategy_plan)
        if mode == "bts" and (merged_params.get("use_loading_strips", True)):
            eff_slots["S4_boundary"] = build_pfc_s4_bts_loading_strips(f"{backbone.backbone_id}-TB-S4")
        eff_slots["S5_loading"] = build_pfc_s5_two_stage_axial(
            f"{backbone.backbone_id}-TB-S5",
            mode_label=mode.upper(),
            gauge_param="diameter" if mode == "bts" else "height",
        )
    ordered_s3 = resolve_and_validate_s3_plugins(eng, routing["merged_s3_plugins"], custom_plugins=custom_plugins)
    for sp in ordered_s3:
        for k, v in sp.default_params.items():
            merged_params.setdefault(k, v)
    if params:
        merged_params.update(params)
    if mode == "bts" and (not params or "radial_axis_2" not in params):
        merged_params["radial_axis_2"] = "z"
    merged_params = derive_backbone_computed_params(eng, mode, merged_params)

    # Validate explicit required params of backbone slots and S3 plugins early
    missing_params: list[str] = []
    for slot_name in FIVE_BACKBONE_SLOTS:
        blk = eff_slots[slot_name]
        for rp in blk.required_params:
            if rp not in merged_params or merged_params[rp] is None:
                missing_params.append(f"{blk.brick_id}:{rp}")
    for sp in ordered_s3:
        for rp in sp.required_params:
            if rp not in merged_params or merged_params[rp] is None:
                missing_params.append(f"{sp.plugin_id}:{rp}")
    if missing_params:
        raise SlotCompileError(f"Missing required parameters: {sorted(set(missing_params))}")

    # 2. Resolve & guard M4 three-hook probes
    probe_res = resolve_probes_from_handoff(
        handoff,
        engine=eng,
        explicit_probe_ids=probe_ids,
        custom_probes=custom_probes,
    )
    mounted_probes: list[HookProbeSpec] = probe_res["mounted_probes"]

    # Pre-render non-hook script lines to detect existing engine flags for C1 auto-injection
    pre_scan_lines: list[str] = []
    for sname in ("S1_geometry", "S2_constitutive", "S4_boundary", "S5_loading"):
        pre_scan_lines.extend(eff_slots[sname].lines)
    for sp in ordered_s3:
        pre_scan_lines.extend(sp.lines)
    guard_res = guard_and_prepare_probes(mounted_probes, "\n".join(pre_scan_lines), engine=eng)

    # 3. Collect unified phase_plan requirements
    req_phases_set: list[str] = []
    for ph_list in (
        [ph for sname in FIVE_BACKBONE_SLOTS for ph in eff_slots[sname].required_phases],
        [ph for sp in ordered_s3 for ph in sp.required_phases],
        [ph for pr in mounted_probes for ph in pr.required_phases],
        list(extra_required_phases),
    ):
        for ph in ph_list:
            tok = str(ph).strip().upper()
            if tok and tok not in req_phases_set:
                req_phases_set.append(tok)

    # 4. Assemble ordered blocks with deterministic [BEGIN/END] markers & exact line spans
    assembled_lines: list[str] = [
        f"; [Itasca-GeoLab M3/M4] backbone={backbone.backbone_id} engine={eng} mode={mode}",
        f"; @required_phases: {','.join(req_phases_set) if req_phases_set else 'EQUIL'}",
    ]
    spans: list[dict[str, Any]] = []

    def _emit_block(
        *,
        slot_label: str,
        brick_id: str,
        raw_lines: Sequence[str],
        eq_ids: Sequence[str] = (),
        selection_reason: str = "",
        strict_format: bool = True,
    ) -> None:
        if strict_format:
            rendered = _render_lines_strict(raw_lines, merged_params, brick_id=brick_id)
        else:
            rendered = []
            for ln in raw_lines:
                rendered.append(ln)
                if _PROGRAM_CALL_RE.match(ln):
                    rendered.append("; [hygiene] CRLF padding line 1 after program call (#48)")
                    rendered.append("; [hygiene] CRLF padding line 2 after program call (#48)")
        if not rendered:
            return
        body_sha = hashlib.sha256("\n".join(rendered).encode("utf-8")).hexdigest()[:16]
        line_start = len(assembled_lines) + 1
        assembled_lines.append(f"; [BEGIN:{slot_label}:{brick_id}:sha256={body_sha}]")
        body_start = len(assembled_lines) + 1
        assembled_lines.extend(rendered)
        body_end = len(assembled_lines)
        assembled_lines.append(f"; [END:{slot_label}:{brick_id}]")
        line_end = len(assembled_lines)
        spans.append({
            "slot": slot_label,
            "brick_id": brick_id,
            "eq_ids": list(eq_ids),
            "selection_reason": selection_reason,
            "sha256": body_sha,
            "line_start": line_start,
            "body_start": body_start,
            "body_end": body_end,
            "line_end": line_end,
        })

    # S1 & S2
    for sname in ("S1_geometry", "S2_constitutive"):
        blk = eff_slots[sname]
        _emit_block(
            slot_label=sname,
            brick_id=blk.brick_id,
            raw_lines=blk.lines,
            selection_reason=f"backbone_slot:{backbone.backbone_id}:{sname}",
        )

    # S3 plugins (topological order)
    for sp in ordered_s3:
        is_moist = sp.plugin_id == "plugin_moisture_weakening"
        eqs = handoff_s3["eq_ids"] if is_moist else ()
        reason_parts = [f"s3_plugin:sub_phase={sp.sub_phase}:slot={sp.group_slot}"]
        if is_moist and handoff_s3["selection_reasons"]:
            reason_parts.extend(handoff_s3["selection_reasons"])
        _emit_block(
            slot_label="S3_field_or_defect_plugin",
            brick_id=sp.plugin_id,
            raw_lines=sp.lines,
            eq_ids=eqs,
            selection_reason=" | ".join(reason_parts),
        )

    # S4 boundary
    s4_blk = eff_slots["S4_boundary"]
    _emit_block(
        slot_label="S4_boundary",
        brick_id=s4_blk.brick_id,
        raw_lines=s4_blk.lines,
        selection_reason=f"backbone_slot:{backbone.backbone_id}:S4_boundary",
    )

    # S5 split cleanly around @hook:pre_load / @hook:during_step / @hook:post_stop
    s5_blk = eff_slots["S5_loading"]
    s5_seg_idx = 0
    s5_buf: list[str] = []

    def _flush_s5_segment() -> None:
        nonlocal s5_seg_idx
        if not s5_buf:
            return
        s5_seg_idx += 1
        _emit_block(
            slot_label="S5_loading",
            brick_id=f"{s5_blk.brick_id}#seg{s5_seg_idx}",
            raw_lines=list(s5_buf),
            selection_reason=f"backbone_slot:{backbone.backbone_id}:S5_loading",
        )
        s5_buf.clear()

    def _emit_hook(hook_name: str) -> None:
        if hook_name == "pre_load" and guard_res["auto_injected_flags"]:
            _emit_block(
                slot_label="M4_pre_load",
                brick_id="M4_AUTO_FLAGS",
                raw_lines=guard_res["auto_injected_flags"],
                selection_reason="C1 auto-injected required_engine_flags",
                strict_format=False,
            )
        for pr in mounted_probes:
            hlines = pr.hooks.get(hook_name) or ()
            if not hlines:
                continue
            rlist = probe_res["selection_reasons"].get(pr.probe_id, [])
            _emit_block(
                slot_label=f"M4_{hook_name}",
                brick_id=pr.probe_id,
                raw_lines=hlines,
                selection_reason="; ".join(rlist) or f"m4_hook:{hook_name}",
                strict_format=False,
            )

    for ln in s5_blk.lines:
        tok = ln.strip().lower()
        if tok == "@hook:pre_load":
            _flush_s5_segment()
            _emit_hook("pre_load")
        elif tok == "@hook:during_step":
            _flush_s5_segment()
            _emit_hook("during_step")
        elif tok == "@hook:post_stop":
            _flush_s5_segment()
            _emit_hook("post_stop")
        else:
            s5_buf.append(ln)
    _flush_s5_segment()

    # 5. Finalize CRLF + #48 padding cleanly
    raw_script = "\n".join(assembled_lines) + "\n"
    if eng.startswith("pfc"):
        script_text = normalize_p3dat_crlf(raw_script)
        ext = ".p3dat"
    else:
        script_text = raw_script.replace("\r\n", "\n").replace("\n", "\r\n")
        ext = ".f3dat"

    eff_filename = script_filename or f"assembled_{eng}_{mode}{ext}"

    # 6. Mandatory post-assembly gate (100% enforced: 57-rule REA-151 + phase_plan + M3/M4 guards)
    rea_viols = find_rea151_violations(script_text, filename=eff_filename)
    rea_crit = [v for v in rea_viols if str(v.get("severity") or "").upper() == "CRITICAL"]
    phase_res = check_phase_plan_requirements(script_text, req_phases_set)
    m34_viols = check_m3_m4_script_guards(script_text, product=eng)
    m34_crit = [v for v in m34_viols if str(v.get("severity") or "").upper() == "CRITICAL"]

    gate_passed = (len(rea_crit) == 0) and bool(phase_res["ok"]) and (len(m34_crit) == 0)
    if not gate_passed:
        raise SlotCompileError(
            f"POST_ASSEMBLY_GATE_FAILED: rea151_crit={rea_crit}, phase_missing={phase_res['missing']}, m34_crit={m34_crit}"
        )

    script_sha = sha256_bytes(script_text.encode("utf-8"))
    assembly_manifest: dict[str, Any] = {
        "schema_version": "assembly_manifest.v1",
        "case_id": case_id,
        "engine": eng,
        "loading_mode": mode,
        "backbone_id": backbone.backbone_id,
        "constitutive_routing": routing,
        "strategy_plan": strategy_plan,
        "s3_plugin_ids": [sp.plugin_id for sp in ordered_s3],
        "s3_group_slots": {sp.plugin_id: sp.group_slot for sp in ordered_s3},
        "probe_ids": list(probe_res["probe_ids"]),
        "script_filename": eff_filename,
        "script_sha256": script_sha,
        "line_count": len(assembled_lines),
        "required_phases": req_phases_set,
        "eq_ids_bound": handoff_s3["eq_ids"],
        "selection_reasons": {
            "s3": handoff_s3["selection_reasons"],
            "probes": probe_res["selection_reasons"],
        },
        "gate_verification": {
            "rea151_critical_count": 0,
            "rea151_warning_count": len([v for v in rea_viols if str(v.get("severity") or "").upper() != "CRITICAL"]),
            "phase_plan_ok": True,
            "m3_m4_guards_ok": True,
            "passed": True,
        },
        "spans": spans,
    }
    assembly_manifest["content_sha256"] = canonical_sha256(assembly_manifest)

    probe_manifest: dict[str, Any] = {
        "schema_version": "probe_manifest.v1",
        "case_id": case_id,
        "engine": eng,
        "probe_ids": list(probe_res["probe_ids"]),
        "available_quantities": list(probe_res["available_quantities"]),
        "requested_quantities": list(probe_res["requested_quantities"]),
        "unfulfilled_quantities": list(probe_res["unfulfilled_quantities"]),
        "auto_injected_flags": list(guard_res["auto_injected_flags"]),
        "reserved_history_ids": list(guard_res["reserved_history_ids"]),
        "output_files": list(guard_res["output_files"]),
        "crack_index_alignment": CRACK_INDEX_ALIGNMENT,
        "selection_reasons": probe_res["selection_reasons"],
        "gate_passed": True,
    }
    probe_manifest["content_sha256"] = canonical_sha256(probe_manifest)

    written_paths: dict[str, str] = {}
    if case_dir is not None:
        cdir = Path(case_dir)
        code_dir = cdir / "outputs" / "code"
        mon_dir = cdir / "outputs" / "monitor"
        script_path = code_dir / eff_filename
        if ext == ".p3dat":
            write_p3dat_crlf(script_path, script_text)
        else:
            script_path.parent.mkdir(parents=True, exist_ok=True)
            script_path.write_bytes(script_text.encode("utf-8"))
        am_path = code_dir / "assembly_manifest.json"
        pm_path = mon_dir / "probe_manifest.json"
        atomic_write_json(am_path, assembly_manifest, idempotent=True, guard_live=False)
        atomic_write_json(pm_path, probe_manifest, idempotent=True, guard_live=False)
        written_paths = {
            "script_path": str(script_path),
            "assembly_manifest_path": str(am_path),
            "probe_manifest_path": str(pm_path),
        }

    return {
        "ok": True,
        "engine": eng,
        "loading_mode": mode,
        "backbone_id": backbone.backbone_id,
        "script_filename": eff_filename,
        "script_text": script_text,
        "script_sha256": script_sha,
        "assembly_manifest": assembly_manifest,
        "probe_manifest": probe_manifest,
        "available_quantities": probe_res["available_quantities"],
        "written_paths": written_paths,
    }
