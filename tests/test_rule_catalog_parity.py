"""P0-2 regression tests: 10 synced rea151 rules (red->green) & canonical dual-end rule_catalog parity."""
from __future__ import annotations

import re
from pathlib import Path

from itasca_geolab.code.rea151_linter import find_rea151_violations
from itasca_geolab.code.rule_catalog import RULE_CATALOG, export_rule_catalog


def _rules(text: str, filename: str = "case.p3dat") -> set[str]:
    return {v["rule"] for v in find_rea151_violations(text, filename=filename)}


def test_all_10_synced_rules_red_to_green() -> None:
    # 1. math.mod
    assert "PFC9_FISH_MATH_MOD" in _rules("fish define f\n  local x = math.mod(10, 3)\nend")
    assert "PFC9_FISH_MATH_MOD" not in _rules("fish define f\n  local x = 10 - int(10 / 3) * 3\nend")

    # 2. list.size(ball.contactmap)
    assert "PFC9_FISH_CONTACTMAP_LIST_SIZE" in _rules("fish define f\n  local n = list.size(ball.contactmap(bp))\nend")
    assert "PFC9_FISH_CONTACTMAP_LIST_SIZE" not in _rules("fish define f\n  local n = map.size(ball.contactmap(bp))\nend")

    # 3. pb_bond
    assert "PFC9_PB_BOND_SYNTAX" in _rules("contact method pb_bond gap 1e-4")
    assert "PFC9_PB_BOND_SYNTAX" not in _rules("contact method bond gap 1e-4")

    # 4. callback -1.0
    assert "PFC9_CALLBACK_NEG1" in _rules("fish callback add @track -1.0")
    assert "PFC9_CALLBACK_NEG1" not in _rules("fish callback add @track event bond_break")

    # 5. C34 entries(3) non-flatjoint vs flatjoint
    assert "C34_CALLBACK_MISUSE" in _rules("fish define add_crack(entries)\n  local m = entries(3)\nend")
    assert "C34_CALLBACK_MISUSE" not in _rules("fish define add_crack(entries)\n  if contact.model(entries(1)) = 'flatjoint' then\n    local m = entries(3)\n  endif\nend")

    # 6. PERF_HALT_BALL_LOOP_EXTRA
    bad_halt = "fish define load_halt\n  loop foreach local bp ball.list\n    ball.extra(bp, 1) = 1.0\n  end_loop\nend\nmodel solve fish-halt @load_halt"
    assert "PERF_HALT_BALL_LOOP_EXTRA" in _rules(bad_halt)
    good_halt = "fish define load_halt\n  local s = 1.0\nend\nmodel solve fish-halt @load_halt"
    assert "PERF_HALT_BALL_LOOP_EXTRA" not in _rules(good_halt)

    # 7. PERF_INNER_LOOP_MODEL_CLEAN
    bad_clean = "fish define ft\n  loop local ii (1, 10)\n    loop local jj (1, 4)\n      command\n        model clean\n      end_command\n    end_loop\n  end_loop\nend"
    assert "PERF_INNER_LOOP_MODEL_CLEAN" in _rules(bad_clean)
    good_clean = "fish define ft\n  loop local ii (1, 10)\n    command\n      model clean\n    end_command\n  end_loop\nend"
    assert "PERF_INNER_LOOP_MODEL_CLEAN" not in _rules(good_clean)

    # 8. SIGN_CONVENTION_OMISSION
    bad_sign = "plot create 's'\nplot 's' item create chart-history 'axial_stress'"
    assert "SIGN_CONVENTION_OMISSION" in _rules(bad_sign)
    good_sign = "plot create 's'\nplot 's' item create chart-history 'axial_stress' ; 压正"
    assert "SIGN_CONVENTION_OMISSION" not in _rules(good_sign)

    # 9. PFC9_MISSING_ENERGY_MECHANICAL_ON (Batch 4B Pitfall 8)
    bad_eng = "model new\nprogram threads 16\nfish define get_e\n  local ek = mech.energy('energy-kinetic')\nend"
    assert "PFC9_MISSING_ENERGY_MECHANICAL_ON" in _rules(bad_eng)
    good_eng = "model new\nmodel energy mechanical on\nprogram threads 16\nfish define get_e\n  local ek = mech.energy('energy-kinetic')\nend"
    assert "PFC9_MISSING_ENERGY_MECHANICAL_ON" not in _rules(good_eng)

    # 10. PFC9_LOADHALT_SINGLE_THRESHOLD (Batch 4B Pitfall 8)
    bad_lh = "fish define loadhalt\n  if cur_sig < 0.7 * peak_sig then\n    loadhalt = 1\n  endif\nend\nmodel solve fish-halt @loadhalt"
    assert "PFC9_LOADHALT_SINGLE_THRESHOLD" in _rules(bad_lh)
    good_lh = "fish define loadhalt\n  if disp_mm > 0.25 and cur_sig < 0.7 * peak_sig then\n    loadhalt = 1\n  endif\nend\nmodel solve fish-halt @loadhalt"
    assert "PFC9_LOADHALT_SINGLE_THRESHOLD" not in _rules(good_lh)


