"""Zero-SSH read-only case inspection & contract/final-sav pipeline helpers for geolab_v2 (<=240L)."""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .case_bridge import (
    DEFAULT_CASES_ROOT,
    is_protected_formal_case,
    resolve_case_dir,
    validate_case_id,
)

_BINARY_EXTS = frozenset({
    ".sav", ".p3sav", ".p2sav", ".f3sav", ".f2sav", ".3dsav", ".udecsav",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf", ".zip", ".gz", ".tar",
    ".sqlite", ".sqlite3", ".db", ".exe", ".dll", ".pyd", ".so", ".npy", ".npz",
})
_WIN_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)


def _safe_rel_path(case_dir: Path, rel_path: str) -> Path:
    raw = (rel_path or "").strip().replace("\\", "/")
    if not raw or raw in (".", "./"):
        return case_dir.resolve()
    if raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":"):
        raise ValueError(f"Absolute path forbidden in case_io_port: {rel_path!r}")
    parts = [p for p in raw.split("/") if p]
    for seg in parts:
        if seg in (".", ".."):
            raise ValueError(f"Path traversal segment forbidden: {rel_path!r}")
        if seg.endswith(".") or seg.endswith(" "):
            raise ValueError(f"Windows trailing dot/space segment forbidden: {seg!r}")
        if seg.split(".")[0].lower() in _WIN_RESERVED:
            raise ValueError(f"Windows reserved device name forbidden: {seg!r}")
    root_res = case_dir.resolve()
    target = (root_res / Path(*parts)).resolve()
    if not (target == root_res or root_res in target.parents):
        raise ValueError(f"Resolved path escapes case directory: {rel_path!r}")
    return target


def list_case_files(
    case_id: str,
    *,
    rel_dir: str = "",
    glob_pattern: str = "*",
    limit: int = 100,
    offset: int = 0,
    cases_root: str | Path | None = None,
) -> dict[str, Any]:
    cid = validate_case_id(case_id)
    cdir = resolve_case_dir(cid, cases_root=cases_root or DEFAULT_CASES_ROOT)
    if not cdir.is_dir():
        return {"ok": False, "case_id": cid, "error": f"Case directory not found: {cdir}"}
    base = _safe_rel_path(cdir, rel_dir)
    if not base.is_dir():
        return {"ok": False, "case_id": cid, "error": f"Subdirectory not found: {rel_dir!r}"}
    pat = (glob_pattern or "*").strip() or "*"
    all_entries: list[dict[str, Any]] = []
    cdir_res = cdir.resolve()
    for p in sorted(base.rglob(pat) if "**" in pat or "/" in pat else base.glob(pat)):
        try:
            rp = p.resolve()
            if cdir_res not in rp.parents and rp != cdir_res:
                continue
            st = rp.stat()
            all_entries.append({
                "rel_path": rp.relative_to(cdir_res).as_posix(),
                "is_dir": rp.is_dir(),
                "size_bytes": 0 if rp.is_dir() else st.st_size,
                "mtime": round(st.st_mtime, 3),
            })
        except OSError:
            continue
    lim = max(1, min(int(limit), 200))
    off = max(0, int(offset))
    page = all_entries[off : off + lim]
    return {
        "ok": True,
        "action": "list_case",
        "case_id": cid,
        "rel_dir": rel_dir,
        "total": len(all_entries),
        "offset": off,
        "limit": lim,
        "has_more": (off + lim) < len(all_entries),
        "entries": page,
    }


def read_case_file(
    case_id: str,
    rel_path: str,
    *,
    start_line: int = 1,
    max_lines: int = 150,
    max_bytes: int = 32768,
    cases_root: str | Path | None = None,
) -> dict[str, Any]:
    cid = validate_case_id(case_id)
    cdir = resolve_case_dir(cid, cases_root=cases_root or DEFAULT_CASES_ROOT)
    if not rel_path or not rel_path.strip():
        return {"ok": False, "case_id": cid, "error": "rel_path is required for read_case_file"}
    target = _safe_rel_path(cdir, rel_path)
    if not target.is_file():
        return {"ok": False, "case_id": cid, "error": f"File not found: {rel_path!r}"}
    if target.suffix.lower() in _BINARY_EXTS:
        return {
            "ok": False,
            "case_id": cid,
            "rel_path": rel_path,
            "error": f"Binary file '{target.suffix}' cannot be read as text; use verify/locate or metadata.",
            "size_bytes": target.stat().st_size,
        }
    raw_lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    total_lines = len(raw_lines)
    s_idx = max(1, int(start_line))
    lim = max(1, min(int(max_lines), 200))
    slice_lines = raw_lines[s_idx - 1 : s_idx - 1 + lim]
    out_lines: list[str] = []
    acc = 0
    byte_cap = max(1024, min(int(max_bytes), 65536))
    truncated_by_bytes = False
    for ln in slice_lines:
        b = len(ln.encode("utf-8")) + 1
        if acc + b > byte_cap and out_lines:
            truncated_by_bytes = True
            break
        out_lines.append(ln)
        acc += b
    end_line = s_idx + len(out_lines) - 1 if out_lines else s_idx - 1
    return {
        "ok": True,
        "action": "read_case_file",
        "case_id": cid,
        "rel_path": target.relative_to(cdir.resolve()).as_posix(),
        "total_lines": total_lines,
        "start_line": s_idx,
        "end_line": end_line,
        "truncated": (end_line < total_lines) or truncated_by_bytes,
        "content": "\n".join(out_lines),
    }


