"""6-domain local 9.0/UDEC700 documentation overlay covering upstream gaps."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

EXCLUDED_DOMAINS = frozenset({"massflow", "mpm"})

DEFAULT_OVERLAY_ROOTS: dict[str, Path] = {
    "wad_wallzone": Path(r"D:\Program Files\Itasca\ItascaSoftware900\exe64\doc\wad\wallzone"),
    "pfc_thermal": Path(r"D:\Program Files\Itasca\ItascaSoftware900\exe64\doc\pfc\pfcthermalmodule"),
    "flac3d_doc": Path(r"D:\Program Files\Itasca\ItascaSoftware900\exe64\doc\flac3d\docproject\source"),
    "common_dfn": Path(r"D:\Program Files\Itasca\ItascaSoftware900\exe64\doc\common\dfn\doc"),
    "udec700_doc": Path(r"D:\Program Files\Itasca\UDEC700\exe64\doc\udec\docproject"),
    "sdk_state_h": Path(r"D:\Program Files\Itasca\ItascaSoftware900\PluginFiles\models\src\state.h"),
}

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _strip_html(raw: str) -> str:
    txt = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.IGNORECASE | re.DOTALL)
    txt = _TAG_RE.sub(" ", txt)
    return _WS_RE.sub(" ", txt).strip()


def discover_overlay_domains(roots: dict[str, Path] | None = None) -> dict[str, dict[str, Any]]:
    active = roots if roots is not None else DEFAULT_OVERLAY_ROOTS
    out: dict[str, dict[str, Any]] = {}
    for domain, path in active.items():
        if domain.lower() in EXCLUDED_DOMAINS:
            continue
        p = Path(path)
        exists = p.exists()
        file_count = 0
        if exists:
            if p.is_file():
                file_count = 1
            else:
                file_count = sum(
                    1
                    for f in p.rglob("*")
                    if f.is_file() and f.suffix.lower() in {".html", ".htm", ".h", ".md", ".txt", ".rst"}
                )
        out[domain] = {"path": str(p), "exists": exists, "file_count": file_count}
    return out


def search_overlay(
    query: str,
    *,
    domain: str | None = None,
    limit: int = 8,
    roots: dict[str, Path] | None = None,
    max_files_per_domain: int = 250,
) -> list[dict[str, Any]]:
    if domain and domain.lower() in EXCLUDED_DOMAINS:
        raise ValueError(f"Domain '{domain}' is explicitly excluded from local 9.0 overlay (Pareto filter).")
    terms = [t.lower() for t in re.findall(r"[a-zA-Z0-9_.\u4e00-\u9fff]+", query) if len(t) >= 2]
    if not terms:
        return []
    active = roots if roots is not None else DEFAULT_OVERLAY_ROOTS
    hits: list[dict[str, Any]] = []
    for dom, root_path in active.items():
        if dom.lower() in EXCLUDED_DOMAINS:
            continue
        if domain and dom != domain:
            continue
        p = Path(root_path)
        if not p.exists():
            continue
        files = [p] if p.is_file() else sorted(
            f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in {".html", ".htm", ".h", ".md", ".txt", ".rst"}
        )[:max_files_per_domain]
        for fp in files:
            name_low = fp.name.lower()
            path_low = str(fp).lower()
            score = sum(3.0 for t in terms if t in name_low or t in path_low)
            try:
                raw = fp.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            text = _strip_html(raw) if fp.suffix.lower() in {".html", ".htm"} else raw
            low = text.lower()
            term_hits = sum(1 for t in terms if t in low)
            if term_hits == 0 and score == 0:
                continue
            score += term_hits * 2.0
            first_pos = min((low.find(t) for t in terms if t in low), default=0)
            start = max(0, first_pos - 60)
            snippet = _WS_RE.sub(" ", text[start : start + 220]).strip()
            hits.append({
                "domain": dom,
                "path": str(fp),
                "title": fp.name,
                "score": round(score, 2),
                "snippet": snippet,
                "evidence_status": "documented_local_900",
            })
    hits.sort(key=lambda item: (-item["score"], item["domain"], item["title"]))
    return hits[: max(1, min(limit, 30))]


def read_overlay_doc(path: str | Path, *, start_line: int = 1, max_lines: int = 150) -> dict[str, Any]:
    fp = Path(path)
    if not fp.is_file():
        raise FileNotFoundError(f"Overlay document not found: {fp}")
    raw = fp.read_text(encoding="utf-8", errors="replace")
    if fp.suffix.lower() in {".html", ".htm"}:
        lines = [ln for ln in _strip_html(raw).splitlines() if ln.strip()]
    else:
        lines = raw.splitlines()
    s = max(1, int(start_line))
    e = min(len(lines), s + max(1, min(int(max_lines), 300)) - 1)
    return {
        "path": str(fp),
        "total_lines": len(lines),
        "start_line": s,
        "end_line": e,
        "text": "\n".join(lines[s - 1 : e]),
    }
