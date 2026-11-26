"""Adaptive FLOW-01/02-floor Roadmap IR (zero 7-swimlane forcing, verified physics extraction, zero truncation)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

MODULES: tuple[str, ...] = (
    "prompt",
    "theory",
    "code",
    "monitor",
    "history",
    "post_processing",
    "plot",
)

MODULE_LABELS: dict[str, str] = {
    "prompt": "指令",
    "theory": "理论",
    "code": "脚本",
    "monitor": "监控",
    "history": "时程",
    "post_processing": "后处理",
    "plot": "成图",
}

NODE_KINDS: tuple[str, ...] = ("process", "decision", "data", "io")
EDGE_KINDS: tuple[str, ...] = ("flow", "coupling", "calibration", "feedback")
ARCHETYPES: tuple[str, ...] = ("flow01_floor", "flow02_floor", "adaptive_composite")


def _format_case_title_prefix(case_id: str) -> str:
    parts = [p for p in str(case_id or "").split("_") if p]
    if len(parts) >= 2 and parts[0][:1].upper() in ("V", "S") and parts[0][1:2].isdigit():
        import re as _re_t
        m_yr = _re_t.match(r"^([A-Za-z]+)(\d{4})$", parts[1])
        if m_yr:
            return f"{parts[0]} ({m_yr.group(1)} {m_yr.group(2)})"
        return f"{parts[0]} ({parts[1]})"
    return str(case_id or "").replace("_", " ").strip()


def _clean_text(val: Any) -> str:
    return " ".join(str(val or "").replace("\r", " ").replace("\n", " ").split())


def _sanitize_mathtext(val: Any) -> str:
    txt = _clean_text(val)
    if txt.count("$") % 2 == 1:
        txt = txt.replace("$", "")
    if "$" in txt:
        txt = txt.replace("\\le ", "\\leq ").replace("\\ge ", "\\geq ").replace("\\%", "%")
    return txt


def validate_ir(ir: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    if not isinstance(ir, dict):
        return ["IR must be a dict"]
    arch = ir.get("archetype")
    if arch is not None and str(arch) not in ARCHETYPES:
        errs.append(f"invalid archetype: {arch!r}")

    nodes = ir.get("nodes")
    edges = ir.get("edges")
    if not isinstance(nodes, list) or not nodes:
        errs.append("IR nodes must be a non-empty list")
        return errs
    if not isinstance(edges, list):
        errs.append("IR edges must be a list")
        return errs

    seen_ids: set[str] = set()
    for idx, n in enumerate(nodes):
        if not isinstance(n, dict):
            errs.append(f"node[{idx}] must be dict")
            continue
        nid = str(n.get("id") or "").strip()
        if not nid:
            errs.append(f"node[{idx}] missing id")
        elif nid in seen_ids:
            errs.append(f"duplicate node id: {nid}")
        else:
            seen_ids.add(nid)
        mod = str(n.get("module") or "theory")
        if mod not in MODULES:
            errs.append(f"node[{nid or idx}] invalid module: {mod!r}")
        kind = str(n.get("kind") or "process")
        if kind not in NODE_KINDS:
            errs.append(f"node[{nid or idx}] invalid kind: {kind!r}")
        if not str(n.get("label") or "").strip():
            errs.append(f"node[{nid or idx}] missing label")

    for idx, e in enumerate(edges):
        if not isinstance(e, dict):
            errs.append(f"edge[{idx}] must be dict")
            continue
        src = str(e.get("src") or "")
        dst = str(e.get("dst") or "")
        if src not in seen_ids:
            errs.append(f"edge[{idx}] unknown src: {src!r}")
        if dst not in seen_ids:
            errs.append(f"edge[{idx}] unknown dst: {dst!r}")
        ek = str(e.get("kind") or "flow")
        if ek not in EDGE_KINDS:
            errs.append(f"edge[{idx}] invalid kind: {ek!r}")
    return errs


def ir_hash(ir: dict[str, Any]) -> str:
    canonical = json.dumps(ir, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_roadmap_spec(path: str | Path) -> dict[str, Any] | None:
    p = Path(path)
    if not p.is_file():
        return None
    data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    errs = validate_ir(data)
    if errs:
        raise ValueError(f"Invalid roadmap spec {p}: {'; '.join(errs)}")
    return data


def _mk_node(nid: str, label: str, sublabel: str = "", module: str = "theory", kind: str = "process") -> dict[str, Any]:
    return {
        "id": nid,
        "label": _sanitize_mathtext(label),
        "sublabel": _sanitize_mathtext(sublabel),
        "module": module if module in MODULES else "theory",
        "kind": kind if kind in NODE_KINDS else "process",
    }


def _mk_edge(src: str, dst: str, kind: str = "flow", label: str = "") -> dict[str, Any]:
    return {
        "src": src,
        "dst": dst,
        "kind": kind if kind in EDGE_KINDS else "flow",
        "label": _sanitize_mathtext(label),
    }


def _extract_coupling_max_iter(smb: dict[str, Any]) -> int:
    iter_rows = smb.get("immersion_iteration_evolution_36m")
    if isinstance(iter_rows, list) and iter_rows:
        iters = [int(r["iter"]) for r in iter_rows if isinstance(r, dict) and isinstance(r.get("iter"), (int, float))]
        if iters:
            return max(iters)
    return 40


def _build_v04_coupling_ir(pe: dict[str, Any], case_id: str) -> dict[str, Any]:
    nms = pe.get("numerical_model_setup") if isinstance(pe.get("numerical_model_setup"), dict) else {}
    sw = _clean_text(nms.get("software") or "FLAC3D")
    if "FLAC3D" in sw.upper():
        sw_short = "FLAC3D"
    elif "PFC3D" in sw.upper():
        sw_short = "PFC3D"
    else:
        sw_short = sw.split()[0] if sw else "FLAC3D"

    geom = nms.get("domain_geometry_m") if isinstance(nms.get("domain_geometry_m"), dict) else {}
    lx, ly, lz = geom.get("length_x_m"), geom.get("width_y_m"), geom.get("height_z_m")
    geom_str = f"模型域 {lx:.0f} m × {ly:.0f} m × {lz:.0f} m" if all(isinstance(v, (int, float)) for v in (lx, ly, lz)) else "三维煤柱地层与原岩平衡"

    smb = pe.get("simulation_matrix_and_benchmarks") if isinstance(pe.get("simulation_matrix_and_benchmarks"), dict) else {}
    max_iter = _extract_coupling_max_iter(smb)

    cit = pe.get("citation") if isinstance(pe.get("citation"), dict) else {}
    subtitle = _clean_text(cit.get("chinese_title") or cit.get("title") or case_id)

    flow_spec = {
        "title": f"{_format_case_title_prefix(case_id)} 渗流-损伤-力学顺序弱耦合路线图",
        "subtitle": f"{subtitle} · 基于 FLOW-01 标准母版自适应拓展（含弹/塑性区并行渗透率更新）",
        "start_label": f"启动 {sw_short} 顺序耦合算法",
        "loop_frame_label": f"FISH 渗流-损伤-弱化顺序弱耦合主循环 (k = 1..{max_iter})",
        "init_blocks": [
            {
                "title": "1. 三维地层建模与原岩应力平衡",
                "body": f"{geom_str}，Mohr-Coulomb 本构\n施加顶覆压力 15 MPa、侧压系数 1.2，求解初始地应力场",
            },
            {
                "title": "2. 采空区开挖与 304 侧水浸边界初始化",
                "body": "开挖工作面采空区并施加水浸渗流边界\n设定初始渗透率 $K_0$、孔隙率 $\\phi_0$ 与应变损伤阈值 $\\varepsilon \\geq 0.002$",
            },
        ],
        "loop_condition": f"迭代 $k < {max_iter}$ 且水力梯度\n大于初始临界梯度?",
        "loop_steps": [
            {
                "title": "单元塑性/应变状态判别",
                "body": "按应变损伤阈值划分弹性核区与塑性损伤区\n为渗透率差异化演化和体积孔隙率更新提供分区掩码",
            },
            {
                "title": "Darcy-Biot 渗流场求解与含水饱和度反算",
                "body": "求解孔隙水压 $p$ 分布（式 20），反算含水饱和度\n$S_w = (\\rho_s - \\rho_d) / (\\phi \\rho_f)$（式 16），刻画梯形水浸区",
            },
            {
                "title": "水浸软化系数计算与煤体力学参数折减",
                "body": "代入水浸修正软化律 $D_c(S_w), D_\\varphi(S_w), D_e(S_w)$（式 5）\n更新水浸单元黏聚力 $c$、内摩擦角 $\\varphi$ 与弹性模量 $E$",
            },
            {
                "title": "力学平衡重算与损伤度/弹性核宽追踪",
                "body": "执行 Mohr-Coulomb 力学平衡求解应力重分布\n统计损伤度 $i$（式 17）、弹性核宽及弹性能密度 $U_e$（式 19）",
            },
        ],
        "parallel_branches": {
            "loop_index": 0,
            "branches": [
                {
                    "title": "弹性核区渗透率 $K_E(\\sigma_1)$",
                    "body": "受压密控制按式 (13) 衰减\n立方律同步折减 $\\phi = \\phi_0 (K/K_0)^{1/3}$",
                },
                {
                    "title": "塑性损伤区渗透率 $K_s(\\sigma_1)$",
                    "body": "破裂扩渗按式 (14) 阶跃放大\n驱动渗流前锋向煤柱深部推进",
                },
            ],
        },
        "loop_update_label": "写回更新场变量\n$k \\leftarrow k + 1$\n场梯度收敛追踪",
        "exit_blocks": [
            {"title": "水力梯度收敛停止", "body": f"k ≤ {max_iter} 梯度低于阈值\n水浸深度与弹性核趋稳"},
            {"title": "开挖邻近工作面", "body": "完成双峰支承应力\n与各截面核宽提取"},
            {"title": "多指标对标验收", "body": "等效宽度与损伤判据\n$i < D_L$ 复核输出"},
        ],
    }

    nodes = [
        _mk_node("v_init1", flow_spec["init_blocks"][0]["title"], flow_spec["init_blocks"][0]["body"], "theory", "data"),
        _mk_node("v_init2", flow_spec["init_blocks"][1]["title"], flow_spec["init_blocks"][1]["body"], "code", "process"),
        _mk_node("v_gate", f"迭代 k < {max_iter} 且梯度未收敛?", "收敛判据", "post_processing", "decision"),
        _mk_node("v_zone", "弹性核/塑性区渗透率更新", "$K_E(\\sigma_1)$ || $K_s(\\sigma_1)$", "monitor", "process"),
        _mk_node("v_flow", "Darcy-Biot 渗流与饱和度反算", "$S_w = (\\rho_s - \\rho_d)/(\\phi\\rho_f)$", "history", "process"),
        _mk_node("v_mech", "水浸软化与力学重算", "$D_c(S_w), D_\\varphi(S_w), D_e(S_w)$", "code", "process"),
        _mk_node("v_exit", "收敛后开挖与弹性核成图", "双峰应力与核宽验证", "plot", "io"),
    ]
    edges = [
        _mk_edge("v_init1", "v_init2", "flow", "初始地应力"),
        _mk_edge("v_init2", "v_gate", "flow", "渗流边界"),
        _mk_edge("v_gate", "v_zone", "flow", "是（进入耦合环）"),
        _mk_edge("v_zone", "v_flow", "flow", "渗透率场"),
        _mk_edge("v_flow", "v_mech", "flow", "饱和度场"),
        _mk_edge("v_mech", "v_gate", "coupling", r"$k \leftarrow k + 1$"),
        _mk_edge("v_gate", "v_exit", "flow", "否（梯度收敛）"),
    ]
    return {
        "schema_version": "2.0",
        "case_id": case_id,
        "archetype": "flow01_floor",
        "template": "flow01_floor",
        "title": flow_spec["title"],
        "subtitle": flow_spec["subtitle"],
        "flow_spec": flow_spec,
        "nodes": nodes,
        "edges": edges,
    }


def _extract_moisture_groups(pe: dict[str, Any]) -> list[str]:
    groups_lbl: list[str] = []
    tml = pe.get("test_matrix_and_loading") if isinstance(pe.get("test_matrix_and_loading"), dict) else {}
    ig = tml.get("immersion_groups")
    if isinstance(ig, list):
        for g in ig:
            if isinstance(g, dict):
                gid = _clean_text(g.get("group") or g.get("group_id") or "")
                w = g.get("mean_moisture_pct")
                if gid and isinstance(w, (int, float)):
                    groups_lbl.append(f"{gid}({w:.2f}%)")
                elif gid:
                    groups_lbl.append(gid)
    if not groups_lbl:
        wmat = pe.get("experimental_and_numerical_water_state_matrix")
        if isinstance(wmat, list):
            for g in wmat:
                if isinstance(g, dict):
                    gid = _clean_text(g.get("state_zh") or g.get("group_id") or "")
                    if gid:
                        groups_lbl.append(gid)
    if not groups_lbl:
        sgp = pe.get("specimen_geometry_and_properties") if isinstance(pe.get("specimen_geometry_and_properties"), dict) else {}
        gs = sgp.get("groups")
        if isinstance(gs, list):
            for g in gs:
                if isinstance(g, dict):
                    groups_lbl.append(_clean_text(g.get("state_zh") or g.get("name") or g.get("group_id") or ""))
                elif isinstance(g, str):
                    groups_lbl.append(_clean_text(g))
    return [x for x in groups_lbl if x]


def _build_three_stage_calib_ir(pe: dict[str, Any], case_id: str) -> dict[str, Any]:
    groups = _extract_moisture_groups(pe)
    grp_str = " / ".join(groups) if groups else "干燥基准组 / 自然含水组 / 饱和水浸组"
    n_groups = max(3, len(groups))

    sgp = pe.get("specimen_geometry_and_properties") if isinstance(pe.get("specimen_geometry_and_properties"), dict) else {}
    geom = sgp.get("geometry") if isinstance(sgp.get("geometry"), dict) else {}
    d_mm, t_mm = geom.get("diameter_mm"), geom.get("thickness_mm")
    geom_txt = f"巴西圆盘 D = {d_mm:.0f} mm, t = {t_mm:.0f} mm (ISRM)" if isinstance(d_mm, (int, float)) and isinstance(t_mm, (int, float)) else "数值试样几何与原生节理/层理 DFN 植入"

    cit = pe.get("citation") if isinstance(pe.get("citation"), dict) else {}
    pm = pe.get("paper_metadata") if isinstance(pe.get("paper_metadata"), dict) else {}
    subtitle = _clean_text(cit.get("chinese_title") or cit.get("title") or pm.get("title_zh") or pm.get("title_en") or case_id)

    flow_spec = {
        "title": f"{_format_case_title_prefix(case_id)} 分级解耦标定与多观测量盲验路线图",
        "subtitle": f"{subtitle} · 基于 FLOW-02 标准母版自适应拓展（双轨并行标定 + 正交嵌套双回环）",
        "stages": [
            {
                "title": "试验矩阵约束与原生层理/割理 DFN 试样构建",
                "body": f"{geom_txt}\n工况序列（共 {n_groups} 组）：{grp_str}，锁定 A/B/C 三级参数约束",
            },
            {
                "title": "干煤基质与割理/层理双轨解耦标定（先刚度后强度）",
                "body": "在无水基准组分离基质变形模量、压拉比与弱面强度比，杜绝多参数耦合过拟合",
            },
            {
                "title": "含水率差异化水致弱化律映射与接触参数折减",
                "body": "按试验弱化曲线折减基质接触参数与弱面刚度/强度/摩擦比，赋参后静态初平衡 (ratio ≤ 1e-5)",
            },
            {
                "title": f"{n_groups} 组含水工况准静态加载、破坏偏转与 3D AE 统计",
                "body": "检验宏观抗拉强度曲线、中心裂纹占比向割理偏转演化及 3D 矩张量声发射特征",
            },
        ],
        "parallel_tracks": {
            "after_index": 0,
            "tracks": [
                {
                    "title": "轨道 A · 煤基质 FlatJoint 标定",
                    "body": "锁定刚度比 $\\kappa$ 调 $E_0^*$ 匹配弹性模量\n压拉比约束标定 $\\sigma_{t,0}^{FJ}, c_0^{FJ}$",
                },
                {
                    "title": "轨道 B · 割理/层理 SmoothJoint 标定",
                    "body": "固定弱面刚度 $k_n^{SJ}, k_s^{SJ}$\n标定弱面强度比 $\\eta_{SJ,0}$ 防干态提前偏转",
                },
            ],
        },
        "convergence_question": f"{n_groups} 组抗拉误差均 ≤ 5% 且\n干→湿裂纹偏转形态吻合?",
        "feedback_label": "敏感度修正",
        "feedback_loops": [
            {"target_index": 2, "label": "内环：弱化律与\n割理折减微调"},
            {"target_index": 1, "label": "外环：干态基质与\n弱面基准重标定"},
        ],
        "validation_stage": {
            "title": "独立多观测量零调参盲验证与对标板输出",
            "body": "同参单轴压拉比 UCS/BTS 盲测 + 3D 矩张量张拉/剪切比例 + 机械能账本守恒全过关",
        },
    }

    nodes = [
        _mk_node("c_init", flow_spec["stages"][0]["title"], flow_spec["stages"][0]["body"], "theory", "data"),
        _mk_node("c_base", flow_spec["stages"][1]["title"], flow_spec["stages"][1]["body"], "code", "process"),
        _mk_node("c_wet", flow_spec["stages"][2]["title"], flow_spec["stages"][2]["body"], "monitor", "process"),
        _mk_node("c_eval", flow_spec["stages"][3]["title"], flow_spec["stages"][3]["body"], "history", "process"),
        _mk_node("c_gate", "多工况误差 ≤ 5% 且破坏形态吻合?", "收敛判据", "post_processing", "decision"),
        _mk_node("c_blind", flow_spec["validation_stage"]["title"], flow_spec["validation_stage"]["body"], "plot", "io"),
    ]
    edges = [
        _mk_edge("c_init", "c_base", "flow", "几何与工况"),
        _mk_edge("c_base", "c_wet", "flow", "干态基准"),
        _mk_edge("c_wet", "c_eval", "flow", "弱化赋参"),
        _mk_edge("c_eval", "c_gate", "flow", "汇总对标"),
        _mk_edge("c_gate", "c_wet", "feedback", "弱化律微调"),
        _mk_edge("c_gate", "c_base", "calibration", "基准重调"),
        _mk_edge("c_gate", "c_blind", "flow", "锁定参数"),
    ]
    return {
        "schema_version": "2.0",
        "case_id": case_id,
        "archetype": "flow02_floor",
        "template": "flow02_floor",
        "title": flow_spec["title"],
        "subtitle": flow_spec["subtitle"],
        "flow_spec": flow_spec,
        "nodes": nodes,
        "edges": edges,
    }


def _build_generic_ir(pe: dict[str, Any], case_id: str) -> dict[str, Any]:
    cit = pe.get("citation") if isinstance(pe.get("citation"), dict) else {}
    subtitle = _clean_text(cit.get("chinese_title") or cit.get("title") or pe.get("paper_id") or case_id)
    flow_spec = {
        "title": f"{_format_case_title_prefix(case_id)} 分级标定与物理核验技术路线图",
        "subtitle": f"{subtitle} · 基于 FLOW-02 标准母版",
        "stages": [
            {"title": "文献与 A/B/C 三级参数卡抽提", "body": "建立可机检理论解析解基线与物理约束"},
            {"title": "离散/连续本构脚本生成与静态门禁", "body": "过 57 项 REA-151 静态检查与相计划校验"},
            {"title": "Headless 求解监控与能量/裂纹提取", "body": "实时核验准静态指标与机械能账本"},
            {"title": "多工况误差对标与后处理统计", "body": "比对实验峰值强度、模量与破坏形态"},
        ],
        "convergence_question": "帕累托对标 ≤ 30%（解析自检 ≤ 2%）且\n物理门禁全通过?",
        "feedback_label": "参数/本构\n迭代修正",
        "feedback_loops": [
            {"target_index": 2, "label": "内环：加载/阻尼调优"},
            {"target_index": 1, "label": "外环：细观参数重标定"},
        ],
        "validation_stage": {
            "title": "独立盲验证与顶刊级对标图件输出",
            "body": "输出 ISRM 压正拉负曲线、3D AE 与 Parity Board 结案",
        },
    }
    nodes = [
        _mk_node("g_theory", flow_spec["stages"][0]["title"], flow_spec["stages"][0]["body"], "theory", "data"),
        _mk_node("g_code", flow_spec["stages"][1]["title"], flow_spec["stages"][1]["body"], "code", "process"),
        _mk_node("g_mon", flow_spec["stages"][2]["title"], flow_spec["stages"][2]["body"], "monitor", "process"),
        _mk_node("g_post", flow_spec["stages"][3]["title"], flow_spec["stages"][3]["body"], "post_processing", "process"),
        _mk_node("g_gate", "物理门禁与误差达标?", "收敛判据", "post_processing", "decision"),
        _mk_node("g_plot", flow_spec["validation_stage"]["title"], flow_spec["validation_stage"]["body"], "plot", "io"),
    ]
    edges = [
        _mk_edge("g_theory", "g_code", "flow", ""),
        _mk_edge("g_code", "g_mon", "flow", ""),
        _mk_edge("g_mon", "g_post", "flow", ""),
        _mk_edge("g_post", "g_gate", "flow", ""),
        _mk_edge("g_gate", "g_code", "calibration", "返工修正"),
        _mk_edge("g_gate", "g_plot", "flow", "通过"),
    ]
    return {
        "schema_version": "2.0",
        "case_id": case_id,
        "archetype": "flow02_floor",
        "template": "flow02_floor",
        "title": flow_spec["title"],
        "subtitle": flow_spec["subtitle"],
        "flow_spec": flow_spec,
        "nodes": nodes,
        "edges": edges,
    }


def build_ir_from_paper_extraction(pe: dict[str, Any], case_id: str) -> dict[str, Any]:
    doc = pe if isinstance(pe, dict) else {}
    smb = doc.get("simulation_matrix_and_benchmarks") if isinstance(doc.get("simulation_matrix_and_benchmarks"), dict) else {}
    if "constitutive_and_weakening_equations" in doc or "immersion_iteration_evolution_36m" in smb:
        return _build_v04_coupling_ir(doc, case_id)
    sgp = doc.get("specimen_geometry_and_properties") if isinstance(doc.get("specimen_geometry_and_properties"), dict) else {}
    tml = doc.get("test_matrix_and_loading") if isinstance(doc.get("test_matrix_and_loading"), dict) else {}
    if "groups" in sgp or "immersion_groups" in tml or "experimental_and_numerical_water_state_matrix" in doc:
        return _build_three_stage_calib_ir(doc, case_id)
    return _build_generic_ir(doc, case_id)
