"""M4 Declarative Graph IR, pure-Python cycle-aware Sugiyama layout, and journal roadmap rendering tests."""
from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PLOT_DIR = REPO_ROOT / "src" / "itasca_geolab" / "plot"


def test_layout_cycle_detection_layering_crossings_and_determinism() -> None:
    from itasca_geolab.plot.roadmap_layout import (
        assign_layers,
        barycenter_order,
        count_crossings,
        find_back_edges,
        is_acyclic,
        layout_roadmap,
    )

    nodes = [
        {"id": "a", "label": "Init"},
        {"id": "b", "label": "Flow"},
        {"id": "c", "label": "Check"},
    ]
    edges = [
        {"src": "a", "dst": "b", "kind": "flow"},
        {"src": "b", "dst": "c", "kind": "flow"},
        {"src": "c", "dst": "a", "kind": "coupling"},
    ]
    back = find_back_edges(nodes, edges)
    assert back == [("c", "a")]
    back_set = set(back)
    dag_edges = [
        {"src": e["dst"], "dst": e["src"]} if (e["src"], e["dst"]) in back_set else {"src": e["src"], "dst": e["dst"]}
        for e in edges
    ]
    assert is_acyclic(nodes, dag_edges) is True
    layers = assign_layers(nodes, dag_edges)
    for e in dag_edges:
        assert layers[e["dst"]] > layers[e["src"]]

    # Crossing check on a 2-layer X-cross graph
    c_nodes = [{"id": n} for n in ("n1", "n2", "n3", "n4")]
    c_layers = {"n1": 0, "n2": 0, "n3": 1, "n4": 1}
    c_edges = [{"src": "n1", "dst": "n4"}, {"src": "n2", "dst": "n3"}]
    init_order = {0: ["n1", "n2"], 1: ["n3", "n4"]}
    init_cross = count_crossings(init_order, c_edges)
    opt_order = barycenter_order(init_order, c_edges, sweeps=24)
    opt_cross = count_crossings(opt_order, c_edges)
    assert opt_cross <= init_cross
    assert opt_cross == 0

    ir = {
        "case_id": "DET_TEST",
        "nodes": [
            {"id": "n1", "label": "理论抽提", "sublabel": "$\\sigma_c = 12$ MPa", "module": "theory", "kind": "data"},
            {"id": "n2", "label": "建立脚本", "sublabel": "FLAC3D", "module": "code", "kind": "process"},
            {"id": "n3", "label": "求解监控", "sublabel": "Ratio $10^{-5}$", "module": "monitor", "kind": "decision"},
        ],
        "edges": [
            {"src": "n1", "dst": "n2", "kind": "flow", "label": ""},
            {"src": "n2", "dst": "n3", "kind": "flow", "label": ""},
            {"src": "n3", "dst": "n2", "kind": "feedback", "label": "返工"},
        ],
    }
    sizes = {n["id"]: (2.4, 0.9) for n in ir["nodes"]}
    l1 = layout_roadmap(ir, sizes)
    l2 = layout_roadmap(ir, sizes)
    assert l1["positions"] == l2["positions"]


