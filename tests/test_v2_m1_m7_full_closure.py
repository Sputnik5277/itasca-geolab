"""Wave F M1-M7 full closure property & empirical e2e tests (F2-F5)."""
from __future__ import annotations

import json
from pathlib import Path
import pytest

from geolab_v2.admission import AdmissionPipeline
from geolab_v2.calibration_loop import compute_next_calibration_step
from geolab_v2.multi_cond_assembler import assemble_multi_condition_bundle
from geolab_v2.paper_ocr_extractor import extract_paper_from_ocr
from geolab_v2.preflight_contract_rules import check_referenced_py_syntax
from geolab_v2.rsi_live_hook import record_live_failure_to_cluster_ledger
from geolab_v2.rsi_promoter import load_auto_rules, save_auto_rules
from geolab_v2.rsi_signal_extract import EXTRA_AUTO_RULE_TEMPLATES, classify_failure_signals


def test_f2_multi_cond_assembler_zero_manual_edit_passes_admission_and_py_compile(tmp_path: Path) -> None:
    conds = [
        {"condition_id": "Dry_w000", "emod": 5.0e9, "pb_ten": 9.17e6, "pb_coh": 18.34e6},
        {"condition_id": "Natural_w082", "emod": 4.2e9, "pb_ten": 7.10e6, "pb_coh": 14.20e6},
        {"condition_id": "Saturated_w204", "emod": 3.5e9, "pb_ten": 4.90e6, "pb_coh": 9.80e6},
    ]
    res = assemble_multi_condition_bundle(case_id="TEST_M3", target_dir=tmp_path, conditions=conds, track="track_b")
    assert res["ok"] is True and res["condition_count"] == 3
    adm = AdmissionPipeline()
    for art in res["artifacts"]:
        assert art["py_compile_ok"] is True and art["rea151_critical_count"] == 0
        dat_txt = Path(art["dat_path"]).read_text(encoding="utf-8")
        assert "model save 'final.p3sav'" in dat_txt
        assert "[_s5_reset_step_budget]" in dat_txt
        assert "[_post_clean_spall]" in dat_txt
        verdict = adm.evaluate(product="pfc3d", script_text=dat_txt, operation="solve", expected_sav_name="final.p3sav")
        assert verdict.admitted is True, f"Zero-edit script rejected: {verdict.violations}"


def test_f3_preflight_py_compile_catches_indentation_error_red_to_green(tmp_path: Path) -> None:
    bad_py = tmp_path / "export_bad.py"
    bad_py.write_text("def broken():\nprint('no indent')\n", encoding="utf-8")
    dat = f"model new\npython exec(\"exec(open('{bad_py.as_posix()}', encoding='utf-8').read())\")\n"
    hits = check_referenced_py_syntax(dat)
    assert len(hits) == 1 and "IndentationError" in hits[0]["content"]

    bad_py.write_text("def fixed():\n    print('ok')\n", encoding="utf-8")
    assert check_referenced_py_syntax(dat) == []


def test_f3_m7_real_rsi_closed_loop_ledger_to_active_rule_to_admission_block(tmp_path: Path) -> None:
    assert "PYTHON_SYNTAX_OR_INDENT_ERROR" in classify_failure_signals("IndentationError: expected an indented block")
    assert "PLAYWRIGHT_VIEWPORT_MISSING" in classify_failure_signals("playwright_missing_viewport:1440x900")
    assert "SAV_CAS_EXT_MISMATCH" in classify_failure_signals("CAS blob not found: abc123.sav")

    rt = tmp_path / "rt"
    rt.mkdir()
    for i in range(2):
        rec = record_live_failure_to_cluster_ledger(
            runtime_dir=rt,
            case_id=f"CASE_{i}",
            product="pfc3d",
            source="supervisor_job",
            error_text="*** Python error: 'FISH variable not found.'", force_allow_test=True,
            job_id=f"job_{i}",
        )
        assert "FISH_VAR_NOT_FOUND" in rec["record"]["signals"]

    rules_path = rt / "rsi_rules_auto.json"
    tpl = EXTRA_AUTO_RULE_TEMPLATES["FISH_VAR_NOT_FOUND"]
    save_auto_rules(
        [{
            "rule_id": tpl["rule_id"],
            "pattern": tpl["pattern"],
            "products": tpl["products"],
            "message": tpl["message"],
            "remediation": tpl["remediation"],
            "stage": "active",
            "severity": "CRITICAL",
            "evidence_count": 2,
        }],
        rules_path=rules_path,
    )
    assert len(load_auto_rules(rules_path)) == 1
    adm = AdmissionPipeline()
    bad_script = "model new\npython exec(\"x = it.fish.get('s5_ckpt_saved')\")\n"
    res_bad = adm.evaluate(product="pfc3d", script_text=bad_script, operation="solve", auto_rules_path=rules_path)
    assert res_bad.admitted is False
    assert any(v.rule_id in (tpl["rule_id"], "PFC9_PY_FISH_GET_UNDECLARED") for v in res_bad.violations)

    good_script = "model new\nmodel cycle 10\n"
    res_good = adm.evaluate(product="pfc3d", script_text=good_script, operation="solve", auto_rules_path=rules_path)
    assert res_good.admitted is True


