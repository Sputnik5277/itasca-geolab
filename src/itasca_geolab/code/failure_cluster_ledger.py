"""Trace-to-Eval failure signature clustering ledger for Itasca Self-Optimizing Harness (<=200L)."""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

FAILURE_SIGNATURES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("THREAD_OVERRIDE", re.compile(r"program\s+threads\s+\d+.*override|4x8=32|threads\s+8", re.I),
     "Strip hardcoded `program threads` in batch_scheduler isolated copy."),
    ("JOB_REAP_GUI", re.compile(r"httpx\.ConnectError|All connection attempts failed|MainWindowHandle\s*=\s*0", re.I),
     "Launch GUI via detached Session-1 ScheduledTask and verify MainWindowHandle!=0 in Session 1."),
    ("BRIDGE_EMPTY_ERR", re.compile(r"DONE:\s*failed\s+OUT:\s*ERR:\s*None", re.I),
     "Normalize failed bridge responses in ItascaBridgeClient.check_task_status."),
    ("POLL_LOOP_REGRESSION", re.compile(r"for\s+_\s+in\s+range\(\d+\).*check_task_status", re.I | re.S),
     "Forbid tight check_task_status polling loops; use schedule TimerCondition."),
    ("MISSING_NATIVE_3C", re.compile(r"missing_verified_native_3c_2curve|缺失原生\s*3cloud|缺\s*3c", re.I),
     "Enforce headless solve -> visible GUI native 3c+2curve signoff before Wave M1/closeout."),
    ("LONG_SESSION_MCP_DRIFT", re.compile(r'unknown tool:\s*"call_mcp_tool"', re.I),
     "Enforce one-case-one-short-window (<250 steps) with Hydrogen Medium."),
    ("SUBAGENT_NO_SHELL_BLIND", re.compile(r"EnableWriteTools=False.*run_command|无\s*shell\s*权限", re.I),
     "Grant read-only shell capability + */3m daemon to local sim_verifier with write-block hook."),
    ("CORRUPT_SAV_BYTEPACK", re.compile(r"integer bytepack|Data format error on restore|CORRUPT_SAV_MODAL_KILLED", re.I),
     "Flush Wave M1 CSVs in memory pre-exit via build_wave_m1_in_memory_flush_script() and guard console with run_console_fail_fast."),
    ("CONSOLE_SYNTAX_STALL", re.compile(r"CONSOLE_SYNTAX_ERROR_KILLED|\*\*\*\s+(?:Unknown command|Bad conversion)", re.I),
     "Lint scripts via rea151_linter before console_batch launch and keep run_console_fail_fast syntax_grace_sec enabled."),
    ("LF_CALL_SWALLOW", re.compile(r"pfc3d>\s*energy mechanical on|PFC9_PROGRAM_CALL_LF_SWALLOW", re.I),
     "Write all .p3dat via pfc_script_hygiene.write_p3dat_crlf() with 2 comment padding lines after program call."),
    ("PREFLIGHT_BLOCKED", re.compile(r"PREFLIGHT_BLOCKED|ParityBrickGateError|REA-151 static gate", re.I),
     "Resolve reported rea151 CRITICAL rule or missing phase_plan command before retrying."),
    ("AE_CLUSTER_COLLAPSED", re.compile(r"AE_CLUSTERING_COLLAPSED|DEGRADED.*ae|n_events\s*[=:]\s*[01]\b", re.I),
     "Use adaptive dt_thresh in moment_tensor_ae and verify real crack timestamps before Wave M1 closeout."),
    ("CLOSEOUT_VISUAL_BLOCKED", re.compile(r"Visual review gate blocked closeout|Summary quality gate blocked closeout", re.I),
     "Audit every PNG via native read_file, update render-review.json sha256/PASS, and resolve DEGRADED summary flags."),
)



_ERROR_CONTEXT_RE = re.compile(
    r"(Command exited with code [1-9]|Traceback|Error|Exception|FAILED|BLOCKING|ConnectError|DONE:\s*failed|TAMPERED)",
    re.I,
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


def cluster_failures_from_texts(texts: list[str]) -> dict[str, Any]:
    """Classify raw transcript/log/ledger snippets into deterministic failure signature clusters."""
    counts: Counter[str] = Counter()
    remediations: dict[str, str] = {}
    for raw_blob in texts:
        for blob in _extract_error_segments(raw_blob):
            for sig, pat, fix in FAILURE_SIGNATURES:
                hits = len(pat.findall(blob))
                if hits:
                    counts[sig] += hits
                    remediations[sig] = fix
    ranked = [
        {
            "signature": sig,
            "count": cnt,
            "must_escalate_mechanical": cnt >= 2,
            "recommended_fix": remediations[sig],
        }
        for sig, cnt in counts.most_common()
    ]
    return {
        "total_hits": sum(counts.values()),
        "cluster_count": len(ranked),
        "escalation_candidates": [r for r in ranked if r["must_escalate_mechanical"]],
        "clusters": ranked,
    }


def scan_paths_to_cluster_ledger(paths: list[str | Path]) -> dict[str, Any]:
    """Read existing transcript/log/TSV files and produce a failure-cluster report."""
    texts: list[str] = []
    scanned: list[str] = []
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            data = p.read_bytes()
            if len(data) > 262144:
                data = data[-262144:]
            texts.append(data.decode("utf-8", errors="replace"))
            scanned.append(str(p))
    report = cluster_failures_from_texts(texts)
    report["scanned_files"] = scanned
    return report


def evaluate_signal_quality_gate(proposal_text: str) -> dict[str, Any]:
    """Signal Quality Gate: block temporary workarounds from polluting permanent base/SKILL rules."""
    low = proposal_text.lower()
    banned_workarounds = [
        ("raw_inline_bridge_poll", re.compile(r"for\s+_\s+in\s+range\(\d+\).*check_task_status", re.I | re.S)),
        ("relax_gate_threshold", re.compile(r"skip\s+pytest|disable\s+gate|non-blocking.*pass", re.I)),
        ("case_local_hack_only", re.compile(r"only\s+patch\s+case\s+script|workaround\s+in\s+work\s+dir", re.I)),
    ]
    violations = [name for name, pat in banned_workarounds if pat.search(proposal_text)]
    has_mechanical = any(k in low for k in ("pytest", "src/", "test_", "gate", "hook", "batch_scheduler", "client.py"))
    ok = (len(violations) == 0) and has_mechanical
    return {
        "ok": ok,
        "violations": violations,
        "has_mechanical_carrier": has_mechanical,
        "verdict": "ACCEPT_FOR_HUMAN_REVIEW" if ok else "REJECT_POLLUTION",
    }
