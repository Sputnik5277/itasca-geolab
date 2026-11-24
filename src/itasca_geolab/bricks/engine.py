#!/usr/bin/env python3
"""
Theory-Simulation Parity Bricks CLI (v1.0 MVP)
Zero third-party dependencies (pure Python 3.10+ stdlib).
Compatible with lu/main fts_store.py (entries_meta / entries_fts) and preflight_gate.py.

Exit codes:
  0 = PASS
  1 = Schema / Parity / Antipattern / State-Machine Violation
  2 = Grade-C Uncalibrated Parameter Blocking Gate (production run denied)
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import json
import math
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

# Safe math evaluator for analytical_checks (no eval() security holes)
_SAFE_MATH_FUNCS = {
    "exp": math.exp,
    "log": math.log,
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "radians": math.radians,
    "pi": math.pi,
    "abs": abs,
    "min": min,
    "max": max,
}


def safe_eval_math(expr: str, env: dict[str, float]) -> float:
    tree = ast.parse(expr, mode="eval")

    def _eval(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id in env:
                return float(env[node.id])
            if node.id in _SAFE_MATH_FUNCS:
                return _SAFE_MATH_FUNCS[node.id]
            raise ValueError(f"Unknown symbol in math expr: {node.id}")
        if isinstance(node, ast.BinOp):
            l, r = _eval(node.left), _eval(node.right)
            if isinstance(node.op, ast.Add):
                return l + r
            if isinstance(node.op, ast.Sub):
                return l - r
            if isinstance(node.op, ast.Mult):
                return l * r
            if isinstance(node.op, ast.Div):
                return l / r
            if isinstance(node.op, ast.Pow):
                return l ** r
            raise ValueError(f"Unsupported binary op: {type(node.op).__name__}")
        if isinstance(node, ast.UnaryOp):
            v = _eval(node.operand)
            if isinstance(node.op, ast.USub):
                return -v
            if isinstance(node.op, ast.UAdd):
                return +v
            raise ValueError(f"Unsupported unary op: {type(node.op).__name__}")
        if isinstance(node, ast.Call):
            fn = _eval(node.func)
            if not callable(fn):
                raise ValueError("Non-callable in math expr")
            args = [_eval(a) for a in node.args]
            return float(fn(*args))
        raise ValueError(f"Disallowed AST node: {type(node).__name__}")

    return float(_eval(tree))


def load_doc(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        return json.loads(text)
    if path.suffix.lower() in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore
        except ImportError as exc:
            raise RuntimeError(f"PyYAML required to read {path}, or use .json format") from exc
        return yaml.safe_load(text)
    raise ValueError(f"Unsupported brick file format: {path}")


class BrickRepository:
    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.theory: dict[str, tuple[Path, dict[str, Any]]] = {}
        self.sim: dict[str, tuple[Path, dict[str, Any]]] = {}
        self.papers: dict[str, tuple[Path, dict[str, Any]]] = {}
        self.compositions: dict[str, tuple[Path, dict[str, Any]]] = {}
        self.load_errors: list[str] = []
        self._load_all()

    def _load_dir(self, sub: str, id_key: str, target: dict[str, tuple[Path, dict[str, Any]]]) -> None:
        d = self.root / sub
        if not d.exists():
            return
        for fp in sorted(d.glob("*.json")):
            try:
                doc = load_doc(fp)
                bid = doc.get(id_key)
                if not isinstance(bid, str) or not bid:
                    self.load_errors.append(f"{fp.name}: missing string '{id_key}'")
                    continue
                if bid in target:
                    self.load_errors.append(f"{fp.name}: duplicate id '{bid}'")
                    continue
                target[bid] = (fp, doc)
            except Exception as exc:
                self.load_errors.append(f"{fp.name}: load failed: {exc}")

    def _load_all(self) -> None:
        self._load_dir("theory", "brick_id", self.theory)
        self._load_dir("sim", "brick_id", self.sim)
        self._load_dir("papers", "paper_id", self.papers)
        self._load_dir("compositions", "composition_id", self.compositions)


def _check_required_keys(doc: dict[str, Any], keys: list[str], label: str, errors: list[str]) -> None:
    for k in keys:
        if k not in doc or doc[k] is None:
            errors.append(f"{label}: missing required field '{k}'")


def validate_repository(root: Path) -> dict[str, Any]:
    repo = BrickRepository(root)
    errors = list(repo.load_errors)
    numeric_checks_passed = 0

    # 1. Validate Theory Bricks + numeric analytical checks
    tb_re = re.compile(r"^TB-(WCM|THM|ANI|DMG|BND|XSC)-[A-Z0-9-]+$")
    valid_families = {"TB-WCM", "TB-THM", "TB-ANI", "TB-DMG", "TB-BND", "TB-XSC"}
    for bid, (fp, doc) in repo.theory.items():
        _check_required_keys(
            doc,
            [
                "schema_version", "kind", "brick_id", "title", "family",
                "domain_tags", "evidence_status", "equations", "assumptions",
                "validity_regime", "dimensionless_groups", "analytical_checks", "interface",
            ],
            bid,
            errors,
        )
        if doc.get("kind") != "theory_brick":
            errors.append(f"{bid}: kind must be 'theory_brick'")
        if not tb_re.match(bid):
            errors.append(f"{bid}: invalid Theory Brick ID format")
        if doc.get("family") not in valid_families:
            errors.append(f"{bid}: invalid family '{doc.get('family')}'")
        eq_map: dict[str, dict[str, Any]] = {}
        for eq in doc.get("equations", []):
            eq_id = eq.get("eq_id")
            if not eq_id or not eq.get("latex") or not eq.get("expr_python"):
                errors.append(f"{bid}: equation missing eq_id/latex/expr_python")
                continue
            eq_map[eq_id] = eq
        for chk in doc.get("analytical_checks", []):
            sample = chk.get("numeric_sample")
            if not sample:
                continue
            eq_id = sample.get("eq_id")
            if eq_id not in eq_map:
                errors.append(f"{bid}: analytical_check '{chk.get('check_id')}' refs unknown eq_id '{eq_id}'")
                continue
            try:
                got = safe_eval_math(eq_map[eq_id]["expr_python"], sample["inputs"])
                exp_v = float(sample["expected_value"])
                tol = float(sample.get("rel_tol", 1e-6))
                denom = max(abs(exp_v), 1e-12)
                if abs(got - exp_v) / denom > tol:
                    errors.append(
                        f"{bid}::{chk.get('check_id')}: math check mismatch got={got:.6g} expected={exp_v:.6g}"
                    )
                else:
                    numeric_checks_passed += 1
            except Exception as exc:
                errors.append(f"{bid}::{chk.get('check_id')}: math eval error: {exc}")

    # 2. Validate Sim Bricks + Parity Link cross-references
    sb_re = re.compile(r"^SB-(GEN|CON|DRV|BC|MON|PLT)-[A-Z0-9-]+$")
    valid_layers = {"SB-GEN", "SB-CON", "SB-DRV", "SB-BC", "SB-MON", "SB-PLT"}
    valid_phases = {"GEN", "PRE_CONDITION", "BOUNDARY", "LOAD_SOLVE", "MONITOR", "POST_PLOT"}
    for bid, (fp, doc) in repo.sim.items():
        _check_required_keys(
            doc,
            [
                "schema_version", "kind", "brick_id", "title", "layer",
                "software", "version_min", "evidence_status", "lifecycle",
                "forbidden_antipatterns", "stage_gates", "param_slots", "parity_links",
            ],
            bid,
            errors,
        )
        if doc.get("kind") != "sim_brick":
            errors.append(f"{bid}: kind must be 'sim_brick'")
        if not sb_re.match(bid):
            errors.append(f"{bid}: invalid Sim Brick ID format")
        if doc.get("layer") not in valid_layers:
            errors.append(f"{bid}: invalid layer '{doc.get('layer')}'")
        lc = doc.get("lifecycle", {})
        if lc.get("phase") not in valid_phases:
            errors.append(f"{bid}: invalid lifecycle.phase '{lc.get('phase')}'")
        for ap in doc.get("forbidden_antipatterns", []):
            try:
                re.compile(ap["regex"])
            except Exception as exc:
                errors.append(f"{bid}: invalid antipattern regex '{ap.get('rule_id')}': {exc}")
        for pl in doc.get("parity_links", []):
            tref = str(pl.get("theory_ref", ""))
            if "::" in tref:
                tb_id, eq_id = [s.strip() for s in tref.split("::", 1)]
                if tb_id not in repo.theory:
                    errors.append(f"{bid}::{pl.get('link_id')}: parity_link refs missing Theory Brick '{tb_id}'")
                else:
                    eq_ids = {e["eq_id"] for e in repo.theory[tb_id][1].get("equations", [])}
                    if eq_id != "*" and eq_id not in eq_ids:
                        errors.append(
                            f"{bid}::{pl.get('link_id')}: parity_link refs unknown eq_id '{eq_id}' in '{tb_id}'"
                        )

    # 3. Validate Paper Parity Cards
    ppc_re = re.compile(r"^PPC-[0-9]{4}-[A-Za-z0-9-]+$")
    for pid, (fp, doc) in repo.papers.items():
        _check_required_keys(
            doc,
            [
                "schema_version", "kind", "paper_id", "title", "evidence_status",
                "source_ocr", "theory_bricks", "sim_bricks", "parameters",
            ],
            pid,
            errors,
        )
        if not ppc_re.match(pid):
            errors.append(f"{pid}: invalid Paper Card ID format")
        for tb_id in doc.get("theory_bricks", []):
            if tb_id not in repo.theory:
                errors.append(f"{pid}: references missing Theory Brick '{tb_id}'")
        for sb_id in doc.get("sim_bricks", []):
            if sb_id not in repo.sim:
                errors.append(f"{pid}: references missing Sim Brick '{sb_id}'")
        params = doc.get("parameters", {})
        for req_grade in ("grade_A_verbatim", "grade_B_morphological", "grade_C_missing_calibrate"):
            if req_grade not in params or not isinstance(params[req_grade], list):
                errors.append(f"{pid}: parameters missing list '{req_grade}'")
        for c_item in params.get("grade_C_missing_calibrate", []):
            bounds = c_item.get("physical_bounds")
            if not (isinstance(bounds, list) and len(bounds) == 2 and bounds[0] < bounds[1]):
                errors.append(f"{pid}: grade_C '{c_item.get('slot')}' has invalid physical_bounds")

    return {
        "status": "PASS" if not errors else "FAIL",
        "counts": {
            "theory_bricks": len(repo.theory),
            "sim_bricks": len(repo.sim),
            "paper_cards": len(repo.papers),
            "compositions": len(repo.compositions),
            "analytical_numeric_checks_passed": numeric_checks_passed,
        },
        "errors": errors,
    }


def check_script_against_bricks(
    script_text: str,
    sim_bricks: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Run all forbidden_antipatterns and required_script_patterns of mounted Sim Bricks."""
    violations: list[dict[str, str]] = []
    # Strip full-line comments starting with ';' for active-code matching
    active_lines = []
    for idx, raw in enumerate(script_text.splitlines(), 1):
        stripped = raw.strip()
        if stripped.startswith(";"):
            continue
        code_only = raw.split(";", 1)[0]
        active_lines.append((idx, code_only))
    active_corpus = "\n".join(line for _, line in active_lines)

    for sb in sim_bricks:
        bid = sb["brick_id"]
        for ap in sb.get("forbidden_antipatterns", []):
            scope = ap.get("scope", "anywhere")
            target_text = active_corpus
            if scope == "after_shell_active":
                m_shell = re.search(r"structure\s+shell\s+(?:import|apply|create)", active_corpus, re.IGNORECASE)
                if not m_shell:
                    continue
                target_text = active_corpus[m_shell.end():]
            m = re.search(ap["regex"], target_text, re.IGNORECASE | re.MULTILINE)
            if m:
                violations.append({
                    "code": "FORBIDDEN_ANTIPATTERN",
                    "brick_id": bid,
                    "rule_id": ap["rule_id"],
                    "match": m.group(0).strip()[:100],
                    "reason": ap["reason"],
                })
        for req in sb.get("required_script_patterns", []):
            if not re.search(req["regex"], active_corpus, re.IGNORECASE | re.MULTILINE):
                violations.append({
                    "code": "MISSING_REQUIRED_PATTERN",
                    "brick_id": bid,
                    "rule_id": req["rule_id"],
                    "reason": req["reason"],
                })
    return violations