def test_f4_calibration_loop_locks_grade_a_decouples_porosity_and_converges() -> None:
    r_lock = compute_next_calibration_step(
        targets={"sigma_t": 6.81}, measured={"sigma_t": 5.5}, current_params={"pb_ten": 9.0e6},
        requested_mutations={"diameter": 0.06},
    )
    assert r_lock["ok"] is False and r_lock["error_code"] == "GRADE_A_MUTATION_FORBIDDEN"

    r_por = compute_next_calibration_step(
        targets={"sigma_t": 6.81}, measured={"sigma_t": 9.32}, current_params={"pb_ten": 12.0e6},
        base_porosity=0.16, current_porosity=0.12, z_bond_base=10.675, z_bond_current=10.929,
    )
    assert r_por["ok"] is False and r_por["error_code"] == "POROSITY_BASELINE_MISMATCH"

    r_step = compute_next_calibration_step(
        targets={"sigma_t": 6.81, "E": 5.0}, measured={"sigma_t": 9.32, "E": 6.0},
        current_params={"pb_ten": 12.0e6, "pb_coh": 24.0e6, "emod": 6.0e9},
        base_porosity=0.16, current_porosity=0.16, z_bond_base=10.675, z_bond_current=10.929,
    )
    assert r_step["ok"] is True and r_step["action"] == "PROPOSE_NEXT_SUBMIT"
    assert r_step["next_params"]["pb_ten"] < 12.0e6 and r_step["next_params"]["emod"] < 6.0e9

    r_ok = compute_next_calibration_step(
        targets={"sigma_t": 6.81}, measured={"sigma_t": 6.80}, current_params={"pb_ten": 9.17e6},
    )
    assert r_ok["ok"] is True and r_ok["converged"] is True and r_ok["action"] == "STOP_CONVERGED"


def test_f5_paper_ocr_extractor_produces_provenance_and_discrepancy_flags(tmp_path: Path) -> None:
    md = tmp_path / "paper_ocr.md"
    md.write_text(
        "# Water-weakening Brazilian Tensile Tests on Sandstone\n"
        "Cylindrical discs of diameter 50 mm x 30 mm were tested.\n"
        "Dry peak tensile strength = 6.81 MPa; typo row 0.01 MPa.\n"
        "Fig. 11 compares water-content tensile curves.\n"
        "Fig. 13 shows crack evolution.\n",
        encoding="utf-8",
    )
    out_j = tmp_path / "paper_extraction.json"
    res = extract_paper_from_ocr(case_id="TEST_OCR", ocr_md_path=md, out_json_path=out_j)
    assert res["ok"] is True and res["needs_verifier_ocr_review"] is True
    assert res["figure_count"] == 2 and res["discrepancy_count"] >= 1
    doc = json.loads(out_j.read_text(encoding="utf-8"))
    assert doc["geometry_mm"] == [50.0, 30.0]
    assert doc["figure_triage_table"][0]["template_id"] == "PAR-01"
    assert doc["provenance"] and doc["discrepancy_candidates"]


