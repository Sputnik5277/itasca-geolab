"""Structured 5-class RSI failure signal extraction, ledger clustering & KnowledgePort recall (<=220L)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

EXTRA_FAILURE_SIGNATURES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "GUI_RENDER_SKIPPED_OR_FAILED",
        re.compile(r"GUI_RENDER_SKIPPED_OR_FAILED|gui_render_blocked_missing_sav|missing\s+output_cas_sha|gui_sidecar.*failed", re.I),
        "Scan local .sav/.p3sav/.f3sav across conditions in plot_render_bridge and raise explicit error when absent.",
    ),
    (
        "POSTPEAK_BRITTLE_SNAP",
        re.compile(r"POSTPEAK_BRITTLE_SNAP|brittle\s+snap|delta_u_post\s*/\s*u_pk\s*<|0\.70.*cut", re.I),
        "Use Track B two-stage halt (0.70 model save checkpoint + continue to 0.30 residual) and loading strips.",
    ),
    (
        "AE_M0_CLAMPED_ZERO",
        re.compile(r"AE_M0_CLAMPED_ZERO|max\s*M_?0\s*=\s*0(?:\.0)?\b|1e-4\s*clamp", re.I),
        "Remove 1e-4 M0 clamp in ae_3d_bubble_plot, use adaptive 1e-18 floor and scientific-notation M0 labels.",
    ),
    (
        "CRACK_METRIC_DIVERGENCE",
        re.compile(r"CRACK_METRIC_DIVERGENCE|tpl-?05.*std-?01.*crack|crack_total.*mismatch", re.I),
        "Align TPL-05 and STD-01 terminal crack counts to canonical metrics.crack_total / cracks_dfn.csv.",
    ),
    (
        "FISH_VAR_NOT_FOUND",
        re.compile(r"FISH_VAR_NOT_FOUND|FISH\s+variable\s+not\s+found|PFC9_PY_FISH_GET_UNDECLARED", re.I),
        "Declare every FISH variable read by it.fish.get(...) via `global`/`fish define` before export (Rule #85).",
    ),
    (
        "EXPECTED_SAV_MISSING",
        re.compile(r"""EXPECTED_SAV_MISSING|expected_sav[_a-z]*\s*['"]?[^'"\n]*missing|PFC9_EXPECTED_SAV_MISMATCH|output_cas_sha\s*=\s*(?:null|none)""", re.I),
        "Ensure script `model save` writes expected_sav_name in the worker cwd or use itasca_pipeline(stage='save_final_sav') (Rule #84).",
    ),
    (
        "PYTHON_SYNTAX_OR_INDENT_ERROR",
        re.compile(r"IndentationError|SyntaxError:|expected an indented block", re.I),
        "[gate:preflight_py_compile] Run py_compile / check_referenced_py_syntax before submit; do not route to .p3dat regex.",
    ),
    (
        "PLAYWRIGHT_VIEWPORT_MISSING",
        re.compile(r"""playwright_missing_viewport|Executable doesn't exist.*chromium|No module named ['"]playwright['"]""", re.I),
        "[gate:env_playwright_probe] Install playwright+chromium in simulation .venv and run headless viewport probe.",
    ),
    (
        "SAV_CAS_EXT_MISMATCH",
        re.compile(r"CAS blob not found:.*\.sav\b|sav_cas_ext_mismatch", re.I),
        "[gate:cas_ext_fallback] Use ContentAddressableStore._SAV_FALLBACK_EXTS (.p3sav/.f3sav/.3dsav) resolution.",
    ),
)

