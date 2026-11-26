"""M3 Sim-Slots & M4 Hook-Probes Case Consolidation Helper (sliced from consolidator.py <= 500L)."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from ..bricks.fts_adapter import upsert_monitor_probe_to_fts, upsert_sim_slot_to_fts
from ..core.io_guards import atomic_write_json, canonical_sha256, sha256_file
from .contracts import WritebackReceipt


def _case_key(case_id: str) -> str:
    first = case_id.split("_")[0]
    if re.match(r"^[A-Za-z]\d+[A-Za-z]?$", first):
        return first.upper()
    return re.sub(r"[^A-Za-z0-9]+", "-", case_id).strip("-").upper()[:40] or "CASE"


def _write_guarded(path: Path, doc: dict[str, Any]) -> str:
    sha, _ = atomic_write_json(path, doc, idempotent=True, guard_live=True)
    if sha is None:
        raise PermissionError(f"Unisolated pytest write blocked for protected live target: {path}")
    return sha


def consolidate_sim_slots_and_monitor_probes(
    cdir: Path,
    *,
    pb_root: Path,
    fts_db: Path,
    default_case_id: str,
    now_utc: str,
) -> list[WritebackReceipt]:
    """Consolidate M3 assembly_manifest.json & M4 probe_manifest.json into parity-bricks (Decision 3A: WATCH if gate ok)."""
    out: list[WritebackReceipt] = []

    am_p = cdir / "outputs" / "code" / "assembly_manifest.json"
    if am_p.is_file():
        try:
            am = json.loads(am_p.read_text(encoding="utf-8", errors="replace"))
            cid = str(am.get("case_id") or default_case_id or cdir.name)
            ckey = _case_key(cid)
            gate_ok = bool((am.get("gate_verification") or {}).get("passed"))
            slot_tier = "WATCH" if gate_ok else "HELD"
            written: list[tuple[str, str, bool, str | None]] = []

            recipe_id = f"SIMSLOT-{ckey}-{str(am.get('engine') or 'pfc3d').upper()}-{str(am.get('loading_mode') or 'ucs').upper()}"
            recipe_doc = {
                "schema_version": "sim_slot_brick.v1",
                "kind": "sim_slot_assembly",
                "brick_id": recipe_id,
                "id": recipe_id,
                "case_id": cid,
                "engine": am.get("engine"),
                "loading_mode": am.get("loading_mode"),
                "backbone_id": am.get("backbone_id"),
                "s3_plugin_ids": am.get("s3_plugin_ids") or [],
                "eq_ids_bound": am.get("eq_ids_bound") or [],
                "script_sha256": am.get("script_sha256"),
                "assembly_manifest_sha256": sha256_file(am_p),
                "tier": slot_tier,
                "title": f"{recipe_id} ({am.get('backbone_id')})",
                "distilled_at_utc": now_utc,
            }
            recipe_doc["content_sha256"] = canonical_sha256(recipe_doc)
            rp = pb_root / "sim_slots" / f"{recipe_id}.json"
            rsha = _write_guarded(rp, recipe_doc)
            f_ok, f_err = True, None
            try:
                upsert_sim_slot_to_fts(rp, db_path=fts_db)
            except Exception as exc:
                f_ok, f_err = False, f"{type(exc).__name__}: {exc}"
            written.append((recipe_id, rsha, f_ok, f_err))

            for pid in am.get("s3_plugin_ids") or []:
                pslug = re.sub(r"[^A-Za-z0-9]+", "-", str(pid)).strip("-").upper()
                s3_id = f"SIMSLOT-{ckey}-{pslug}"
                s3_doc = {
                    "schema_version": "sim_slot_brick.v1",
                    "kind": "s3_feature_plugin",
                    "brick_id": s3_id,
                    "id": s3_id,
                    "plugin_id": str(pid),
                    "case_id": cid,
                    "engine": am.get("engine"),
                    "loading_mode": am.get("loading_mode"),
                    "group_slot": (am.get("s3_group_slots") or {}).get(pid),
                    "s3_plugin_ids": [str(pid)],
                    "eq_ids_bound": am.get("eq_ids_bound") or [],
                    "tier": slot_tier,
                    "title": f"{s3_id} ({am.get('engine')})",
                    "distilled_at_utc": now_utc,
                }
                s3_doc["content_sha256"] = canonical_sha256(s3_doc)
                sp = pb_root / "sim_slots" / f"{s3_id}.json"
                ssha = _write_guarded(sp, s3_doc)
                p_ok, p_err = True, None
                try:
                    upsert_sim_slot_to_fts(sp, db_path=fts_db)
                except Exception as exc:
                    p_ok, p_err = False, f"{type(exc).__name__}: {exc}"
                written.append((s3_id, ssha, p_ok, p_err))

            s_ids = [sid for sid, _, _, _ in written]
            all_ok = all(ok for _, _, ok, _ in written)
            first_err = next((er for _, _, ok, er in written if not ok and er), None)
            agg_sha = hashlib.sha256("|".join(s for _, s, _, _ in written).encode("utf-8")).hexdigest()
            out.append(WritebackReceipt(
                substore="sim_slots",
                status="WATCH_SIM_SLOT" if (slot_tier == "WATCH" and all_ok) else ("HELD_SIM_SLOT" if all_ok else "PARTIAL_FTS_FAILED"),
                record_id=s_ids[0],
                record_ids=s_ids,
                record_path=str(pb_root / "sim_slots"),
                error=first_err,
                module_id="M3",
                target_pool="parity-bricks/sim_slots",
                tier=slot_tier,
                sha256=agg_sha,
                fts_synced=all_ok,
                fts_error=first_err,
            ))
        except Exception as exc:
            out.append(WritebackReceipt(
                substore="sim_slots", status="ERROR", error=str(exc),
                module_id="M3", target_pool="parity-bricks/sim_slots", tier="SKIPPED", skip_reason="sim_slot_write_failed",
            ))

    pm_p = cdir / "outputs" / "monitor" / "probe_manifest.json"
    if pm_p.is_file():
        try:
            pm = json.loads(pm_p.read_text(encoding="utf-8", errors="replace"))
            cid = str(pm.get("case_id") or default_case_id or cdir.name)
            ckey = _case_key(cid)
            probe_tier = "WATCH" if bool(pm.get("gate_passed")) else "HELD"
            written_p: list[tuple[str, str, bool, str | None]] = []
            for pid in pm.get("probe_ids") or []:
                pslug = re.sub(r"[^A-Za-z0-9]+", "-", str(pid)).strip("-").upper()
                mprobe_id = f"MPROBE-{ckey}-{pslug}"
                mp_doc = {
                    "schema_version": "monitor_probe_brick.v1",
                    "kind": "monitor_probe",
                    "probe_card_id": mprobe_id,
                    "id": mprobe_id,
                    "probe_id": str(pid),
                    "case_id": cid,
                    "engine": pm.get("engine"),
                    "available_quantities": pm.get("available_quantities") or [],
                    "reserved_history_ids": pm.get("reserved_history_ids") or [],
                    "probe_manifest_sha256": sha256_file(pm_p),
                    "tier": probe_tier,
                    "title": f"{mprobe_id} ({pm.get('engine')})",
                    "distilled_at_utc": now_utc,
                }
                mp_doc["content_sha256"] = canonical_sha256(mp_doc)
                mpp = pb_root / "monitor_probes" / f"{mprobe_id}.json"
                msha = _write_guarded(mpp, mp_doc)
                f_ok, f_err = True, None
                try:
                    upsert_monitor_probe_to_fts(mpp, db_path=fts_db)
                except Exception as exc:
                    f_ok, f_err = False, f"{type(exc).__name__}: {exc}"
                written_p.append((mprobe_id, msha, f_ok, f_err))
            if written_p:
                p_ids = [pid for pid, _, _, _ in written_p]
                all_p_ok = all(ok for _, _, ok, _ in written_p)
                first_p_err = next((er for _, _, ok, er in written_p if not ok and er), None)
                agg_p_sha = hashlib.sha256("|".join(s for _, s, _, _ in written_p).encode("utf-8")).hexdigest()
                out.append(WritebackReceipt(
                    substore="monitor_probes",
                    status="WATCH_MONITOR_PROBE" if (probe_tier == "WATCH" and all_p_ok) else ("HELD_MONITOR_PROBE" if all_p_ok else "PARTIAL_FTS_FAILED"),
                    record_id=p_ids[0],
                    record_ids=p_ids,
                    record_path=str(pb_root / "monitor_probes"),
                    error=first_p_err,
                    module_id="M4",
                    target_pool="parity-bricks/monitor_probes",
                    tier=probe_tier,
                    sha256=agg_p_sha,
                    fts_synced=all_p_ok,
                    fts_error=first_p_err,
                ))
        except Exception as exc:
            out.append(WritebackReceipt(
                substore="monitor_probes", status="ERROR", error=str(exc),
                module_id="M4", target_pool="parity-bricks/monitor_probes", tier="SKIPPED", skip_reason="monitor_probe_write_failed",
            ))

    return out
