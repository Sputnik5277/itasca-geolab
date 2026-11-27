"""Batch-3 coupled E2E regression tests: FTS5 snippet/ranking + S3 + Five-Slot + M4 probes."""
from __future__ import annotations

from pathlib import Path

from geolab_v2.admission import AdmissionPipeline
from geolab_v2.capabilities import CapabilityRegistry
from itasca_geolab.code.rea151_linter import find_rea151_violations
from itasca_geolab.code.slot_compiler import compile_five_slot_script
from itasca_geolab.knowledge import fts_store
from itasca_geolab.monitor.hook_probes import check_m3_m4_script_guards


def test_batch3_stage_a_fts5_snippet_authority_and_runtime_history_filter(tmp_path: Path) -> None:
    db = tmp_path / "batch3_fts.sqlite3"
    fts_store.bulk_upsert(
        [
            {
                "id": "runtime:uuid-noise-01",
                "title": "job 027b7a0d fracture create",
                "software": "pfc3d",
                "version": "9.0",
                "collection": "runtime-history",
                "kind": "runtime",
                "evidence_status": "runtime_evidence",
                "path": "runtime/job_027b7a0d.log",
                "search_text": "fracture create dfn create fracture create dfn create",
            },
            {
                "id": "src:catalog-01",
                "title": "fracture.create snippet",
                "software": "pfc3d",
                "version": "9.0",
                "collection": "source-catalog:D01",
                "kind": "code",
                "evidence_status": "source_code",
                "path": "catalog/fracture.dat",
                "search_text": "fracture.create(dfn_p, arg) example from catalog",
            },
            {
                "id": "doc:installed-900-01",
                "title": "fracture.create FISH function",
                "software": "pfc3d",
                "version": "9.00.184",
                "collection": "installed-doc-900",
                "kind": "manual",
                "evidence_status": "documented_local_900",
                "path": "doc/fracture_create.html",
                "search_text": "local fnew = fracture.create(dfn_p, arg) with 5-element array arg(1)='disk'",
            },
        ],
        db_path=db,
    )
    hits = fts_store.search_fts("fracture create", softwares=("pfc3d", "pfc"), version_family="unified_9", limit=5, db_path=db)
    assert hits, "Expected FTS5 hits"
    assert all(h["collection"] != "runtime-history" for h in hits)
    assert hits[0]["collection"] == "installed-doc-900"
    assert "fracture.create" in hits[0]["snippet"]

    hits_with_rt = fts_store.search_fts(
        "fracture create", softwares=("pfc3d", "pfc"), version_family="unified_9",
        exclude_runtime_history=False, limit=5, db_path=db,
    )
    assert any(h["collection"] == "runtime-history" for h in hits_with_rt)
    assert hits_with_rt[0]["collection"] == "installed-doc-900"
    assert hits_with_rt[-1]["collection"] == "runtime-history"


def test_batch3_stage_b_s3_flac_dp_kphi_and_pfc_multiplicative_het_preserve(tmp_path: Path) -> None:
    res_dp = compile_five_slot_script(
        engine="flac3d",
        loading_mode="ucs",
        s3_plugins=("plugin_moisture_weakening",),
        params={"constitutive_model": "drucker-prager", "coh_dry": 8.0e6, "dp_kphi": 15.5e6, "sr_pct": 50.0},
        case_dir=tmp_path / "dp",
    )
    assert res_dp["ok"] is True
    txt_dp = res_dp["script_text"]
    assert "local k_loc = c_fac * 15500000.0" in txt_dp
    assert "local k_loc = c_fac * 8000000.0" not in txt_dp

    res_pfc = compile_five_slot_script(
        engine="pfc3d",
        loading_mode="ucs",
        s3_plugins=("plugin_moisture_weakening",),
        params={"pb_coh_dry": 20.0e6, "pb_ten_dry": 10.0e6, "sr_pct": 50.0},
        case_dir=tmp_path / "pfc_s3",
    )
    assert res_pfc["ok"] is True
    txt_pfc = res_pfc["script_text"]
    assert "if contact.prop(cp, 'pb_state') == 3 then" in txt_pfc
    assert "contact.prop(cp, 'pb_coh') = contact.prop(cp, 'pb_coh') * c_fac" in txt_pfc
    assert "contact.prop(cp, 'pb_ten') = contact.prop(cp, 'pb_ten') * t_fac" in txt_pfc
    assert "contact.prop(cp, 'pb_coh') = c_fac * 20000000.0" not in txt_pfc


