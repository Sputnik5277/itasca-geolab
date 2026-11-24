"""Permanent 8-Dimension Cross-Verify Invariant Guard (prevents regressions across D1-D8)."""
from __future__ import annotations

import ast
import math
import re
from pathlib import Path

from itasca_personal.bricks import theory_oracle as oracle
from itasca_personal.code.console_fail_fast import detect_branch_retry_spin
from itasca_personal.code.rea151_linter import find_rea151_violations
from itasca_personal.code.self_harness_audit import _summarize_timing_ledgers
from itasca_personal.knowledge import fts_store
from itasca_personal.monitor.energy_budget import compute_quasistatic_ek_eeb

SRC_PKG = Path(__file__).resolve().parents[1] / "src" / "itasca_geolab"


def test_d1_zero_missing_utf8_encoding_across_src() -> None:
    missing: list[str] = []
    for p in sorted(SRC_PKG.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("read_text", "write_text"):
                if not any(kw.arg == "encoding" for kw in node.keywords):
                    missing.append(f"{p.relative_to(SRC_PKG)}:{node.lineno}")
    assert missing == [], f"Missing explicit encoding='utf-8' (Windows GBK risk): {missing}"


def test_d3_gate_phase_plan_tokens_all_handled_by_theory_oracle() -> None:
    gate_src = (SRC_PKG / "bricks" / "gate.py").read_text(encoding="utf-8")
    emitted = set(re.findall(r'req_tokens\.append\("([A-Z0-9_]+)"\)', gate_src))
    assert emitted, "No phase tokens found in bricks/gate.py"
    res = oracle.check_phase_plan_requirements("model new\n", sorted(emitted))
    reported = {m["phase"] for m in res["missing"]}
    assert emitted == reported, f"Unhandled phase_plan tokens in theory_oracle.py: {emitted - reported}"


def test_d4_theory_oracle_physical_bounds_and_no_overflow() -> None:
    for sr in (0.0, 20.0, 40.0, 60.0, 77.0, 100.0):
        d = oracle.ding2026_imbibition_props(sr)
        assert 20.0 <= d["phi_deg"] <= 45.0, f"Unphysical phi_deg={d['phi_deg']} at sr={sr}"
        assert d["e_gpa"] > 0.0 and d["coh_mpa"] > 0.0
    pts = oracle.fang2026_triaxial_damage(
        strains=[0.0, 1e-6, 0.001, 0.01, 0.5],
        e0_mpa=8000, e_p_mpa=10000, eps_cc=0.002,
        a_gumbel=0.05, b_gumbel=1e-6, s_wri=0.2, p_weibull=0.008, k_weibull=5.0,
    )
    assert all(math.isfinite(y) for _, y in pts)


def test_d5_every_sqlite_module_sets_busy_timeout() -> None:
    missing: list[str] = []
    for p in sorted(SRC_PKG.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        if "sqlite3.connect(" in txt and "busy_timeout" not in txt.lower():
            missing.append(p.relative_to(SRC_PKG).as_posix())
    assert missing == [], f"SQLite modules missing PRAGMA busy_timeout: {missing}"


def test_d4_quasistatic_ek_eeb_catches_near_zero_denom_artifact() -> None:
    stress = [0.06, 0.12, 0.30, 0.60, 0.90, 1.20]
    eb = [0.001, 0.005, 0.04, 0.12, 0.25, 0.45]
    ek = [0.00008, 0.00005, 0.00003, 0.00005, 0.00010, 0.00020]
    res = compute_quasistatic_ek_eeb(stress, ek, eb)
    assert res["ok"] is True
    assert res["max_ek_eeb_main_load_pct"] < 1.0
    assert res["max_ek_eeb_full_pct"] > 5.0
    assert res["near_zero_denom_artifact"] is True


def test_d1_rea151_quote_safe_semicolon_and_new_rules_49_51() -> None:
    clean = "model new\nmodel deterministic on\n; don't call model solve without halt\nmodel solve ratio-average 1e-5 or cycles 100\n"
    vs = find_rea151_violations(clean, filename="ok.p3dat")
    assert not any(v["rule"] == "SOLVE_WITHOUT_HALT" for v in vs), vs

    bad_pre = "model new\nball distribute porosity 0.35 radius 0.002 0.003\nmodel solve ratio-average 1e-5 or cycles 100\n"
    rules_pre = {v["rule"] for v in find_rea151_violations(bad_pre, filename="pre.p3dat")}
    assert "PFC9_PREPROCESS_MISSING_ORPHAN_CLEAN" in rules_pre
    assert "PFC9_MISSING_DETERMINISTIC_ON" in rules_pre

    bad_py = "if sig_t[i] >= 0.05 * pk_bts:\n    ek_eeb_pre.append(100.0 * ek_v[i] / eb_v[i])\n"
    rules_py = {v["rule"] for v in find_rea151_violations(bad_py, filename="runner.py")}
    assert "PERF_EK_EEB_NEAR_ZERO_DENOM" in rules_py


def test_d6_pack5_fts5_and_first_get_entry_by_id_and_overnight_gap(tmp_path: Path) -> None:
    db = tmp_path / "fts_t.sqlite3"
    fts_store.bulk_upsert([
        {"id": "DOC-1", "title": "含水煤岩巴西劈裂声发射", "software": "pfc3d", "version": "9.0", "kind": "paper", "path": "C:/a.md", "search_text": "含水 煤岩 巴西 劈裂 声发射"},
        {"id": "DOC-2", "title": "model energy mechanical on", "software": "pfc3d", "version": "9.0", "kind": "cmd", "path": "C:/b.p3dat", "search_text": "model energy mechanical on"},
    ], db_path=db)
    h1 = fts_store.search_fts("含水煤岩巴西劈裂", db_path=db, limit=5)
    assert any(h["id"] == "DOC-1" for h in h1)
    e1 = fts_store.get_entry_by_id("DOC-1", db_path=db)
    assert e1 is not None and e1["path"] == "C:/a.md"

    w = detect_branch_retry_spin([Path("run_A1_dry_v4.p3dat")])
    assert w is not None and w["code"] == "FUSE_RETRY_SPIN_WARNING"

    lp = tmp_path / "timing-ledger.jsonl"
    lp.write_text(
        '{"phase":"loading_solve","duration_sec":60,"ts":"2026-11-24T01:00:00Z"}\n'
        '{"phase":"loading_solve","duration_sec":60,"ts":"2026-11-24T11:00:00Z"}\n',
        encoding="utf-8",
    )
    tv = _summarize_timing_ledgers([lp])
    assert tv["wall_clock_min"] <= 3.0 and tv["effective_solve_min"] == 2.0


def test_d6_no_v1_fts_split_brain_and_cjk_upsert(tmp_path: Path) -> None:
    """Prevent v1/v2 SQLite write split-brain and ensure unspaced CJK runtime upserts are searchable."""
    bad = []
    for p in sorted(SRC_PKG.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        for idx, ln in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            stripped = ln.strip()
            if "knowledge_fts.sqlite3" in stripped and not stripped.startswith(("#", '"', "'")):
                bad.append(f"{p.relative_to(SRC_PKG)}:{idx}")
    assert bad == [], f"Hardcoded legacy v1 knowledge_fts.sqlite3 write/read in src: {bad}"

    db = tmp_path / "cjk_v2.sqlite3"
    fts_store.upsert_entry(
        {"id": "CJK-INV", "title": "含水弱化煤岩单轴压缩", "software": "pfc3d", "version": "9.00.184", "kind": "experience", "path": "C:/x.md", "search_text": "含水弱化煤岩单轴压缩标定"},
        db_path=db,
    )
    hits = fts_store.search_fts("含水弱化", product_version="9.0", version_family="unified_9", db_path=db)
    assert any(h["id"] == "CJK-INV" for h in hits), hits
