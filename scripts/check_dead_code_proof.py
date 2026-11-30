#!/usr/bin/env python3
"""Read-only Dead-Code Proof gate + AST Reachability Cut Map (277-file codebase audit, 0 deletions)."""
from __future__ import annotations

import argparse
import ast
import collections
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOT_STANDBY_PREFIXES = ("src/itasca_personal/", "itasca_personal")
DYNAMIC_PROTECTED_STEMS = frozenset({
    "composition_facade",
    "user_figure_engine_script",
    "modeling_recipes",
    "gui_diag_recipes",
})
COCKPIT_FILES = (
    ROOT / "apps" / "itasca-cockpit" / "bin" / "server.mjs",
    ROOT / "apps" / "itasca-cockpit" / "bin" / "promotion-gate.mjs",
)


def _to_module_tokens(target: str) -> tuple[str, str, str]:
    norm = target.replace("\\", "/").strip()
    if norm.startswith("src/"):
        mod = norm[4:].removesuffix(".py").replace("/", ".")
    else:
        mod = norm.removesuffix(".py").replace("/", ".")
    stem = mod.split(".")[-1]
    return norm, mod, stem


def evaluate_dead_code_proof(target: str, repo_root: Path = ROOT) -> dict:
    norm, mod, stem = _to_module_tokens(target)
    reasons: list[str] = []
    evidence: list[str] = []

    if any(norm.startswith(p) or mod.startswith(p) for p in HOT_STANDBY_PREFIXES):
        reasons.append("HOT_STANDBY_2WEEK_PROTECTED")
    if stem in DYNAMIC_PROTECTED_STEMS or "/recipes/" in norm or ".recipes." in mod:
        reasons.append("DYNAMIC_REGISTRY_PROTECTED")

    pat = re.compile(rf"(?<![A-Za-z0-9_])(?:{re.escape(mod)}|{re.escape(stem)})(?![A-Za-z0-9_])")
    target_abs = (repo_root / norm).resolve() if (repo_root / norm).exists() else None

    for cf in COCKPIT_FILES:
        if cf.is_file():
            txt = cf.read_text(encoding="utf-8", errors="replace")
            if pat.search(txt) or norm.replace("src/", "") in txt:
                reasons.append(f"COCKPIT_DIRECT_REF:{cf.name}")
                evidence.append(str(cf.relative_to(repo_root).as_posix()))

    for scan_dir in (repo_root / "src", repo_root / "scripts"):
        if not scan_dir.is_dir():
            continue
        for fp in sorted(scan_dir.rglob("*.py")):
            if "__pycache__" in fp.parts:
                continue
            if fp.resolve() == Path(__file__).resolve() or (target_abs is not None and fp.resolve() == target_abs):
                continue
            txt = fp.read_text(encoding="utf-8", errors="replace")
            if pat.search(txt):
                evidence.append(fp.relative_to(repo_root).as_posix())
                if "REPO_CODE_REF" not in reasons:
                    reasons.append("REPO_CODE_REF")
                if len(evidence) >= 15:
                    break

    alive = bool(reasons)
    return {
        "target": target,
        "module": mod,
        "verdict": "BLOCKED_ALIVE" if alive else "DEAD_PROOF_OK",
        "safe_to_delete": not alive,
        "reasons": reasons,
        "ref_samples": evidence[:10],
    }


