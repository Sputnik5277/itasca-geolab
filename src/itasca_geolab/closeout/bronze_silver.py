"""A1 Joint Lineage + Python AST Script Classifier (Bronze trials vs Silver winning scripts, 3A non-destructive)."""
from __future__ import annotations

import ast
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

SCRIPT_EXTS = frozenset({".p3dat", ".f3dat", ".p3fis", ".fis", ".py"})

TRIAL_NAME_RE = re.compile(
    r"(?:_cal\d+|_diag_|_ablation_|_test_|_smoke_|_eval_dry|^phase1_gui_|_run_refined_)",
    re.I,
)

ENTRYPOINT_NAME_RE = re.compile(
    r"(?:^build_.*closeout|^generate_.*plots|render_|^build_.*job|_orchestrator|_eval_all|"
    r"_full_remediate|_branch_pipeline|^phase2_build_plots|^phase2_save_p3prj|^phase2_fast_wave|"
    r"^phase1_seepage|^phase1_generate|^phase1_build_summary|^phase1_rerender|"
    r"^v03[ab]_bts_runner|^v03[ab]_ucs_runner|^v03[ab]_prep_std01|^v03[ab]_render_|"
    r"^run_v01_|^fvm_moisture_field$|^branch_state_applier$|^01_fracture_zero_intrusion$|"
    r"^02_build_dry_specimen$|^02b_prepare_mineral_dry_base$)",
    re.I,
)

_DEFAULT_DB_PATH = Path(os.environ.get("GEOLAB_V2_RUNTIME", r"D:\CodexSidecars\itasca-geolab\runtime\v2-supervisor")) / "v2-workflow.sqlite3"


