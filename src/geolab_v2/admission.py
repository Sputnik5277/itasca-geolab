from __future__ import annotations
import ast
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .capabilities import CapabilityRegistry
from .decision_log import append_decision_records, build_decision_record, resolve_enforcement_action

_DAT_CALL_RE = re.compile(r"(?i)^\s*(?:program\s+)?call\s+(?:'([^']+)'|\"([^\"]+)\"|(\S+))")


def _strip_continuation_inline_comment(line: str) -> tuple[str, bool]:
    """Quote-aware removal of trailing ';...' comments after '...' continuation marker (fixes B3-M1)."""
    in_quote: str | None = None
    semi_pos = -1
    for i, ch in enumerate(line):
        if in_quote:
            if ch == in_quote:
                in_quote = None
        else:
            if ch in ("'", '"'):
                in_quote = ch
            elif ch == ";":
                semi_pos = i
                break
    if semi_pos == -1:
        return line, False
    before = line[:semi_pos].rstrip()
    if before.endswith("..."):
        return before, True
    return line, False


@dataclass
class AdmissionViolation:
    rule_id: str
    severity: str
    line: int
    message: str
    remediation: str
    evidence_id: str = ""
    source_file: str = "<inline>"
    enforcement_action: str = "deny"


@dataclass
class AdmissionResult:
    admitted: bool
    product: str
    driver: str
    operation: str
    mutated_script: str
    mutations_applied: list[str] = field(default_factory=list)
    violations: list[AdmissionViolation] = field(default_factory=list)
    recommended_threads: int = 8
    trace_id: str = ""
    lineage_receipt: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "admitted": self.admitted,
            "trace_id": self.trace_id,
            "product": self.product,
            "driver": self.driver,
            "operation": self.operation,
            "mutations_applied": list(self.mutations_applied),
            "recommended_threads": self.recommended_threads,
            "violations": [v.__dict__ for v in self.violations],
            "lineage_receipt": dict(self.lineage_receipt),
        }


