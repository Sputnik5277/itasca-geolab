"""P2-1 regression tests: promoted sleeved_triaxial_v2 & cleat fracture_v3 templates + preflight recall."""
from __future__ import annotations

from pathlib import Path

from itasca_personal.code.preflight_gate import match_own_library_templates
from itasca_personal.code.rea151_linter import find_rea151_violations

TPL_DIR = Path(r"D:\CodexSidecars\itasca-mcp\own-library\templates")


def test_sleeved_triaxial_v2_template_passes_rea151_and_hardens_l98_bond_gate() -> None:
    p = TPL_DIR / "template_pfc9_sleeved_triaxial_v2.p3dat"
    assert p.is_file()
    txt = p.read_text(encoding="utf-8")
    crit = [v for v in find_rea151_violations(txt, filename=p.name) if v["severity"] == "CRITICAL"]
    assert not crit, f"Promoted sleeve template has CRITICAL violations: {crit}"
    # Verify Batch 4B & L98 invariants encoded directly in template
    assert "dkt-cst" in txt
    assert "model mechanical timestep scale" in txt
    assert "timestep automatic" not in txt.lower() or "; " in [l for l in txt.splitlines() if "timestep automatic" in l.lower()][0]
    assert "velocity-max" in txt
    assert "model energy mechanical on" in txt
    assert "(n_b + n_u) = 0 & n_bb > 0" in txt  # L98 #1 all-linear silent bypass blocked
    assert "model save 'stage2_sleeved_base.sav'" in txt


def test_fracture_v3_template_preserves_cleat_dfn_and_splits_cleat_vs_matrix() -> None:
    p = TPL_DIR / "template_fracture_zero_intrusion_v3.p3fis"
    assert p.is_file()
    txt = p.read_text(encoding="utf-8")
    crit = [v for v in find_rea151_violations(txt, filename=p.name) if v["severity"] == "CRITICAL"]
    assert not crit, f"Upgraded fracture v3 template has CRITICAL violations: {crit}"
    assert "crack_num_cleat" in txt
    assert "crack_num_matrix" in txt
    assert "fracture delete dfn [dname]" in txt
    # Bare 'fracture delete' line must NOT exist (would wipe embedded cleat DFNs)
    bare_del = [l.strip() for l in txt.splitlines() if l.strip().lower() == "fracture delete"]
    assert not bare_del


def test_preflight_template_matcher_recalls_promoted_templates() -> None:
    sleeve_hits = match_own_library_templates("dkt-cst 柔性膜三轴 dk06")
    assert any(h["name"] == "template_pfc9_sleeved_triaxial_v2.p3dat" for h in sleeve_hits)

    cleat_hits = match_own_library_templates("3D 割理巴西劈裂 cleat smoothjoint")
    assert any(h["name"] == "template_fracture_zero_intrusion_v3.p3fis" for h in cleat_hits)