def compose_check(
    comp_doc: dict[str, Any],
    repo: BrickRepository,
    script_text: str | None = None,
) -> dict[str, Any]:
    """Validate Theory + Sim Brick composition: refs, Grade-C gate, state machine, antipatterns."""
    violations: list[dict[str, Any]] = []
    grade_c_blockers: list[dict[str, Any]] = []
    warnings: list[str] = []

    comp_id = comp_doc.get("composition_id", "UNKNOWN")
    run_mode = comp_doc.get("run_mode", "production")
    target_sw = str(comp_doc.get("target_software", "pfc3d")).lower()

    # 1. Verify existence & software compatibility
    mounted_sb: list[dict[str, Any]] = []
    for tb_id in comp_doc.get("theory_bricks", []):
        if tb_id not in repo.theory:
            violations.append({"code": "MISSING_THEORY_BRICK", "brick_id": tb_id})
    for sb_id in comp_doc.get("sim_bricks", []):
        if sb_id not in repo.sim:
            violations.append({"code": "MISSING_SIM_BRICK", "brick_id": sb_id})
            continue
        sb = repo.sim[sb_id][1]
        mounted_sb.append(sb)
        sw = str(sb.get("software", "")).lower()
        if sw and sw != target_sw and target_sw not in sw.split("+"):
            violations.append({
                "code": "SOFTWARE_MISMATCH",
                "brick_id": sb_id,
                "reason": f"Sim Brick requires '{sw}' but composition targets '{target_sw}'",
            })

    # 2. Grade-C missing parameter blocking gate
    overrides = comp_doc.get("parameter_overrides", {})
    for pid in comp_doc.get("paper_refs", []):
        if pid not in repo.papers:
            violations.append({"code": "MISSING_PAPER_CARD", "paper_id": pid})
            continue
        pdoc = repo.papers[pid][1]
        for c_item in pdoc.get("parameters", {}).get("grade_C_missing_calibrate", []):
            slot = c_item["slot"]
            eff_status = c_item.get("status", "uncalibrated")
            if slot in overrides and overrides[slot].get("status"):
                eff_status = overrides[slot]["status"]
            if eff_status == "uncalibrated":
                entry = {
                    "code": "GRADE_C_UNCALIBRATED",
                    "paper_id": pid,
                    "slot": slot,
                    "physical_bounds": c_item.get("physical_bounds"),
                    "reason": c_item.get("reason"),
                    "calibration_hook": c_item.get("calibration_hook", "calibrate_3pass"),
                }
                if run_mode == "production":
                    grade_c_blockers.append(entry)
                else:
                    warnings.append(f"[{run_mode}] Grade-C slot '{slot}' from {pid} is uncalibrated (allowed in non-production)")

    # 3. State machine & timestep_regime phase transition checks
    phase_plan = sorted(comp_doc.get("phase_plan", []), key=lambda x: x.get("step", 0))
    prev_ts_mode: str | None = None
    seen_bricks: set[str] = set()
    accumulated_state: dict[str, Any] = {}

    for step_obj in phase_plan:
        step_no = step_obj.get("step")
        ts_mode = step_obj.get("timestep_mode", "inherit")
        eff_ts = prev_ts_mode if ts_mode == "inherit" else ts_mode
        trans_cmd = str(step_obj.get("explicit_transition_cmd", "")).strip()

        # Detect cross-phase timestep mode switch requiring explicit transition command
        if prev_ts_mode and eff_ts and eff_ts != prev_ts_mode:
            expected_kw = f"timestep {eff_ts}"
            if expected_kw not in trans_cmd.lower():
                violations.append({
                    "code": "MISSING_TIMESTEP_TRANSITION",
                    "step": step_no,
                    "from_mode": prev_ts_mode,
                    "to_mode": eff_ts,
                    "reason": f"Phase switches timestep {prev_ts_mode} -> {eff_ts} without explicit_transition_cmd containing '{expected_kw}'",
                })

        for sb_id in step_obj.get("sim_bricks", []):
            if sb_id not in repo.sim:
                continue
            sb = repo.sim[sb_id][1]
            lc = sb.get("lifecycle", {})
            req_ts = lc.get("timestep_regime", {}).get("required_mode", "any")
            if req_ts in ("scale", "automatic") and eff_ts and eff_ts != req_ts:
                violations.append({
                    "code": "TIMESTEP_MODE_VIOLATION",
                    "step": step_no,
                    "brick_id": sb_id,
                    "required_mode": req_ts,
                    "actual_mode": eff_ts,
                    "reason": f"Brick '{sb_id}' forbids timestep '{eff_ts}' (requires '{req_ts}')",
                })
            # Check order constraints (must_follow)
            for dep in lc.get("order_constraints", {}).get("must_follow", []):
                if dep in comp_doc.get("sim_bricks", []) and dep not in seen_bricks:
                    violations.append({
                        "code": "PHASE_ORDER_VIOLATION",
                        "step": step_no,
                        "brick_id": sb_id,
                        "missing_predecessor": dep,
                        "reason": f"Brick '{sb_id}' must follow '{dep}'",
                    })
            # Check state requirements (only enforce keys declared by other bricks in this composition)
            for k, v in lc.get("requires_state", {}).items():
                if k in accumulated_state and accumulated_state[k] != v:
                    violations.append({
                        "code": "STATE_CONTRACT_MISMATCH",
                        "step": step_no,
                        "brick_id": sb_id,
                        "state_key": k,
                        "expected": v,
                        "actual": accumulated_state[k],
                    })
            for k, v in lc.get("produces_state", {}).items():
                accumulated_state[k] = v
            seen_bricks.add(sb_id)

        if eff_ts:
            prev_ts_mode = eff_ts

    # 4. Script antipattern & required pattern checks (if script provided)
    if script_text is not None:
        violations.extend(check_script_against_bricks(script_text, mounted_sb))

    exit_code = 0
    if grade_c_blockers:
        exit_code = 2
    elif violations:
        exit_code = 1

    return {
        "composition_id": comp_id,
        "run_mode": run_mode,
        "status": "PASS" if exit_code == 0 else ("BLOCKED_GRADE_C" if exit_code == 2 else "FAIL"),
        "exit_code": exit_code,
        "grade_c_blockers": grade_c_blockers,
        "violations": violations,
        "warnings": warnings,
        "final_state": accumulated_state,
    }