def _compute_contract_sha(payload: dict[str, Any]) -> str:
    body = {k: v for k, v in payload.items() if k != "contract_sha256"}
    canon = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canon).hexdigest()


def run_case_io_pipeline_stage(
    *,
    stage: str,
    cid: str,
    cdir: Path,
    target_dir: Path,
    params: dict[str, Any],
    write_outputs: bool,
    eff_trace: str,
    sup: Any,
) -> dict[str, Any]:
    if stage == "init_contract":
        contract = dict(params.get("contract") or {})
        contract.setdefault("schema_version", "run_contract.v1")
        contract["case_id"] = cid
        contract.setdefault("created_at", datetime.now(timezone.utc).isoformat())
        conds = list(params.get("required_subcases") or params.get("conditions") or [])
        contract.setdefault("required_subcases", conds)
        contract.setdefault("conditions", conds)
        contract.setdefault("guardrails", dict(params.get("guardrails") or {"orphan_balls_max": 0, "ek_eb_max_pct": 1.0}))
        contract.setdefault("budget", {
            "max_submits": int(params.get("max_submits") or 12),
            "max_wall_minutes": float(params.get("max_wall_minutes") or 120.0),
            "no_progress_patience": int(params.get("no_progress_patience") or 3),
        })
        contract["contract_sha256"] = _compute_contract_sha(contract)
        out_p = target_dir / "run_contract.json"
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(contract, ensure_ascii=False, indent=2), encoding="utf-8")
        return {
            "ok": True,
            "stage": stage,
            "case_id": cid,
            "trace_id": eff_trace,
            "write_outputs": bool(write_outputs),
            "contract_path": str(out_p) if write_outputs else None,
            "contract_sha256": contract["contract_sha256"],
            "contract": contract,
        }

    if stage == "save_final_sav":
        src_rel = str(params.get("source_rel_path") or "").strip()
        dst_rel = str(params.get("target_rel_path") or "outputs/sim/final.p3sav").strip()
        src_p: Path | None = None
        if src_rel:
            cand = _safe_rel_path(cdir, src_rel)
            if cand.is_file():
                src_p = cand
        else:
            savs = sorted(
                (p for p in cdir.rglob("*") if p.is_file() and p.suffix.lower() in (".p3sav", ".sav", ".f3sav", ".p2sav", ".3dsav")),
                key=lambda x: x.stat().st_mtime,
                reverse=True,
            )
            src_p = savs[0] if savs else None
        if src_p is None:
            return {"ok": False, "stage": stage, "case_id": cid, "error": "No .p3sav/.sav found to finalize"}
        dst_p = _safe_rel_path(target_dir, dst_rel)
        dst_p.parent.mkdir(parents=True, exist_ok=True)
        if src_p.resolve() != dst_p.resolve():
            shutil.copy2(src_p, dst_p)
        blob = sup.cas.put_file(dst_p, kind="sav") if hasattr(sup, "cas") else None
        return {
            "ok": True,
            "stage": stage,
            "case_id": cid,
            "trace_id": eff_trace,
            "write_outputs": bool(write_outputs),
            "source_path": str(src_p),
            "final_sav_path": str(dst_p) if write_outputs else None,
            "sav_cas_sha256": getattr(blob, "sha256", None),
            "size_bytes": dst_p.stat().st_size,
        }
    if stage == "extract_paper":
        from .paper_ocr_extractor import extract_paper_from_ocr
        ocr_rel = str(params.get("ocr_rel_path") or "").strip()
        if ocr_rel:
            ocr_p = _safe_rel_path(cdir, ocr_rel)
        else:
            mds = sorted((cdir / "inputs").glob("*.md")) if (cdir / "inputs").is_dir() else []
            ocr_p = mds[0] if mds else (cdir / "inputs" / "paper_ocr.md")
        return extract_paper_from_ocr(
            case_id=cid,
            ocr_md_path=ocr_p,
            crops_dir=cdir / "outputs" / "paper_crops",
            out_json_path=(target_dir / "outputs" / "paper_extraction.json") if write_outputs else None,
        )
    if stage == "assemble_multi":
        from .multi_cond_assembler import assemble_multi_condition_bundle
        return assemble_multi_condition_bundle(
            case_id=cid,
            target_dir=target_dir,
            conditions=list(params.get("conditions") or []),
            track=str(params.get("track") or "track_a"),
        )
    if stage == "calibrate_loop":
        from .calibration_loop import compute_next_calibration_step
        return compute_next_calibration_step(
            targets=dict(params.get("targets") or {}),
            measured=dict(params.get("measured") or {}),
            current_params=dict(params.get("current_params") or {}),
            submits_used=int(params.get("submits_used", 1)),
            max_submits=int(params.get("max_submits", 12)),
            no_progress_rounds=int(params.get("no_progress_rounds", 0)),
            no_progress_patience=int(params.get("no_progress_patience", 3)),
            damping=float(params.get("damping", 0.70)),
            base_porosity=params.get("base_porosity"),
            current_porosity=params.get("current_porosity"),
            z_bond_base=params.get("z_bond_base"),
            z_bond_current=params.get("z_bond_current"),
            requested_mutations=params.get("requested_mutations"),
        )
    return {"ok": False, "stage": stage, "case_id": cid, "error": f"Unknown case_io stage: {stage!r}"}