class AdmissionPipeline:
    """Single Mutating -> Validating AdmissionPipeline backed by CapabilityRegistry (B3 hardened)."""

    def __init__(self, registry: CapabilityRegistry | None = None) -> None:
        self.registry = registry or CapabilityRegistry()

    def evaluate(
        self,
        *,
        product: str,
        script_text: str,
        operation: str = "solve",
        language: str = "dat",
        concurrent_workers: int = 1,
        inject_threads: bool = True,
        work_dir: Path | str | None = None,
        sav_origin: str | None = None,
        trace_id: str | None = None,
        enforcement_policy: dict[str, str] | None = None,
        decision_log_path: Path | None = None,
        source: str = "submit",
        record_decision: bool = True,
        bypass_auto_rules: list[str] | tuple[str, ...] | None = None,
        auto_rules_path: Path | None = None,
        case_id: str = "", expected_sav_name: str | None = None,
    ) -> AdmissionResult:
        eff_trace_id = (trace_id or "").strip() or f"trc-{uuid.uuid4().hex[:12]}"
        cap = self.registry.get_product(product)
        driver = self.registry.route_driver(product, operation)
        rec_threads = self.registry.recommend_threads(product, concurrent_workers)
        mutations: list[str] = []
        text = script_text.replace("\r\n", "\n").replace("\r", "\n")

        # --- Stage 1: Mutating Admission ---
        if language == "dat":
            new_lines: list[str] = []
            fixed_cont = 0
            for ln in text.split("\n"):
                fixed_ln, changed = _strip_continuation_inline_comment(ln)
                if changed:
                    fixed_cont += 1
                new_lines.append(fixed_ln)
            if fixed_cont:
                text = "\n".join(new_lines)
                mutations.append(f"M1_STRIP_CONTINUATION_INLINE_COMMENT({fixed_cont} lines)")

            if (
                inject_threads
                and operation == "solve"
                and driver == "ConsoleBatchDriver"
                and not re.search(r"(?im)^\s*program\s+threads\b", text)
            ):
                text = f"program threads {rec_threads}\n" + text
                mutations.append(f"M2_INJECT_THREAD_KNEE(program threads {rec_threads})")

        # --- Stage 2: Validating Admission ---
        violations: list[AdmissionViolation] = []

        # V0: Capability-driven console_sav_handoff_safe enforcement (closes dead-config gap!)
        if operation == "render" and sav_origin in (None, "console"):
            if cap.console_sav_handoff_safe is not True:
                violations.append(AdmissionViolation(
                    rule_id="CAPABILITY_CONSOLE_SAV_HANDOFF_UNSAFE",
                    severity="CRITICAL",
                    line=1,
                    message=(
                        f"{cap.product} {cap.version} console_sav_handoff_safe={cap.console_sav_handoff_safe!r} "
                        f"({cap.console_sav_bug or 'unverified console .sav restore'})."
                    ),
                    remediation="Flush metrics in-memory during headless console solve, or pass sav_origin='gui' from a GUI-saved CAS .sav.",
                    evidence_id="error:20261116T032415:d7208e6fcb",
                ))

        # V1: Python AST scan blocking Import, ImportFrom, __import__, importlib.import_module, exec/eval
        if language == "python":
            self._check_python_ast_plot_guard(text, violations)

        # V2: Declarative REA 151 rules (recursively expanding .dat `program call` / `call` targets!)
        sources: list[tuple[str, str]] = [("<inline>", text)]
        if language == "dat":
            self._expand_dat_calls(text, Path(work_dir) if work_dir else None, sources, violations, seen=set())

        _has_pure_crlf_inline = ("\r\n" in script_text) and ("\n" not in script_text.replace("\r\n", ""))
        for src_name, src_text in sources:
            src_lang = "python" if src_name.lower().endswith(".py") else language
            self._apply_capability_rules(cap.product, driver, src_lang, src_name, src_text, violations)
            lint_text = src_text.replace("\n", "\r\n") if (src_name == "<inline>" and _has_pure_crlf_inline) else src_text
            self._apply_rea151_full_linter(cap.product, src_lang, src_name, lint_text, violations)
            if expected_sav_name and operation == "solve":
                from .preflight_contract_rules import check_rule84_expected_sav
                violations.extend(AdmissionViolation(rule_id=h["rule"], severity="CRITICAL", message=h["msg"], remediation=h["fix_action"]) for h in check_rule84_expected_sav(lint_text, expected_sav_name=expected_sav_name))
            if src_lang == "dat":
                from itasca_geolab.monitor.hook_probes import check_m3_m4_script_guards
                for mv in check_m3_m4_script_guards(src_text, product=cap.product):
                    violations.append(AdmissionViolation(
                        rule_id=str(mv["rule_id"]),
                        severity=str(mv["severity"]),
                        line=int(mv["line"]),
                        message=str(mv["message"]),
                        remediation=str(mv["remediation"]),
                        source_file=src_name,
                    ))

        if language == "dat":
            self._apply_phase_plan_gate(script_text, Path(work_dir) if work_dir else None, sources, violations)

        # V2.5: Declarative Auto-RSI rules (rsi_rules_auto.json) across inline + expanded program-call sources
        from .rsi_promoter import load_auto_rules
        from itasca_geolab.code.rea151_rsi_rules import (
            extract_python_command_calls,
            strip_comments_safe,
            strip_non_command_quotes,
        )
        _auto_rules = load_auto_rules(auto_rules_path)
        _auto_stage_map: dict[str, str] = {}
        if _auto_rules:
            _auto_sources: list[tuple[str, list[tuple[int, str]]]] = []
            for _sname, _stext in sources:
                _sext = ".py" if (language == "python" and _sname == "<inline>") else (Path(_sname).suffix.lower() or ".dat")
                _slines = [(ln, strip_non_command_quotes(c, _sext)) for ln, c in strip_comments_safe(_stext, _sext)]
                if _sext == ".py":
                    _slines.extend(extract_python_command_calls(_stext))
                _auto_sources.append((_sname, _slines))
            for ar in _auto_rules:
                _prods = ar.get("products") or []
                if _prods and cap.product not in _prods:
                    continue
                _rid = str(ar.get("rule_id") or "")
                _st = str(ar.get("stage") or "dryrun").lower()
                if not _rid or _st not in ("held", "dryrun", "warn", "deny"):
                    continue
                _auto_stage_map[_rid] = "dryrun" if _st == "held" else _st
                try:
                    _apat = re.compile(str(ar.get("pattern") or ""), re.IGNORECASE)
                except re.error:
                    continue
                _matched = False
                for _sname, _slines in _auto_sources:
                    for _aln, _ac in _slines:
                        if _ac.strip() and _apat.search(_ac):
                            violations.append(AdmissionViolation(
                                rule_id=_rid,
                                severity="CRITICAL" if _st == "deny" else "WARNING",
                                line=_aln,
                                message=str(ar.get("message") or _rid),
                                remediation=str(ar.get("remediation") or "Review auto-RSI hazard."),
                                evidence_id=f"auto_rsi:{ar.get('cluster_sig', '')}",
                                source_file=_sname,
                            ))
                            _matched = True
                            break
                    if _matched:
                        break

        # V2.5: Micro-skeleton static guards (rocktesting3d porosity <= 0.25 & FLAC3D radial dr <= 1.05 mm)
        if operation == "solve" and product.lower() == "pfc3d":
            m_por = re.search(r"(?im)^\s*ball\s+distribute\b[^\n]*\bporosity\s+([0-9]+(?:\.[0-9]+)?)", text)
            if m_por and float(m_por.group(1)) > 0.25:
                violations.append(AdmissionViolation(
                    rule_id="V2_PFC_POROSITY_TOO_HIGH",
                    severity="CRITICAL",
                    line=text[:m_por.start()].count("\n") + 1,
                    message=f"PFC3D ball distribute porosity={float(m_por.group(1)):.3f} > 0.25 (violates rocktesting3d dense packing standard).",
                    remediation="Use porosity in [0.15, 0.20] with matched radius range so mean coordination Z >= 9.0.",
                ))
        if operation == "solve" and product.lower() == "flac3d":
            m_cyl = re.search(
                r"(?im)^\s*zone\s+create\s+cylinder\b[^\n]*point\s+3\s*\(\s*([0-9.eE+-]+)\s*,\s*([0-9.eE+-]+)\s*,\s*([0-9.eE+-]+)\s*\)[^\n]*\bsize\s+(\d+)\s+(\d+)\s+(\d+)",
                text,
            )
            if m_cyl:
                p3 = (float(m_cyl.group(1)), float(m_cyl.group(2)), float(m_cyl.group(3)))
                m_p0 = re.search(
                    r"point\s+0\s*\(\s*([0-9.eE+-]+)\s*,\s*([0-9.eE+-]+)\s*,\s*([0-9.eE+-]+)\s*\)",
                    m_cyl.group(0),
                    re.IGNORECASE,
                )
                p0 = (float(m_p0.group(1)), float(m_p0.group(2)), float(m_p0.group(3))) if m_p0 else (0.0, 0.0, 0.0)
                r_m = ((p3[0] - p0[0]) ** 2 + (p3[1] - p0[1]) ** 2 + (p3[2] - p0[2]) ** 2) ** 0.5
                mr = int(m_cyl.group(4))
                if r_m > 0 and mr > 0 and (r_m * 1000.0 / mr) > 1.05:
                    violations.append(AdmissionViolation(
                        rule_id="V2_FLAC_RADIAL_MESH_TOO_COARSE",
                        severity="CRITICAL",
                        line=text[:m_cyl.start()].count("\n") + 1,
                        message=f"FLAC3D cylinder radial dr={r_m*1000.0/mr:.2f} mm > 1.0 mm (size {mr} for R={r_m*1000:.1f} mm).",
                        remediation="Increase radial zones (e.g., mesh_r >= 25 for R=25 mm) so dr <= 1.0 mm.",
                    ))

        # V3: Headless driver cannot execute plot bitmap export
        if driver == "ConsoleBatchDriver" and re.search(r"(?im)^\s*plot\s+export\b", text):
            violations.append(AdmissionViolation(
                rule_id="V2_HEADLESS_PLOT_EXPORT_ROUTING",
                severity="CRITICAL",
                line=1,
                message="ConsoleBatchDriver cannot export GUI plot bitmaps.",
                remediation="Save .sav in headless solve and hand off to GuiRenderSidecarDriver via CAS.",
                evidence_id="ev_b532cb2eb8374b18f6ff04256b2303441347bb7ba72ae198c93b60c4b9958946",
            ))

        from .contract_guard import check_submit_contract, is_non_bypassable_contract_rule
        for cv in check_submit_contract(case_id=case_id, work_dir=work_dir, operation=operation, source=source):
            violations.append(AdmissionViolation(**cv))
        bypass_set = {str(b).strip() for b in (bypass_auto_rules or ()) if str(b).strip()}
        eff_policy = dict(_auto_stage_map)
        if enforcement_policy:
            eff_policy.update(enforcement_policy)

        intercepted_by: list[str] = []
        warned_by: list[str] = []
        dryrun_preview: list[str] = []
        bypassed_by: list[str] = []
        decision_records: list[dict[str, Any]] = []
        for v in violations:
            if is_non_bypassable_contract_rule(v.rule_id):
                action, verdict = "deny", "DENY"
                intercepted_by.append(v.rule_id)
            elif v.rule_id.startswith(("AUTO_RSI_", "RSI_CANDIDATE_")) and v.rule_id in bypass_set:
                action = "bypass"
                verdict = "BYPASS"
                bypassed_by.append(v.rule_id)
            else:
                action = resolve_enforcement_action(v.rule_id, v.severity, eff_policy)
                if action == "deny":
                    intercepted_by.append(v.rule_id)
                    verdict = "DENY"
                elif action == "dryrun":
                    dryrun_preview.append(v.rule_id)
                    verdict = "DRYRUN"
                else:
                    warned_by.append(v.rule_id)
                    verdict = "WARN"
            v.enforcement_action = action
            decision_records.append(build_decision_record(
                trace_id=eff_trace_id,
                product=cap.product,
                operation=operation,
                source=source,
                rule_id=v.rule_id,
                enforcement_action=action,
                verdict=verdict,
                line=v.line,
                severity=v.severity,
                case_id=case_id,
            ))
        if not decision_records:
            decision_records.append(build_decision_record(
                trace_id=eff_trace_id,
                product=cap.product,
                operation=operation,
                source=source,
                rule_id="ADMISSION_CLEAN",
                enforcement_action="allow",
                verdict="ALLOW",
                line=0,
                severity="INFO",
                case_id=case_id,
            ))
        decision_written = append_decision_records(decision_records, log_path=decision_log_path) if record_decision else False
        from itasca_geolab.code.rule_catalog import RULE_CATALOG as _REA151_CATALOG
        receipt = {
            "trace_id": eff_trace_id,
            "rea151_rules_evaluated": len(_REA151_CATALOG),
            "rules_evaluated": len(_REA151_CATALOG) + len(self.registry.rules),
            "rsi_rules_active": [
                "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA",
                "PFC9_RESTORE_CHART_HISTORY_EMPTY",
                "PFC9_FREEZE_THAW_LIN_MODE_ONE",
            ],
            "intercepted_by": sorted(set(intercepted_by)),
            "warned_by": sorted(set(warned_by)),
            "dryrun_preview": sorted(set(dryrun_preview)),
            "bypassed_by": sorted(set(bypassed_by)),
            "decision_log_written": decision_written,
        }
        return AdmissionResult(
            admitted=(len(intercepted_by) == 0),
            product=cap.product,
            driver=driver,
            operation=operation,
            mutated_script=text,
            mutations_applied=mutations,
            violations=violations,
            recommended_threads=rec_threads,
            trace_id=eff_trace_id,
            lineage_receipt=receipt,
        )

    def _expand_dat_calls(
        self,
        text: str,
        base_dir: Path | None,
        sources: list[tuple[str, str]],
        violations: list[AdmissionViolation],
        *,
        seen: set[Path],
        depth: int = 0,
    ) -> None:
        if depth > 8:
            violations.append(AdmissionViolation(
                rule_id="DAT_CALL_MAX_DEPTH",
                severity="CRITICAL",
                line=1,
                message="Recursive program call depth > 8.",
                remediation="Flatten nested .dat call chain.",
            ))
            return
        for idx, raw_ln in enumerate(text.split("\n"), 1):
            ln = raw_ln.strip()
            if not ln or ln.startswith(";"):
                continue
            m = _DAT_CALL_RE.match(ln)
            if not m:
                continue
            target = (m.group(1) or m.group(2) or m.group(3) or "").strip()
            if not target:
                continue
            cand = Path(target)
            if not cand.is_absolute():
                if base_dir is None:
                    violations.append(AdmissionViolation(
                        rule_id="DAT_UNRESOLVED_PROGRAM_CALL",
                        severity="CRITICAL",
                        line=idx,
                        message=f"Cannot audit external call target '{target}' without work_dir.",
                        remediation="Pass work_dir or inline the script so AdmissionPipeline can inspect called files.",
                    ))
                    continue
                cand = (base_dir / cand).resolve()
                # Guard against path escape outside work_dir
                try:
                    cand.relative_to(base_dir.resolve())
                except ValueError:
                    violations.append(AdmissionViolation(
                        rule_id="DAT_CALL_PATH_ESCAPE",
                        severity="CRITICAL",
                        line=idx,
                        message=f"External call target '{target}' escapes work_dir.",
                        remediation="Keep called .dat files inside job work_dir.",
                    ))
                    continue
            if not cand.is_file():
                violations.append(AdmissionViolation(
                    rule_id="DAT_UNRESOLVED_PROGRAM_CALL",
                    severity="CRITICAL",
                    line=idx,
                    message=f"Called script does not exist for preflight inspection: {cand}",
                    remediation="Ensure called script exists before submission.",
                ))
                continue
            if cand in seen:
                continue
            seen.add(cand)
            sub_txt = cand.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
            sources.append((str(cand), sub_txt))
            if cand.suffix.lower() != ".py":
                self._expand_dat_calls(sub_txt, cand.parent, sources, violations, seen=seen, depth=depth + 1)

        if depth == 0:
            cases_root = Path(r"D:\CodexSidecars\itasca-mcp\own-library\cases").resolve()
            for raw_ln in text.split("\n"):
                ln = raw_ln.strip()
                if not ln or ln.startswith(";"):
                    continue
                m_py = re.search(r"\bpython\s+exec\s*\(\s*open\s*\(\s*r?['\"]([^'\"]+\.py)['\"]", ln, re.IGNORECASE)
                if not m_py:
                    continue
                py_cand = Path(m_py.group(1).strip())
                if not py_cand.is_absolute():
                    if base_dir is None:
                        continue
                    py_cand = (base_dir / py_cand).resolve()
                else:
                    py_cand = py_cand.resolve()
                allowed = (base_dir is not None and py_cand.is_relative_to(base_dir.resolve())) or (
                    cases_root.is_dir() and py_cand.is_relative_to(cases_root)
                )
                if allowed and py_cand.is_file() and py_cand not in seen:
                    seen.add(py_cand)
                    py_txt = py_cand.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
                    sources.append((str(py_cand), py_txt))

    def _apply_phase_plan_gate(
        self,
        inline_text: str,
        work_dir: Path | None,
        sources: list[tuple[str, str]],
        violations: list[AdmissionViolation],
    ) -> None:
        from itasca_geolab.bricks.theory_oracle import check_phase_plan_requirements
        req_phases: list[str] = []
        for ln in inline_text.replace("\r\n", "\n").split("\n"):
            m_ph = re.match(r"^\s*;\s*@required_phases\s*:\s*(.+)$", ln, re.IGNORECASE)
            if m_ph:
                for tok in m_ph.group(1).split(","):
                    t = tok.strip().upper()
                    if t and t not in req_phases:
                        req_phases.append(t)
        if work_dir is not None:
            for cand in (
                work_dir / "outputs" / "code" / "assembly_manifest.json",
                work_dir / "assembly_manifest.json",
            ):
                if cand.is_file():
                    try:
                        import json as _json
                        am = _json.loads(cand.read_text(encoding="utf-8", errors="replace"))
                        for tok in (am.get("required_phases") or []):
                            t = str(tok).strip().upper()
                            if t and t not in req_phases:
                                req_phases.append(t)
                    except Exception as exc:
                        violations.append(AdmissionViolation(
                            rule_id="ASSEMBLY_MANIFEST_CORRUPT",
                            severity="CRITICAL",
                            line=1,
                            message=f"Failed to parse {cand.name}: {exc}",
                            remediation=f"Repair or regenerate valid JSON in {cand} before submit/verify.",
                        ))
        if not req_phases:
            return
        combined = "\n".join(st for _, st in sources)
        res = check_phase_plan_requirements(combined, req_phases)
        for item in res.get("missing") or []:
            violations.append(AdmissionViolation(
                rule_id=f"PHASE_PLAN_MISSING_{item['phase']}",
                severity="CRITICAL",
                line=1,
                message=str(item["reason"]),
                remediation=f"Implement required phase {item['phase']} command in script before submit/verify.",
            ))

    def _apply_rea151_full_linter(
        self,
        product: str,
        language: str,
        src_name: str,
        text: str,
        violations: list[AdmissionViolation],
    ) -> None:
        """Bridge full 70-rule itasca_geolab rea151_linter (preserving severity stratification)."""
        try:
            from itasca_geolab.code.rea151_linter import find_rea151_violations
        except ImportError as exc:
            violations.append(AdmissionViolation(
                rule_id="LINTER_UNAVAILABLE",
                severity="CRITICAL",
                line=1,
                message=f"REA-151 static linter unavailable: {exc}",
                remediation="Ensure itasca_geolab.code.rea151_linter imports cleanly without external dependencies.",
                source_file=src_name,
            ))
            return
        _ext_by_product = {
            "pfc3d": ".p3dat",
            "pfc2d": ".p2dat",
            "flac3d": ".f3dat",
            "flac2d": ".f2dat",
            "3dec": ".3ddat",
            "udec": ".udat",
        }
        ext = ".py" if language == "python" else _ext_by_product.get(product.lower(), ".dat")
        fname = src_name if (src_name and src_name != "<inline>") else f"inline_{product}{ext}"
        seen_keys = {(v.rule_id, v.line, v.source_file) for v in violations}
        for hit in find_rea151_violations(text, filename=fname):
            rid = str(hit.get("rule") or "REA151_RULE")
            sev = str(hit.get("severity") or "WARNING").upper()
            ln = int(hit.get("line") or 1)
            key = (rid, ln, src_name)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            violations.append(AdmissionViolation(
                rule_id=rid,
                severity=sev,
                line=ln,
                message=str(hit.get("msg") or hit.get("content") or rid),
                remediation=str(hit.get("fix_action") or "Follow REA-151 specification."),
                source_file=src_name,
            ))

    def _apply_capability_rules(
        self, product: str, driver: str, language: str, src_name: str, text: str,
        violations: list[AdmissionViolation],
    ) -> None:
        from itasca_geolab.code.rea151_rsi_rules import strip_comments_safe, strip_non_command_quotes
        ext_hint = ".py" if language == "python" else ".dat"
        cleaned_lines = [
            (ln, strip_non_command_quotes(c, ext_hint))
            for ln, c in strip_comments_safe(text, ext_hint)
        ]
        if language == "python":
            from itasca_geolab.code.rea151_rsi_rules import extract_python_command_calls
            cleaned_lines.extend(extract_python_command_calls(text))
        cleaned_text = "\n".join(c for _, c in cleaned_lines)
        has_large_strain = bool(re.search(r"(?im)^\s*model\s+large-strain\s+on\b", cleaned_text))
        for rule in self.registry.rules:
            prods = rule.get("products", [])
            if prods and product not in prods:
                continue
            dscope = rule.get("driver_scope")
            if dscope and driver not in dscope:
                continue
            pat = re.compile(rule["pattern"], re.IGNORECASE)
            if rule.get("coupling_requires_large_strain"):
                if pat.search(cleaned_text) and not has_large_strain:
                    violations.append(AdmissionViolation(
                        rule_id=rule["rule_id"], severity=rule["severity"], line=1,
                        message=rule["reason"], remediation=rule["remediation"],
                        evidence_id=rule.get("evidence_id", ""), source_file=src_name,
                    ))
                continue
            for idx, ln_clean in cleaned_lines:
                if not ln_clean.strip():
                    continue
                if pat.search(ln_clean):
                    violations.append(AdmissionViolation(
                        rule_id=rule["rule_id"], severity=rule["severity"], line=idx,
                        message=rule["reason"], remediation=rule["remediation"],
                        evidence_id=rule.get("evidence_id", ""), source_file=src_name,
                    ))

    def _is_forbidden_pkg(self, name: str) -> bool:
        forbidden = self.registry.forbidden_plot_libs
        return any(name == pkg or name.startswith(pkg + ".") for pkg in forbidden)

    def _check_python_ast_plot_guard(self, code: str, violations: list[AdmissionViolation]) -> None:
        try:
            tree = ast.parse(code)
        except SyntaxError as exc:
            violations.append(AdmissionViolation(
                rule_id="PYTHON_SYNTAX_ERROR",
                severity="CRITICAL",
                line=int(getattr(exc, "lineno", 1) or 1),
                message=f"Python syntax error in script: {exc.msg}",
                remediation="Fix Python syntax before submitting to solver or GUI sidecar.",
            ))
            return
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                for mod_name in names:
                    if self._is_forbidden_pkg(mod_name):
                        violations.append(AdmissionViolation(
                            rule_id="FORBIDDEN_PLOT_LIBRARY", severity="CRITICAL",
                            line=getattr(node, "lineno", 1),
                            message=f"Disallowed external plot library import '{mod_name}'.",
                            remediation="Export 2400x1600 native plot via GuiRenderSidecarDriver.",
                            evidence_id="patch:bridge/0005-absorbed",
                        ))
            elif isinstance(node, ast.Call):
                fn = node.func
                fn_name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                # Block __import__('matplotlib'), importlib.import_module('PIL.Image'), exec/eval containing forbidden libs
                if fn_name in ("__import__", "import_module"):
                    if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                        target = node.args[0].value.strip()
                        if self._is_forbidden_pkg(target):
                            violations.append(AdmissionViolation(
                                rule_id="FORBIDDEN_PLOT_LIBRARY", severity="CRITICAL",
                                line=getattr(node, "lineno", 1),
                                message=f"Disallowed dynamic import '{fn_name}({target!r})'.",
                                remediation="Export 2400x1600 native plot via GuiRenderSidecarDriver.",
                                evidence_id="patch:bridge/0005-absorbed",
                            ))
                    else:
                        violations.append(AdmissionViolation(
                            rule_id="FORBIDDEN_DYNAMIC_IMPORT", severity="CRITICAL",
                            line=getattr(node, "lineno", 1),
                            message=f"Opaque dynamic import via '{fn_name}(...)' is forbidden.",
                            remediation="Use static imports only.",
                            evidence_id="patch:bridge/0005-absorbed",
                        ))
                elif fn_name in ("exec", "eval", "compile"):
                    raw_arg = ast.unparse(node.args[0]) if node.args else ""
                    if any(pkg in raw_arg for pkg in self.registry.forbidden_plot_libs):
                        violations.append(AdmissionViolation(
                            rule_id="FORBIDDEN_PLOT_LIBRARY", severity="CRITICAL",
                            line=getattr(node, "lineno", 1),
                            message=f"Disallowed dynamic '{fn_name}' referencing external plot library.",
                            remediation="Export 2400x1600 native plot via GuiRenderSidecarDriver.",
                            evidence_id="patch:bridge/0005-absorbed",
                        ))