def test_batch3_stage_c_d_full_coupled_pfc_ucs_triax_bts_and_probes(tmp_path: Path) -> None:
    reg = CapabilityRegistry()
    adm = AdmissionPipeline(reg)
    all_probes = ("probe_stress_strain", "probe_energy_budget", "probe_crack_dfn", "probe_force_chain_fabric")

    ucs = compile_five_slot_script(
        engine="pfc3d",
        loading_mode="ucs",
        s3_plugins=("plugin_moisture_weakening",),
        probe_ids=all_probes,
        case_dir=tmp_path / "ucs",
    )
    assert ucs["ok"] is True
    t_ucs = ucs["script_text"]
    assert "contact cmat default model linear method deform emod 5.0e9 kratio 1.5" in t_ucs
    assert t_ucs.count("wall delete walls range id 1") == 1
    assert t_ucs.index("wall delete walls range id 1") < t_ucs.index("contact method bond gap")
    assert "contact property lin_force (0,0,0) lin_mode 1" in [l.strip() for l in t_ucs.splitlines()]
    assert "local f_top = wall.force.contact.z(wall.find(3))" in t_ucs
    assert "local f_bot = -wall.force.contact.z(wall.find(2))" in t_ucs
    assert "0.70 * s5_peak_force_n" in t_ucs
    assert "(global.step - s5_start_step) >= " in t_ucs
    assert t_ucs.index("global s5_ax_force_n = 0.0") < t_ucs.index("fish history name '101' @s5_ax_force_n")
    assert "model history name '201' mechanical energy energy-strain" in t_ucs
    assert "model history name '204' mechanical energy energy-pbstrain" in t_ucs
    assert "dfn.create(dfn_label)" in t_ucs and "fracture.create(dfn_p, arg)" in t_ucs
    assert "itasca').ballballarray.force_normal()" in t_ucs
    assert "contactarray" not in t_ucs
    assert not [v for v in find_rea151_violations(t_ucs, filename="ucs.p3dat") if v.get("severity") == "CRITICAL"]
    assert adm.evaluate(product="pfc3d", script_text=t_ucs).admitted is True

    tri = compile_five_slot_script(
        engine="pfc3d",
        loading_mode="triaxial",
        probe_ids=all_probes,
        case_dir=tmp_path / "triax",
    )
    assert tri["ok"] is True
    t_tri = tri["script_text"]
    assert "wall delete walls range id 1" not in t_tri
    assert "wall servo force" in t_tri
    assert adm.evaluate(product="pfc3d", script_text=t_tri).admitted is True

    bts = compile_five_slot_script(
        engine="pfc3d",
        loading_mode="bts",
        s3_plugins=("plugin_moisture_weakening",),
        probe_ids=all_probes,
        params={"radius": 0.025, "thickness": 0.025},
        case_dir=tmp_path / "bts",
    )
    assert bts["ok"] is True
    t_bts = bts["script_text"]
    assert "cap true true one-wall" in t_bts
    assert "+ ball.radius(bp) > 0.025" in t_bts
    assert "wall generate id 2 name 'bot_platen' polygon" in t_bts
    assert "wall generate id 3 name 'top_platen' polygon" in t_bts
    assert "wall.disp.z(wall.find(3)) / 0.05" in t_bts
    assert "contact cmat default type 'ball-facet' model linear" in t_bts
    assert adm.evaluate(product="pfc3d", script_text=t_bts).admitted is True


def test_batch3_stage_d_history_name_collision_guard() -> None:
    dup_script = (
        "model energy mechanical on\n"
        "history interval 50\n"
        "model history name '201' mechanical energy energy-strain\n"
        "model history name '201' mechanical energy energy-pbstrain\n"
    )
    viols = check_m3_m4_script_guards(dup_script, product="pfc3d")
    assert any(v["rule_id"] == "M4_HISTORY_ID_COLLISION" for v in viols)


def test_batch3_1_flac3d_dynamic_stress_strain_probe_coupled(tmp_path: Path) -> None:
    reg = CapabilityRegistry()
    adm = AdmissionPipeline(reg)
    res = compile_five_slot_script(
        engine="flac3d",
        loading_mode="ucs",
        s3_plugins=("plugin_moisture_weakening",),
        probe_ids=("probe_stress_strain", "probe_energy_budget"),
        params={"constitutive_model": "drucker-prager", "dp_kphi": 12.0e6, "coh_dry": 6.0e6, "sr_pct": 50.0},
        case_dir=tmp_path / "flac_dp_b31",
    )
    assert res["ok"] is True
    txt = res["script_text"]
    assert "fish define _m4_flac_ss_init" in txt
    assert "local z0 = gp.pos.z(g) - gp.disp.z(g)" in txt
    assert "fish define _m4_flac_sig_z" in txt
    assert "-zone.stress.zz(z)" in txt and "zone.vol(z)" in txt
    assert "fish define _m4_flac_eps_z" in txt
    assert "fish history name '101' @_m4_flac_sig_z" in txt
    assert "fish history name '102' @_m4_flac_eps_z" in txt
    assert "local k_loc = c_fac * 12000000.0" in txt
    assert not [v for v in find_rea151_violations(txt, filename="flac_dp.f3dat") if v.get("severity") == "CRITICAL"]
    assert adm.evaluate(product="flac3d", script_text=txt).admitted is True
