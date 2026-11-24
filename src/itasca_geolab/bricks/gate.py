"""Brick-aware preflight gate for lu/main preflight_gate.py (zero-intrusion when @bricks/@papers absent)."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from ..config import OWN_LIBRARY_ROOT
from .engine import BrickRepository, check_script_against_bricks
from .theory_oracle import check_phase_plan_requirements

DEFAULT_PARITY_BRICKS_ROOT = OWN_LIBRARY_ROOT / "parity-bricks"


class ParityBrickGateError(ValueError):
    """Raised when a script declaring @bricks/@papers violates Sim Brick or Grade-C calibration gates."""

    def __init__(self, report: dict[str, Any]):
        self.report = report
        self.exit_code = int(report.get("exit_code", 1))
        parts: list[str] = []
        for b in report.get("grade_c_blockers", []):
            parts.append(f"GRADE_C[{b['paper_id']}:{b['slot']}] {b.get('reason', '')}")
        for v in report.get("violations", []):
            parts.append(f"{v.get('code')}[{v.get('rule_id') or v.get('brick_id', '')}] {v.get('reason', '')}")
        detail = "; ".join(parts[:4])
        super().__init__(f"ParityBrickGate {report['status']} (exit={self.exit_code}): {detail}")


def inspect_parity_bricks_text(
    text: str,
    *,
    parity_bricks_root: Path | None = None,
    label: str = "<inline>",
) -> dict[str, Any]:
    """Parse @bricks/@papers/@composition/@run_mode headers from script text and run brick gates."""
    bricks: list[str] = []
    papers: list[str] = []
    comp_id: str | None = None
    run_mode = "production"
    for line in text.splitlines()[:50]:
        m_b = re.match(r"^\s*;\s*@bricks:\s*(.+)$", line, re.IGNORECASE)
        if m_b:
            bricks.extend([x.strip() for x in m_b.group(1).split(",") if x.strip()])
        m_p = re.match(r"^\s*;\s*@papers:\s*(.+)$", line, re.IGNORECASE)
        if m_p:
            papers.extend([x.strip() for x in m_p.group(1).split(",") if x.strip()])
        m_c = re.match(r"^\s*;\s*@composition:\s*(\S+)", line, re.IGNORECASE)
        if m_c:
            comp_id = m_c.group(1).strip()
        m_r = re.match(r"^\s*;\s*@run_mode:\s*(\S+)", line, re.IGNORECASE)
        if m_r:
            run_mode = m_r.group(1).strip().lower()

    if not bricks and not papers:
        return {"status": "SKIPPED_NO_DECLARATION", "exit_code": 0, "bricks": [], "papers": []}

    root = Path(parity_bricks_root) if parity_bricks_root else DEFAULT_PARITY_BRICKS_ROOT
    if not root.exists():
        return {"status": "SKIPPED_NO_REPO", "exit_code": 0, "bricks": bricks, "papers": papers}

    repo = BrickRepository(root)
    overrides: dict[str, Any] = {}
    comp_doc: dict[str, Any] = {}
    if comp_id and comp_id in repo.compositions:
        comp_doc = repo.compositions[comp_id][1]
        overrides = comp_doc.get("parameter_overrides", {})

    mounted_sb: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    grade_c_blockers: list[dict[str, Any]] = []

    for sb_id in bricks:
        if sb_id not in repo.sim:
            violations.append({"code": "UNKNOWN_SIM_BRICK", "brick_id": sb_id, "reason": f"Unknown Sim Brick '{sb_id}'"})
        else:
            mounted_sb.append(repo.sim[sb_id][1])

    violations.extend(check_script_against_bricks(text, mounted_sb))
    if comp_doc.get("phase_plan"):
        violations.extend(check_phase_plan(text, comp_doc["phase_plan"], composition_id=comp_id or ""))

    if run_mode == "production":
        for pid in papers:
            if pid not in repo.papers:
                violations.append({"code": "UNKNOWN_PAPER_CARD", "paper_id": pid, "reason": f"Unknown Paper Card '{pid}'"})
                continue
            for c_item in repo.papers[pid][1].get("parameters", {}).get("grade_C_missing_calibrate", []):
                slot = c_item["slot"]
                eff_status = c_item.get("status", "uncalibrated")
                if slot in overrides and overrides[slot].get("status"):
                    eff_status = overrides[slot]["status"]
                if eff_status == "uncalibrated":
                    grade_c_blockers.append({
                        "code": "GRADE_C_UNCALIBRATED",
                        "paper_id": pid,
                        "slot": slot,
                        "reason": c_item.get("reason", ""),
                    })

    exit_code = 2 if grade_c_blockers else (1 if violations else 0)
    return {
        "script": label,
        "composition_id": comp_id,
        "run_mode": run_mode,
        "bricks": bricks,
        "papers": papers,
        "status": "PASS" if exit_code == 0 else ("BLOCKED_GRADE_C" if exit_code == 2 else "FAIL"),
        "exit_code": exit_code,
        "grade_c_blockers": grade_c_blockers,
        "violations": violations,
    }


def check_phase_plan(
    text: str,
    phase_plan: list[dict[str, Any]] | list[str],
    *,
    composition_id: str = "",
) -> list[dict[str, Any]]:
    """Static 0-second workflow-DAG check against composition phase_plan declarations."""
    req_tokens: list[str] = []
    for item in phase_plan:
        if isinstance(item, str):
            req_tokens.append(item.upper())
            continue
        blob = " ".join([
            str(item.get("phase", "")),
            str(item.get("name", "")),
            " ".join(str(x) for x in item.get("sim_bricks", [])),
        ]).upper()
        if any(k in blob for k in ("CYCLIC", "UNLOAD", "RELOAD")):
            req_tokens.append("CYCLIC_LOAD")
        if any(k in blob for k in ("ENERGY", "SB-ENERGY")):
            req_tokens.append("ENERGY_ON")
        if any(k in blob for k in ("SWELL", "WET_SWELL")):
            req_tokens.append("WET_SWELLING")
        if any(k in blob for k in ("EQUIL", "RELAX")):
            req_tokens.append("EQUIL")
        if any(k in blob for k in ("FLAC", "LARGE_STRAIN")):
            req_tokens.append("FLAC_LARGE_STRAIN")
    req_unique = sorted(set(req_tokens))
    if not req_unique:
        return []
    res = check_phase_plan_requirements(text, req_unique)
    out: list[dict[str, Any]] = []
    for m in res.get("missing", []):
        out.append({
            "code": "PHASE_PLAN_MISSING",
            "rule_id": f"{composition_id}:{m}" if composition_id else m,
            "reason": f"Composition phase_plan requires '{m}' but script lacks corresponding command/loop.",
        })
    return out


_SOLVE_CMD_RE = re.compile(r"\bmodel\s+(?:solve|cycle)\b", re.IGNORECASE)


def audit_undeclared_production_script(
    text: str,
    *,
    path: str | Path | None = None,
    label: str = "<inline>",
) -> dict[str, Any] | None:
    """Detect production scripts under own-library/cases/ that omit @bricks/@papers headers.

    Returns a structured warning dict in default mode (making bypass observable instead of
    silently returning SKIPPED_NO_DECLARATION), or raises ParityBrickGateError when
    ITASCA_REQUIRE_BRICKS_DECLARATION=1 is enabled.
    """
    if not path:
        return None
    norm = str(path).replace("\\", "/").lower()
    if "/own-library/cases/" not in norm:
        return None
    if "@bricks:" in text.lower() or "@papers:" in text.lower():
        return None
    has_solve = bool(_SOLVE_CMD_RE.search(text))
    if not has_solve:
        from ..code.batch_scheduler import collect_script_dependencies
        for dep in collect_script_dependencies(Path(path), max_depth=2)[1:]:
            try:
                dt = dep.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            if "@bricks:" in dt.lower() or "@papers:" in dt.lower():
                return None
            if _SOLVE_CMD_RE.search(dt):
                has_solve = True
                break
    if not has_solve:
        return None
    warning = {
        "code": "UNDECLARED_PARITY_BRICKS",
        "severity": "WARNING",
        "script": str(path) if path else label,
        "reason": "Production case script under own-library/cases/ omits `; @bricks:` / `; @papers:` header; Pillar-5 theory_oracle/brick checks were skipped.",
        "fix_action": "Add `; @bricks: ...` / `; @papers: ...` header at top of script or run `itasca_parity_bricks(action='search')`.",
    }
    if os.environ.get("ITASCA_REQUIRE_BRICKS_DECLARATION", "").strip().lower() in {"1", "true", "yes"}:
        raise ParityBrickGateError({
            "status": "FAIL",
            "exit_code": 1,
            "grade_c_blockers": [],
            "violations": [warning],
        })
    return warning


def enforce_parity_bricks_text(
    text: str,
    *,
    parity_bricks_root: Path | None = None,
    label: str = "<inline>",
) -> dict[str, Any]:
    """Run parity brick checks and raise ParityBrickGateError on failure."""
    report = inspect_parity_bricks_text(text, parity_bricks_root=parity_bricks_root, label=label)
    if report["exit_code"] != 0:
        raise ParityBrickGateError(report)
    return report
