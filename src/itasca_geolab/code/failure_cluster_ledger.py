"""Trace-to-Eval failure signature clustering ledger for Itasca Self-Optimizing Harness (<=220L)."""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

FAILURE_SIGNATURES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "FISH_VAR_NOT_FOUND",
        re.compile(r"FISH_VAR_NOT_FOUND|FISH\s+variable\s+not\s+found|PFC9_PY_FISH_GET_UNDECLARED", re.I),
        "Declare every FISH variable read by it.fish.get(...) before export (Rule #85).",
    ),
    (
        "EXPECTED_SAV_MISSING",
        re.compile(r"""EXPECTED_SAV_MISSING|expected_sav[_a-z]*\s*['"]?[^'"\n]*missing|PFC9_EXPECTED_SAV_MISMATCH|output_cas_sha\s*=\s*(?:null|none)""", re.I),
        "Align `model save` target with expected_sav_name in worker cwd (Rule #84).",
    ),
    ("THREAD_OVERRIDE", re.compile(r"program\s+threads\s+\d+.*override|4x8=32|thread_override_conflict|oversubscrib", re.I),
     "Strip hardcoded `program threads` in src/itasca_geolab/code/batch_scheduler.py isolated copy."),
    ("JOB_REAP_GUI", re.compile(r"httpx\.ConnectError|All connection attempts failed|MainWindowHandle\s*=\s*0", re.I),
     "Launch GUI via detached Session-1 ScheduledTask and assert MainWindowHandle!=0 in gui_job gate."),
    ("BRIDGE_EMPTY_ERR", re.compile(r"DONE:\s*failed\s+OUT:\s*ERR:\s*None", re.I),
     "Normalize failed bridge responses in ItascaBridgeClient.check_task_status (client.py)."),
    ("POLL_LOOP_REGRESSION", re.compile(r"for\s+_\s+in\s+range\(\d+\).*check_task_status", re.I | re.S),
     "Forbid tight check_task_status polling loops via rea151_linter gate; use schedule TimerCondition."),
    ("MISSING_NATIVE_3C", re.compile(r"missing_verified_native_3c_2curve|缺失原生\s*3cloud|缺\s*3c", re.I),
     "Enforce headless solve -> visible GUI native 3c+2curve signoff in closeout assertions gate."),
    ("LONG_SESSION_MCP_DRIFT", re.compile(r'unknown tool:\s*"call_mcp_tool"', re.I),
     "Enforce one-case-one-short-window (<250 steps) with hook budget gate."),
    ("SUBAGENT_NO_SHELL_BLIND", re.compile(r"EnableWriteTools=False.*run_command|无\s*shell\s*权限", re.I),
     "Grant read-only shell capability + */3m daemon to local sim_verifier with write-block hook."),
    ("CORRUPT_SAV_BYTEPACK", re.compile(r"integer bytepack|Data format error on restore|CORRUPT_SAV_MODAL_KILLED", re.I),
     "Flush Wave M1 CSVs in memory pre-exit via src/itasca_geolab/code/sav_extractor.py and console_fail_fast gate."),
    ("CONSOLE_SYNTAX_STALL", re.compile(r"CONSOLE_SYNTAX_ERROR_KILLED|\*\*\*\s+(?:Unknown command|Bad conversion)", re.I),
     "Lint scripts via rea151_linter gate before console_batch launch and keep console_fail_fast enabled."),
    ("LF_CALL_SWALLOW", re.compile(r"pfc3d>\s*energy mechanical on|PFC9_PROGRAM_CALL_LF_SWALLOW", re.I),
     "Write all .p3dat via src/itasca_geolab/code/pfc_script_hygiene.py write_p3dat_crlf() with 2-line buffer."),
    ("PREFLIGHT_BLOCKED", re.compile(r"PREFLIGHT_BLOCKED|ParityBrickGateError|REA-151 static gate", re.I),
     "Resolve reported rea151_linter CRITICAL gate or missing phase_plan command before retrying."),
    ("AE_CLUSTER_COLLAPSED", re.compile(r"AE_CLUSTERING_COLLAPSED|DEGRADED.*ae|n_events\s*[=:]\s*[01]\b", re.I),
     "Use adaptive dt_thresh in src/itasca_geolab/monitor/moment_tensor_ae.py and verify crack timestamps."),
    ("CLOSEOUT_VISUAL_BLOCKED", re.compile(r"Visual review gate blocked closeout|Summary quality gate blocked closeout|closeout_rejected_", re.I),
     "Audit PNGs via native read_file, update render-review.json sha256/PASS in closeout gate."),
    ("GUI_RENDER_SKIPPED_OR_FAILED", re.compile(r"GUI_RENDER_SKIPPED_OR_FAILED|gui_render_blocked_missing_sav|missing\s+output_cas_sha", re.I),
     "Scan local .sav/.p3sav/.f3sav across conditions in plot_render_bridge and never silently skip GUI render."),
    ("POSTPEAK_BRITTLE_SNAP", re.compile(r"POSTPEAK_BRITTLE_SNAP|delta_u_post\s*/\s*u_pk\s*<|brittle\s+snap", re.I),
     "Use Track B two-stage halt (0.70 checkpoint save + continue to 0.30 residual) and loading strips."),
    ("AE_M0_CLAMPED_ZERO", re.compile(r"AE_M0_CLAMPED_ZERO|max\s*M_?0\s*=\s*0(?:\.0)?\b|1e-4\s*clamp", re.I),
     "Remove 1e-4 M0 clamp in ae_3d_bubble_plot and format M0 in scientific notation."),
    ("CRACK_METRIC_DIVERGENCE", re.compile(r"CRACK_METRIC_DIVERGENCE|tpl-?05.*std-?01.*crack|crack_total.*mismatch", re.I),
     "Align TPL-05 and STD-01 terminal crack counts to canonical metrics.crack_total / cracks_dfn.csv."),
)

