"""FAIR RO-Crate 1.1 + W3C PROV packager, recursive metrics_lock, and Tier-0/1 .sav audit (BS5/BS6)."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from ..bricks.pid_resolver import path_to_pid
from ..code.env_fingerprint import collect_env_fingerprint, get_geolab_git_sha
from ..config import OWN_LIBRARY_ROOT

PACKAGER_SCHEMA_VERSION = "1.0"
TIER0_OPEN_EXTS = frozenset({".csv", ".json", ".tab", ".png", ".p3dat", ".f3dat", ".p3fis", ".fis", ".py", ".md", ".txt"})
TIER1_SAV_EXTS = frozenset({".sav", ".f3sav", ".p3sav"})
_TIMING_KEY_RE = re.compile(r"(?:^|_)(?:sec|secs|seconds|wall_sec|elapsed_seconds|duration_sec|stage_timings_sec)$", re.I)


def _is_unisolated_pytest_case_target(case_dir: Path) -> bool:
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    if os.environ.get("ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK") == "1":
        return False
    live_cases = (OWN_LIBRARY_ROOT / "cases").resolve()
    target = case_dir.resolve()
    return target == live_cases or live_cases in target.parents


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_json(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def flatten_numeric_metrics(doc: Any) -> tuple[dict[str, float | int], dict[str, float | int]]:
    """Recursively flatten heterogeneous results_summary.json into (metrics, timings) dot-keyed maps."""
    metrics: dict[str, float | int] = {}
    timings: dict[str, float | int] = {}

    def _walk(obj: Any, prefix: str, in_timing: bool) -> None:
        if isinstance(obj, bool) or obj is None:
            return
        if isinstance(obj, (int, float)):
            if not prefix:
                return
            is_t = in_timing or bool(_TIMING_KEY_RE.search(prefix.split(".")[-1]))
            (timings if is_t else metrics)[prefix] = obj
            return
        if isinstance(obj, dict):
            for k, v in sorted(obj.items()):
                ks = str(k)
                nxt = f"{prefix}.{ks}" if prefix else ks
                _walk(v, nxt, in_timing or bool(_TIMING_KEY_RE.search(ks)))
            return
        if isinstance(obj, list):
            for idx, item in enumerate(obj):
                if isinstance(item, dict):
                    label = item.get("name") or item.get("case") or item.get("label") or item.get("id") or str(idx)
                    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(label)).strip("_") or str(idx)
                    _walk(item, f"{prefix}[{safe}]", in_timing)
                elif isinstance(item, (int, float)) and not isinstance(item, bool) and len(obj) <= 16:
                    _walk(item, f"{prefix}[{idx}]", in_timing)

    _walk(doc, "", False)
    return metrics, timings


def build_sav_tiering_audit(case_dir: str | Path) -> dict[str, Any]:
    """Read-only Tier-0 (open archival) vs Tier-1 (reconstructible .sav cache) storage inventory."""
    cdir = Path(case_dir)
    tier0_bytes = 0
    tier0_files = 0
    tier1_bytes = 0
    tier1_sav_entries: list[dict[str, Any]] = []
    other_bytes = 0

    if cdir.is_dir():
        for f in sorted(cdir.rglob("*")):
            if not f.is_file():
                continue
            sz = f.stat().st_size
            ext = f.suffix.lower()
            if ext in TIER1_SAV_EXTS:
                tier1_bytes += sz
                tier1_sav_entries.append({
                    "rel_path": f.relative_to(cdir).as_posix(),
                    "size_mb": round(sz / 1e6, 2),
                })
            elif ext in TIER0_OPEN_EXTS:
                tier0_bytes += sz
                tier0_files += 1
            else:
                other_bytes += sz

    total = tier0_bytes + tier1_bytes + other_bytes
    return {
        "schema_version": PACKAGER_SCHEMA_VERSION,
        "policy": "tier0_open_archival_truth__tier1_sav_reconstructible_cache",
        "auto_delete_enabled": False,
        "tier0_open_files": tier0_files,
        "tier0_open_mb": round(tier0_bytes / 1e6, 2),
        "tier1_sav_files": len(tier1_sav_entries),
        "tier1_sav_mb": round(tier1_bytes / 1e6, 2),
        "tier1_share_pct": round(100.0 * tier1_bytes / total, 1) if total else 0.0,
        "tier1_sav_inventory_sample": tier1_sav_entries[:25],
    }


def _find_summary_path(cdir: Path) -> Path | None:
    for cand in (cdir / "outputs" / "results_summary.json", cdir / "results_summary.json"):
        if cand.is_file():
            return cand
    return None


def _collect_open_extract_hashes(cdir: Path, *, max_files: int = 40) -> dict[str, str]:
    hashes: dict[str, str] = {}
    candidates: list[Path] = []
    for sub in (cdir / "outputs", cdir / "evidence"):
        if not sub.is_dir():
            continue
        for pat in ("*results_summary*.json", "*wave_m1_manifest*.json", "*wave_m1_continuity_summary*.json", "*autoloop-closeout*.json", "*render-review*.json", "*lineage-events*.jsonl", "theory_spec.json", "theory_to_sim_handoff.json", "gallery_theory_manifest.json", "derivation_card.md", "plot_plan.json", "assembly_manifest.json", "probe_manifest.json", "*.png"):
            candidates.extend(sorted(sub.rglob(pat)))
    seen: set[Path] = set()
    for f in candidates:
        if f in seen or not f.is_file():
            continue
        seen.add(f)
        if f.name in ("metrics_lock.json", "ro-crate-metadata.json"):
            continue
        rel = f.relative_to(cdir).as_posix()
        hashes[rel] = _sha256_file(f)
        if len(hashes) >= max_files:
            break
    return hashes


def _collect_manifest_used_bricks(cdir: Path) -> list[str]:
    used: set[str] = set()
    am_p = cdir / "outputs" / "code" / "assembly_manifest.json"
    if am_p.is_file():
        try:
            am = json.loads(am_p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(am, dict):
                if am.get("backbone_id"):
                    used.add(str(am["backbone_id"]))
                for pid in am.get("s3_plugin_ids") or []:
                    if str(pid).strip():
                        used.add(str(pid).strip())
                for pr in am.get("probe_ids") or []:
                    if str(pr).strip():
                        used.add(str(pr).strip())
        except Exception:
            pass
    pm_p = cdir / "outputs" / "monitor" / "probe_manifest.json"
    if pm_p.is_file():
        try:
            pm = json.loads(pm_p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(pm, dict):
                for pr in pm.get("probe_ids") or []:
                    if str(pr).strip():
                        used.add(str(pr).strip())
        except Exception:
            pass
    return sorted(used)


def _load_used_assets_from_events(cdir: Path) -> list[str]:
    used: set[str] = set(_collect_manifest_used_bricks(cdir))
    ev_p = cdir / "evidence" / "lineage-events.jsonl"
    if ev_p.is_file():
        for ln in ev_p.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            try:
                ev = json.loads(ln)
            except Exception:
                continue
            if not isinstance(ev, dict) or ev.get("event_type") != "INTAKE_HYDRATED":
                continue
            pl = ev.get("payload") or {}
            if not isinstance(pl, dict):
                continue
            for key in ("fts_ids", "error_ids", "capability_rule_ids", "used_ids"):
                for item in pl.get(key) or []:
                    s = str(item).strip()
                    if s:
                        used.add(s)
    return sorted(used)


def package_case_research_object(
    case_dir: str | Path,
    *,
    verdict: str = "PASS",
    env_fingerprint: dict[str, Any] | None = None,
    paper_id: str | None = None,
    used_assets: list[str] | None = None,
    derived_assets: list[str] | None = None,
) -> dict[str, Any]:
    """Emit `outputs/metrics_lock.json` and `ro-crate-metadata.json` (RO-Crate 1.1 + W3C PROV)."""
    cdir = Path(case_dir)
    if not cdir.is_dir():
        return {"ok": False, "status": "MISSING_CASE_DIR", "case_dir": str(cdir)}
    if _is_unisolated_pytest_case_target(cdir):
        return {"ok": False, "status": "SKIPPED_PYTEST_ISOLATION", "case_dir": str(cdir)}

    case_pid = path_to_pid(cdir)
    ef = env_fingerprint or collect_env_fingerprint()
    now_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    geolab_sha = ef.get("geolab_git_sha") or get_geolab_git_sha()

    # 1. Build metrics_lock.json
    sum_p = _find_summary_path(cdir)
    metrics: dict[str, float | int] = {}
    timings: dict[str, float | int] = {}
    sum_sha: str | None = None
    sum_rel: str | None = None
    if sum_p is not None:
        sum_rel = sum_p.relative_to(cdir).as_posix()
        sum_sha = _sha256_file(sum_p)
        try:
            sdoc = json.loads(sum_p.read_text(encoding="utf-8"))
            metrics, timings = flatten_numeric_metrics(sdoc)
        except Exception:
            metrics, timings = {}, {}

    lock_core = {
        "schema_version": PACKAGER_SCHEMA_VERSION,
        "case_pid": case_pid,
        "source_summary_rel": sum_rel,
        "source_summary_sha256": sum_sha,
        "metrics": metrics,
        "timings": timings,
    }
    lock_sha = hashlib.sha256(json.dumps(lock_core, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    metrics_lock = {
        **lock_core,
        "metrics_count": len(metrics),
        "timings_count": len(timings),
        "metrics_lock_sha256": lock_sha,
        "env_fingerprint_sha256": ef.get("fingerprint_sha256"),
        "geolab_git_sha": geolab_sha,
        "generated_at_utc": now_utc,
    }
    lock_path = cdir / "outputs" / "metrics_lock.json"
    _reuse_lock = False
    if lock_path.is_file():
        try:
            _old_lock = json.loads(lock_path.read_text(encoding="utf-8"))
            if isinstance(_old_lock, dict) and _old_lock.get("metrics_lock_sha256") == lock_sha:
                _reuse_lock = True
        except Exception:
            _reuse_lock = False
    if not _reuse_lock:
        _atomic_write_json(lock_path, metrics_lock)

    # 2. Build RO-Crate 1.1 + W3C PROV metadata
    tiering = build_sav_tiering_audit(cdir)
    open_hashes = _collect_open_extract_hashes(cdir)
    open_hashes["outputs/metrics_lock.json"] = _sha256_file(lock_path)

    resolved_used = sorted({str(u).strip() for u in ((list(used_assets) + _collect_manifest_used_bricks(cdir)) if used_assets is not None else _load_used_assets_from_events(cdir)) if str(u).strip()})
    resolved_derived = sorted({str(d).strip() for d in (derived_assets or []) if str(d).strip()})
    prov_used_nodes = [{"@id": u} for u in resolved_used]
    prov_derived_nodes = [{"@id": d} for d in resolved_derived]

    has_part = [{"@id": rel} for rel in sorted(open_hashes)]
    file_entities = [
        {
            "@id": rel,
            "@type": ["File", "prov:Entity"],
            "sha256": digest,
            "prov:wasGeneratedBy": {"@id": "#activity-closeout"},
        }
        for rel, digest in sorted(open_hashes.items())
    ]

    crate = {
        "@context": [
            "https://w3id.org/ro/crate/1.1/context",
            {"prov": "http://www.w3.org/ns/prov#"},
        ],
        "schema_version": PACKAGER_SCHEMA_VERSION,
        "@graph": [
            {
                "@id": "ro-crate-metadata.json",
                "@type": "CreativeWork",
                "conformsTo": {"@id": "https://w3id.org/ro/crate/1.1"},
                "about": {"@id": "./"},
            },
            {
                "@id": "./",
                "@type": ["Dataset", "prov:Entity"],
                "identifier": case_pid,
                "name": cdir.name,
                "datePublished": now_utc,
                "verdict": verdict,
                "paper_id": paper_id,
                "metrics_lock_sha256": lock_sha,
                "env_fingerprint": ef,
                "storage_tiering": tiering,
                "hasPart": has_part,
                "prov:used": prov_used_nodes,
                "prov:wasDerivedFrom": prov_derived_nodes,
            },
            {
                "@id": "#activity-closeout",
                "@type": ["CreateAction", "prov:Activity"],
                "endTime": now_utc,
                "prov:wasAssociatedWith": {"@id": f"urn:itasca:repo:itasca-geolab@{geolab_sha}"},
                "prov:used": prov_used_nodes,
                "prov:wasDerivedFrom": prov_derived_nodes,
                "result": [{"@id": "outputs/metrics_lock.json"}],
            },
            {
                "@id": f"urn:itasca:repo:itasca-geolab@{geolab_sha}",
                "@type": ["SoftwareApplication", "prov:SoftwareAgent"],
                "name": "itasca-geolab",
                "softwareVersion": geolab_sha,
            },
            *file_entities,
        ],
    }
    crate_path = cdir / "ro-crate-metadata.json"
    _reuse_crate = False
    if crate_path.is_file():
        try:
            _old_crate = json.loads(crate_path.read_text(encoding="utf-8"))
            _old_graph = _old_crate.get("@graph") or []
            _old_ds = next((n for n in _old_graph if isinstance(n, dict) and n.get("@id") == "./"), None)
            _old_file_hashes = {
                n.get("@id"): n.get("sha256")
                for n in _old_graph
                if isinstance(n, dict)
                and isinstance(n.get("@type"), list)
                and "File" in n["@type"]
                and n.get("@id")
            }
            if isinstance(_old_ds, dict) and (
                _old_ds.get("metrics_lock_sha256") == lock_sha
                and _old_ds.get("verdict") == verdict
                and _old_ds.get("hasPart") == has_part
                and _old_file_hashes == open_hashes
                and _old_ds.get("prov:used") == prov_used_nodes
                and _old_ds.get("prov:wasDerivedFrom") == prov_derived_nodes
            ):
                _reuse_crate = True
        except Exception:
            _reuse_crate = False
    if not _reuse_crate:
        _atomic_write_json(crate_path, crate)

    return {
        "ok": True,
        "status": "PACKAGED_RO_CRATE",
        "case_pid": case_pid,
        "ro_crate_path": str(crate_path),
        "metrics_lock_path": str(lock_path),
        "metrics_lock_sha256": lock_sha,
        "metrics_count": len(metrics),
        "open_hashed_files": len(open_hashes),
        "tier1_sav_mb": tiering["tier1_sav_mb"],
        "used_assets": resolved_used,
        "derived_assets": resolved_derived,
        "ro_crate_sha256": _sha256_file(crate_path),
    }