def test_ir_hash_and_paper_extraction_adapters() -> None:
    from itasca_geolab.plot.roadmap_ir import build_ir_from_paper_extraction, ir_hash, validate_ir

    pe_v04 = {
        "schema_version": "1.0",
        "case_id": "V04_test",
        "constitutive_and_weakening_equations": {"equations": [{"name": "Water softening"}]},
        "numerical_model_setup": {"software": "FLAC3D", "constitutive_and_flow_models": "Mohr-Coulomb + Darcy"},
        "simulation_matrix_and_benchmarks": {"immersion_iteration_evolution_36m": [{"iter": 40}]},
    }
    ir_v04 = build_ir_from_paper_extraction(pe_v04, "V04_test")
    assert validate_ir(ir_v04) == []
    assert any(e["kind"] in ("coupling", "feedback", "calibration") for e in ir_v04["edges"])

    h1 = ir_hash(ir_v04)
    h2 = ir_hash(ir_v04)
    assert h1 == h2 and len(h1) == 64
    ir_mod = {**ir_v04, "nodes": [{**ir_v04["nodes"][0], "label": "Changed Label"}, *ir_v04["nodes"][1:]]}
    assert ir_hash(ir_mod) != h1

    pe_v03b = {
        "schema_version": "1.0",
        "case_id": "V03b_test",
        "specimen_geometry_and_properties": {"groups": [{"name": "Dry"}, {"name": "Natural"}, {"name": "Saturated"}]},
        "constitutive_and_strength_equations": {"equations": [{"name": "BTS"}]},
    }
    ir_v03b = build_ir_from_paper_extraction(pe_v03b, "V03b_test")
    assert validate_ir(ir_v03b) == []
    assert any(e["kind"] in ("calibration", "feedback") for e in ir_v03b["edges"])

    pe_v03a = {
        "experimental_and_numerical_water_state_matrix": [
            {"group_id": "Dry", "state_zh": "干燥"},
            {"group_id": "Natural", "state_zh": "自然"},
            {"group_id": "Saturated", "state_zh": "饱水"},
        ],
        "constitutive_and_water_weakening_equations": [{"eq_id": "Eq_1", "name": "BTS"}],
    }
    ir_v03a = build_ir_from_paper_extraction(pe_v03a, "V03a_test")
    assert validate_ir(ir_v03a) == []


def test_render_two_divergent_topologies_zero_overlap_and_zero_dot_deps(tmp_path: Path) -> None:
    import matplotlib
    from itasca_geolab.plot.roadmap_render import render_roadmap

    ir_coupling = {
        "case_id": "V04_coupling",
        "template": "sequential_coupling_loop",
        "nodes": [
            {"id": "n1", "label": "原岩平衡初始化", "sublabel": "15 MPa 顶覆压力", "module": "theory", "kind": "data"},
            {"id": "n2", "label": "渗流场 Darcy 求解", "sublabel": "$S_w = (\\rho_s - \\rho_d)/(\\phi\\rho_f)$", "module": "code", "kind": "process"},
            {"id": "n3", "label": "水浸损伤软化更新", "sublabel": "$D_c(S_w), D_\\varphi(S_w)$", "module": "monitor", "kind": "process"},
            {"id": "n4", "label": "力学平衡重算", "sublabel": "Mohr-Coulomb 平衡", "module": "history", "kind": "process"},
            {"id": "n5", "label": "梯度收敛判据", "sublabel": "$k < 40$ 且梯度未收敛?", "module": "post_processing", "kind": "decision"},
            {"id": "n6", "label": "输出损伤与核宽图", "sublabel": "弹性核 20/14.5/12 m", "module": "plot", "kind": "io"},
        ],
        "edges": [
            {"src": "n1", "dst": "n2", "kind": "flow", "label": "初始化"},
            {"src": "n2", "dst": "n3", "kind": "flow", "label": ""},
            {"src": "n3", "dst": "n4", "kind": "flow", "label": ""},
            {"src": "n4", "dst": "n5", "kind": "flow", "label": ""},
            {"src": "n5", "dst": "n2", "kind": "coupling", "label": "未收敛 $k \\leftarrow k+1$"},
            {"src": "n5", "dst": "n6", "kind": "flow", "label": "已收敛"},
        ],
    }

    ir_calib = {
        "case_id": "V03b_calib",
        "template": "three_stage_calibration",
        "nodes": [
            {"id": "c1", "label": "干燥基线标定", "sublabel": "Dry BTS & UCS", "module": "code", "kind": "process"},
            {"id": "c2", "label": "自然含水弱化", "sublabel": "粘结折减系数", "module": "monitor", "kind": "process"},
            {"id": "c3", "label": "饱和水浸状态", "sublabel": "声发射 AE 对撞", "module": "history", "kind": "process"},
            {"id": "c4", "label": "三组误差 ≤2%?", "sublabel": "$|\\Delta \\sigma_t| \\le 2\\%$", "module": "post_processing", "kind": "decision"},
            {"id": "c5", "label": "独立盲验证输出", "sublabel": "Parity Board", "module": "plot", "kind": "io"},
        ],
        "edges": [
            {"src": "c1", "dst": "c2", "kind": "flow", "label": ""},
            {"src": "c2", "dst": "c3", "kind": "flow", "label": ""},
            {"src": "c3", "dst": "c4", "kind": "flow", "label": ""},
            {"src": "c4", "dst": "c1", "kind": "calibration", "label": "超差调参"},
            {"src": "c4", "dst": "c5", "kind": "flow", "label": "达标放行"},
        ],
    }

    m1 = render_roadmap(ir_coupling, tmp_path / "c1")
    m2 = render_roadmap(ir_calib, tmp_path / "c2")
    assert matplotlib.rcParams["text.usetex"] is False

    for out_d, man in ((tmp_path / "c1", m1), (tmp_path / "c2", m2)):
        assert man["overlaps"] == 0, f"Overlap detected: {man}"
        assert man["back_edges"] >= 1
        png_p = out_d / man["png"]
        svg_p = out_d / man["svg"]
        assert png_p.is_file() and png_p.stat().st_size > 20_000
        raw = png_p.read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        assert raw[12:16] == b"IHDR"
        assert svg_p.is_file() and svg_p.stat().st_size > 1_000

    # Pure Python guard: zero dot / graphviz / pydot / subprocess imports or calls
    for fname in ("roadmap_ir.py", "roadmap_layout.py", "roadmap_render.py"):
        src = (PLOT_DIR / fname).read_text(encoding="utf-8")
        assert not re.search(r"\b(graphviz|pydot|subprocess)\b", src), f"Forbidden external layout dep in {fname}"
        assert "import dot" not in src and '"dot"' not in src and "'dot'" not in src


