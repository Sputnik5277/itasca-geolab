"""M2 Theory Specification Validator, Safe Piecewise AST Evaluator & B2 Handoff Validator."""
from __future__ import annotations

import ast
from typing import Any, Sequence

from . import theory_oracle
from .engine import safe_eval_math

VALID_EVIDENCE_TIERS = frozenset({
    "paper_self_contradiction",
    "physics_inference",
    "calibration_fill",
})
FIVE_SLOTS: tuple[str, ...] = (
    "S1_geometry",
    "S2_constitutive",
    "S3_field_or_defect_plugin",
    "S4_boundary",
    "S5_loading",
)
ORACLE_ALLOWLIST: dict[str, Any] = {
    "newman_2d_3d_diffusion": theory_oracle.newman_2d_3d_diffusion,
    "xrd_4x4_cohesion_mean": theory_oracle.xrd_4x4_cohesion_mean,
    "ding2026_imbibition_props": theory_oracle.ding2026_imbibition_props,
    "hondros_brazilian_bts": theory_oracle.hondros_brazilian_bts,
    "fang2026_triaxial_damage": theory_oracle.fang2026_triaxial_damage,
}


class TheoryAuditError(ValueError):
    """Raised when M2 physical bounds, unit checks, or equation assertions fail."""


def safe_eval_condition(cond: str, env: dict[str, float]) -> bool:
    """Safely evaluate boolean comparison expressions over numeric variables (no exec)."""
    c = (cond or "").strip().lower()
    if c in ("else", "otherwise", "true"):
        return True
    if c == "false":
        return False
    tree = ast.parse(cond, mode="eval")

    def _eval_cmp(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _eval_cmp(node.body)
        if isinstance(node, ast.BoolOp):
            vals = [_eval_cmp(v) for v in node.values]
            if isinstance(node.op, ast.And):
                return all(bool(v) for v in vals)
            if isinstance(node.op, ast.Or):
                return any(bool(v) for v in vals)
            raise ValueError(f"Unsupported BoolOp: {type(node.op).__name__}")
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return not bool(_eval_cmp(node.operand))
        if isinstance(node, ast.Compare):
            left = safe_eval_math(ast.unparse(node.left), env)
            for op, comp in zip(node.ops, node.comparators):
                right = safe_eval_math(ast.unparse(comp), env)
                ok = (
                    (isinstance(op, ast.Lt) and left < right)
                    or (isinstance(op, ast.LtE) and left <= right)
                    or (isinstance(op, ast.Gt) and left > right)
                    or (isinstance(op, ast.GtE) and left >= right)
                    or (isinstance(op, ast.Eq) and left == right)
                    or (isinstance(op, ast.NotEq) and left != right)
                )
                if not ok:
                    return False
                left = right
            return True
        raise ValueError(f"Disallowed condition AST node: {type(node).__name__}")

    return bool(_eval_cmp(tree))


def safe_eval_piecewise(branches: Sequence[dict[str, str]], env: dict[str, float]) -> float:
    """Evaluate ordered piecewise branches ([{'when': ..., 'expr': ...}]) via safe AST evaluation."""
    if not branches:
        raise ValueError("Empty piecewise branches")
    for br in branches:
        if safe_eval_condition(str(br.get("when") or "else"), env):
            return safe_eval_math(str(br["expr"]), env)
    raise ValueError("No piecewise branch matched current environment")


def validate_theory_spec(spec: dict[str, Any]) -> list[str]:
    """Validate theory_spec.v1 schema: mandatory unit + physical_bounds on variables & equations."""
    errs: list[str] = []
    if str(spec.get("schema_version") or "") != "theory_spec.v1":
        errs.append("theory_spec.schema_version must be 'theory_spec.v1'")
    if not str(spec.get("case_id") or "").strip():
        errs.append("theory_spec.case_id is required")

    variables = spec.get("variables")
    if not isinstance(variables, dict) or not variables:
        errs.append("theory_spec.variables must be a non-empty dict declaring unit and physical_bounds")
    else:
        constants = spec.get("constants") or {}
        for var_name, meta in variables.items():
            if not isinstance(meta, dict):
                errs.append(f"variable {var_name!r}: metadata must be dict")
                continue
            unit = str(meta.get("unit") or "").strip()
            bounds = meta.get("physical_bounds")
            if not unit:
                errs.append(f"variable {var_name!r}: missing mandatory 'unit'")
            if (
                not isinstance(bounds, (list, tuple))
                or len(bounds) != 2
                or not all(isinstance(x, (int, float)) for x in bounds)
                or float(bounds[0]) > float(bounds[1])
            ):
                errs.append(f"variable {var_name!r}: invalid physical_bounds (expected [lo, hi])")
            elif var_name in constants and isinstance(constants[var_name], (int, float)):
                val = float(constants[var_name])
                if val < float(bounds[0]) or val > float(bounds[1]):
                    errs.append(
                        f"constant {var_name}={val} ({unit}) outside physical_bounds [{bounds[0]}, {bounds[1]}] "
                        "(check MPa/GPa or unit scale mismatch)"
                    )

    for link in spec.get("errata_links") or []:
        if not isinstance(link, dict):
            errs.append("errata_links entries must be dicts")
            continue
        tier = str(link.get("evidence_tier") or "").strip()
        if tier not in VALID_EVIDENCE_TIERS:
            errs.append(f"errata_link {link.get('errata_id')}: invalid evidence_tier={tier!r}")

    eqs = spec.get("equations")
    if not isinstance(eqs, list) or not eqs:
        errs.append("theory_spec.equations must be a non-empty list")
    else:
        for eq in eqs:
            if not isinstance(eq, dict) or not eq.get("eq_id"):
                errs.append("each equation requires eq_id")
                continue
            eid = str(eq["eq_id"])
            if not str(eq.get("output_unit") or "").strip():
                errs.append(f"{eid}: missing output_unit")
            ob = eq.get("physical_bounds")
            if not isinstance(ob, (list, tuple)) or len(ob) != 2 or float(ob[0]) > float(ob[1]):
                errs.append(f"{eid}: missing/invalid output physical_bounds [lo, hi]")
            if not (eq.get("expr") or eq.get("piecewise") or eq.get("oracle_ref")):
                errs.append(f"{eid}: must specify one of 'expr', 'piecewise', or 'oracle_ref'")
    return errs


def _eval_equation_value(eq: dict[str, Any], env: dict[str, float]) -> float:
    for step in eq.get("intermediate") or []:
        env[str(step["var"])] = safe_eval_math(str(step["expr"]), env)
    if eq.get("piecewise"):
        return safe_eval_piecewise(eq["piecewise"], env)
    if eq.get("expr"):
        return safe_eval_math(str(eq["expr"]), env)
    raise ValueError(f"Equation {eq.get('eq_id')} missing expr/piecewise")


def _check_assertions(
    eq: dict[str, Any],
    *,
    pts: list[tuple[float, float]] | None,
    scalar_val: float | None,
    base_env: dict[str, float],
) -> list[str]:
    eid = str(eq["eq_id"])
    fails: list[str] = []
    sweep = eq.get("sweep") or {}
    svar = str(sweep.get("var") or "")

    ob = eq.get("physical_bounds")
    if isinstance(ob, (list, tuple)) and len(ob) == 2:
        lo, hi = float(ob[0]), float(ob[1])
        if pts is not None:
            for xv, yv in pts:
                if yv < lo - 1e-9 or yv > hi + 1e-9:
                    fails.append(f"{eid}: at {svar}={xv}, value={yv:.5g} outside physical_bounds [{lo}, {hi}]")
                    break
        elif scalar_val is not None:
            if scalar_val < lo - 1e-9 or scalar_val > hi + 1e-9:
                fails.append(f"{eid}: scalar={scalar_val:.5g} outside physical_bounds [{lo}, {hi}]")

    for chk in eq.get("assertions") or []:
        kind = str(chk.get("kind") or "")
        if kind == "boundary_at":
            if not svar:
                fails.append(f"{eid}: boundary_at requires sweep.var")
                continue
            env = dict(base_env)
            env[svar] = float(chk["x"])
            got = _eval_equation_value(eq, env)
            exp = float(chk["expected"])
            tol = float(chk.get("tol", 1e-3))
            if abs(got - exp) > tol:
                fails.append(f"{eid}: boundary_at({svar}={chk['x']}) got {got:.5g} != {exp} (tol={tol})")
        elif kind == "range":
            lo, hi = float(chk["min"]), float(chk["max"])
            vals = [y for _, y in pts] if pts is not None else ([scalar_val] if scalar_val is not None else [])
            for v in vals:
                if v < lo - 1e-9 or v > hi + 1e-9:
                    fails.append(f"{eid}: value={v:.5g} outside range [{lo}, {hi}]")
                    break
        elif kind == "inequality":
            lhs = float(base_env[chk["lhs"]]) if chk["lhs"] in base_env else float(scalar_val or 0.0)
            rhs = float(base_env[chk["rhs"]]) if chk["rhs"] in base_env else float(chk["rhs"])
            op = str(chk.get("op") or ">")
            ok = (
                (op == ">" and lhs > rhs)
                or (op == ">=" and lhs >= rhs)
                or (op == "<" and lhs < rhs)
                or (op == "<=" and lhs <= rhs)
            )
            if not ok:
                fails.append(f"{eid}: inequality failed ({chk['lhs']}={lhs} {op} {chk['rhs']}={rhs})")
        elif kind in ("monotonic", "assert_monotonic"):
            if not pts or len(pts) < 2:
                fails.append(f"{eid}: assert_monotonic requires >=2 sweep points")
                continue
            ys = [p[1] for p in pts]
            d = str(chk.get("direction") or "non_increasing")
            if d == "non_increasing" and any(ys[i + 1] > ys[i] + 1e-9 for i in range(len(ys) - 1)):
                fails.append(f"{eid}: expected non_increasing, got {[round(y, 4) for y in ys[:6]]}")
            elif d == "non_decreasing" and any(ys[i + 1] < ys[i] - 1e-9 for i in range(len(ys) - 1)):
                fails.append(f"{eid}: expected non_decreasing, got {[round(y, 4) for y in ys[:6]]}")
            elif d == "strictly_increasing" and any(ys[i + 1] <= ys[i] + 1e-12 for i in range(len(ys) - 1)):
                fails.append(f"{eid}: expected strictly_increasing")
            elif d == "strictly_decreasing" and any(ys[i + 1] >= ys[i] - 1e-12 for i in range(len(ys) - 1)):
                fails.append(f"{eid}: expected strictly_decreasing")
        elif kind == "assert_peak_exists":
            if not pts or len(pts) < 3:
                fails.append(f"{eid}: assert_peak_exists requires >=3 sweep points")
                continue
            peak_idx = max(range(len(pts)), key=lambda i: pts[i][1])
            px, py = pts[peak_idx]
            if peak_idx == 0 or peak_idx == len(pts) - 1 or not (py > pts[0][1] + 1e-9 and py > pts[-1][1] + 1e-9):
                fails.append(f"{eid}: assert_peak_exists failed (peak not interior maximum)")
                continue
            if "min_peak_x" in chk and px < float(chk["min_peak_x"]):
                fails.append(f"{eid}: peak x={px} < min_peak_x={chk['min_peak_x']}")
            if "max_peak_x" in chk and px > float(chk["max_peak_x"]):
                fails.append(f"{eid}: peak x={px} > max_peak_x={chk['max_peak_x']}")
            if "min_peak_y" in chk and py < float(chk["min_peak_y"]):
                fails.append(f"{eid}: peak y={py} < min_peak_y={chk['min_peak_y']}")
            if "max_peak_y" in chk and py > float(chk["max_peak_y"]):
                fails.append(f"{eid}: peak y={py} > max_peak_y={chk['max_peak_y']}")
        else:
            fails.append(f"{eid}: unsupported assertion kind={kind!r}")
    return fails


def evaluate_theory_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Deterministically evaluate theory_spec.v1 equations and run all physical/unit assertions."""
    violations = validate_theory_spec(spec)
    if violations:
        return {"ok": False, "violations": violations, "equations": {}}

    variables = spec.get("variables") or {}
    constants = dict(spec.get("constants") or {})
    eq_outputs: dict[str, Any] = {}

    for eq in spec.get("equations") or []:
        eid = str(eq["eq_id"])
        base_env = {k: float(v) for k, v in constants.items() if isinstance(v, (int, float))}
        for k, v in (eq.get("local_constants") or {}).items():
            if isinstance(v, (int, float)):
                base_env[str(k)] = float(v)

        pts: list[tuple[float, float]] | None = None
        scalar_val: float | None = None
        if eq.get("oracle_ref"):
            oref = eq["oracle_ref"]
            fn_name = str(oref.get("func") or "")
            fn = ORACLE_ALLOWLIST.get(fn_name)
            if fn is None:
                violations.append(f"{eid}: disallowed oracle_ref.func={fn_name!r}")
                continue
            out = fn(**dict(oref.get("kwargs") or {}))
            if isinstance(out, dict) and isinstance(out.get("points"), list):
                pts = [(float(x), float(y)) for x, y in out["points"]]
            elif isinstance(out, list):
                pts = [(float(x), float(y)) for x, y in out]
            elif isinstance(out, (int, float)):
                scalar_val = float(out)
            else:
                violations.append(f"{eid}: oracle_ref {fn_name!r} returned unsupported payload")
                continue
        elif eq.get("sweep"):
            sw = eq["sweep"]
            svar = str(sw["var"])
            vals = [float(x) for x in sw["values"]]
            if svar in variables and isinstance(variables[svar].get("physical_bounds"), (list, tuple)):
                vlo, vhi = float(variables[svar]["physical_bounds"][0]), float(variables[svar]["physical_bounds"][1])
                if any(v < vlo - 1e-9 or v > vhi + 1e-9 for v in vals):
                    violations.append(f"{eid}: sweep variable {svar} outside physical_bounds [{vlo}, {vhi}]")
                    continue
            pts = []
            for xv in vals:
                env = dict(base_env)
                env[svar] = xv
                pts.append((xv, _eval_equation_value(eq, env)))
        else:
            scalar_val = _eval_equation_value(eq, dict(base_env))

        eq_fails = _check_assertions(eq, pts=pts, scalar_val=scalar_val, base_env=base_env)
        violations.extend(eq_fails)
        eq_outputs[eid] = {
            "name": str(eq.get("name") or eid),
            "output_unit": str(eq.get("output_unit") or "-"),
            "points": pts,
            "scalar": scalar_val,
            "passed": len(eq_fails) == 0,
        }

    return {"ok": len(violations) == 0, "violations": violations, "equations": eq_outputs}


def validate_theory_to_sim_handoff(handoff: dict[str, Any]) -> list[str]:
    """Validate B2 5-slot theory_to_sim_handoff.v1 + required_monitor_probes."""
    errs: list[str] = []
    if str(handoff.get("schema_version") or "") != "theory_to_sim_handoff.v1":
        errs.append("handoff.schema_version must be 'theory_to_sim_handoff.v1'")
    slots = handoff.get("slots")
    if not isinstance(slots, dict):
        errs.append("handoff.slots must be dict")
    else:
        for slot_name in FIVE_SLOTS:
            items = slots.get(slot_name)
            if not isinstance(items, list) or not items:
                errs.append(f"handoff.slots.{slot_name} must be a non-empty list")
                continue
            for it in items:
                if str(it.get("tier") or "") not in ("A", "B", "C"):
                    errs.append(f"{slot_name}.{it.get('param')}: invalid tier={it.get('tier')!r}")
                if not isinstance(it.get("engine_bindings"), dict) or not it["engine_bindings"]:
                    errs.append(f"{slot_name}.{it.get('param')}: missing engine_bindings")
    probes = handoff.get("required_monitor_probes")
    if not isinstance(probes, list) or not probes:
        errs.append("handoff.required_monitor_probes must be a non-empty list for M4/M5 bridging")
    else:
        for pr in probes:
            if not pr.get("probe_id") or not pr.get("quantities"):
                errs.append(f"probe missing probe_id or quantities: {pr}")
    if not isinstance(handoff.get("relaxed_assumptions"), list) or not handoff["relaxed_assumptions"]:
        errs.append("handoff.relaxed_assumptions must be non-empty")
    if not isinstance(handoff.get("pending_c_tier_calibration"), list):
        errs.append("handoff.pending_c_tier_calibration must be a list")
    return errs