def _collect_case_scripts(cdir: Path) -> list[Path]:
    found: list[Path] = []
    for f in sorted(cdir.glob("*")):
        if f.is_file() and f.suffix.lower() in SCRIPT_EXTS:
            found.append(f)
    sdir = cdir / "scripts"
    if sdir.is_dir():
        for f in sorted(sdir.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts and f.suffix.lower() in SCRIPT_EXTS:
                found.append(f)
    return found


def _build_ast_ref_graph(scripts: list[Path]) -> dict[str, set[str]]:
    by_name: dict[str, list[str]] = {}
    for p in scripts:
        by_name.setdefault(p.name, []).append(p.name)
    names = set(by_name)
    graph: dict[str, set[str]] = {p.name: set() for p in scripts}
    for p in scripts:
        txt = p.read_text(encoding="utf-8", errors="replace")
        if p.suffix.lower() == ".py":
            try:
                tree = ast.parse(txt)
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for al in node.names:
                            cand = al.name.split(".")[-1] + ".py"
                            if cand in names and cand != p.name:
                                graph[p.name].add(cand)
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        cand = node.module.split(".")[-1] + ".py"
                        if cand in names and cand != p.name:
                            graph[p.name].add(cand)
            except SyntaxError:
                pass
        for nm in names:
            if nm != p.name and nm in txt:
                graph[p.name].add(nm)
    return graph


def _load_case_sql_jobs(case_id: str, db_path: Path | None) -> list[dict[str, Any]]:
    eff_db = Path(db_path) if db_path is not None else _DEFAULT_DB_PATH
    if not eff_db.is_file() or not case_id:
        return []
    try:
        con = sqlite3.connect(f"file:{eff_db.as_posix()}?mode=ro", uri=True, timeout=5.0)
        con.execute("PRAGMA busy_timeout=5000")
        con.row_factory = sqlite3.Row
        try:
            cols = {r[1] for r in con.execute("PRAGMA table_info(jobs)")}
            if "case_id" not in cols:
                return []
            rows = con.execute(
                "SELECT job_id, trace_id, operation, status, idempotency_key, log_path FROM jobs WHERE case_id = ?",
                (case_id,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()
    except Exception:
        return []


def classify_case_scripts(
    case_dir: str | Path,
    *,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Classify case scripts into Silver (winning) vs Bronze (trial drafts) without moving files (3A)."""
    cdir = Path(case_dir)
    scripts = _collect_case_scripts(cdir)
    if not scripts:
        return {
            "silver_scripts": [],
            "bronze_scripts": [],
            "tiers_by_script": {},
            "winning_job_ids": [],
            "failed_job_ids": [],
        }

    rs_p = cdir / "outputs" / "results_summary.json"
    co_p = cdir / "evidence" / "autoloop-closeout.json"
    mf_p = cdir / "outputs" / "v2_manifest.json"
    rs = json.loads(rs_p.read_text(encoding="utf-8", errors="replace")) if rs_p.is_file() else {}
    co = json.loads(co_p.read_text(encoding="utf-8", errors="replace")) if co_p.is_file() else {}
    mf = json.loads(mf_p.read_text(encoding="utf-8", errors="replace")) if mf_p.is_file() else {}
    if not isinstance(rs, dict):
        rs = {}
    if not isinstance(co, dict):
        co = {}
    if not isinstance(mf, dict):
        mf = {}

    case_id = str(rs.get("case_id") or co.get("case_id") or cdir.name)
    sql_jobs = _load_case_sql_jobs(case_id, db_path)

    win_job_ids = {str(v) for v in (rs.get("job_ids") or {}).values()} if isinstance(rs.get("job_ids"), dict) else set()
    win_subcases = {str(s) for s in (rs.get("subcases_completed") or []) if str(s).strip()}
    for run in mf.get("runs") or []:
        if isinstance(run, dict) and str(run.get("status") or "SUCCEEDED").upper() == "SUCCEEDED":
            if run.get("job_id") and not win_job_ids:
                # Only add manifest run if not explicitly superseded by results_summary job_ids
                pass

    sql_win_stems: set[str] = set()
    sql_bronze_stems: set[str] = set()
    failed_job_ids: list[str] = []
    for j in sql_jobs:
        jid = str(j.get("job_id") or "")
        st = str(j.get("status") or "").upper()
        if st in ("FAILED", "CRASHED"):
            failed_job_ids.append(jid)
        if j.get("operation") != "solve":
            continue
        idem = str(j.get("idempotency_key") or "")
        if jid in win_job_ids:
            for sc in win_subcases:
                if sc.lower() in idem.lower():
                    sql_win_stems.add(f"solve_{sc}".lower())
        elif win_job_ids:
            m = re.search(r"((?:Dry|Wet)_[^_]+(?:_cal\d+|_coarse|_fine)?)", idem, re.I)
            if m:
                sql_bronze_stems.add(f"solve_{m.group(1)}".lower())

    graph = _build_ast_ref_graph(scripts)
    rs_txt = json.dumps(rs, ensure_ascii=False)
    co_txt = json.dumps(co, ensure_ascii=False)

    silver_seeds: set[str] = set()
    for p in scripts:
        sl = p.stem.lower()
        if TRIAL_NAME_RE.search(p.stem) or sl in sql_bronze_stems:
            continue
        if sl in sql_win_stems or p.name in rs_txt or p.name in co_txt or ENTRYPOINT_NAME_RE.search(p.stem):
            silver_seeds.add(p.name)
        elif any(sl == f"solve_{sc}".lower() for sc in win_subcases):
            silver_seeds.add(p.name)

    # For minimal synthetic cases (e.g. unit tests with a single runner script and no trial scripts/anchors),
    # treat non-trial scripts as Silver ONLY when there are no failed jobs; once failed jobs, anchors, or trials exist,
    # require explicit Silver seeds / AST reachability.
    has_trials = any(TRIAL_NAME_RE.search(p.stem) or p.stem.lower() in sql_bronze_stems for p in scripts)
    reasons_by_name: dict[str, str] = {}
    if not silver_seeds and not has_trials and not failed_job_ids:
        silver_set = {p.name for p in scripts}
        for p in scripts:
            reasons_by_name[p.name] = "sole_non_failed_script"
    else:
        silver_set = set(silver_seeds)
        for nm in silver_seeds:
            reasons_by_name[nm] = "seed_anchor_match"
        queue = list(silver_seeds)
        while queue:
            cur = queue.pop(0)
            for dep in graph.get(cur, ()):
                dep_stem = Path(dep).stem
                if TRIAL_NAME_RE.search(dep_stem) or dep_stem.lower() in sql_bronze_stems:
                    continue
                if dep not in silver_set:
                    silver_set.add(dep)
                    reasons_by_name[dep] = f"ast_reachable_from:{cur}"
                    queue.append(dep)

    silver_scripts: list[str] = []
    bronze_scripts: list[str] = []
    tiers_by_script: dict[str, str] = {}
    classification_reasons: dict[str, str] = {}
    for p in scripts:
        rel = p.relative_to(cdir).as_posix()
        if TRIAL_NAME_RE.search(p.stem):
            bronze_scripts.append(rel)
            tiers_by_script[rel] = "BRONZE"
            classification_reasons[rel] = "trial_name_pattern"
        elif p.stem.lower() in sql_bronze_stems:
            bronze_scripts.append(rel)
            tiers_by_script[rel] = "BRONZE"
            classification_reasons[rel] = "sql_bronze_stem"
        elif p.name in silver_set:
            silver_scripts.append(rel)
            tiers_by_script[rel] = "SILVER"
            classification_reasons[rel] = reasons_by_name.get(p.name, "seed_or_ast_reachable")
        else:
            bronze_scripts.append(rel)
            tiers_by_script[rel] = "BRONZE"
            classification_reasons[rel] = (
                "only_failed_jobs_no_winner"
                if (failed_job_ids and not win_job_ids and not silver_seeds)
                else "unreachable_from_silver_seeds"
            )

    return {
        "silver_scripts": sorted(silver_scripts),
        "bronze_scripts": sorted(bronze_scripts),
        "tiers_by_script": tiers_by_script,
        "classification_reasons": classification_reasons,
        "winning_job_ids": sorted(win_job_ids),
        "failed_job_ids": sorted(set(failed_job_ids)),
    }
