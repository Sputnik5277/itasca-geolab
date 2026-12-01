"""Declarative Wave 4 Auto-RSI Promoter & Reverse Circuit-Breaker (0 .py self-modification)."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_AUTO_RULES_PATH = Path(r"D:\CodexSidecars\itasca-geolab\runtime\v2-supervisor\rsi_rules_auto.json")
DEFAULT_RSI_POLICY_PATH = Path(r"D:\CodexSidecars\itasca-geolab\runtime\v2-supervisor\rsi_policy.json")
_LIVE_RUNTIME_ROOT = Path(r"D:\CodexSidecars\itasca-geolab\runtime").resolve()

# Bounded deterministic candidate templates for uncovered cluster signatures (never raw user log regexes)
SIGNATURE_TO_AUTO_RULE: dict[str, dict[str, Any]] = {
    "POLL_LOOP_REGRESSION": {
        "rule_id": "AUTO_RSI_POLL_LOOP_REGRESSION",
        "pattern": r"for\s+\w+\s+in\s+range\(\d+\)[^\n]*check_task_status",
        "products": ["pfc3d", "pfc2d", "flac3d", "flac2d", "3dec"],
        "message": "Tight check_task_status polling loop detected; use schedule TimerCondition or itasca_job(events).",
        "remediation": "Replace polling loop with schedule(TimerCondition) or itasca_job(action='events').",
    },
    "CORRUPT_SAV_BYTEPACK": {
        "rule_id": "AUTO_RSI_CORRUPT_SAV_BYTEPACK",
        "pattern": r"\bmodel\s+restore\b[^\n]*\.sav\b",
        "products": ["pfc3d", "flac3d"],
        "message": "Restoring 3D console .sav risks 9.00.184 integer bytepack corruption; verify sav_origin='gui' or replay .dat.",
        "remediation": "Use replay_endstate .dat or GUI-saved .sav (sav_origin='gui').",
    },
    "BRIDGE_EMPTY_ERR": {
        "rule_id": "AUTO_RSI_BRIDGE_EMPTY_ERR",
        "pattern": r"\bcheck_task_status\s*\(",
        "products": ["pfc3d", "pfc2d", "flac3d", "flac2d", "3dec"],
        "message": "Legacy check_task_status() bridge pattern detected; use geolab_v2 itasca_job.",
        "remediation": "Switch to itasca_job(action='status'|'events').",
    },
    "AE_CLUSTER_COLLAPSED": {
        "rule_id": "AUTO_RSI_AE_CLUSTER_COLLAPSED",
        "pattern": r"\bcompute_ae_clusters\s*\([^\n]*dt_thresh\s*=\s*0(?:\.0+)?\b",
        "products": ["pfc3d", "pfc2d"],
        "message": "Zero dt_thresh collapses AE clustering into a single event.",
        "remediation": "Use adaptive dt_thresh in itasca_geolab.monitor.moment_tensor_ae.",
    },
    "CONSOLE_SYNTAX_STALL": {
        "rule_id": "AUTO_RSI_CONSOLE_SYNTAX_STALL",
        "pattern": r"(?:^|\n)\s*wall\s+delete\s+range\b|\bmodel\s+large-strain\s+on\b(?=[\s\S]*Illegal\s+geometry)",
        "products": ["pfc3d", "pfc2d", "flac3d", "flac2d", "3dec"],
        "message": "Console syntax or geometry-incompatible command detected from failed trial cluster.",
        "remediation": "Check wall delete 'walls' keyword / FLAC3D large-strain compatibility before submit.",
    },
}

_CANONICAL_HOLDOUT: tuple[tuple[str, str, str], ...] = (
    ("pfc3d", "dat", "model new\nprogram threads 8\nmodel solve ratio-average 1e-5 or cycles 1000\n"),
    ("flac3d", "dat", "model new\nprogram threads 8\nmodel large-strain on\nmodel solve ratio-average 1e-5 or cycles 1000\n"),
    ("pfc3d", "python", "import itasca\nitasca.command(\"plot create 'v2_pub'\")\n"),
    ("pfc3d", "dat", "fish define dbg\n  local msg = 'plot view projection orthographic'\nend\n"),
)

_TEST_TOKENS = ("e2e", "smoke", "dryrun", "dry-run", "probe", "selftest", "test-", "test_")


def _is_test_token(val: str) -> bool:
    low = (val or "").strip().lower()
    return low.startswith("_") or any(tok in low for tok in _TEST_TOKENS)


def _atomic_write_json(path: Path, doc: dict[str, Any]) -> bool:
    if os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK") != "1":
        rt = path.resolve()
        if rt == _LIVE_RUNTIME_ROOT or _LIVE_RUNTIME_ROOT in rt.parents:
            return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    return True


def load_auto_rules(rules_path: Path | None = None) -> list[dict[str, Any]]:
    p = rules_path or DEFAULT_AUTO_RULES_PATH
    if not p.is_file():
        return []
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("rules"), list):
            return [r for r in raw["rules"] if isinstance(r, dict) and str(r.get("rule_id") or "").startswith(("AUTO_RSI_", "RSI_CANDIDATE_"))]
    except Exception:
        pass
    return []


_GENERIC_CMD_ALLOWLIST = frozenset({
    "model large-strain on",
    "model large-strain off",
    "model new",
    "zone fluid biot off",
    "zone fluid biot on",
})

_CASE_SPECIFIC_CMD_RE = re.compile(
    r"(\brange\s+group\s+['\"][^'\"]+['\"]|"
    r"\bslot\s+['\"][^'\"]+['\"]|"
    r"^\s*model\s+solve\s+fluid\s+cycles\s+\d+\s*$|"
    r"^\s*zone\s+gridpoint\s+fix\s+velocity-[xyz]\s+range\s+position-[xyz]\b)",
    re.IGNORECASE,
)


def _extract_contrast_candidate_cmds(forbidden_cmds: list[str]) -> list[str]:
    """Strategy B: filter generic/case-specific literals and generalize unphysical parameter bugs."""
    generalized_high_signal: list[str] = []
    other_cmds: list[str] = []
    seen: set[str] = set()
    for raw_cmd in forbidden_cmds:
        c = str(raw_cmd or "").strip()
        if not c:
            continue
        if c.lower() in _GENERIC_CMD_ALLOWLIST:
            continue
        m_biot = re.match(r"^(zone\s+gridpoint\s+initialize\s+biot\s+([0-9.eE+-]+))(?:\s+range\b.*)?$", c, re.I)
        if m_biot:
            try:
                if float(m_biot.group(2)) > 1.0:
                    gen = m_biot.group(1)
                    if gen not in seen:
                        seen.add(gen)
                        generalized_high_signal.append(gen)
                    continue
            except ValueError:
                pass
        if _CASE_SPECIFIC_CMD_RE.search(c):
            continue
        if c not in seen:
            seen.add(c)
            other_cmds.append(c)
    return (generalized_high_signal + other_cmds)[:8]


def _load_raw_policy_doc(pp: Path) -> dict[str, Any]:
    if not pp.is_file():
        return {}
    try:
        old = json.loads(pp.read_text(encoding="utf-8"))
        if isinstance(old, dict):
            return dict(old)
    except Exception:
        pass
    return {}


def save_auto_rules(
    rules: list[dict[str, Any]],
    *,
    rules_path: Path | None = None,
    policy_path: Path | None = None,
) -> bool:
    rp = rules_path or DEFAULT_AUTO_RULES_PATH
    pp = policy_path or DEFAULT_RSI_POLICY_PATH
    ok_rules = _atomic_write_json(rp, {"schema_version": "1.0", "updated_at": time.time(), "rules": rules})
    existing_pol = _load_raw_policy_doc(pp)
    for r in rules:
        rid = str(r.get("rule_id") or "")
        st = str(r.get("stage") or "dryrun").lower()
        if not rid:
            continue
        if st in ("dryrun", "warn", "deny"):
            existing_pol[rid] = st
        elif st == "held":
            cur_val = str(existing_pol.get(rid) or "").lower()
            if cur_val not in ("dryrun", "warn", "deny"):
                existing_pol[rid] = "held"
    ok_pol = _atomic_write_json(pp, existing_pol)
    return ok_rules and ok_pol


def _verify_holdout_details(
    pattern: str,
    products: list[str],
    holdout_scripts: list[tuple[str, str, str]] | None = None,
) -> tuple[bool, float, list[str]]:
    try:
        pat = re.compile(pattern, re.IGNORECASE)
    except re.error:
        return False, 1.0, ["invalid_regex"]
    samples = list(_CANONICAL_HOLDOUT) + list(holdout_scripts or [])
    if not samples:
        return True, 0.0, []
    checked = 0
    hits = 0
    matched: list[str] = []
    for idx, (prod, lang, txt) in enumerate(samples):
        if products and prod not in products:
            continue
        checked += 1
        m = pat.search(txt)
        if m:
            hits += 1
            matched.append(f"{prod}:{lang}#{idx}:{m.group(0)[:60]}")
    if checked == 0:
        return True, 0.0, []
    fp_rate = hits / float(checked)
    return hits == 0, round(fp_rate, 4), matched[:5]


def verify_zero_holdout_false_positives(
    pattern: str,
    products: list[str],
    holdout_scripts: list[tuple[str, str, str]] | None = None,
) -> tuple[bool, float]:
    """Verify pattern hits 0% of canonical + caller-provided valid holdout scripts."""
    ok_fp, fp_rate, _ = _verify_holdout_details(pattern, products, holdout_scripts)
    return ok_fp, fp_rate


def _scan_recent_case_clusters(cases_root: Path | None, db_path: Path | None = None) -> dict[str, int]:
    """Scan recent 3 real cases' solver logs + DurableLedger failed job logs for cluster recurrence."""
    if not cases_root or not cases_root.is_dir():
        return {}
    from itasca_geolab.code.failure_cluster_ledger import FAILURE_SIGNATURES

    real_dirs: list[tuple[float, Path]] = []
    for d in cases_root.iterdir():
        if not d.is_dir() or d.name.startswith(("_", ".")) or _is_test_token(d.name):
            continue
        sp = d / "outputs" / "results_summary.json"
        mt = sp.stat().st_mtime if sp.is_file() else d.stat().st_mtime
        real_dirs.append((mt, d))
    real_dirs.sort(key=lambda x: -x[0])
    recent3 = [d for _, d in real_dirs[:3]]
    counts: dict[str, int] = {}
    for cdir in recent3:
        texts: list[str] = []
        for pat in ("outputs/sim/**/*.log", "outputs/**/*.log", "logs/**/*.log", "*.log"):
            for lp in cdir.glob(pat):
                if lp.is_file():
                    try:
                        texts.append(lp.read_text(encoding="utf-8", errors="replace")[-32768:])
                    except OSError:
                        pass
        va = cdir / "evidence" / "verifier-audit.md"
        if va.is_file():
            try:
                bf_lines = [ln for ln in va.read_text(encoding="utf-8", errors="replace").splitlines() if "BLOCKING FAIL" in ln]
                if bf_lines:
                    texts.append("\n".join(bf_lines))
            except OSError:
                pass
        blob = "\n".join(texts)
        for sig, rx, _ in FAILURE_SIGNATURES:
            if rx.search(blob):
                counts[sig] = counts.get(sig, 0) + 1
    if db_path and db_path.is_file():
        try:
            con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=5.0)
            try:
                con.execute("PRAGMA busy_timeout=5000")
                rows = con.execute(
                    "SELECT DISTINCT case_id, log_path FROM jobs WHERE status IN ('FAILED', 'CRASHED') AND log_path IS NOT NULL ORDER BY created_at DESC LIMIT 24"
                ).fetchall()
            finally:
                con.close()
            by_case_hits: dict[str, set[str]] = {}
            for cid, lp_str in rows:
                cid_s = str(cid or "").strip()
                if _is_test_token(cid_s):
                    continue
                lp = Path(str(lp_str))
                if not lp.is_file():
                    continue
                try:
                    txt = lp.read_text(encoding="utf-8", errors="replace")[-32768:]
                except OSError:
                    continue
                bucket = cid_s or lp.parent.name
                for sig, rx, _ in FAILURE_SIGNATURES:
                    if rx.search(txt):
                        by_case_hits.setdefault(bucket, set()).add(sig)
            for sigs in by_case_hits.values():
                for sig in sigs:
                    counts[sig] = counts.get(sig, 0) + 1
        except Exception:
            pass
    return counts