_ERROR_CONTEXT_RE = re.compile(
    r"(Command exited with code [1-9]|Traceback|Error|Exception|FAILED|BLOCKING|ConnectError|DONE:\s*failed|TAMPERED|\*\*\*\s+)",
    re.I,
)
_NOVEL_HEADLINE_RE = re.compile(
    r'(?:^title:\s*(.+)$|\*\*\*\s+(?!\*?\s*Logging started)([^\n]{8,100})|([A-Za-z]+Error:\s*[^\n]{4,100})|"rejected_hypothesis":\s*"([^"]{8,100})")',
    re.M,
)


def _extract_error_segments(raw_text: str) -> list[str]:
    """Filter JSONL transcripts to error-bearing tool outputs only (zero prompt/normal-report false positives)."""
    lines = raw_text.splitlines()
    if lines and lines[0].lstrip().startswith("{"):
        segs: list[str] = []
        parsed_any = False
        for ln in lines:
            if not ln.strip():
                continue
            try:
                o = json.loads(ln)
                parsed_any = True
            except Exception:
                continue
            tp = str(o.get("type") or "").upper()
            if tp in ("USER_INPUT", "PLANNER_RESPONSE"):
                continue
            c = str(o.get("content") or "")
            if c and _ERROR_CONTEXT_RE.search(c):
                segs.append(c)
        if parsed_any:
            return segs
    return [raw_text]


def _extract_novel_headline(blob: str) -> str | None:
    m = _NOVEL_HEADLINE_RE.search(blob)
    if not m:
        return None
    for grp in m.groups():
        if grp and grp.strip():
            return re.sub(r"\s+", " ", grp.strip())[:110]
    return None


def _derive_source_bucket(path: Path) -> str:
    parts = path.parts
    for i, part in enumerate(parts):
        if part.lower() == "cases" and i + 1 < len(parts):
            return f"case:{parts[i + 1]}"
        if part.lower() == "errors":
            return f"error:{path.stem}"
        if part.lower() == "falsifications":
            return f"falsification:{path.stem}"
    return f"file:{path.stem}"