def build_ast_cut_map(repo_root: Path = ROOT) -> dict:
    """Read-only AST reachability Cut Map across all src/**/*.py (0 file deletions)."""
    src_root = repo_root / "src"
    py_files = sorted(p for p in src_root.rglob("*.py") if "__pycache__" not in p.parts)
    mod_to_file: dict[str, str] = {}
    file_to_mod: dict[str, str] = {}
    file_lines: dict[str, int] = {}
    for p in py_files:
        rel_src = p.relative_to(src_root).as_posix()
        mod = rel_src[:-3].replace("/", ".")
        if mod.endswith(".__init__"):
            mod = mod[:-9]
        rel = p.relative_to(repo_root).as_posix()
        mod_to_file[mod] = rel
        file_to_mod[rel] = mod
        file_lines[rel] = len(p.read_text(encoding="utf-8", errors="replace").splitlines())

    all_mods = set(mod_to_file)

    def _imports(path: Path, cur_mod: str) -> set[str]:
        txt = path.read_text(encoding="utf-8", errors="replace")
        refs: set[str] = set()
        try:
            tree = ast.parse(txt)
        except SyntaxError:
            return refs
        pkg = cur_mod.split(".")
        if path.name != "__init__.py":
            pkg = pkg[:-1]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for al in node.names:
                    parts = al.name.split(".")
                    for k in range(len(parts), 0, -1):
                        cand = ".".join(parts[:k])
                        if cand in all_mods:
                            refs.add(cand)
                            break
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    up = pkg[: max(0, len(pkg) - node.level + 1)]
                    base = ".".join(up)
                    if node.module:
                        base = f"{base}.{node.module}" if base else node.module
                else:
                    base = node.module or ""
                if base:
                    if base in all_mods:
                        refs.add(base)
                    for al in node.names:
                        full = f"{base}.{al.name}"
                        if full in all_mods:
                            refs.add(full)
        return refs

    adj = {mod: _imports(repo_root / rel, mod) for rel, mod in file_to_mod.items()}

    def _bfs(seeds: set[str]) -> set[str]:
        vis = set(seeds)
        q = collections.deque(seeds)
        while q:
            cur = q.popleft()
            for nxt in adj.get(cur, ()):
                if nxt not in vis:
                    vis.add(nxt)
                    q.append(nxt)
        return vis

    v2_seeds = {m for m in all_mods if m == "geolab_v2" or m.startswith("geolab_v2.")}
    for reg_name in ("case_entrypoints.json", "module_capability_sources.json"):
        rp = src_root / "itasca_geolab" / reg_name
        if rp.is_file():
            rtxt = rp.read_text(encoding="utf-8", errors="replace")
            for m in all_mods:
                stem = m.split(".")[-1]
                if (m in rtxt) or (".recipes." in m and stem in rtxt):
                    v2_seeds.add(m)
    v1_seeds = {m for m in all_mods if m == "itasca_personal" or m.startswith("itasca_personal.") or m == "itasca_geolab.server"}
    v2_reach = _bfs(v2_seeds)
    v1_reach = _bfs(v1_seeds)

    p0_true_dead = sorted(all_mods - v2_reach - v1_reach)
    p1_non_v2_after_hotstandby = sorted((all_mods - v2_reach) & v1_reach)

    # Identify heavy legacy clusters still pulled in via v2 bridge edges (candidates to decouple after 2026-12-14)
    legacy_root_clusters = sorted(
        m for m in v2_reach
        if m.startswith("itasca_geolab.")
        and (
            len(m.split(".")) == 2  # root-level monoliths in src/itasca_geolab/*.py
            or m.startswith(("itasca_geolab.gui.", "itasca_geolab.recipes.", "itasca_geolab.modules.", "itasca_geolab.corpus."))
        )
    )

    def _pack(mods: list[str]) -> dict:
        items = sorted(((file_lines[mod_to_file[m]], mod_to_file[m], m) for m in mods), reverse=True)
        return {
            "files": len(items),
            "lines": sum(x[0] for x in items),
            "entries": [{"lines": ln, "path": fp, "module": m} for ln, fp, m in items],
        }

    p0 = _pack(p0_true_dead)
    p1 = _pack(p1_non_v2_after_hotstandby)
    p2 = _pack(legacy_root_clusters)
    return {
        "schema": "dead_code_cut_map.v1",
        "hot_standby_freeze_until": "2026-12-14",
        "deletions_performed": 0,
        "total_src_files": len(all_mods),
        "total_src_lines": sum(file_lines.values()),
        "summary": {
            "P0_TRUE_DEAD_UNREACHABLE": {"files": p0["files"], "lines": p0["lines"]},
            "P1_V1_ISLAND_AFTER_20261214": {"files": p1["files"], "lines": p1["lines"]},
            "P2_LEGACY_BRIDGE_DECOUPLE_AFTER_20261214": {"files": p2["files"], "lines": p2["lines"]},
            "COMBINED_CUT_POTENTIAL_LINES": p0["lines"] + p1["lines"] + p2["lines"],
        },
        "tiers": {
            "P0_TRUE_DEAD_UNREACHABLE": p0,
            "P1_V1_ISLAND_AFTER_20261214": p1,
            "P2_LEGACY_BRIDGE_DECOUPLE_AFTER_20261214": p2,
        },
    }


def _self_test() -> int:
    must_block = [
        "src/itasca_personal/server.py",
        "src/itasca_geolab/plot/composition_facade.py",
        "src/itasca_geolab/plot/user_figure_engine_script.py",
        "src/itasca_geolab/bricks/promoter.py",
    ]
    for tgt in must_block:
        res = evaluate_dead_code_proof(tgt)
        assert res["verdict"] == "BLOCKED_ALIVE", f"Expected BLOCKED_ALIVE for {tgt}: {res}"
    fake = evaluate_dead_code_proof("src/itasca_geolab/_nonexistent_dead_probe_999.py")
    assert fake["verdict"] == "DEAD_PROOF_OK", f"Expected DEAD_PROOF_OK for fake probe: {fake}"
    cm = build_ast_cut_map()
    assert cm["deletions_performed"] == 0 and cm["total_src_files"] >= 270
    print(f"[dead-code-proof] self-test PASS ({len(must_block)} alive blocked, 1 synthetic dead ok, cut-map={cm['total_src_files']} files / potential={cm['summary']['COMBINED_CUT_POTENTIAL_LINES']}L)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only Dead-Code Proof checker & AST Cut Map")
    ap.add_argument("target", nargs="?", help="Repo-relative path or dotted module name")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--cut-map", action="store_true", help="Emit full AST reachability Cut Map JSON (0 deletions)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        return _self_test()
    if args.cut_map:
        print(json.dumps(build_ast_cut_map(), ensure_ascii=False, indent=2))
        return 0
    if not args.target:
        ap.error("target is required unless --self-test or --cut-map is passed")
    res = evaluate_dead_code_proof(args.target)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"[{res['verdict']}] {res['target']} reasons={res['reasons']} refs={len(res['ref_samples'])}")
    return 0 if res["safe_to_delete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
