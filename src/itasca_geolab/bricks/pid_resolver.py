"""Path-independent Persistent Identifier (URN) resolver for Itasca-Geolab research assets."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..config import OWN_LIBRARY_ROOT

DEFAULT_PID_REGISTRY = OWN_LIBRARY_ROOT / "pid_registry.json"
URN_PREFIX = "urn:itasca:"
VALID_KINDS = frozenset({"repo", "tpl", "case", "ppc", "tb", "sb", "pl", "cfc", "work", "ocr", "asset", "module"})

_HARDCODED_RE = re.compile(
    r"(?:[CD]:[/\\]+CodexSidecars[/\\]+(?:work|itasca-mcp[/\\]+upstream)|(?<![a-zA-Z0-9_-])own-library/|(?<![a-zA-Z0-9_/-])lu/main\b)"
)


def load_pid_registry(registry_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(registry_path) if registry_path else DEFAULT_PID_REGISTRY
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "schema_version": "1.0",
        "scheme": "urn:itasca",
        "roots": {
            "own_library": str(OWN_LIBRARY_ROOT),
            "templates": str(OWN_LIBRARY_ROOT / "templates"),
            "cases": str(OWN_LIBRARY_ROOT / "cases"),
            "parity_bricks": str(OWN_LIBRARY_ROOT / "parity-bricks"),
            "work": r"D:\CodexSidecars\work",
        },
        "aliases": {},
    }


def make_pid(kind: str, ident: str) -> str:
    k = kind.strip().lower()
    if k not in VALID_KINDS:
        raise ValueError(f"Unsupported PID kind: {kind!r}")
    clean = ident.strip().replace("\\", "/").strip("/")
    return f"{URN_PREFIX}{k}:{clean}"


def is_pid(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(URN_PREFIX) and value.count(":") >= 3


def resolve_pid(pid: str, *, registry: dict[str, Any] | None = None) -> Path:
    """Resolve a `urn:itasca:<kind>:<ident>` identifier to a local filesystem Path."""
    if not is_pid(pid):
        raise ValueError(f"Invalid Itasca PID: {pid!r}")
    reg = registry or load_pid_registry()
    roots = reg.get("roots", {})
    rest = pid[len(URN_PREFIX):]
    kind, _, ident = rest.partition(":")
    if kind == "repo":
        key = f"repo:{ident.split('/', 1)[0]}"
        if key not in roots:
            raise KeyError(f"Unknown repo PID root: {key}")
        base = Path(roots[key])
        sub = ident.split("/", 1)[1] if "/" in ident else ""
        return base / sub if sub else base
    kind_root_map = {
        "tpl": "templates",
        "case": "cases",
        "work": "work",
        "ocr": "papers_ocr",
        "asset": "own_library",
        "ppc": "parity_bricks",
        "tb": "parity_bricks",
        "sb": "parity_bricks",
        "cfc": "parity_bricks",
    }
    if kind not in kind_root_map:
        raise KeyError(f"PID kind {kind!r} is symbolic and has no direct filesystem root")
    base = Path(roots[kind_root_map[kind]])
    if kind == "ppc":
        name = ident if ident.endswith(".json") else f"{ident}.json"
        return base / "papers" / name
    if kind == "tb":
        name = ident if ident.endswith(".json") else f"{ident}.json"
        return base / "theory" / name
    if kind == "sb":
        name = ident if ident.endswith(".json") else f"{ident}.json"
        return base / "sim" / name
    if kind == "cfc":
        name = ident if ident.endswith(".json") else f"{ident}.json"
        return base / "cases_feedback" / name
    return base / ident


def path_to_pid(raw: str | Path, *, registry: dict[str, Any] | None = None) -> str:
    """Convert a known local Windows/POSIX path or legacy ref into a canonical URN PID."""
    s = str(raw).strip()
    if is_pid(s):
        return s
    norm = s.replace("\\", "/")
    # Check well-known prefixes in priority order
    m = re.match(r"^(?:[A-Za-z]:/CodexSidecars/itasca-mcp/)?own-library/templates/(.+)$", norm, re.I)
    if m:
        return make_pid("tpl", m.group(1))
    m = re.match(r"^(?:[A-Za-z]:/CodexSidecars/itasca-mcp/)?own-library/cases/(.+)$", norm, re.I)
    if m:
        return make_pid("case", m.group(1))
    m = re.match(r"^(?:[A-Za-z]:/CodexSidecars/itasca-mcp/)?own-library/parity-bricks/papers/([^/]+?)(?:\.json)?$", norm, re.I)
    if m:
        return make_pid("ppc", m.group(1))
    m = re.match(r"^(?:[A-Za-z]:/CodexSidecars/itasca-mcp/)?own-library/(.+)$", norm, re.I)
    if m:
        return make_pid("asset", m.group(1))
    m = re.match(r"^[A-Za-z]:/CodexSidecars/work/(.+)$", norm, re.I)
    if m:
        return make_pid("work", m.group(1))
    m = re.match(r"^[A-Za-z]:/CodexSidecars/itasca-(?:geolab|mcp/upstream)(?:/(.*))?$", norm, re.I)
    if m:
        sub = (m.group(1) or "").strip("/")
        return make_pid("repo", f"itasca-geolab/{sub}" if sub else "itasca-geolab")
    m = re.match(r"^lu/main\s+(.+)$", norm)
    if m:
        return make_pid("module", f"itasca-geolab/{m.group(1).strip()}")
    return s


def audit_hardcoded_paths(root: str | Path) -> list[dict[str, Any]]:
    """Return JSON files under root that still contain legacy hardcoded paths or `lu/main` refs."""
    hits: list[dict[str, Any]] = []
    base = Path(root)
    for jf in sorted(base.rglob("*.json")):
        txt = jf.read_text(encoding="utf-8", errors="ignore")
        found = sorted(set(_HARDCODED_RE.findall(txt)))
        if found:
            hits.append({"file": jf.relative_to(base).as_posix(), "matches": found[:8]})
    return hits