def emit_skeleton(comp_doc: dict[str, Any], repo: BrickRepository) -> str:
    """Emit a verified PFC3D/FLAC3D stage-switched skeleton script from a passing composition."""
    lines = [
        "; ==============================================================================",
        f"; Auto-Composed Parity-Brick Skeleton: {comp_doc['composition_id']}",
        f"; Title: {comp_doc['title']}",
        f"; @composition: {comp_doc['composition_id']}",
        f"; @run_mode: {comp_doc['run_mode']}",
        f"; @theory_bricks: {', '.join(comp_doc.get('theory_bricks', []))}",
        f"; @bricks: {', '.join(comp_doc.get('sim_bricks', []))}",
        f"; @papers: {', '.join(comp_doc.get('paper_refs', []))}",
        "; Generated by brick_cli.py (Theory-Simulation Parity Bricks v1.0)",
        "; ==============================================================================",
        "program threads 8",
        "model new",
        "model large-strain on",
        "",
    ]
    phase_plan = sorted(comp_doc.get("phase_plan", []), key=lambda x: x.get("step", 0))
    for st in phase_plan:
        lines.append(f"; --- STEP {st['step']}: [{st['phase']}] {st.get('name', '')} (timestep={st['timestep_mode']}) ---")
        trans_cmd = str(st.get("explicit_transition_cmd", "")).strip()
        if trans_cmd:
            lines.append(f"; [Phase-Boundary Transition Guard]")
            lines.append(trans_cmd)
        elif st["timestep_mode"] in ("scale", "automatic"):
            lines.append(f"model mechanical timestep {st['timestep_mode']}")
        for sb_id in st.get("sim_bricks", []):
            sb = repo.sim[sb_id][1]
            lines.append(f"; >>> Brick: {sb_id} ({sb['title']})")
            if sb.get("template_ref"):
                lines.append(f";     Template Ref: {sb['template_ref']}")
            for cmd in sb.get("snippet_commands", []):
                lines.append(cmd)
            for gate in sb.get("stage_gates", []):
                lines.append(f"; [Stage-Gate:{gate['stage']}] ASSERT: {'; '.join(gate['asserts'])}")
        lines.append("")
    return "\n".join(lines)


