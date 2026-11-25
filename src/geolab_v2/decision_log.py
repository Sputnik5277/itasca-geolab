"""Structured admission decision log and 3-state RSI enforcement (dryrun -> warn -> deny)."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

DEFAULT_DECISION_LOG_PATH = Path(r"D:\CodexSidecars\itasca-geolab\runtime\v2-supervisor\decision_logs.jsonl")
DEFAULT_RSI_POLICY_PATH = Path(r"D:\CodexSidecars\itasca-geolab\runtime\v2-supervisor\rsi_policy.json")
_LIVE_RUNTIME_ROOT = Path(r"D:\CodexSidecars\itasca-geolab\runtime").resolve()

VALID_ENFORCEMENT_ACTIONS = frozenset({"dryrun", "warn", "deny"})

# Map linter/capability rule IDs to canonical 13-signature cluster buckets
RULE_TO_CLUSTER_SIG: dict[str, str] = {
    "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA": "CONSOLE_SYNTAX_STALL",
    "PFC9_WALL_DELETE_NO_WALLS": "CONSOLE_SYNTAX_STALL",
    "PFC9_RESTORE_CHART_HISTORY_EMPTY": "CONSOLE_SYNTAX_STALL",
    "PFC9_FREEZE_THAW_LIN_MODE_ONE": "CONSOLE_SYNTAX_STALL",
    "PFC9_INVALID_PLOT_KEYWORD": "CONSOLE_SYNTAX_STALL",
    "V9_PFC_WALL_DELETE_BARE": "CONSOLE_SYNTAX_STALL",
    "CAPABILITY_CONSOLE_SAV_HANDOFF_UNSAFE": "CORRUPT_SAV_BYTEPACK",
    "FORBIDDEN_PLOT_LIBRARY": "PLOT_GUARD",
    "LINTER_UNAVAILABLE": "PREFLIGHT_BLOCKED",
}


def load_rsi_policy(policy_path: Path | None = None) -> dict[str, str]:
    p = policy_path or DEFAULT_RSI_POLICY_PATH
    if not p.is_file():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {str(k): str(v).lower() for k, v in raw.items() if str(v).lower() in VALID_ENFORCEMENT_ACTIONS}
    except Exception:
        pass
    return {}


def resolve_enforcement_action(
    rule_id: str,
    severity: str,
    policy: dict[str, str] | None = None,
) -> str:
    """Resolve effective 3-state action ('dryrun' | 'warn' | 'deny') for a rule hit."""
    merged = load_rsi_policy()
    if policy:
        for k, v in policy.items():
            lv = str(v).lower()
            if lv in VALID_ENFORCEMENT_ACTIONS:
                merged[str(k)] = lv
    if rule_id in merged:
        return merged[rule_id]
    if rule_id.startswith("RSI_CANDIDATE_"):
        return "dryrun"
    sev = (severity or "").upper()
    if sev in ("CRITICAL", "ERROR"):
        return "deny"
    return "warn"


def cluster_sig_for_rule(rule_id: str) -> str:
    if rule_id in RULE_TO_CLUSTER_SIG:
        return RULE_TO_CLUSTER_SIG[rule_id]
    low = rule_id.lower()
    if "thread" in low:
        return "THREAD_OVERRIDE"
    if "plot" in low or "chart" in low:
        return "CONSOLE_SYNTAX_STALL"
    if "sav" in low or "bytepack" in low:
        return "CORRUPT_SAV_BYTEPACK"
    return "PREFLIGHT_BLOCKED"


def append_decision_records(
    records: list[dict[str, Any]],
    log_path: Path | None = None,
) -> bool:
    """Atomically append structured decision records to decision_logs.jsonl (never writes to solver .log)."""
    if not records:
        return False
    target = Path(log_path) if log_path is not None else DEFAULT_DECISION_LOG_PATH
    if os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK") != "1":
        rt = target.resolve()
        if rt == _LIVE_RUNTIME_ROOT or _LIVE_RUNTIME_ROOT in rt.parents:
            return False
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records).encode("utf-8")
    fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, payload)
        os.fsync(fd)
    finally:
        os.close(fd)
    return True


def build_decision_record(
    *,
    trace_id: str,
    product: str,
    operation: str,
    source: str,
    rule_id: str,
    enforcement_action: str,
    verdict: str,
    line: int = 1,
    severity: str = "",
    case_id: str = "",
) -> dict[str, Any]:
    return {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "trace_id": trace_id,
        "product": product,
        "operation": operation,
        "source": source,
        "rule_id": rule_id,
        "cluster_sig": cluster_sig_for_rule(rule_id),
        "severity": severity,
        "enforcement_action": enforcement_action,
        "verdict": verdict,
        "line": int(line),
        **({"case_id": case_id} if case_id else {}),
    }
