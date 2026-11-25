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
    return violations