def preflight_script(script_path: Path, repo: BrickRepository) -> dict[str, Any]:
    """Parse @bricks/@papers/@composition/@run_mode headers from a .p3dat/.p3fis script and enforce brick gates."""
    text = script_path.read_text(encoding="utf-8", errors="replace")
    bricks: list[str] = []
    papers: list[str] = []
    comp_id: str | None = None
    run_mode = "production"
    for line in text.splitlines()[:40]:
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

    overrides: dict[str, Any] = {}
    if comp_id and comp_id in repo.compositions:
        overrides = repo.compositions[comp_id][1].get("parameter_overrides", {})

    mounted_sb: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    grade_c_blockers: list[dict[str, Any]] = []

    for sb_id in bricks:
        if sb_id not in repo.sim:
            violations.append({"code": "UNKNOWN_SIM_BRICK", "brick_id": sb_id})
        else:
            mounted_sb.append(repo.sim[sb_id][1])

    violations.extend(check_script_against_bricks(text, mounted_sb))

    if run_mode == "production":
        for pid in papers:
            if pid not in repo.papers:
                violations.append({"code": "UNKNOWN_PAPER_CARD", "paper_id": pid})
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
                        "reason": c_item.get("reason"),
                    })

    exit_code = 2 if grade_c_blockers else (1 if violations else 0)
    return {
        "script": str(script_path),
        "composition_id": comp_id,
        "run_mode": run_mode,
        "bricks": bricks,
        "papers": papers,
        "status": "PASS" if exit_code == 0 else ("BLOCKED_GRADE_C" if exit_code == 2 else "FAIL"),
        "exit_code": exit_code,
        "grade_c_blockers": grade_c_blockers,
        "violations": violations,
    }


