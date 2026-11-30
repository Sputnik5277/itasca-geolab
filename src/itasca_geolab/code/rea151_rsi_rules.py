"""RSI-promoted static lint rules (#55-#57) + comment/quote/continuation helpers."""
from __future__ import annotations

import ast
import io
import re
import tokenize
from typing import Any

_PY_HINT_RE = re.compile(r"^\s*(?:#|import|from|def|class)\b|\b(?:itasca|it)\s*\.\s*command", re.MULTILINE)
_PY_CMD_RE = re.compile(r"\b(?:itasca|it)\s*\.\s*command(?:s)?\s*\(")


def strip_dat_inline_comment(line: str) -> str:
    """Quote-aware removal of trailing ';...' comments on Itasca .dat/.fis lines."""
    in_q = ""
    for ci, ch in enumerate(line):
        if ch in ("'", '"'):
            in_q = "" if in_q == ch else (in_q or ch)
        elif ch == ";" and not in_q:
            return line[:ci].rstrip()
    return line.rstrip()


def strip_non_command_quotes(line: str, ext: str = "") -> str:
    """Blank out string literals EXCEPT Python itasca.command(...) / it.command(...) calls."""
    if _PY_CMD_RE.search(line):
        return line
    return re.sub(r"'[^']*'|\"[^\"]*\"", "''", line)


def strip_comments_safe(raw_text: str, ext: str) -> list[tuple[int, str]]:
    """Strip comments/docstrings preserving 1-based lines without breaking multiline itasca.command strings."""
    lines = raw_text.splitlines()
    is_py = ext == ".py" or (ext == "" and bool(_PY_HINT_RE.search(raw_text)))
    if not is_py:
        out: list[tuple[int, str]] = []
        for idx, line in enumerate(lines, 1):
            if line.strip().startswith(";") or line.strip().startswith("#"):
                out.append((idx, ""))
            else:
                out.append((idx, strip_dat_inline_comment(line)))
        return out

    doc_lines: set[int] = set()
    try:
        tree = ast.parse(raw_text)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                body = getattr(node, "body", None) or []
                if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
                    s_ln = getattr(body[0], "lineno", 0)
                    e_ln = getattr(body[0], "end_lineno", s_ln)
                    if s_ln:
                        doc_lines.update(range(s_ln, e_ln + 1))
    except SyntaxError:
        pass

    comment_cols: dict[int, int] = {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(raw_text).readline):
            if tok.type == tokenize.COMMENT:
                ln, col = tok.start
                if ln not in comment_cols or col < comment_cols[ln]:
                    comment_cols[ln] = col
    except (tokenize.TokenError, IndentationError):
        pass

    out_py: list[tuple[int, str]] = []
    for idx, line in enumerate(lines, 1):
        if idx in doc_lines:
            out_py.append((idx, ""))
            continue
        if idx in comment_cols:
            line = line[:comment_cols[idx]].rstrip()
        st = line.strip()
        if st.startswith("#") or st.startswith(";"):
            out_py.append((idx, ""))
        else:
            out_py.append((idx, line))
    return out_py