def _parse_ts_epoch(ts_str: str) -> float:
    if not ts_str:
        return 0.0
    try:
        return datetime.fromisoformat(ts_str).timestamp()
    except Exception:
        return 0.0


def run_cycle(
    *,
    closeout_case_id: str | None = None,
    closeout_verdict: str | None = None,
    closeout_trace_id: str | None = None,
    runtime_dir: Path | str | None = None,
    rules_path: Path | None = None,
    policy_path: Path | None = None,
    decision_log_path: Path | None = None,
    db_path: Path | None = None,
    cases_root: Path | None = None,
    parity_bricks_root: Path | None = None,
    holdout_scripts: list[tuple[str, str, str]] | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Run one automatic Wave 4 RSI promotion/demotion cycle and persist JSON state."""
    from .decision_log import DEFAULT_DECISION_LOG_PATH, RULE_TO_CLUSTER_SIG
    from .rsi_signal_extract import EXTRA_AUTO_RULE_TEMPLATES, scan_failure_cluster_ledger

    now = float(now_ts if now_ts is not None else time.time())
    rdir = Path(runtime_dir) if runtime_dir is not None else None
    rp = rules_path or ((rdir / "rsi_rules_auto.json") if rdir else DEFAULT_AUTO_RULES_PATH)
    pp = policy_path or ((rdir / "rsi_policy.json") if rdir else DEFAULT_RSI_POLICY_PATH)
    dlog_p = decision_log_path or ((rdir / "decision_logs.jsonl") if rdir else DEFAULT_DECISION_LOG_PATH)
    if db_path is None and rdir is not None and (rdir / "v2-workflow.sqlite3").is_file():
        db_path = rdir / "v2-workflow.sqlite3"
    ledger_p = (rdir / "failure_cluster_ledger.jsonl") if rdir else (rp.parent / "failure_cluster_ledger.jsonl")
    rules = load_auto_rules(rp)
    by_id = {str(r["rule_id"]): r for r in rules}

    # 1. Load jobs (trace_id, operation) -> (status, case_id, is_admission_rejected) without cross-op overwrite
    trace_job: dict[str, tuple[str, str, bool]] = {}
    trace_job_by_op: dict[tuple[str, str], tuple[str, str, bool]] = {}
    if db_path and db_path.is_file():
        try:
            con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=5.0)
            try:
                con.execute("PRAGMA busy_timeout=5000")
                cols = {r[1] for r in con.execute("PRAGMA table_info(jobs)")}
                cid_col = "case_id" if "case_id" in cols else "idempotency_key"
                err_col = "error_json" if "error_json" in cols else "''"
                op_col = "operation" if "operation" in cols else "'solve'"
                ord_col = "updated_at" if "updated_at" in cols else ("created_at" if "created_at" in cols else "rowid")
                for tr, st, cid, err_raw, op_raw in con.execute(
                    f"SELECT trace_id, status, {cid_col}, {err_col}, {op_col} FROM jobs WHERE trace_id != '' ORDER BY {ord_col} ASC"
                ):
                    is_adm_rej = False
                    if err_raw:
                        try:
                            ed = json.loads(str(err_raw))
                            if isinstance(ed, dict) and str(ed.get("code") or "") == "ADMISSION_REJECTED":
                                is_adm_rej = True
                        except Exception:
                            pass
                    tr_s = str(tr)
                    op_s = str(op_raw or "solve").strip().lower() or "solve"
                    val = (str(st or "").upper(), str(cid or ""), is_adm_rej)
                    trace_job_by_op[(tr_s, op_s)] = val
                    if op_s == "solve" or tr_s not in trace_job:
                        trace_job[tr_s] = val
            finally:
                con.close()
        except Exception:
            pass

    raw_policy_doc = _load_raw_policy_doc(pp)
    approved_held_map: dict[str, str] = {}
    if isinstance(raw_policy_doc.get("approved_held"), dict):
        for k, v in raw_policy_doc["approved_held"].items():
            lv = str(v or "").lower()
            if lv in ("dryrun", "warn"):
                approved_held_map[str(k)] = lv
    for k, v in raw_policy_doc.items():
        if k == "approved_held" or not isinstance(v, str):
            continue
        lv = v.lower()
        if lv in ("dryrun", "warn"):
            approved_held_map.setdefault(str(k), lv)

    # 2. Load decision_logs.jsonl
    dec_rows: list[dict[str, Any]] = []
    if dlog_p.is_file():
        for ln in dlog_p.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            try:
                row = json.loads(ln)
                if isinstance(row, dict):
                    dec_rows.append(row)
            except Exception:
                continue

    created_dryrun: list[str] = []
    promoted: list[dict[str, str]] = []
    demoted: list[dict[str, str]] = []
    rejected_candidates: list[dict[str, Any]] = []

    # 3. CLUSTERED -> dryrun from recent 3 real cases + failed DurableLedger logs
    covered_sigs = {s.upper() for s in RULE_TO_CLUSTER_SIG.values()} | {str(r.get("cluster_sig") or "").upper() for r in rules}
    rec_counts = _scan_recent_case_clusters(cases_root, db_path=db_path)
    led_counts, led_cases = scan_failure_cluster_ledger(ledger_p, is_test_fn=_is_test_token)
    for lsig, lcnt in led_counts.items():
        rec_counts[lsig] = max(rec_counts.get(lsig, 0), lcnt)
    all_templates = {**SIGNATURE_TO_AUTO_RULE, **EXTRA_AUTO_RULE_TEMPLATES}
    for sig, cnt in rec_counts.items():
        if cnt >= 2 and sig.upper() not in covered_sigs and sig in all_templates:
            tmpl = all_templates[sig]
            ok_fp, _ = verify_zero_holdout_false_positives(tmpl["pattern"], tmpl["products"], holdout_scripts)
            if ok_fp:
                entry = {
                    "rule_id": tmpl["rule_id"],
                    "cluster_sig": sig,
                    "pattern": tmpl["pattern"],
                    "products": list(tmpl["products"]),
                    "severity": "WARNING",
                    "stage": "dryrun",
                    "message": tmpl["message"],
                    "remediation": tmpl["remediation"],
                    "created_at": now,
                    "updated_at": now,
                    "cooldown_until": None,
                    "metrics": {"submit_hits": 0, "distinct_traces": [], "distinct_cases": led_cases.get(sig, []), "formal_evals": 0, "warn_hits": 0, "fail_correlated_hits": 0, "bypass_pass_streak": 0, "last_bypass_at": None},
                }
                rules.append(entry)
                by_id[entry["rule_id"]] = entry
                created_dryrun.append(entry["rule_id"])

    # 3b. Register HELD contrastive candidate rules from parity-bricks/contrast/CONTRAST-*.json
    pb_contrast_dir = (Path(parity_bricks_root) / "contrast") if parity_bricks_root else None
    if pb_contrast_dir and pb_contrast_dir.is_dir():
        parsed_contrasts: list[tuple[Path, dict[str, Any], dict[str, Any], str, list[str], str, list[str], str]] = []
        pattern_cases: dict[tuple[str, tuple[str, ...]], set[str]] = {}
        for cf in sorted(pb_contrast_dir.glob("CONTRAST-*.json")):
            try:
                cdoc = json.loads(cf.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            cand = cdoc.get("candidate_rsi_rule") if isinstance(cdoc, dict) else None
            if not isinstance(cand, dict):
                continue
            crid = str(cand.get("rule_id") or "").strip()
            forb_raw = [str(c).strip() for c in (cand.get("forbidden_cmds") or []) if str(c).strip()]
            if not crid or not forb_raw:
                continue
            prods = [str(p) for p in (cand.get("products") or ["flac3d"])]
            filtered_cmds = _extract_contrast_candidate_cmds(forb_raw)
            src_case = str(cdoc.get("case_id") or "").strip()
            if not filtered_cmds:
                if crid not in by_id:
                    rejected_candidates.append({
                        "rule_id": crid,
                        "source_contrast_id": str(cdoc.get("contrast_id") or cf.stem),
                        "case_id": src_case,
                        "pattern": "",
                        "reason": "only_generic_or_case_specific_cmds",
                        "fp_rate": 0.0,
                        "matched_samples": [],
                    })
                continue
            pat = "|".join(re.escape(c) for c in filtered_cmds)
            pkey = (pat, tuple(sorted(prods)))
            if src_case and not _is_test_token(src_case):
                pattern_cases.setdefault(pkey, set()).add(src_case)
            parsed_contrasts.append((cf, cdoc, cand, crid, filtered_cmds, pat, prods, src_case))

        # Refresh source_cases on existing contrastive rules if new cross-case bricks appeared
        for existing_r in rules:
            epkey = (str(existing_r.get("pattern") or ""), tuple(sorted(str(p) for p in (existing_r.get("products") or []))))
            if epkey in pattern_cases:
                merged_sc = set(existing_r.get("source_cases") or []) | pattern_cases[epkey]
                existing_r["source_cases"] = sorted(merged_sc)

        for cf, cdoc, cand, crid, filtered_cmds, pat, prods, src_case in parsed_contrasts:
            if crid in by_id:
                continue
            ok_fp, fp_rate, matched_samples = _verify_holdout_details(pat, prods, holdout_scripts)
            if not ok_fp:
                rejected_candidates.append({
                    "rule_id": crid,
                    "source_contrast_id": str(cdoc.get("contrast_id") or cf.stem),
                    "case_id": src_case,
                    "pattern": pat,
                    "reason": "holdout_false_positive",
                    "fp_rate": fp_rate,
                    "matched_samples": matched_samples,
                })
                continue
            pkey = (pat, tuple(sorted(prods)))
            src_cases_list = sorted(pattern_cases.get(pkey, {src_case} if src_case and not _is_test_token(src_case) else set()))
            centry = {
                "rule_id": crid,
                "cluster_sig": f"CONTRAST:{cdoc.get('contrast_id', cf.stem)}",
                "pattern": pat,
                "products": prods,
                "severity": "WARNING",
                "stage": "held",
                "admission_state": "HELD",
                "source_contrast_id": str(cdoc.get("contrast_id") or cf.stem),
                "source_cases": src_cases_list,
                "message": f"Contrastive trial delta rule from {src_case}: avoid {filtered_cmds[0]}",
                "remediation": f"Prefer {cand.get('recommended_cmds') or ['canonical Silver recipe']}",
                "created_at": now,
                "updated_at": now,
                "cooldown_until": None,
                "metrics": {
                    "submit_hits": 0, "distinct_traces": [], "distinct_cases": [],
                    "formal_evals": 0, "warn_hits": 0, "fail_correlated_hits": 0,
                    "bypass_pass_streak": 0, "last_bypass_at": None,
                },
            }
            rules.append(centry)
            by_id[crid] = centry
            created_dryrun.append(crid)

    # 4. Compute formal metrics per auto rule & evaluate state transitions
    formal_rows = [
        dr for dr in dec_rows
        if str(dr.get("source") or "").startswith("submit")
        and not _is_test_token(str(dr.get("trace_id") or ""))
        and not _is_test_token(trace_job.get(str(dr.get("trace_id") or ""), ("", ""))[1])
    ]
    formal_eval_traces = {str(dr.get("trace_id") or "") for dr in formal_rows if dr.get("trace_id")}

    for r in rules:
        rid = str(r["rule_id"])
        st = str(r.get("stage") or "dryrun").lower()
        cd_until = r.get("cooldown_until")
        in_cooldown = isinstance(cd_until, (int, float)) and now < float(cd_until)
        created_at = float(r.get("created_at") or 0.0)
        demoted_at = float(r.get("demoted_at") or 0.0)
        since_ts = max(created_at - 1.0, demoted_at)

        hits = [dr for dr in formal_rows if dr.get("rule_id") == rid and _parse_ts_epoch(str(dr.get("ts") or "")) >= since_ts]
        hit_traces = sorted({str(h.get("trace_id") or "") for h in hits if h.get("trace_id")})
        hit_cases = sorted({
            cid for h in hits
            for cid in [str(h.get("case_id") or trace_job.get(str(h.get("trace_id") or ""), ("", "", False))[1] or "")]
            if cid and not _is_test_token(cid)
        })
        warn_hits = [h for h in hits if str(h.get("verdict") or "").upper() in ("WARN", "DENY")]
        eval_pool = warn_hits if warn_hits else hits
        fail_hits = 0
        outcome_cnt = 0
        for h in eval_pool:
            tr = str(h.get("trace_id") or "")
            src_s = str(h.get("source") or "").strip().lower()
            target_op = src_s.split(":", 1)[1] if ":" in src_s else "solve"
            jst, jcid, is_adm_rej = trace_job_by_op.get((tr, target_op)) or trace_job.get(tr, ("", "", False))
            if is_adm_rej:
                continue
            is_close_fail = bool(closeout_case_id and closeout_verdict == "FAIL" and (tr == closeout_trace_id or (jcid and jcid == closeout_case_id)))
            if jst in ("FAILED", "CRASHED") or is_close_fail:
                fail_hits += 1
                outcome_cnt += 1
            elif jst == "SUCCEEDED" or (closeout_case_id and closeout_verdict == "PASS" and tr == closeout_trace_id):
                outcome_cnt += 1
        denom = outcome_cnt if outcome_cnt > 0 else len(eval_pool)
        fail_ratio = (fail_hits / float(denom)) if denom > 0 else 0.0

        bypass_rows = [dr for dr in formal_rows if dr.get("rule_id") == rid and str(dr.get("verdict") or "").upper() == "BYPASS"]
        last_bypass_at = max((_parse_ts_epoch(str(b.get("ts") or "")) for b in bypass_rows), default=None)

        metrics = r.setdefault("metrics", {})
        metrics["submit_hits"] = len(hits)
        metrics["distinct_traces"] = hit_traces
        metrics["distinct_cases"] = hit_cases
        metrics["formal_evals"] = len(formal_eval_traces)
        metrics["fail_correlated_hits"] = fail_hits
        metrics["fail_ratio"] = round(fail_ratio, 3)
        if last_bypass_at is not None:
            metrics["last_bypass_at"] = last_bypass_at

        # Reverse circuit-breaker tracking on closeout PASS after bypass (deduped by case_id:trace_id)
        if closeout_verdict == "PASS" and closeout_case_id and not _is_test_token(closeout_case_id):
            trace_bypassed = any(
                b.get("rule_id") == rid and (b.get("trace_id") == closeout_trace_id or trace_job.get(str(b.get("trace_id") or ""), ("", ""))[1] == closeout_case_id)
                for b in bypass_rows
            )
            seen_keys = list(metrics.get("bypass_pass_keys") or [])
            pass_key = f"{closeout_case_id}:{closeout_trace_id or 'no_trace'}"
            if trace_bypassed and (not closeout_trace_id or trace_job.get(closeout_trace_id, ("SUCCEEDED", ""))[0] in ("", "SUCCEEDED")):
                if pass_key not in seen_keys:
                    metrics["bypass_pass_streak"] = int(metrics.get("bypass_pass_streak") or 0) + 1
                    seen_keys.append(pass_key)
                    metrics["bypass_pass_keys"] = seen_keys[-20:]
            elif any(h.get("trace_id") == closeout_trace_id for h in hits):
                metrics["bypass_pass_streak"] = 0
                metrics["bypass_pass_keys"] = []

        def _sync_admission_state(rule_obj: dict[str, Any]) -> None:
            cd = rule_obj.get("cooldown_until")
            if isinstance(cd, (int, float)) and now < float(cd):
                rule_obj["admission_state"] = "DEMOTED"
                return
            st_cur = str(rule_obj.get("stage") or "held").lower()
            rule_obj["admission_state"] = {"held": "HELD", "dryrun": "HELD", "warn": "WATCH", "deny": "PROMOTED"}.get(st_cur, "HELD")

        # State transitions
        if st == "deny" and int(metrics.get("bypass_pass_streak") or 0) >= 2:
            r["stage"] = "warn"
            r["demoted_at"] = now
            r["cooldown_until"] = now + 14 * 86400.0
            r["updated_at"] = now
            metrics["bypass_pass_streak"] = 0
            metrics["bypass_pass_keys"] = []
            _sync_admission_state(r)
            demoted.append({"rule_id": rid, "from": "deny", "to": "warn", "reason": "2x_bypass_succeeded_closeout_pass"})
            continue

        if in_cooldown:
            _sync_admission_state(r)
            continue

        if st == "held":
            approved_target = approved_held_map.get(rid)
            distinct_src_cases = [str(c) for c in (r.get("source_cases") or []) if c and not _is_test_token(str(c))]
            if approved_target in ("dryrun", "warn"):
                ok_fp, _ = verify_zero_holdout_false_positives(str(r.get("pattern") or ""), list(r.get("products") or []), holdout_scripts)
                if ok_fp:
                    r["stage"] = approved_target
                    r["admission_state"] = "WATCH" if approved_target == "warn" else "HELD"
                    r["updated_at"] = now
                    promoted.append({"rule_id": rid, "from": "held", "to": approved_target, "reason": "policy_approved_held"})
            elif len(set(distinct_src_cases)) >= 2:
                ok_fp, _ = verify_zero_holdout_false_positives(str(r.get("pattern") or ""), list(r.get("products") or []), holdout_scripts)
                if ok_fp:
                    r["stage"] = "dryrun"
                    r["admission_state"] = "HELD"
                    r["updated_at"] = now
                    promoted.append({"rule_id": rid, "from": "held", "to": "dryrun", "reason": "contrast_reproduced_ge2_cases"})
        elif st == "dryrun":
            if len(hits) >= 3 and len(hit_traces) >= 2 and len(formal_eval_traces) >= 5:
                ok_fp, _ = verify_zero_holdout_false_positives(str(r.get("pattern") or ""), list(r.get("products") or []), holdout_scripts)
                if ok_fp:
                    r["stage"] = "warn"
                    r["updated_at"] = now
                    promoted.append({"rule_id": rid, "from": "dryrun", "to": "warn"})
        elif st == "warn":
            no_recent_bypass = last_bypass_at is None or (now - last_bypass_at) > 7 * 86400.0
            if len(warn_hits) >= 5 and len(hit_cases) >= 2 and fail_ratio >= 0.60 and no_recent_bypass:
                ok_fp, _ = verify_zero_holdout_false_positives(str(r.get("pattern") or ""), list(r.get("products") or []), holdout_scripts)
                if ok_fp:
                    r["stage"] = "deny"
                    r["updated_at"] = now
                    promoted.append({"rule_id": rid, "from": "warn", "to": "deny"})
        _sync_admission_state(r)

    saved = save_auto_rules(rules, rules_path=rp, policy_path=pp)
    return {
        "saved": saved,
        "created_dryrun": created_dryrun,
        "promoted": promoted,
        "demoted": demoted,
        "rejected_candidates": rejected_candidates,
        "active_auto_rules": [{"rule_id": r["rule_id"], "stage": r["stage"], "admission_state": ("DEMOTED" if (isinstance(r.get("cooldown_until"), (int, float)) and now < float(r["cooldown_until"])) else {"held": "HELD", "dryrun": "HELD", "warn": "WATCH", "deny": "PROMOTED"}.get(str(r.get("stage") or "").lower(), "HELD"))} for r in rules],
    }