def _cjk_bigram_tokens(text: str) -> str:
    """Append CJK 2-grams/3-grams so SQLite default unicode61 FTS5 matches Chinese substrings with zero DDL changes."""
    cjk_runs = re.findall(r"[\u4e00-\u9fff]{2,}", text)
    grams: set[str] = set()
    for run in cjk_runs:
        for n in (2, 3, 4):
            if len(run) >= n:
                for i in range(len(run) - n + 1):
                    grams.add(run[i : i + n])
    return text + "\n" + " ".join(sorted(grams))


def ensure_fts_schema(db_path: Path) -> None:
    """Exact table DDL matching lu/main src/itasca_geolab/knowledge/fts_store.py."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path, timeout=15.0) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS entries_meta (
                id TEXT PRIMARY KEY,
                title TEXT,
                software TEXT,
                version TEXT,
                collection TEXT,
                kind TEXT,
                evidence_status TEXT,
                path TEXT,
                updated_at TEXT,
                payload_json TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
                id UNINDEXED,
                title,
                software,
                version,
                collection,
                kind,
                path,
                search_text
            )
            """
        )
        conn.commit()


def build_fts_entries(repo: BrickRepository) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for bid, (fp, doc) in repo.theory.items():
        eq_txt = " ".join(f"{e['eq_id']} {e['name']} {e['latex']}" for e in doc.get("equations", []))
        raw_text = " ".join([
            bid, doc["title"], doc.get("summary_zh", ""), doc["family"],
            " ".join(doc.get("domain_tags", [])), eq_txt,
            " ".join(doc.get("assumptions", [])),
        ])
        entries.append({
            "id": bid,
            "title": doc["title"],
            "software": "theory",
            "version": doc["schema_version"],
            "collection": "parity_bricks",
            "kind": "theory_brick",
            "evidence_status": doc["evidence_status"],
            "path": str(fp),
            "payload": doc,
            "search_text": _cjk_bigram_tokens(raw_text)[:16000],
        })
    for bid, (fp, doc) in repo.sim.items():
        ap_txt = " ".join(f"{a['rule_id']} {a['reason']}" for a in doc.get("forbidden_antipatterns", []))
        pl_txt = " ".join(f"{p['theory_ref']} {p['code_ref']}" for p in doc.get("parity_links", []))
        slot_txt = " ".join(s["name"] for s in doc.get("param_slots", []))
        raw_text = " ".join([
            bid, doc["title"], doc["layer"], doc["software"],
            " ".join(doc.get("domain_tags", [])), ap_txt, pl_txt, slot_txt,
        ])
        entries.append({
            "id": bid,
            "title": doc["title"],
            "software": doc["software"],
            "version": doc["version_min"],
            "collection": "parity_bricks",
            "kind": "sim_brick",
            "evidence_status": doc["evidence_status"],
            "path": str(fp),
            "payload": doc,
            "search_text": _cjk_bigram_tokens(raw_text)[:16000],
        })
    for pid, (fp, doc) in repo.papers.items():
        aliases = " ".join(doc.get("source_ocr", {}).get("case_alias", []))
        c_slots = " ".join(
            f"{c['slot']} {c['reason']}" for c in doc.get("parameters", {}).get("grade_C_missing_calibrate", [])
        )
        raw_text = " ".join([
            pid, doc["title"], doc.get("authors", ""), doc.get("journal", ""),
            aliases, " ".join(doc.get("theory_bricks", [])), " ".join(doc.get("sim_bricks", [])), c_slots,
        ])
        entries.append({
            "id": pid,
            "title": doc["title"],
            "software": "pfc3d",
            "version": "9.0",
            "collection": "parity_bricks",
            "kind": "paper_card",
            "evidence_status": doc["evidence_status"],
            "path": str(fp),
            "payload": doc,
            "search_text": _cjk_bigram_tokens(raw_text)[:16000],
        })
    return entries