def test_v3_flow01_flow02_adaptive_no_slicing_and_parallel_svg(tmp_path: Path) -> None:
    """Red->Green: FLOW-01/02 adaptive v3 removes silent [:2]/[:4]/[:3]/[:6] truncation, supports parallel tracks, nested feedback, and SVG."""
    from itasca_geolab.plot.flow_archetypes import (
        FLOW_ARCHETYPE_CATALOG,
        render_flow01_coupling_loop,
        render_flow02_calibration_loop,
    )

    f1 = tmp_path / "f1_v3.png"
    s1 = tmp_path / "f1_v3.svg"
    r1 = render_flow01_coupling_loop(
        title="FLOW-01 扩展测试（>2初始化 / >4循环步 / >3退出 / 并行支路）",
        init_blocks=[
            {"title": "Init 1", "body": "Geometry $217\\times 100\\times 87$ m"},
            {"title": "Init 2", "body": "In-situ stress equilibrium"},
            {"title": "Init 3 (Must Not Drop)", "body": "DFN + initial seepage boundary"},
        ],
        loop_condition="$k < 40$ 且梯度未收敛?",
        loop_steps=[
            {"title": "Step 1", "body": "Permeability update"},
            {"title": "Step 2", "body": "Darcy-Biot $S_w$ solve"},
            {"title": "Step 3", "body": "Softening $D_c, D_\\varphi, D_E$"},
            {"title": "Step 4", "body": "Mechanical equilibrium"},
            {"title": "Step 5 (Must Not Drop)", "body": "Damage & elastic core tracking"},
        ],
        loop_update_label="$k \\leftarrow k + 1$",
        exit_blocks=[
            {"title": "Exit 1", "body": "302 face"},
            {"title": "Exit 2", "body": "Energy map"},
            {"title": "Exit 3", "body": "Field blind check"},
            {"title": "Exit 4 (Must Not Drop)", "body": "Archive"},
        ],
        parallel_branches={
            "loop_index": 1,
            "branches": [
                {"title": "Elastic Core $K_E(\\sigma_1)$", "body": "Eq. (13) compaction"},
                {"title": "Plastic Zone $K_s(\\sigma_1)$", "body": "Eq. (14) damage boost"},
            ],
        },
        out_png=f1,
        out_svg=s1,
    )
    assert r1["ok"] is True
    assert r1["n_init_blocks"] == 3
    assert r1["n_loop_steps"] == 5
    assert r1["n_exit_blocks"] == 4
    assert f1.is_file() and f1.stat().st_size > 20_000
    assert s1.is_file() and s1.stat().st_size > 2_000

    f2 = tmp_path / "f2_v3.png"
    s2 = tmp_path / "f2_v3.svg"
    r2 = render_flow02_calibration_loop(
        title="FLOW-02 扩展测试（>6阶段 / 并行双轨 / 双嵌套回环）",
        stages=[
            {"title": f"Stage {i}", "body": f"Calibration step {i}"}
            for i in range(1, 8)
        ],
        parallel_tracks={
            "after_index": 0,
            "tracks": [
                {"title": "Matrix Track (FJ)", "body": "Dry $E_0^*, \\sigma_t^{FJ}, c_0^{FJ}$"},
                {"title": "Cleat Track (SJ)", "body": "Weakening ratio $\\eta_{SJ} \\in [0.05, 0.80]$"},
            ],
        },
        convergence_question="BTS <= 5% & diversion ok?",
        feedback_label="Outer feedback",
        feedback_loops=[
            {"target_index": 4, "label": "Inner: Weakening law"},
            {"target_index": 1, "label": "Outer: Matrix baseline"},
        ],
        validation_stage={"title": "Blind Validation", "body": "UCS/BTS = 12.16 + 3D AE"},
        out_png=f2,
        out_svg=s2,
    )
    assert r2["ok"] is True
    assert r2["n_stages"] == 7
    assert r2.get("crossings", 0) == 0
    assert f2.is_file() and f2.stat().st_size > 20_000
    assert s2.is_file() and s2.stat().st_size > 2_000
    assert "FLOW-ADAPTIVE" in FLOW_ARCHETYPE_CATALOG or "FLOW-IR" in FLOW_ARCHETYPE_CATALOG


