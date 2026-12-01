"""Rule #84 (expected_sav_name <-> model save) & Rule #85 (it.fish.get undeclared) preflight checks (<=180L)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_MODEL_SAVE_RE = re.compile(r"""(?im)^\s*model\s+save\s+(?:['"]([^'"]+)['"]|([^\s;]+))""")
_EXPECTED_SAV_ANN_RE = re.compile(r"(?im)^\s*;\s*@expected_sav\s*:\s*([^\s;#]+)")
_FISH_GET_RE = re.compile(r"""(?:\bit|\bitasca)\.fish\.get\(\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]\s*\)""")
_FISH_DEFINE_RE = re.compile(r"(?im)^\s*fish\s+define\s+([A-Za-z_][A-Za-z0-9_]*)\b")
_FISH_GLOBAL_RE = re.compile(r"(?im)^\s*global\s+([A-Za-z_][A-Za-z0-9_]*)\b")
_FISH_BRACKET_ASSIGN_RE = re.compile(r"\[\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)")
_EXEC_OPEN_PY_RE = re.compile(r"""open\(\s*['"]([^'"]+\.py)['"]""")


def _norm_sav_target(raw: str) -> str:
    s = (raw or "").strip().strip("'\" ").replace("\\", "/")
    return s.lower()


def _matches_expected_sav(save_target: str, expected_sav_name: str) -> bool:
    s = _norm_sav_target(save_target)
    e = _norm_sav_target(expected_sav_name)
    if not s or not e:
        return False
    # If expected_sav_name is a bare filename (relative to worker cwd), an absolute save path elsewhere misses cwd!
    is_abs_save = s.startswith("/") or (len(s) >= 2 and s[1] == ":")
    is_abs_exp = e.startswith("/") or (len(e) >= 2 and e[1] == ":")
    if is_abs_save and not is_abs_exp:
        return False
    s_base = s.rsplit("/", 1)[-1]
    e_base = e.rsplit("/", 1)[-1]
    if s_base == e_base:
        return True
    # PFC appends .p3sav / .sav automatically when omitted in model save
    for ext in (".p3sav", ".p2sav", ".f3sav", ".f2sav", ".3dsav", ".sav"):
        if s_base + ext == e_base or e_base + ext == s_base:
            return True
    return False


def check_rule84_expected_sav(
    script_text: str,
    *,
    expected_sav_name: str | None = None,
) -> list[dict[str, Any]]:
    """Rule #84: Verify expected_sav_name (param or @expected_sav annotation) matches a `model save` target."""
    exp = (expected_sav_name or "").strip()
    if not exp:
        m = _EXPECTED_SAV_ANN_RE.search(script_text or "")
        if m:
            exp = m.group(1).strip()
    if not exp:
        return []
    targets: list[str] = []
    for m in _MODEL_SAVE_RE.finditer(script_text or ""):
        t = (m.group(1) or m.group(2) or "").strip()
        if t:
            targets.append(t)
    if any(_matches_expected_sav(t, exp) for t in targets):
        return []
    return [{
        "rule": "PFC9_EXPECTED_SAV_MISMATCH",
        "severity": "CRITICAL",
        "line": 1,
        "content": f"expected_sav={exp} | model_save={targets[:3]}",
        "msg": f"expected_sav_name='{exp}' does not match any relative/matching 'model save' target in script (found: {targets or 'none'}).",
        "fix_action": f"Add `model save '{exp}'` in the script working directory or align expected_sav_name with the saved file.",
    }]


_FISH_BLOCK_ASSIGN_RE = re.compile(r"^\s*(?:global\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)")


def _collect_declared_fish_symbols(text: str) -> set[str]:
    norm = (text or "").replace("\\n", "\n")
    syms: set[str] = set()
    for pat in (_FISH_DEFINE_RE, _FISH_GLOBAL_RE, _FISH_BRACKET_ASSIGN_RE):
        for m in pat.finditer(norm):
            syms.add(m.group(1).lower())
    in_fish = False
    for raw_ln in norm.splitlines():
        s = raw_ln.strip()
        sl = s.lower()
        if "fish define " in sl:
            in_fish = True
            continue
        if in_fish and (sl in ("end", "end_fish", "endfish") or sl.startswith(("end\",", "end'", '"""', "'''"))):
            in_fish = False
            continue
        if in_fish and not sl.startswith(("local ", ";", "if ", "elseif ", "loop ")):
            m = _FISH_BLOCK_ASSIGN_RE.match(s)
            if m:
                syms.add(m.group(1).lower())
    return syms


def check_rule85_fish_get_undeclared(
    script_text: str,
    *,
    filename: str = "",
) -> list[dict[str, Any]]:
    """Rule #85: Verify every it.fish.get('var') in inline Python or referenced export .py is declared in FISH."""
    ext = Path(filename).suffix.lower() if filename else ""
    if ext == ".py" and "fish define" not in (script_text or "").lower() and "model new" not in (script_text or "").lower():
        # Standalone Python module without accompanying FISH context cannot prove undeclared FISH globals
        return []
    declared = _collect_declared_fish_symbols(script_text)
    referenced: list[tuple[str, int, str]] = []
    for idx, ln in enumerate((script_text or "").splitlines(), 1):
        for m in _FISH_GET_RE.finditer(ln):
            referenced.append((m.group(1), idx, ln.strip()[:120]))
    # Also inspect local .py files invoked via exec(open('...py')) from .dat/.p3dat
    seen_py: set[str] = set()
    for idx, ln in enumerate((script_text or "").splitlines(), 1):
        for m in _EXEC_OPEN_PY_RE.finditer(ln):
            py_raw = m.group(1)
            if py_raw in seen_py:
                continue
            seen_py.add(py_raw)
            py_p = Path(py_raw)
            if py_p.is_file():
                try:
                    py_txt = py_p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                for fm in _FISH_GET_RE.finditer(py_txt):
                    referenced.append((fm.group(1), idx, f"{py_p.name}: it.fish.get('{fm.group(1)}')"))
    if not referenced:
        return []
    violations: list[dict[str, Any]] = []
    reported: set[str] = set()
    for var_name, line_no, snippet in referenced:
        vl = var_name.lower()
        if vl in declared or vl in reported:
            continue
        reported.add(vl)
        violations.append({
            "rule": "PFC9_PY_FISH_GET_UNDECLARED",
            "severity": "CRITICAL",
            "line": line_no,
            "content": snippet,
            "msg": f"Python calls it.fish.get('{var_name}') but '{var_name}' is never declared via `fish define` / `global` in the script (triggers exit 66 ValueError).",
            "fix_action": f"Declare `global {var_name} = 0` in FISH before loading/export or guard with try/except in Python.",
        })
    return violations


def find_contract_preflight_violations(
    script_text: str,
    *,
    filename: str = "",
    expected_sav_name: str | None = None,
) -> list[dict[str, Any]]:
    out = check_rule84_expected_sav(script_text, expected_sav_name=expected_sav_name)
    out.extend(check_rule85_fish_get_undeclared(script_text, filename=filename))
    out.extend(check_referenced_py_syntax(script_text))
    return out


def check_referenced_py_syntax(script_text: str) -> list[dict[str, Any]]:
    """Preflight syntax/indentation check on local .py scripts invoked via exec(open('...py')) (prevents mid-run exit 66)."""
    violations: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, ln in enumerate((script_text or "").splitlines(), 1):
        for m in _EXEC_OPEN_PY_RE.finditer(ln):
            raw = m.group(1)
            if raw in seen:
                continue
            seen.add(raw)
            pp = Path(raw)
            if not pp.is_file():
                continue
            try:
                compile(pp.read_text(encoding="utf-8", errors="replace"), str(pp), "exec")
            except SyntaxError as exc:
                violations.append({
                    "rule": "PFC9_PY_FISH_GET_UNDECLARED",
                    "severity": "CRITICAL",
                    "line": idx,
                    "content": f"{pp.name}:L{exc.lineno}: {type(exc).__name__}: {exc.msg}",
                    "msg": f"Referenced Python export script '{pp.name}' has {type(exc).__name__} at line {exc.lineno}: {exc.msg}",
                    "fix_action": f"Fix Python syntax/indentation in '{pp.name}' and verify with py_compile before submitting.",
                })
    return violations