def index_fts(root: Path, db_path: Path) -> dict[str, Any]:
    repo = BrickRepository(root)
    entries = build_fts_entries(repo)
    ensure_fts_schema(db_path)
    now_s = dt.datetime.now(dt.timezone.utc).isoformat()
    with sqlite3.connect(db_path, timeout=15.0) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        for e in entries:
            payload_str = json.dumps(e["payload"], ensure_ascii=False)
            conn.execute(
                """
                INSERT INTO entries_meta (id, title, software, version, collection, kind, evidence_status, path, updated_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title=excluded.title, software=excluded.software, version=excluded.version,
                    collection=excluded.collection, kind=excluded.kind,
                    evidence_status=excluded.evidence_status, path=excluded.path,
                    updated_at=excluded.updated_at, payload_json=excluded.payload_json
                """,
                (
                    e["id"], e["title"], e["software"], e["version"], e["collection"],
                    e["kind"], e["evidence_status"], e["path"], now_s, payload_str,
                ),
            )
            conn.execute("DELETE FROM entries_fts WHERE id = ?", (e["id"],))
            conn.execute(
                "INSERT INTO entries_fts (id, title, software, version, collection, kind, path, search_text) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    e["id"], e["title"], e["software"], e["version"], e["collection"],
                    e["kind"], e["path"], e["search_text"],
                ),
            )
        conn.commit()
    return {"db": str(db_path), "indexed": len(entries)}


