"""Pure AST + REA151 + V9 preflight gate for Block 2 (Code Orchestration)."""
from __future__ import annotations

import ast
import re
import shlex
import sqlite3
from pathlib import Path

from .contracts import PreflightInput, PreflightVerdict
from .pfc_script_hygiene import read_script_preserve_newlines
from .rea151_linter import check_rea151_gate, find_rea151_violations
from ..render_scope import read_scope
from .workflow_runner import (
    WorkflowError,
    _bm25_top3_references,
    _check_product,
    _classify_gate_rule,
    _cw_call,
    _is_formal_plot_write,
    _resolve_case_hint,
    _snapshot_figures,
    catalog,
    check_staged_assert_gate,
    digest,
    inject_program_threads,
    recommend_threads,
    record_gate_event,
    reserve,
)

def _check_fish_and_ft_corpus(corpus: list[str]) -> None:
    """Deterministic PFC 9.0 FISH syntax & DK.04 freeze-thaw physics guard."""
    import math as _math

    cleaned_chunks: list[str] = []
    for chunk in corpus:
        lines = [re.sub(r";.*$", "", l) for l in chunk.splitlines()]
        cleaned_chunks.append("\n".join(lines))
    joined = "\n".join(cleaned_chunks)

    for pat, msg in (
        (r"\bmath\.mod\s*\(", "Invalid PFC 9.0 FISH function 'math.mod(...)'; use integer arithmetic a - int(a / b) * b"),
        (r"\blist\.size\s*\([^)]*contactmap", "Invalid PFC 9.0 FISH conversion 'list.size(ball.contactmap(...))'; use map.size(ball.contactmap(bp))"),
        (r"\bcontact\s+method\s+pb_bond\b", "Invalid PFC 9.0 command 'contact method pb_bond'; use 'contact method bond'"),
        (r"\bfish\s+callback\s+add\b[^\n]*\s-1(?:\.0)?(?:\s|$)", "Invalid PFC 9.0 callback 'fish callback add ... -1.0'; move step monitoring inside fish-halt"),
        (r"\bplot\b[^\n]*\bitem\s+create\b[^\n]*?\bactive\s+true\b", "Invalid PFC 9.0 plot item keyword 'active true'; use 'active on'"),
    ):
        if re.search(pat, joined, re.IGNORECASE):
            raise WorkflowError(msg)

    has_constrained_uv = bool(
        re.search(r"\b(?:ft_pi|cal_pi)\b", joined)
        and re.search(r"\b(?:uv|u_v)\b", joined)
        and re.search(r"\bE_(?:yanshi|rock)\b", joined)
    )
    if re.search(r"0\.09\s*\*[^\n]*\b(?:v0|v0_new|vol)\b|\b(?:v0|v0_new|vol)\b[^\n]*\*\s*0\.09", joined, re.IGNORECASE) and not has_constrained_uv:
        raise WorkflowError("Freeze-thaw physics gate (FT-EXP-01): free-water 0.09*v0 expansion is forbidden; use constrained radial displacement uv with E/nu/n/ft_pi")

    # Performance anti-pattern checks (G-2): halt-loop ball.extra(1) & inner-loop model clean
    funcs: dict[str, list[str]] = {}
    cur_fn: str | None = None
    cur_body: list[str] = []
    halt_targets: set[str] = set()
    loop_stack: list[str] = []
    for raw_l in joined.splitlines():
        st = raw_l.strip()
        if not st:
            continue
        for mh in re.finditer(r"\bfish-halt\s+@([A-Za-z0-9_]+)", st, re.IGNORECASE):
            halt_targets.add(mh.group(1).lower())
        md = re.match(r"^fish\s+define\s+([A-Za-z0-9_]+)", st, re.IGNORECASE)
        if md:
            cur_fn = md.group(1).lower()
            cur_body = []
            loop_stack.clear()
            continue
        if re.match(r"^end\b", st, re.IGNORECASE):
            if cur_fn is not None:
                funcs[cur_fn] = cur_body
                cur_fn = None
                cur_body = []
            loop_stack.clear()
            continue
        if cur_fn is not None:
            cur_body.append(st)
        if re.match(r"^loop\b", st, re.IGNORECASE):
            loop_stack.append(st.lower())
            continue
        if re.match(r"^end_?loop\b", st, re.IGNORECASE):
            if loop_stack:
                loop_stack.pop()
            continue
        if re.search(r"\bmodel\s+clean\b", st, re.IGNORECASE):
            if len(loop_stack) >= 2 or any(re.search(r"\b(?:jj|substep|sub_step)\b", hdr) for hdr in loop_stack):
                raise WorkflowError("Performance gate (PERF_INNER_LOOP_MODEL_CLEAN): avoid 'model clean' inside high-frequency inner/substep loops; move to outer cycle tail")

    extra_loop_fns = {
        fn for fn, body in funcs.items()
        if re.search(r"\bloop\s+foreach\b[^\n]*\bball\.list\b", "\n".join(body), re.IGNORECASE)
        and re.search(r"\bball\.extra\s*\(", "\n".join(body), re.IGNORECASE)
    }
    for fn, body in funcs.items():
        if "halt" in fn or fn in halt_targets:
            btxt = "\n".join(body)
            if fn in extra_loop_fns or any(re.search(rf"\b{re.escape(ef)}\b", btxt, re.IGNORECASE) for ef in extra_loop_fns):
                raise WorkflowError(f"Performance gate (PERF_HALT_BALL_LOOP_EXTRA): halt/sampling FISH '{fn}' updates ball.extra across ball.list (~3.2x slower); move ball.extra update post-solve")

    if "0.139" in joined and "0.268" in joined:
        lines = joined.splitlines()
        anchors = [i for i, l in enumerate(lines) if "0.139" in l or "0.268" in l]
        lo, hi = max(0, min(anchors) - 10), min(len(lines), max(anchors) + 15)
        block = "\n".join(l.strip() for l in lines[lo:hi] if l.strip())
        has_damping = bool(
            re.search(r"\bbr\b\s*\*\s*\(\s*1(?:\.0)?\s*-\s*ex\s*\)", block)
            or re.search(r"\(\s*1(?:\.0)?\s*-\s*ex\s*\)\s*\*\s*\bbr\b", block)
            or re.search(r"\*\s*\(\s*1(?:\.0)?\s*-\s*(?:math\.)?exp\s*\(", block)
        )
        ex = _math.exp(-0.268 * 0.1)
        br = max(0.0, min(1.0, 1.0 + 0.139 * (10.0 ** (1.0 / 3.0)) * _math.log((1.0 + ex) / 2.0)))
        dj_01 = br * (1.0 - ex) if has_damping else br
        if not has_damping or dj_01 > 0.08:
            raise WorkflowError(f"Freeze-thaw physics gate (FT-WU-02): missing (1-ex) damping factor (dj at -0.1C = {dj_01:.4f} vs paper 0.0263)")