EXTRA_AUTO_RULE_TEMPLATES: dict[str, dict[str, Any]] = {
    "GUI_RENDER_SKIPPED_OR_FAILED": {
        "rule_id": "AUTO_RSI_GUI_RENDER_SKIPPED",
        "pattern": r"chain_gui_renders\s*=\s*False|skip_gui_render\s*=\s*True",
        "products": ["pfc3d", "pfc2d", "flac3d", "flac2d", "3dec"],
        "message": "Silently disabling GUI render violates the mandatory 3D GUI render invariant.",
        "remediation": "Keep chain_gui_renders=True and ensure .sav/.p3sav is mirrored or ingested into CAS.",
    },
    "POSTPEAK_BRITTLE_SNAP": {
        "rule_id": "AUTO_RSI_POSTPEAK_BRITTLE_SNAP",
        "pattern": r"s5_ax_force_n\s*<=\s*\(?\s*0\.70?\s*\*\s*s5_peak_force_n\)?\s*\n\s*_s5_load_halt\s*=\s*1",
        "products": ["pfc3d", "pfc2d"],
        "message": "Hard-stopping at 0.70 peak without checkpoint continuation truncates post-peak ductility.",
        "remediation": "Use Track B two-stage halt: save at 0.70 peak and continue to 0.30 residual.",
    },
    "AE_M0_CLAMPED_ZERO": {
        "rule_id": "AUTO_RSI_AE_M0_CLAMPED_ZERO",
        "pattern": r"np\.maximum\s*\(\s*m0\s*,\s*1e-4\s*\)|max\s*\([^,\n]+,\s*1e-4\s*\)",
        "products": ["pfc3d", "pfc2d"],
        "message": "Hard-clamping seismic moment M0 at 1e-4 collapses micro-scale lab AE colorbars to zero.",
        "remediation": "Use adaptive floor 1e-18 and quantile log10 scaling in ae_3d_bubble_plot.py.",
    },
    "CRACK_METRIC_DIVERGENCE": {
        "rule_id": "AUTO_RSI_CRACK_METRIC_DIVERGENCE",
        "pattern": r"crack_total\s*=\s*ss\[[\"']crack_total[\"']\]\[-1\](?!.*metrics)",
        "products": ["pfc3d", "pfc2d", "flac3d"],
        "message": "Using unsynchronized sampled stress_strain crack_total diverges from final cracks_dfn count.",
        "remediation": "Reconcile terminal crack_total against metrics.json / cracks_dfn.csv.",
    },
    "FISH_VAR_NOT_FOUND": {
        "rule_id": "AUTO_RSI_FISH_VAR_NOT_FOUND",
        "pattern": r"""(?:it|itasca)\.fish\.get\(\s*['"]s5_ckpt_saved['"]\s*\)""",
        "products": ["pfc3d", "pfc2d", "flac3d"],
        "message": "Calling it.fish.get() on an undeclared FISH variable crashes with exit 66 ValueError.",
        "remediation": "Declare the FISH global before export or guard with try/except (Rule #85).",
    },
    "EXPECTED_SAV_MISSING": {
        "rule_id": "AUTO_RSI_EXPECTED_SAV_MISSING",
        "pattern": r"""model\s+save\s+['"][A-Za-z]:[/\\]""",
        "products": ["pfc3d", "pfc2d", "flac3d", "3dec"],
        "message": "Saving only to an external absolute path leaves expected_sav_name missing in worker cwd.",
        "remediation": "Save expected_sav_name in worker cwd or call itasca_pipeline(stage='save_final_sav') (Rule #84).",
    },
}

_ERR_LINE_RE = re.compile(
    r"(\*\*\*\s+(?!\*?\s*Logging)|[A-Za-z]+Error:|Exception:|Traceback|BLOCKED|TAMPERED|FAILED:|CRITICAL)",
    re.I,
)


def extract_rich_error_from_log(fallback_text: str, log_path: str | Path | None = None) -> str:
    """Upgrade bare 'FAILED'/'CRASHED' strings by reading the real diagnostic tail from log_path."""
    base = str(fallback_text or "").strip()
    if base and base.upper() not in ("FAILED", "CRASHED", "ERROR", "CANCELLED"):
        return base
    if not log_path:
        return base or "FAILED"
    lp = Path(log_path)
    if not lp.is_file():
        return base or "FAILED"
    try:
        tail = lp.read_text(encoding="utf-8", errors="replace")[-2400:]
    except Exception:
        return base or "FAILED"
    lines = [ln.strip() for ln in tail.splitlines() if ln.strip()]
    for ln in reversed(lines):
        if _ERR_LINE_RE.search(ln):
            return ln[:240]
    return (" | ".join(lines[-3:]))[:240] if lines else (base or "FAILED")


def detect_postpeak_brittle_snap(
    u_peak: float,
    u_end: float,
    *,
    min_post_ratio: float = 0.05,
) -> dict[str, Any]:
    """Detect premature post-peak brittle snap when (u_end - u_peak) / u_peak < min_post_ratio."""
    up = float(u_peak)
    ue = float(u_end)
    ratio = ((ue - up) / up) if up > 0 else 0.0
    is_snap = up > 0 and ratio < float(min_post_ratio)
    return {
        "u_peak": up,
        "u_end": ue,
        "post_peak_ratio": round(ratio, 6),
        "threshold": float(min_post_ratio),
        "is_brittle_snap": is_snap,
        "signal_code": "POSTPEAK_BRITTLE_SNAP" if is_snap else None,
    }