def _sanitize_query(raw: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_\-\.]+|[\u4e00-\u9fff]+", raw.strip())
    expanded: list[str] = []
    for tok in tokens:
        if re.fullmatch(r"[\u4e00-\u9fff]{5,}", tok):
            # Split long CJK phrase into overlapping 2-3 char tokens matching index bigrams
            expanded.extend([f'"{tok[i:i+2]}"' for i in range(0, len(tok) - 1, 2)])
        else:
            expanded.append(f'"{tok}"')
    return " AND ".join(expanded) if expanded else '""'


def search_fts_db(db_path: Path, query: str, kind: str | None = None, limit: int = 8) -> list[dict[str, Any]]:
    q = _sanitize_query(query)
    with sqlite3.connect(db_path, timeout=15.0) as conn:
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.row_factory = sqlite3.Row
        sql = (
            "SELECT m.id, m.title, m.software, m.collection, m.kind, m.evidence_status, m.path, "
            "bm25(entries_fts) AS rank "
            "FROM entries_fts JOIN entries_meta m ON entries_fts.id = m.id "
            "WHERE entries_fts MATCH ? "
        )
        params: list[Any] = [q]
        if kind:
            sql += "AND lower(m.kind) = ? "
            params.append(kind.strip().lower())
        sql += "ORDER BY rank ASC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def export_moc(root: Path, out_path: Path) -> None:
    repo = BrickRepository(root)
    lines = [
        "# 理论-仿真双栖积木库总览（自动单向生成 · 只读视图）",
        "",
        "> 本文件由 `brick_cli.py export-moc` 单向导出；唯一正本（SSOT）为 `own-library/parity-bricks/*.json`，严禁在此双写。",
        "",
        "## 一、Theory Bricks（理论原子块）",
        "",
        "| Brick ID | 家族 | 名称 | 状态 | 核心方程数 |",
        "| :--- | :--- | :--- | :--- | :---: |",
    ]
    for bid, (_, doc) in sorted(repo.theory.items()):
        lines.append(f"| `{bid}` | `{doc['family']}` | {doc['title']} | `{doc['evidence_status']}` | {len(doc['equations'])} |")

    lines += [
        "",
        "## 二、Sim Bricks（仿真原语块与状态机约束）",
        "",
        "| Brick ID | 分层 | 阶段 / 时步约束 | 反模式数 | 绑定母版 |",
        "| :--- | :--- | :--- | :---: | :--- |",
    ]
    for bid, (_, doc) in sorted(repo.sim.items()):
        lc = doc["lifecycle"]
        ts = lc["timestep_regime"]["required_mode"]
        tpl = doc.get("template_ref", "—")
        lines.append(f"| `{bid}` | `{doc['layer']}` | `{lc['phase']}` / `{ts}` | {len(doc['forbidden_antipatterns'])} | `{tpl}` |")

    lines += [
        "",
        "## 三、Paper Parity Cards（A/B/C 三级参数隔离台账）",
        "",
        "| Paper ID | 别名 | 标题 | A 级实值 | B 级判据 | C 级缺失标定项（状态） |",
        "| :--- | :--- | :--- | :---: | :---: | :--- |",
    ]
    for pid, (_, doc) in sorted(repo.papers.items()):
        p = doc["parameters"]
        aliases = ", ".join(doc["source_ocr"].get("case_alias", []))
        c_desc = "; ".join(f"`{c['slot']}`({c['status']})" for c in p["grade_C_missing_calibrate"]) or "无"
        lines.append(
            f"| `{pid}` | `{aliases}` | {doc['title']} | {len(p['grade_A_verbatim'])} | {len(p['grade_B_morphological'])} | {c_desc} |"
        )

    lines += [
        "",
        "## 四、Parity Links（理论 ↔ 代码 ↔ 探针强绑定）",
        "",
        "| Link ID | Theory Ref | Code Ref | 离散化假设 |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for bid, (_, doc) in sorted(repo.sim.items()):
        for pl in doc.get("parity_links", []):
            lines.append(f"| `{pl['link_id']}` | `{pl['theory_ref']}` | `{pl['code_ref']}` | {pl['discretization_note']} |")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Theory-Simulation Parity Bricks CLI v1.0")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_val = sub.add_parser("validate", help="Validate all bricks, cross-refs, and analytical math checks")
    p_val.add_argument("root", type=Path)

    p_cmp = sub.add_parser("compose-check", help="Validate composition manifest and optionally emit skeleton")
    p_cmp.add_argument("composition", type=Path)
    p_cmp.add_argument("--root", type=Path, required=True)
    p_cmp.add_argument("--script", type=Path, default=None)
    p_cmp.add_argument("--emit-skeleton", type=Path, default=None)

    p_pre = sub.add_parser("preflight", help="Run brick-aware preflight gate on a .p3dat/.p3fis script")
    p_pre.add_argument("script", type=Path)
    p_pre.add_argument("--root", type=Path, required=True)

    p_idx = sub.add_parser("index-fts", help="Index parity bricks into lu/main compatible SQLite FTS5")
    p_idx.add_argument("root", type=Path)
    p_idx.add_argument("--db", type=Path, required=True)

    p_sea = sub.add_parser("search-fts", help="Search indexed parity bricks via FTS5")
    p_sea.add_argument("query", type=str)
    p_sea.add_argument("--db", type=Path, required=True)
    p_sea.add_argument("--kind", type=str, default=None)
    p_sea.add_argument("--limit", type=int, default=8)

    p_moc = sub.add_parser("export-moc", help="Export read-only Obsidian MOC Markdown view")
    p_moc.add_argument("root", type=Path)
    p_moc.add_argument("--out", type=Path, required=True)

    args = parser.parse_args(argv)

    if args.cmd == "validate":
        res = validate_repository(args.root)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["status"] == "PASS" else 1

    if args.cmd == "compose-check":
        repo = BrickRepository(args.root)
        comp_doc = load_doc(args.composition)
        script_txt = args.script.read_text(encoding="utf-8", errors="replace") if args.script else None
        res = compose_check(comp_doc, repo, script_text=script_txt)
        if res["exit_code"] == 0 and args.emit_skeleton:
            skel = emit_skeleton(comp_doc, repo)
            # Self-verify generated skeleton before declaring PASS
            self_chk = compose_check(comp_doc, repo, script_text=skel)
            if self_chk["exit_code"] != 0:
                print(json.dumps(self_chk, ensure_ascii=False, indent=2))
                return self_chk["exit_code"]
            args.emit_skeleton.parent.mkdir(parents=True, exist_ok=True)
            args.emit_skeleton.write_text(skel, encoding="utf-8")
            res["emitted_skeleton"] = str(args.emit_skeleton)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return res["exit_code"]

    if args.cmd == "preflight":
        repo = BrickRepository(args.root)
        res = preflight_script(args.script, repo)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return res["exit_code"]

    if args.cmd == "index-fts":
        res = index_fts(args.root, args.db)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "search-fts":
        hits = search_fts_db(args.db, args.query, kind=args.kind, limit=args.limit)
        print(json.dumps(hits, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "export-moc":
        export_moc(args.root, args.out)
        print(json.dumps({"exported": str(args.out)}, ensure_ascii=False))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