_TEMPLATE_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("template_pfc9_twophase_freeze_thaw_specimen.p3dat", ("freeze", "thaw", "twophase", "two-phase", "shui", "yanshi", "dongzhang", "bushui", "冻融", "两相", "dk04", "s03")),
    ("template_pfc9_freeze_thaw_driver.p3fis", ("freeze", "thaw", "dongzhang", "bushui", "freeze-thaw", "冻融", "冻胀", "补水", "dk04", "s03")),
    ("template_fracture_zero_intrusion_v3.p3fis", ("fracture", "crack", "bond_break", "dfn", "cleat", "smoothjoint", "brazilian", "裂纹", "断裂", "割理", "劈裂")),
    ("template_pfc9_sleeved_triaxial_v2.p3dat", ("sleeve", "membrane", "dkt-cst", "dkt", "sleeved", "dk06", "柔性膜", "围压膜")),
    ("template_pfc9_servo_triaxial.p3dat", ("triaxial", "servo", "confining", "三轴", "伺服")),
    ("template_pfc9_mode_b_v2.p3dat", ("mode_b", "ucs", "uniaxial", "单轴", "compression")),
)


def match_own_library_templates(query_or_text: str, script_path: Path | None = None) -> list[dict[str, str]]:
    """Surface matching own-library/templates scripts so established recipes have a deterministic arrival path."""
    from .. import config as _cfg

    tpl_dir = _cfg.OWN_LIBRARY_ROOT / "templates"
    if not tpl_dir.is_dir():
        return []
    haystack = f"{query_or_text or ''} {script_path.name if script_path else ''}".lower()
    hits: list[dict[str, str]] = []
    for fname, kws in _TEMPLATE_KEYWORDS:
        fp = tpl_dir / fname
        if fp.is_file() and any(k in haystack for k in kws):
            hits.append({"name": fname, "path": str(fp)})
    if not hits and any(k in haystack for k in ("specimen", "成样", "pfc", "ball")):
        for fname, _ in _TEMPLATE_KEYWORDS[:2]:
            fp = tpl_dir / fname
            if fp.is_file():
                hits.append({"name": fname, "path": str(fp)})
    return hits