def test_v3_paper_extraction_truth_and_no_swimlanes_no_truncation(tmp_path: Path) -> None:
    """Red->Green: V04 must say k < 40 (never k < 90 or Drying moisture), V03b 5 groups, zero truncation, zero 7-swimlanes."""
    from itasca_geolab.plot.roadmap_ir import build_ir_from_paper_extraction, validate_ir
    from itasca_geolab.plot.roadmap_layout import count_segment_crossings
    from itasca_geolab.plot.roadmap_render import render_roadmap

    # 1) Back-edge segment crossing detector must catch crossed channels (Red proof)
    crossed = [
        [(3.0, 2.0), (5.0, 2.0), (5.0, 6.0), (3.0, 6.0)],  # outer height, inner x
        [(3.0, 3.0), (6.0, 3.0), (6.0, 5.0), (3.0, 5.0)],  # inner height, outer x -> crosses!
    ]
    assert count_segment_crossings(crossed) > 0
    nested = [
        [(3.0, 2.0), (6.0, 2.0), (6.0, 6.0), (3.0, 6.0)],  # outer height, outer x
        [(3.0, 3.0), (5.0, 3.0), (5.0, 5.0), (3.0, 5.0)],  # inner height, inner x -> 0 crossings
    ]
    assert count_segment_crossings(nested) == 0

    pe_v04 = {
        "schema_version": "1.0",
        "case_id": "V04_Shi2024_SciRep_WaterPillar",
        "citation": {"chinese_title": "煤柱水浸损伤特征及等效宽度研究"},
        "constitutive_and_weakening_equations": {
            "equations": [
                {"eq_id": "Eq_1", "name": "Drying moisture content vs drying time"},
                {"eq_id": "Eq_5", "name": "Softening coefficient regression functions vs water saturation"},
                {"eq_id": "Eq_20", "name": "Biot fluid-solid coupling PDEs"},
            ]
        },
        "numerical_model_setup": {
            "software": "FLAC3D with FISH",
            "domain_geometry_m": {"length_x_m": 217.0, "width_y_m": 100.0, "height_z_m": 87.0},
            "constitutive_and_flow_models": {"mechanical": "Mohr-Coulomb", "flow": "Isotropic Darcy"},
        },
        "simulation_matrix_and_benchmarks": {
            "immersion_iteration_evolution_36m": [{"iter": i * 5} for i in range(9)]  # 9 rows, max iter=40
        },
    }
    ir_v04 = build_ir_from_paper_extraction(pe_v04, "V04_Shi2024_SciRep_WaterPillar")
    assert validate_ir(ir_v04) == []
    blob_v04 = str(ir_v04)
    assert "Drying moisture content" not in blob_v04
    assert "k < 90" not in blob_v04
    assert "k < 40" in blob_v04
    assert "…" not in blob_v04 and "..." not in blob_v04

    pe_v03b = {
        "schema_version": "1.0",
        "case_id": "V03b_Han2022_Coal_Water_BTS",
        "citation": {"chinese_title": "巴西试验中水对煤力学行为和声发射特性的影响"},
        "test_matrix_and_loading": {
            "immersion_groups": [
                {"group": "A1", "mean_moisture_pct": 0.0},
                {"group": "A2", "mean_moisture_pct": 1.1},
                {"group": "A3", "mean_moisture_pct": 2.2},
                {"group": "A4", "mean_moisture_pct": 3.29},
                {"group": "A5", "mean_moisture_pct": 4.41},
            ]
        },
    }
    ir_v03b = build_ir_from_paper_extraction(pe_v03b, "V03b_Han2022_Coal_Water_BTS")
    assert validate_ir(ir_v03b) == []
    assert "…" not in str(ir_v03b) and "..." not in str(ir_v03b)

    m4 = render_roadmap(ir_v04, tmp_path / "v04")
    m3b = render_roadmap(ir_v03b, tmp_path / "v03b")
    for man in (m4, m3b):
        assert man["ok"] is True
        assert man["overlaps"] == 0
        assert man["crossings"] == 0
        assert man.get("truncated_count", 0) == 0
        assert man.get("archetype") in ("flow01_floor", "flow02_floor", "adaptive_composite")