def test_rule_catalog_covers_every_emitted_rea151_rule() -> None:
    code_dir = Path(__file__).resolve().parents[1] / "src" / "itasca_geolab" / "code"
    linter_src = (
        (code_dir / "rea151_linter.py").read_text(encoding="utf-8")
        + "\n"
        + (code_dir / "rea151_rsi_rules.py").read_text(encoding="utf-8")
        + (code_dir / "rea151_flac3d_rules.py").read_text(encoding="utf-8")
    )
    # Every literal rule name in rea151_linter.py must be registered in RULE_CATALOG
    emitted = set(re.findall(r'"rule":\s*"([A-Z0-9_]+)"', linter_src))
    emitted.update(re.findall(r'"(PFC9_[A-Z0-9_]+)",\s*r"', linter_src))
    catalog_rules = {r["rule"] for r in RULE_CATALOG}
    assert len(catalog_rules) == len(RULE_CATALOG), "Duplicate rule ID in RULE_CATALOG"
    missing = emitted - catalog_rules
    assert not missing, f"Rules in rea151_linter.py missing from RULE_CATALOG: {sorted(missing)}"

    exported = export_rule_catalog()
    assert exported["rule_count"] >= 37
    assert exported["lu_to_mac_aliases"]["PFC9_PROGRAM_CALL_PY_FOLLOWED_BY_CMD"] == "PFC9_PROGRAM_CALL_PY_FOLLOWED_BY_CMD"
    assert all(k == v for k, v in exported["lu_to_mac_aliases"].items()), "Expected zero Sim<->Mac alias drift"
    assert exported["mac_to_lu_aliases"]["PFC9_HEAVY_LOW_THREADS"] == "PFC9_HEAVY_LOW_THREADS"


def test_final_4_mac_parity_rules_red_to_green_and_pfc9_legal_table_fix() -> None:
    # 1. PYSIDE_GUI_CRASH (incl. ItascaDockWidget)
    assert "PYSIDE_GUI_CRASH" in _rules("w = ItascaDockWidget()\napp.processEvents()", filename="ui.py")
    assert "PYSIDE_GUI_CRASH" not in _rules("itasca.command(\"plot 'main' current\")", filename="ui.py")

    # 2. SOLVE_WITHOUT_HALT
    assert "SOLVE_WITHOUT_HALT" in _rules("model new\nmodel solve\n")
    assert "SOLVE_WITHOUT_HALT" not in _rules("model new\nmodel solve ratio-average 1e-5 or cycles 10000\n")

    # 3. TABLE_CHUNKING_PERF (must NOT suggest invalid PFC9 'table copy history')
    v_tab = [v for v in find_rea151_violations("loop local i (1, 100)\n  table.add('t', i, i)\nend_loop", filename="a.p3dat") if v["rule"] == "TABLE_CHUNKING_PERF"]
    assert v_tab and "chart-history" in v_tab[0]["fix_action"]
    assert "do NOT use invalid PFC9 'table copy history'" in v_tab[0]["fix_action"]

    # 4. V9_PIP_INSTALL_ITASCA
    assert "V9_PIP_INSTALL_ITASCA" in _rules("pip install itasca\n", filename="setup.py")
    assert "V9_PIP_INSTALL_ITASCA" not in _rules("pip install pytest\n", filename="setup.py")

    exported = export_rule_catalog()
    assert exported["rule_count"] >= 42
    assert len(exported["mac_to_lu_aliases"]) == exported["rule_count"] >= 53


def test_rule_42_ae_fake_random_data_red_to_green() -> None:
    bad_ae = "import numpy as np\ndef compute_moment_tensor():\n    return np.random.normal(0, 1, 100)\n"
    assert "AE_FAKE_RANDOM_DATA" in _rules(bad_ae, filename="ae_post.py")
    good_ae = "import csv\ndef compute_moment_tensor(path):\n    return list(csv.reader(open(path)))\n"
    assert "AE_FAKE_RANDOM_DATA" not in _rules(good_ae, filename="ae_post.py")
    # Explicit synthetic test escape hatch allowed
    synth_ae = "# ALLOW_SYNTHETIC_TEST\nimport numpy as np\ndef compute_moment_tensor():\n    return np.random.normal(0, 1, 10)\n"
    assert "AE_FAKE_RANDOM_DATA" not in _rules(synth_ae, filename="ae_unit.py")