_ITASCA_CMD_EXTS = {".dat", ".p3dat", ".f3dat", ".p2dat", ".udat", ".fis", ".p3fis", ".f3fis"}
_COMMAND_CODE_TYPES = frozenset({"command", "commands", "fish", "dat"})


def _check_unregistered(text: str, base: Path, filename: str = "") -> None:
    """Reject alternate diagnostic loaders before a GUI or bridge is touched.

    Ordinary Python queries and physical commands remain supported. Dynamic
    execution cannot establish which reviewed renderer would actually run.
    """
    eff_ext = Path(filename).suffix.lower() if filename else ""
    if eff_ext in _ITASCA_CMD_EXTS:
        pending = [text]
    else:
        tree = ast.parse(text)
        bindings = {target.id: node.value for node in ast.walk(tree)
                    if isinstance(node, ast.Assign) for target in node.targets
                    if isinstance(target, ast.Name)}

        def command_strings(node, seen=frozenset()):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return [node.value]
            if isinstance(node, ast.Name) and node.id in bindings and node.id not in seen:
                return command_strings(bindings[node.id], seen | {node.id})
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
                return [left + right for left in command_strings(node.left, seen)
                        for right in command_strings(node.right, seen)]
            if isinstance(node, ast.JoinedStr):
                return [''.join(part.value for part in node.values
                                if isinstance(part, ast.Constant) and isinstance(part.value, str))]
            return []

        for node in ast.walk(tree):
            if isinstance(node, (ast.While, ast.For)):
                for inner in ast.walk(node):
                    if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) and inner.func.attr == "command" and inner.args:
                        candidates = command_strings(inner.args[0]) or [ast.unparse(inner.args[0])]
                        if any(re.search(r"\bmodel\s+(?:cycle|solve)\b", c, re.I) for c in candidates):
                            raise WorkflowError(
                                "Forbidden Python outer loop driving 'model cycle/solve'. Use native FISH servo "
                                "(wall attribute velocity + fish-halt); see own-library/templates/template_pfc9_servo_triaxial.p3dat"
                            )
            if isinstance(node, ast.Attribute) and node.attr == "sum":
                val = node.value
                if isinstance(val, ast.Attribute) and val.attr == "energy":
                    inner_val = val.value
                    if (isinstance(inner_val, ast.Name) and inner_val.id == "ball") or (isinstance(inner_val, ast.Attribute) and inner_val.attr == "ball"):
                        raise WorkflowError(
                            "Invalid energy key/function. Use itasca.ball.energy('energy-kinetic'|'energy-damp') "
                            "and itasca.contact.energy('energy-strain'|'energy-pbstrain'|'energy-linear'|'energy-pb'|'energy-slip'|'energy-dashpot')"
                        )
            if isinstance(node, ast.Call):
                name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
                if (isinstance(node.func, ast.Name) and name in {"exec", "eval", "compile", "__import__"}
                        or name in {"run_path", "run_module", "import_module", "exec_module"}):
                    raise WorkflowError("Dynamic code loading requires a registered reviewed entry")
                if name == "splitDockWidget":
                    raise WorkflowError("Qt splitDockWidget is forbidden; use single-window map axis xyz translate via gui_plot / user_figure")
                if (isinstance(node.func, ast.Attribute) and name == "energy" and node.args
                        and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                    target_obj = node.func.value
                    is_contact = (isinstance(target_obj, ast.Name) and target_obj.id == "contact") or (
                        isinstance(target_obj, ast.Attribute) and target_obj.attr == "contact"
                    )
                    if is_contact and node.args[0].value in {"strain", "pb_strain", "slip"}:
                        raise WorkflowError(
                            "Invalid energy key/function. Use itasca.ball.energy('energy-kinetic'|'energy-damp') "
                            "and itasca.contact.energy('energy-strain'|'energy-pbstrain'|'energy-linear'|'energy-pb'|'energy-slip'|'energy-dashpot')"
                        )
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                modules = [alias.name for alias in node.names]
                if isinstance(node, ast.ImportFrom):
                    modules.append(node.module or "")
                if any("case_render" in name or "gui_diag_recipes" in name for name in modules):
                    raise WorkflowError("Shared diagnostic recipes require a registered render entry")
                forbidden_plot_libs = {"matplotlib", "PIL", "Pillow", "PyQt5", "PySide2", "PySide6", "seaborn", "cv2", "plotly"}
                if any(name.split(".", 1)[0] in forbidden_plot_libs for name in modules if name):
                    raise WorkflowError("External plotting/GUI libraries (matplotlib/seaborn/cv2/plotly/PIL/Qt) are forbidden; use native itasca_user_figure / gui_plot")
        # Inspect executed command literals, including escaped/adjacent literals.
        # Comments and documentation strings are not engine operations.
        pending = [value for node in ast.walk(tree)
                   if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                   and node.func.attr == "command" and node.args
                   for value in command_strings(node.args[0])]
    visited = set()
    command_corpus: list[str] = []
    while pending:
        value = pending.pop()
        command_corpus.append(value)
        for line in value.splitlines():
            # Itasca uses ';' for comments. Tokenize quoted plot names/paths so
            # query arguments and names containing policy words stay inert.
            lexer = shlex.shlex(line, posix=True)
            lexer.whitespace_split = True
            lexer.escape = ""  # Backslashes in Windows paths are literal.
            lexer.commenters = ";"
            tokens = list(lexer)
            words = [token.lower() for token in tokens]
            if words[:2] == ["wall", "delete"] and "walls" not in words[2:]:
                raise WorkflowError("Invalid 'wall delete' without 'walls' keyword (deletes facets!). Replace with 'wall delete walls range ...'")
            if "range" in words:
                r_idx = words.index("range")
                for j in range(r_idx + 1, len(words) - 1):
                    if words[j] in {"x", "y", "z"} and words[j - 1] not in {"group", "name", "slot", "named-range", "component-id", "fish"} and re.match(r"^(?:[-+]?\d|\[)", words[j + 1]):
                        raise WorkflowError(
                            f"Invalid PFC 9.0 range axis keyword '{words[j]}'; replace bare '{words[j]}' after 'range' with 'position-{words[j]}' (e.g. 'range position-{words[j]} -10.0 10.0')."
                        )
            if "max-cycles" in words:
                raise WorkflowError("Invalid PFC 9.0 solve keyword 'max-cycles'; use 'cycles' instead (e.g. 'model solve ratio-average 1e-4 cycles 3000').")
            if re.search(r"\bball\.energy\.sum\b", " ".join(words)) or re.search(r"contact\.energy\(\s*['\"](?:strain|pb_strain|slip)['\"]\s*\)", line):
                raise WorkflowError(
                    "Invalid energy key/function. Use itasca.ball.energy('energy-kinetic'|'energy-damp') "
                    "and itasca.contact.energy('energy-strain'|'energy-pbstrain'|'energy-linear'|'energy-pb'|'energy-slip'|'energy-dashpot')"
                )
            # Every plot export format must be blocked, not just 'bitmap'. The
            # engine also offers csv / datafile / dxf / pdf / postscript / svg /
            # print (verified against the 9.0 command reference on 2026-11-07),
            # and any of them writes a presentation artifact outside the
            # registered render entry. Blocking only 'bitmap' left a real hole.
            if words[:1] == ["plot"] and _is_formal_plot_write(words):
                raise WorkflowError("Formal plot work must use a registered shared-mother-model render entry")
            if words[:2] == ["fracture", "contact-model"] and "type" in words and "activate" in words:
                raise WorkflowError("Smooth-joint installation must not combine 'type' and 'activate' (causes Qt5Core.dll crash); use install distance only")
            if words[:2] == ["contact", "delete"] and "inactive" in words:
                raise WorkflowError("Post-peak crash guard: 'contact delete range contact inactive' causes dangling pointers; keep inactive contacts or use read-only memory export")
            if words[:2] == ["model", "save"] and ("post-peak" in value.lower() or "post_peak" in value.lower() or "after fracture" in value.lower()):
                raise WorkflowError("Post-peak save guard: do not call 'model save' after post-peak fracture; export read-only tables (*.tab) instead")
            if "chart-table" in words and not ("table" in value.lower() and "import" in value.lower()):
                raise WorkflowError("C41 static probe: chart-table plot script must include 'table <name> import' (model restore clears memory tables)")
            if words[:1] == ["program"]:
                tokens = tokens[1:]
                words = words[1:]
            if words[:1] != ["call"] or len(tokens) < 2:
                continue
            target = (base / tokens[1]).resolve()
            if target in visited:
                continue
            visited.add(target)
            if target.suffix.lower() == ".py" or not target.is_file():
                raise WorkflowError("Unreviewed or unresolved called script; submit a registered entry")
            sub_text = read_script_preserve_newlines(target, encoding="utf-8-sig")
            check_rea151_gate(sub_text, filename=target.name, error_cls=WorkflowError)
            pending.append(sub_text)
    _check_fish_and_ft_corpus(command_corpus)
    combined_commands = "\n".join(command_corpus)
    if re.search(r"\bmodel\s+linearpbond\b", combined_commands, re.I) and not re.search(r"\bdeform(?:ability)?\s+emod\b", combined_commands, re.I):
        raise WorkflowError("Missing 'method deform emod' for linearpbond contact model. Add 'contact method deform emod <E> krat <k>'")


def preflight(*, entry_script: str | None = None, code: str | None = None, reserve_hops: bool = True, filename: str = "", code_type: str | None = None) -> dict | None:
    try:
        return _preflight_impl(entry_script=entry_script, code=code, reserve_hops=reserve_hops, filename=filename, code_type=code_type)
    except (OSError, ValueError, SyntaxError, sqlite3.Error) as exc:
        record_gate_event(
            "gate_interception",
            _classify_gate_rule(str(exc)),
            str(exc),
            case_id=_resolve_case_hint(entry_script),
        )
        raise


def _preflight_impl(*, entry_script: str | None = None, code: str | None = None, reserve_hops: bool = True, filename: str = "", code_type: str | None = None) -> dict | None:
    entries = _cw_call('catalog', catalog)
    path = Path(entry_script).resolve() if entry_script else None
    eff_name = path.name if path else (Path(filename).name if filename else "")
    eff_ext = Path(eff_name).suffix.lower() if eff_name else ""
    if not eff_ext and str(code_type or "").strip().lower() in _COMMAND_CODE_TYPES:
        eff_name = eff_name or "__inline__.dat"
        eff_ext = ".dat"
    if path and path.is_file():
        try:
            text = read_script_preserve_newlines(path, encoding="utf-8-sig")
        except UnicodeDecodeError:
            # A file that is not text cannot be a case entry, so the gate has nothing
            # to admit and must not turn ordinary execution into a policy rejection.
            return None
    else:
        text = code or ""
    check_staged_assert_gate(text)
    from ..rea151_linter import check_rea151_gate
    check_rea151_gate(text, filename=eff_name, error_cls=WorkflowError)
    # Complete Mediation: enforce Parity Bricks / theory_oracle BEFORE any early return
    if "@bricks:" in text.lower() or "@papers:" in text.lower():
        from ..bricks.gate import ParityBrickGateError, enforce_parity_bricks_text
        try:
            enforce_parity_bricks_text(text, label=eff_name or "<inline>")
        except ParityBrickGateError as exc:
            raise WorkflowError(str(exc)) from exc
    else:
        from ..bricks.gate import ParityBrickGateError, audit_undeclared_production_script
        try:
            undecl_warn = audit_undeclared_production_script(text, path=path, label=eff_name or "<inline>")
            if undecl_warn:
                import logging
                logging.getLogger(__name__).warning("PREFLIGHT_UNDECLARED_BRICKS: %s", undecl_warn.get("reason"))
                if reserve_hops:
                    record_gate_event("bricks_audit", "undeclared_production_script", str(undecl_warn.get("script", "")))
        except ParityBrickGateError as exc:
            raise WorkflowError(str(exc)) from exc
    for case, spec in entries.items():
        for phase in ("solve", "render"):
            if path != Path(spec[phase]).resolve():
                continue
            for name, expected in spec["pinned"].items():
                if digest(Path(name)) != expected:
                    raise WorkflowError(f"Reviewed entry/helper changed: {name}; review and update the manifest")
            _cw_call('_check_product', _check_product, case, spec)
            if phase == "solve":
                if re.search(r"export\s+bitmap", text, re.I):
                    raise WorkflowError("Solve entry must not export presentation images")
                bm25_refs = _bm25_top3_references(f"{case} {Path(spec['solve']).stem} {spec.get('product', '')}")
                if bm25_refs and reserve_hops:
                    record_gate_event("bm25_injection", "auto_bm25_top3", f"injected {len(bm25_refs)} refs", case_id=case)
                perf_warns = [v for v in find_rea151_violations(text, filename=eff_name) if v.get("severity") != "CRITICAL"]
                return {
                    "case_id": case,
                    "phase": phase,
                    "bm25_references": bm25_refs,
                    "recommended_threads": recommend_threads("solo"),
                    "perf_warnings": perf_warns,
                }
            if "render_case(" not in text or "gui_diag_recipes" not in text:
                raise WorkflowError("Render entry must call the shared diagnostic renderer")
            # A scoped render narrows both the reservation set and the work
            # case_render performs, from one shared file in the evidence
            # directory, so the gate and the renderer can never disagree.
            scope_root = Path(spec["work"]).parent
            only = read_scope(scope_root)
            figures = _snapshot_figures(spec, only=only)
            reservations = _cw_call('reserve', reserve, case, figures, consume=reserve_hops, reviewed_pins=spec["pinned"])
            bm25_refs = (
                list(reservations[0].get("bm25_references") or [])
                if reservations
                else _bm25_top3_references(f"{case} {Path(spec['render']).stem} {spec.get('product', '')}")
            )
            if bm25_refs and reserve_hops:
                record_gate_event("bm25_injection", "auto_bm25_top3", f"injected {len(bm25_refs)} refs", case_id=case)
            return {
                "case_id": case,
                "phase": phase,
                "scope": only,
                "reservations": reservations,
                "bm25_references": bm25_refs,
            }
        # Old files cannot be submitted, even if their contents are now wrappers.
        if path and path.parent == Path(spec["solve"]).parent:
            raise WorkflowError(f"Unregistered case entry: use {spec['solve']} or {spec['render']}")
    from ..module_manifest import admission as module_admission
    module = module_admission(path, text, reserve_hops=reserve_hops)
    if module is not None:
        if isinstance(module, dict) and "bm25_references" not in module:
            module["bm25_references"] = _bm25_top3_references(f"{module.get('case_id', '')} {path.stem if path else ''}")
        return module
    if path and path.name.lower().startswith("probe_"):
        head_lines = "\n".join(text.splitlines()[:5])
        in_controlled_dir = path.parent.name.lower() in {"probes", "trials"}
        if not in_controlled_dir and "# ALLOW_CONTROLLED_PROBE" not in head_lines:
            raise WorkflowError(
                "Blind probe guard (C40): unregistered 'probe_*.py' scripts are blocked unless placed in probes/ or trials/ "
                "or marked '# ALLOW_CONTROLLED_PROBE' (alternatively name run_stage*_probe.py or use plot_sav)"
            )
    _check_unregistered(text, path.parent if path else Path.cwd(), filename=eff_name)
    # Parity Bricks Gate already enforced above before registered-case/module returns.
    # Pre-flight guard: strictly forbid PySide reflection and invalid table copying
    if "onShowPlot" in text or "processEvents" in text:
        raise WorkflowError("PySide private slot reflection (onShowPlot/processEvents) is strictly forbidden; use official native 'plot <name> current'")
    if "table" in text.lower() and "copy history" in text.lower():
        raise WorkflowError("Invalid PFC 9 syntax: 'table copy history' does not exist; use native 'chart-history' directly")
    if eff_ext not in _ITASCA_CMD_EXTS:
        tree = ast.parse(text)
        referenced = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                referenced.update(alias.name.split('.')[-1] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                referenced.add((node.module or '').split('.')[-1])
        if any(Path(spec[phase]).stem in referenced for spec in entries.values() for phase in ("solve", "render")):
            raise WorkflowError("Submit the canonical entry_script; inline execution cannot bypass case preflight")
    return None




def run_preflight_checks(req: PreflightInput) -> PreflightVerdict:
    """Structured Block 2 preflight contract combining REA151/V9 linter & AST/command death-gates."""
    violations = find_rea151_violations(req.script, filename=req.filename)
    blockers = [v for v in violations if v.get("severity") == "CRITICAL"]
    warnings = [v for v in violations if v.get("severity") != "CRITICAL"]
    rec_threads = recommend_threads("solo")
    details: dict = {
        "product": req.product,
        "version": req.version,
        "stage": req.stage,
        "recommended_threads": rec_threads,
    }
    if re.search(r"\bmodel\s+(?:solve|cycle\s+\d{3,})\b", req.script, re.I):
        details["threads_injected_preview"] = inject_program_threads(req.script, threads=rec_threads)
    try:
        res = preflight(code=req.script, reserve_hops=req.reserve_hops, filename=req.filename)
        if res:
            details["admission"] = res
    except WorkflowError as exc:
        blockers.append({
            "rule": _classify_gate_rule(str(exc)),
            "severity": "CRITICAL",
            "line": 0,
            "content": "",
            "msg": str(exc),
        })
    return PreflightVerdict(ok=(len(blockers) == 0), blockers=blockers, warnings=warnings, details=details)