def _eval_py_str_expr(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            elif isinstance(v, ast.FormattedValue):
                inner = _eval_py_str_expr(v.value)
                if inner is not None:
                    parts.append(inner)
                elif isinstance(v.value, ast.Constant):
                    parts.append(str(v.value.value))
                else:
                    parts.append("0")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _eval_py_str_expr(node.left), _eval_py_str_expr(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def extract_python_command_calls(raw_text: str) -> list[tuple[int, str]]:
    """Extract Itasca command lines from single/multiline/f-string (itasca|it).command(...) calls via AST."""
    try:
        tree = ast.parse(raw_text)
    except SyntaxError:
        return []
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if not (isinstance(fn, ast.Attribute) and fn.attr in ("command", "commands")):
            continue
        # Match it.command / itasca.command / obj.it.command
        base_ok = (isinstance(fn.value, ast.Name) and fn.value.id in ("itasca", "it")) or (
            isinstance(fn.value, ast.Attribute) and fn.value.attr in ("itasca", "it")
        )
        if not base_ok or not node.args:
            continue
        payload = _eval_py_str_expr(node.args[0])
        if not payload:
            continue
        base_ln = int(getattr(node.args[0], "lineno", getattr(node, "lineno", 1)) or 1)
        for off, raw_sub in enumerate(payload.splitlines()):
            cleaned = strip_dat_inline_comment(raw_sub)
            if cleaned.strip():
                out.append((base_ln + off, cleaned))
    return out


def _iter_joined_continuations(code_lines: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Join Itasca '...' line continuations into single logical commands anchored at start line."""
    joined: list[tuple[int, str]] = []
    buf: list[str] = []
    start_ln = 0
    for ln, c in code_lines:
        st = c.strip()
        if not buf:
            if st.endswith("..."):
                start_ln = ln
                buf.append(st[:-3].rstrip())
            else:
                joined.append((ln, st))
        else:
            if st.endswith("..."):
                buf.append(st[:-3].rstrip())
            else:
                buf.append(st)
                joined.append((start_ln, " ".join(p for p in buf if p)))
                buf.clear()
    if buf:
        joined.append((start_ln, " ".join(p for p in buf if p)))
    return joined


def find_rsi_promoted_violations(
    full_lower: str,
    code_lines: list[tuple[int, str]],
    *,
    ext: str = "",
    raw_text: str = "",
) -> list[dict[str, Any]]:
    """Return violations for high-frequency RSI errors promoted into static gates (#55-#57 + continuation guard)."""
    violations: list[dict[str, Any]] = []

    # #55: `plot view projection orthographic` -> ValueError: Unused extra parameter (orthographic)
    for ln, c in code_lines:
        _c_unquoted = strip_non_command_quotes(c, ext)
        if re.search(r"\bplot\b[^\n;]*\b(?:view|projection)\b[^\n;]*\borthographic\b", _c_unquoted, re.IGNORECASE):
            violations.append({
                "rule": "PFC9_PLOT_VIEW_ORTHOGRAPHIC_EXTRA",
                "severity": "CRITICAL",
                "line": ln,
                "content": c.strip()[:120],
                "msg": "Itasca 9.0 rejects 'orthographic' in plot view projection (ValueError: Unused extra parameter).",
                "fix_action": "Replace 'orthographic' with 'parallel' (or 'perspective') in plot view projection.",
            })

    # #56: `chart-history` right after `model restore` without solve/cycle exports blank 1e301 grid
    if (
        re.search(r"\bmodel\s+restore\b", full_lower)
        and re.search(r"\bchart-history\b", full_lower)
        and not re.search(r"\b(?:model\s+(?:solve|cycle)|chart-table)\b", full_lower)
    ):
        violations.append({
            "rule": "PFC9_RESTORE_CHART_HISTORY_EMPTY",
            "severity": "WARNING",
            "line": 1,
            "content": "model restore + chart-history without solve/cycle or chart-table",
            "msg": "'model restore' clears in-memory history buffers; static 'chart-history' exports a blank 1e301 grid.",
            "fix_action": "Export .tab data during solve and plot with 'table import' + 'chart-table' after restore.",
        })

    # #57: PFC3D `lin_mode 1` swallows freeze-thaw water-ball radius expansion force
    if (
        re.search(r"\blin_mode\s+1\b", full_lower)
        and re.search(r"(?:freeze|thaw|ice|water[^\n]{0,40}expan|radius\s+multiply|ball\.radius\s*=)", full_lower)
        and "rgap" not in full_lower
    ):
        violations.append({
            "rule": "PFC9_FREEZE_THAW_LIN_MODE_ONE",
            "severity": "WARNING",
            "line": 1,
            "content": "lin_mode 1 inside freeze-thaw / radius-expansion script without rgap",
            "msg": "PFC3D incremental 'lin_mode 1' ignores contact overlap from water-ball radius expansion (0 cracks).",
            "fix_action": "Use reference gap ('rgap') or switch expansion contacts to absolute 'lin_mode 0' per S-03 template.",
        })

    # Continuation-joined `wall delete ...\n range` check for .p3dat/.dat
    if ext in {".p3dat", ".p3fis", ".dat", ".fis", ""}:
        for ln, joined_cmd in _iter_joined_continuations(code_lines):
            orig = next((c for i, c in code_lines if i == ln), "")
            if orig.strip().endswith("...") and re.search(r"\bwall\s+delete\s+(?!(?:walls|facets)\b)[a-zA-Z0-9_-]", joined_cmd, re.IGNORECASE):
                violations.append({
                    "rule": "PFC9_WALL_DELETE_NO_WALLS",
                    "severity": "CRITICAL",
                    "line": ln,
                    "content": joined_cmd[:120],
                    "msg": "Invalid 'wall delete' across continuation without 'walls' keyword.",
                    "fix_action": "Replace with 'wall delete walls range ...'.",
                })
        # #73: PFC contact loop weakens pb_coh/pb_ten with zero pb_kn/pb_ks/pb_emod update (Yu2026 Fig.5 lesson)
    if ext in {".py", ".p2dat", ".p3dat", ".p2fis", ".p3fis", ".fis", ".dat", ""}:
        raw_lines_73 = raw_text.splitlines() if raw_text else [c for _, c in code_lines]
        code_by_ln_73: dict[int, str] = {}
        for ln_i, c_i in code_lines:
            if ln_i not in code_by_ln_73:
                code_by_ln_73[ln_i] = c_i
        n_lines_73 = max(len(raw_lines_73), max(code_by_ln_73.keys(), default=0))
        def _has_pragma_comment_73(raw_ln: str, *, comment_only: bool = False) -> bool:
            if comment_only and not raw_ln.lstrip().startswith(("#", ";")):
                return False
            in_q = ""
            esc = False
            for idx_c, ch in enumerate(raw_ln):
                if esc:
                    esc = False
                    continue
                if ch == "\\" and in_q:
                    esc = True
                    continue
                if ch in ("'", '"'):
                    in_q = "" if in_q == ch else (in_q or ch)
                elif ch in ("#", ";") and not in_q:
                    return bool(re.search(r"\bintentional_strength_only\b", raw_ln[idx_c + 1 :], re.IGNORECASE))
            return False

        file_exempt_73 = any(_has_pragma_comment_73(r, comment_only=True) for r in raw_lines_73[:5])
        str_write_re_73 = re.compile(
            r"(?:\.\s*set_prop\s*\(\s*['\"]pb_(?:coh|ten)['\"]"
            r"|\.\s*prop\s*\(\s*['\"]pb_(?:coh|ten)['\"]\s*,"
            r"|contact\.prop\s*\([^,\n)]+,\s*['\"]pb_(?:coh|ten)['\"]\s*\)\s*="
            r"|\bcontact\s+property\b[^\n;]*\bpb_(?:coh|ten)\b)",
            re.IGNORECASE,
        )
        stiff_write_re_73 = re.compile(
            r"(?:\.\s*set_prop\s*\(\s*['\"]pb_(?:kn|ks|emod)['\"]"
            r"|\.\s*prop\s*\(\s*['\"]pb_(?:kn|ks|emod)['\"]\s*,"
            r"|contact\.prop\s*\([^,\n)]+,\s*['\"]pb_(?:kn|ks|emod)['\"]\s*\)\s*="
            r"|\bcontact\s+property\b[^\n;]*\bpb_(?:kn|ks|emod)\b)",
            re.IGNORECASE,
        )
        contact_vars_73: set[str] = set()
        fish_vars_73: set[str] = set()
        for ln_i in range(1, n_lines_73 + 1):
            c_line = code_by_ln_73.get(ln_i, "")
            m_py_v = re.match(r"^\s*([a-zA-Z_]\w*)\s*=[^\n]*(?:contact\.list|contactmap|\.contacts\s*\(|contactarray)", c_line, re.IGNORECASE)
            if m_py_v:
                contact_vars_73.add(m_py_v.group(1))
            m_fi_v = re.match(r"^\s*(?:local\s+|global\s+)?([a-zA-Z_]\w*)\s*=[^\n]*(?:contact\.list|ball\.contactmap|contactmap)", c_line, re.IGNORECASE)
            if m_fi_v:
                fish_vars_73.add(m_fi_v.group(1))

            end_ln_73: int | None = None
            m_py_for = re.match(r"^(\s*)for\s+[^\n:]*\bin\b([^\n:]*):", c_line, re.IGNORECASE)
            if m_py_for:
                rhs = m_py_for.group(2)
                is_c_loop = bool(re.search(r"contact\.list|contactmap|\.contacts\s*\(|contactarray", rhs, re.IGNORECASE)) or any(
                    re.search(rf"\b{re.escape(v)}\b", rhs) for v in contact_vars_73
                )
                if is_c_loop:
                    base_ind = len(m_py_for.group(1).expandtabs(4))
                    end_ln_73 = ln_i
                    for j in range(ln_i + 1, n_lines_73 + 1):
                        cj = code_by_ln_73.get(j, "")
                        if not cj.strip():
                            end_ln_73 = j
                            continue
                        if len(cj.expandtabs(4)) - len(cj.expandtabs(4).lstrip()) > base_ind:
                            end_ln_73 = j
                        else:
                            break
            else:
                m_fi_loop = re.match(r"^\s*loop\s+(?:foreach\s+([^\n]+)|while\s+([^\n]*contact\.head[^\n]*))", c_line, re.IGNORECASE)
                if m_fi_loop:
                    hdr = (m_fi_loop.group(1) or "") + " " + (m_fi_loop.group(2) or "")
                    is_fi_c = bool(re.search(r"contact\.list|contactmap|contact\.head", hdr, re.IGNORECASE)) or any(
                        re.search(rf"\b{re.escape(v)}\b", hdr) for v in fish_vars_73
                    )
                    if is_fi_c:
                        depth = 1
                        end_ln_73 = ln_i
                        for j in range(ln_i + 1, n_lines_73 + 1):
                            cj = code_by_ln_73.get(j, "")
                            if re.match(r"^\s*loop\b", cj, re.IGNORECASE):
                                depth += 1
                            elif re.match(r"^\s*end_?loop\b", cj, re.IGNORECASE):
                                depth -= 1
                                end_ln_73 = j
                                if depth <= 0:
                                    break
                            end_ln_73 = j

            if end_ln_73 is not None and end_ln_73 > ln_i:
                blk_code = "\n".join(code_by_ln_73.get(k, "") for k in range(ln_i, end_ln_73 + 1))
                lo_raw = max(0, ln_i - 3)
                blk_raw_lines = raw_lines_73[lo_raw:min(len(raw_lines_73), end_ln_73)]
                has_dyn_stiff_write = bool(
                    re.search(r"[\(\[\{][^\)\]\}\n]*['\"]pb_(?:kn|ks|emod)['\"]", blk_code, re.IGNORECASE)
                    and re.search(r"\.\s*set_prop\s*\(\s*[a-zA-Z_]\w*\s*,", blk_code)
                )
                has_blk_exempt = any(_has_pragma_comment_73(r) for r in blk_raw_lines)
                if (
                    str_write_re_73.search(blk_code)
                    and not stiff_write_re_73.search(blk_code)
                    and not has_dyn_stiff_write
                    and not file_exempt_73
                    and not has_blk_exempt
                ):
                    violations.append({
                        "rule": "PFC9_PB_STRENGTH_ONLY_NO_STIFFNESS",
                        "severity": "CRITICAL",
                        "line": ln_i,
                        "content": c_line.strip()[:120],
                        "msg": (
                            "Contact loop weakens parallel-bond strength (pb_coh/pb_ten) with zero stiffness update "
                            "(pb_kn/pb_ks/pb_emod), which can trigger brittle early cracking under strain-controlled loading (Yu2026 Fig.5 lesson)."
                        ),
                        "fix_action": (
                            "Co-soften parallel-bond stiffness (pb_kn/pb_ks) alongside pb_coh/pb_ten, or add "
                            "'# intentional_strength_only' ('; intentional_strength_only' in FISH) if strength-only ablation is intentional."
                        ),
                    })

    # #74: PERF_CONTACT_LIST_IN_STEP_LOOP (unguarded it.contact.list() inside stepping/solving loop)
    if ext == ".py" or (ext == "" and re.search(r"\b(?:itasca|it)\s*\.\s*contact\s*\.\s*list\b", raw_text)):
        try:
            tree_74 = ast.parse(raw_text)
        except SyntaxError:
            tree_74 = None
        if tree_74 is not None:
            raw_lines_74 = raw_text.splitlines()

            def _has_pragma_74(raw_ln: str, *, comment_only: bool = False) -> bool:
                if comment_only and not raw_ln.lstrip().startswith("#"):
                    return False
                in_q = ""
                esc = False
                for idx_c, ch in enumerate(raw_ln):
                    if esc:
                        esc = False
                        continue
                    if ch == "\\" and in_q:
                        esc = True
                        continue
                    if ch in ("'", '"'):
                        in_q = "" if in_q == ch else (in_q or ch)
                    elif ch == "#" and not in_q:
                        return bool(re.search(r"\bintentional_per_step_contact_scan\b", raw_ln[idx_c + 1 :], re.IGNORECASE))
                return False

            def _is_small_stage_loop_74(loop_node: ast.AST) -> bool:
                if not isinstance(loop_node, ast.For):
                    return False
                it_n = loop_node.iter
                if isinstance(it_n, (ast.List, ast.Tuple, ast.Set)) and len(it_n.elts) <= 8:
                    return True
                if isinstance(it_n, ast.Call) and isinstance(it_n.func, ast.Name) and it_n.func.id == "range" and len(it_n.args) == 1:
                    arg0 = it_n.args[0]
                    if isinstance(arg0, ast.Constant) and isinstance(arg0.value, int) and arg0.value <= 8:
                        return True
                return False

            def _has_step_cmd_74(stmts: list[ast.stmt]) -> bool:
                stack: list[ast.AST] = list(stmts)
                while stack:
                    cur = stack.pop()
                    if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        continue
                    if isinstance(cur, ast.Call) and isinstance(cur.func, ast.Attribute):
                        fn = cur.func
                        if isinstance(fn.value, ast.Name) and fn.value.id in ("it", "itasca"):
                            if fn.attr in ("cycle", "solve"):
                                return True
                            if fn.attr in ("command", "commands") and cur.args:
                                segs = [
                                    n.value for n in ast.walk(cur.args[0])
                                    if isinstance(n, ast.Constant) and isinstance(n.value, str)
                                ]
                                if re.search(r"\bmodel\s+(?:cycle|solve|step)\b", " ".join(segs), re.IGNORECASE):
                                    return True
                    stack.extend(ast.iter_child_nodes(cur))
                return False

            def _unguarded_contact_list_lines_74(stmts: list[ast.stmt]) -> list[int]:
                hits: list[int] = []
                for st in stmts:
                    if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        continue
                    if isinstance(st, ast.If):
                        if isinstance(st.test, ast.Constant) and st.test.value is True:
                            hits.extend(_unguarded_contact_list_lines_74(st.body))
                        continue
                    for sub in ast.walk(st):
                        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "list":
                            v = sub.func.value
                            if (
                                isinstance(v, ast.Attribute)
                                and v.attr == "contact"
                                and isinstance(v.value, ast.Name)
                                and v.value.id in ("it", "itasca")
                            ):
                                hits.append(getattr(sub, "lineno", st.lineno))
                return hits

            if not any(_has_pragma_74(r, comment_only=True) for r in raw_lines_74[:5]):
                for node_74 in ast.walk(tree_74):
                    if not isinstance(node_74, (ast.For, ast.While)):
                        continue
                    if _is_small_stage_loop_74(node_74) or not _has_step_cmd_74(node_74.body):
                        continue
                    lo_74 = max(0, node_74.lineno - 2)
                    hi_74 = min(len(raw_lines_74), getattr(node_74, "end_lineno", node_74.lineno))
                    if any(_has_pragma_74(r) for r in raw_lines_74[lo_74:hi_74]):
                        continue
                    for hit_ln in sorted(set(_unguarded_contact_list_lines_74(node_74.body))):
                        src_ln = raw_lines_74[hit_ln - 1].strip() if 1 <= hit_ln <= len(raw_lines_74) else ""
                        violations.append({
                            "rule": "PERF_CONTACT_LIST_IN_STEP_LOOP",
                            "severity": "WARNING",
                            "line": hit_ln,
                            "content": src_ln[:120],
                            "msg": (
                                "Stepping/loading loop calls it.contact.list() on every iteration without cadence guard, "
                                "which can trigger millions of Python-C++ calls and 180s SOLVE_TIMEOUT (job 255be2ca511d408e lesson)."
                            ),
                            "fix_action": (
                                "Gate contact scans by sampling cadence (e.g. 'if step % 10 == 0:') or move outside the stepping loop; "
                                "add '# intentional_per_step_contact_scan' if per-step scanning is strictly required."
                            ),
                        })

    # #75: PFC9_ENERGY_BOUNDARY_WITHOUT_DISSIPATION (boundary energy logged without slip/damp subchannels)
    _eb_re = re.compile(r"(?:['\"]energy-boundary['\"]|\benergy-boundary\b|\be_boundary\b)", re.IGNORECASE)
    _esl_re = re.compile(r"(?:['\"]energy-slip['\"]|\benergy-slip\b|\be_slip\b)", re.IGNORECASE)
    _edm_re = re.compile(r"(?:['\"]energy-(?:damp|dashpot)['\"]|\benergy-(?:damp|dashpot)\b|\be_(?:damp|dashpot)\b)", re.IGNORECASE)
    _chunks75: list[tuple[int, str]] = []
    if ext == ".py" or (ext == "" and raw_text and _PY_HINT_RE.search(raw_text)):
        try:
            _t75 = ast.parse(raw_text)
            _inert75 = {id(n.value) for n in ast.walk(_t75) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)}
            for _n in ast.walk(_t75):
                if isinstance(_n, ast.Constant) and isinstance(_n.value, str) and id(_n) not in _inert75:
                    _chunks75.append((getattr(_n, "lineno", 1), _n.value))
                elif isinstance(_n, ast.Name):
                    _chunks75.append((getattr(_n, "lineno", 1), _n.id))
                elif isinstance(_n, ast.Attribute):
                    _chunks75.append((getattr(_n, "lineno", 1), _n.attr))
                if isinstance(_n, ast.Call) and isinstance(_n.func, ast.Attribute) and _n.func.attr == "list" and isinstance(_n.func.value, ast.Attribute) and _n.func.value.attr == "fracture" and isinstance(_n.func.value.value, ast.Name) and _n.func.value.value.id in ("it", "itasca"):
                    violations.append({"rule": "PFC9_FRACTURE_LIST_CRASH", "severity": "CRITICAL", "line": getattr(_n, "lineno", 1), "content": f"{_n.func.value.value.id}.fracture.list()", "msg": "it.fracture.list() triggers 0xC0000005 in PFC3D 9.00.184; use [f for d in it.dfn.list() for f in d.fractures()].", "fix_action": "Replace it.fracture.list() with [f for d in it.dfn.list() for f in d.fractures()]."})
        except SyntaxError:
            _chunks75 = list(code_lines)
    else:
        _chunks75 = [(ln, strip_dat_inline_comment(c)) for ln, c in code_lines]
    _eb_lns = sorted({ln for ln, txt in _chunks75 if _eb_re.search(txt)})
    if _eb_lns:
        _miss75 = ([ "energy-slip" ] if not any(_esl_re.search(txt) for _, txt in _chunks75) else []) + (
            ["energy-damp|energy-dashpot"] if not any(_edm_re.search(txt) for _, txt in _chunks75) else []
        )
        if _miss75:
            violations.append({
                "rule": "PFC9_ENERGY_BOUNDARY_WITHOUT_DISSIPATION",
                "severity": "WARNING",
                "line": _eb_lns[0],
                "content": f"missing: {', '.join(_miss75)}",
                "msg": f"Script tracks energy-boundary without dissipation subchannels ({', '.join(_miss75)}); residual E_res cannot be claimed as independent 1st-law closure.",
                "fix_action": "Log mech.energy('energy-slip'), mech.energy('energy-dashpot'), and mech.energy('energy-damp') alongside energy-boundary.",
            })
    return violations