def test_m4_text_polyline_collision_gate_and_v04_clear_arrow(tmp_path: Path) -> None:
    """Red->Green: detect_text_polyline_collisions catches arrow-through-text; V04 & V03b pass with 0 collisions."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from itasca_geolab.plot.flow_primitives import detect_text_polyline_collisions
    from itasca_geolab.plot.roadmap_ir import build_ir_from_paper_extraction
    from itasca_geolab.plot.roadmap_render import render_roadmap

    # Negative repro: vertical arrow crossing text bbox must be caught
    fig, ax = plt.subplots(figsize=(6, 4), dpi=100)
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 10)
    t_art = ax.text(5.0, 5.0, "FISH 顺序弱耦合主循环 (k = 1..40)", ha="center", va="center", fontsize=11)
    hits = detect_text_polyline_collisions(fig, [("frame_hdr", t_art)], [[(5.8, 1.0), (5.8, 9.0)]])
    plt.close(fig)
    assert len(hits) >= 1, "Collision detector failed to catch vertical arrow crossing text!"

    # Positive check: real V04 & V03b IRs render cleanly with 0 overlaps & 0 crossings and readable title
    ir_v04 = build_ir_from_paper_extraction(
        {
            "schema_version": "1.0",
            "case_id": "V04_Shi2024_SciRep_WaterPillar",
            "citation": {"chinese_title": "煤柱水浸损伤特征及等效宽度研究"},
            "numerical_model_setup": {"software": "FLAC3D with FISH", "domain_geometry_m": {"length_x_m": 217.0, "width_y_m": 100.0, "height_z_m": 87.0}},
            "simulation_matrix_and_benchmarks": {"immersion_iteration_evolution_36m": [{"iter": i * 5} for i in range(9)]},
        },
        "V04_Shi2024_SciRep_WaterPillar",
    )
    assert "_" not in str(ir_v04.get("title") or "").split(" ")[0], f"Raw underscore case_id leaked into title: {ir_v04.get('title')}"
    m4 = render_roadmap(ir_v04, tmp_path / "v04_clean")
    assert m4["ok"] is True and m4["overlaps"] == 0 and m4["crossings"] == 0