def classify_failure_signals(text: str) -> list[str]:
    """Match text against core + extended RSI failure signatures deterministically."""
    from itasca_geolab.code.failure_cluster_ledger import FAILURE_SIGNATURES

    raw = str(text or "")
    if not raw.strip():
        return []
    hits: set[str] = set()
    for sig, pat, _ in (*FAILURE_SIGNATURES, *EXTRA_FAILURE_SIGNATURES):
        if pat.search(raw):
            hits.add(sig)
    return sorted(hits)


def scan_failure_cluster_ledger(
    ledger_path: Path,
    *,
    is_test_fn: Callable[[str], bool],
) -> tuple[dict[str, int], dict[str, list[str]]]:
    """Return (sig -> distinct_formal_case_count, sig -> distinct_case_ids) from failure_cluster_ledger.jsonl."""
    if not ledger_path.is_file():
        return {}, {}
    sig_cases: dict[str, set[str]] = {}
    for ln in ledger_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not ln.strip():
            continue
        try:
            row = json.loads(ln)
        except Exception:
            continue
        if not isinstance(row, dict):
            continue
        cid = str(row.get("case_id") or "").strip()
        if not cid or is_test_fn(cid):
            continue
        sigs = list(row.get("signals") or [])
        if not sigs:
            blob = f"{row.get('headline', '')}\n{row.get('error_tail', '')}"
            sigs = classify_failure_signals(blob)
        for s in sigs:
            sig_cases.setdefault(str(s), set()).add(cid)
    return {k: len(v) for k, v in sig_cases.items()}, {k: sorted(v) for k, v in sig_cases.items()}


def recall_rsi_knowledge(
    runtime_dir: Path | None,
    query: str,
    product: str | None = None,
    *,
    limit: int = 6,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Recall active/warn/dryrun auto-RSI rules and matching failure_cluster_ledger hits for KnowledgePort."""
    if runtime_dir is None:
        return [], []
    rdir = Path(runtime_dir)
    prod_low = (product or "").strip().lower()
    toks = [t for t in re.split(r"[^a-z0-9_]+", (query or "").lower()) if len(t) >= 2]

    def _score(blob: str) -> int:
        if not toks:
            return 1
        bl = blob.lower()
        return sum(1 for t in toks if t in bl)

    rsi_hits: list[tuple[int, dict[str, Any]]] = []
    rp = rdir / "rsi_rules_auto.json"
    if rp.is_file():
        try:
            doc = json.loads(rp.read_text(encoding="utf-8", errors="replace"))
            for r in doc.get("rules") or []:
                if not isinstance(r, dict):
                    continue
                prods = [str(p).lower() for p in (r.get("products") or [])]
                if prod_low and prods and prod_low not in prods:
                    continue
                sc = _score(json.dumps(r, ensure_ascii=False))
                if sc > 0:
                    stage_bonus = {"deny": 4, "warn": 3, "dryrun": 2, "held": 1}.get(str(r.get("stage") or "").lower(), 0)
                    rsi_hits.append((sc * 10 + stage_bonus, {
                        "rule_id": r.get("rule_id"),
                        "cluster_sig": r.get("cluster_sig"),
                        "stage": r.get("stage"),
                        "message": r.get("message"),
                        "remediation": r.get("remediation"),
                    }))
        except Exception:
            pass
    rsi_hits.sort(key=lambda x: x[0], reverse=True)

    cluster_hits: list[tuple[int, dict[str, Any]]] = []
    lp = rdir / "failure_cluster_ledger.jsonl"
    if lp.is_file():
        seen_sig: set[str] = set()
        for ln in reversed(lp.read_text(encoding="utf-8", errors="replace").splitlines()):
            if not ln.strip():
                continue
            try:
                row = json.loads(ln)
            except Exception:
                continue
            if prod_low and str(row.get("product") or "").lower() not in ("", prod_low):
                continue
            blob = f"{row.get('case_id','')} {row.get('headline','')} {row.get('error_tail','')} {' '.join(row.get('signals') or [])}"
            sc = _score(blob)
            if sc > 0:
                key = f"{row.get('case_id')}:{row.get('headline','')[:60]}"
                if key in seen_sig:
                    continue
                seen_sig.add(key)
                cluster_hits.append((sc, {
                    "case_id": row.get("case_id"),
                    "product": row.get("product"),
                    "source": row.get("source"),
                    "signals": row.get("signals") or classify_failure_signals(blob),
                    "headline": row.get("headline"),
                }))
    cluster_hits.sort(key=lambda x: x[0], reverse=True)
    return [x[1] for x in rsi_hits[:limit]], [x[1] for x in cluster_hits[:limit]]