def test_f4_redteam_unit_suffixed_grade_a_lock_and_pa_micro_params_and_no_op_guard() -> None:
    # Red-team bug #1: diameter_m / thickness_m must be blocked by Grade-A lock!
    for bad_k in ("diameter_m", "thickness_m", "height_mm", "density_kg_m3"):
        r = compute_next_calibration_step(
            targets={"sigma_t": 6.81}, measured={"sigma_t": 8.0},
            current_params={"pb_ten_pa": 10.0e6}, requested_mutations={bad_k: 0.06},
        )
        assert r["ok"] is False and r["error_code"] == "GRADE_A_MUTATION_FORBIDDEN"

    # Red-team bug #2: pb_ten_pa / pb_coh_pa / emod_pa must update (never freeze!)
    r_pa = compute_next_calibration_step(
        targets={"sigma_t": 6.81, "E": 5.0}, measured={"sigma_t": 8.0, "E": 6.0},
        current_params={"pb_ten_pa": 10.0e6, "pb_coh_pa": 20.0e6, "emod_pa": 6.0e9},
    )
    assert r_pa["ok"] is True and r_pa["next_params"]["pb_ten_pa"] < 10.0e6
    assert r_pa["next_params"]["emod_pa"] < 6.0e9

    # Guard against silent no-op stall if unrecognized param keys passed
    r_noop = compute_next_calibration_step(
        targets={"sigma_t": 6.81}, measured={"sigma_t": 8.0}, current_params={"unknown_x": 1.0},
    )
    assert r_noop["ok"] is False and r_noop["error_code"] == "NO_ADJUSTABLE_MICRO_PARAM"


def test_fix3_multi_cond_assembler_has_real_3d_packing_bond_and_energy_export(tmp_path: Path) -> None:
    res = assemble_multi_condition_bundle(
        case_id="TEST_REAL3D",
        target_dir=tmp_path,
        conditions=[{"condition_id": "dry", "emod": 5.0e9, "pb_ten": 8.0e6, "pb_coh": 16.0e6, "max_cycles": 300}],
        track="track_a",
    )
    assert res["ok"] is True
    art = res["artifacts"][0]
    dat_txt = Path(art["dat_path"]).read_text(encoding="utf-8")
    exp_txt = Path(art["export_py_path"]).read_text(encoding="utf-8")
    assert "ball distribute porosity" in dat_txt
    assert "contact method bond gap" in dat_txt
    assert "wall attribute velocity-z" in dat_txt
    assert "mech.energy('energy-boundary')" in exp_txt
    assert "energy_pbstrain" in exp_txt
    verdict = AdmissionPipeline().evaluate(
        product="pfc3d", script_text=dat_txt, operation="solve", expected_sav_name="final.p3sav"
    )
    assert verdict.admitted is True, f"Real-3D assembled script rejected: {verdict.violations}"


def test_fix3_calibration_loop_accepts_unit_suffixed_target_keys() -> None:
    res = compute_next_calibration_step(
        targets={"ucs_mpa": 35.0, "emod_gpa": 7.5},
        measured={"ucs_mpa": 44.02, "emod_gpa": 9.48},
        current_params={"emod_pa": 5.0e9, "pb_ten_pa": 8.0e6, "pb_coh_pa": 16.0e6},
        submits_used=1,
    )
    assert res["ok"] is True and res["action"] == "PROPOSE_NEXT_SUBMIT"
    assert res["next_params"]["pb_ten_pa"] < 8.0e6
    assert res["next_params"]["emod_pa"] < 5.0e9


def test_fix3_paper_ocr_extractor_triages_ct_and_sem_as_non_reproducible(tmp_path: Path) -> None:
    md = tmp_path / "paper_ocr.md"
    md.write_text(
        "# Coal Brazilian test\n"
        "Fig. 4. Stress-strain curves under different water contents.\n"
        "Fig. 11. CT images of coal sample before and after soaking.\n"
        "Fig. 12. SEM micrograph showing micro-failure structure.\n",
        encoding="utf-8",
    )
    res = extract_paper_from_ocr(case_id="TEST_CT_SEM", ocr_md_path=md)
    assert res["ok"] is True
    by_id = {f["paper_fig_id"]: f for f in res["paper_extraction"]["figure_triage_table"]}
    assert by_id["Fig.4"]["status"] == "reproducible"
    assert by_id["Fig.11"]["status"] == "non_reproducible_experimental"
    assert by_id["Fig.11"]["template_id"] == "SKIP_EXPERIMENTAL"
    assert by_id["Fig.12"]["status"] == "non_reproducible_experimental"
    assert by_id["Fig.12"]["template_id"] == "SKIP_EXPERIMENTAL"