def cluster_failures_from_texts(
    texts: list[str],
    *,
    source_keys: list[str] | None = None,
) -> dict[str, Any]:
    """Classify raw transcript/log/error records into deterministic failure clusters with novel catch-all."""
    counts: Counter[str] = Counter()
    distinct_sources: dict[str, set[str]] = defaultdict(set)
    remediations: dict[str, str] = {}
    novel_headlines: list[str] = []

    for idx, raw_blob in enumerate(texts):
        skey = source_keys[idx] if (source_keys and idx < len(source_keys)) else f"src_{idx}"
        matched_any = False
        for blob in _extract_error_segments(raw_blob):
            for sig, pat, fix in FAILURE_SIGNATURES:
                hits = len(pat.findall(blob))
                if hits:
                    matched_any = True
                    counts[sig] += hits
                    distinct_sources[sig].add(skey)
                    remediations[sig] = fix
            if not matched_any and _ERROR_CONTEXT_RE.search(blob):
                hl = _extract_novel_headline(blob)
                if hl:
                    counts["UNCLASSIFIED_ERROR"] += 1
                    distinct_sources["UNCLASSIFIED_ERROR"].add(skey)
                    if hl not in novel_headlines and len(novel_headlines) < 8:
                        novel_headlines.append(hl)
                    remediations["UNCLASSIFIED_ERROR"] = (
                        f"Triage {len(distinct_sources['UNCLASSIFIED_ERROR'])} novel error(s) into rea151_linter gate / pytest: "
                        + "; ".join(novel_headlines[:3])
                    )

    ranked = []
    for sig, cnt in counts.most_common():
        n_src = len(distinct_sources[sig])
        # Escalate only when recurring across >=2 distinct cases/records (or raw hits>=2 if no case_keys passed)
        esc = (n_src >= 2) if (source_keys and len(texts) >= 2) else (cnt >= 2)
        entry: dict[str, Any] = {
            "signature": sig,
            "count": cnt,
            "distinct_sources": n_src,
            "must_escalate_mechanical": esc,
            "recommended_fix": remediations[sig],
        }
        if sig == "UNCLASSIFIED_ERROR":
            entry["sample_headlines"] = novel_headlines
        ranked.append(entry)

    return {
        "total_hits": sum(counts.values()),
        "cluster_count": len(ranked),
        "escalation_candidates": [r for r in ranked if r["must_escalate_mechanical"]],
        "clusters": ranked,
    }


def scan_paths_to_cluster_ledger(paths: list[str | Path]) -> dict[str, Any]:
    """Read existing transcript/log/error/falsification files and produce a source-deduped cluster report."""
    texts: list[str] = []
    source_keys: list[str] = []
    scanned: list[str] = []
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            data = p.read_bytes()
            if len(data) > 262144:
                data = data[-262144:]
            texts.append(data.decode("utf-8", errors="replace"))
            source_keys.append(_derive_source_bucket(p))
            scanned.append(str(p))
    report = cluster_failures_from_texts(texts, source_keys=source_keys)
    report["scanned_files"] = scanned
    return report


def evaluate_signal_quality_gate(proposal_text: str) -> dict[str, Any]:
    """Signal Quality Gate: block temporary workarounds and prose-only advice lacking mechanical carriers."""
    low = proposal_text.lower()
    banned_workarounds = [
        ("raw_inline_bridge_poll", re.compile(r"for\s+_\s+in\s+range\(\d+\).*check_task_status", re.I | re.S)),
        ("relax_gate_threshold", re.compile(r"skip\s+pytest|disable\s+gate|non-blocking.*pass", re.I)),
        ("case_local_hack_only", re.compile(r"only\s+patch\s+case\s+script|workaround\s+in\s+work\s+dir", re.I)),
    ]
    violations = [name for name, pat in banned_workarounds if pat.search(proposal_text)]
    has_mechanical = any(
        k in low for k in (
            "pytest", "src/", "test_", "rea151", "gate", "hook",
            "batch_scheduler", "client.py", "sav_extractor", "pfc_script_hygiene",
            "moment_tensor_ae", "closeout", "sim_loop_fuse",
        )
    )
    ok = (len(violations) == 0) and has_mechanical
    return {
        "ok": ok,
        "violations": violations,
        "has_mechanical_carrier": has_mechanical,
        "verdict": "ACCEPT_FOR_HUMAN_REVIEW" if ok else "REJECT_POLLUTION",
    }
