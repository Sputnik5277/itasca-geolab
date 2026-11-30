#!/usr/bin/env python3
"""Read-only Dead-Code Proof gate: blocks deleting any >100L module with static/dynamic/cockpit/hot-standby refs."""
from __future__ import annotations

import argparse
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
    print(f"[dead-code-proof] self-test PASS ({len(must_block)} alive blocked, 1 synthetic dead ok)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only Dead-Code Proof checker")
    ap.add_argument("target", nargs="?", help="Repo-relative path or dotted module name")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        return _self_test()
    if not args.target:
        ap.error("target is required unless --self-test is passed")
    res = evaluate_dead_code_proof(args.target)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"[{res['verdict']}] {res['target']} reasons={res['reasons']} refs={len(res['ref_samples'])}")
    return 0 if res["safe_to_delete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
