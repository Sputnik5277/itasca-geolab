"""Declarative Graph IR for adaptive journal-grade research roadmaps."""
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


def _clean_text(val: Any, max_len: int) -> str:
    txt = " ".join(str(val or "").replace("\r", " ").replace("\n", " ").split())
    if len(txt) > max_len:
        txt = txt[: max(1, max_len - 1)].rstrip() + "…"
    return txt


def _sanitize_mathtext(val: Any, max_len: int) -> str:
    txt = _clean_text(val, max_len)
    if txt.count("$") % 2 == 1:
        txt = txt.replace("$", "")
    if "$" in txt:
        txt = txt.replace("\\le ", "\\leq ").replace("\\ge ", "\\geq ").replace("\\%", "%")
    return txt


def validate_ir(ir: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    if not isinstance(ir, dict):
        return ["IR must be a dict"]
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
        mod = str(n.get("module") or "")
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
        src = str(e.get("src") or "").strip()
        dst = str(e.get("dst") or "").strip()
        if src not in seen_ids:
            errs.append(f"edge[{idx}] dangling src: {src!r}")
        if dst not in seen_ids:
            errs.append(f"edge[{idx}] dangling dst: {dst!r}")
        ekind = str(e.get("kind") or "flow")
        if ekind not in EDGE_KINDS:
            errs.append(f"edge[{idx}] invalid kind: {ekind!r}")
    return errs


def ir_hash(ir: dict[str, Any]) -> str:
    canonical = json.dumps(ir, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_roadmap_spec(path: str | Path) -> dict[str, Any] | None:
    p = Path(path)
    if not p.is_file():
        return None
    doc = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    return doc if isinstance(doc, dict) else None


def _mk_node(nid: str, label: str, sublabel: str, module: str, kind: str = "process") -> dict[str, str]:
    return {
        "id": nid,
        "label": _clean_text(label, 28),
        "sublabel": _sanitize_mathtext(sublabel, 60),
        "module": module if module in MODULES else "theory",
        "kind": kind if kind in NODE_KINDS else "process",
    }


def _mk_edge(src: str, dst: str, kind: str = "flow", label: str = "") -> dict[str, str]:
    return {
        "src": src,
        "dst": dst,
        "kind": kind if kind in EDGE_KINDS else "flow",
        "label": _sanitize_mathtext(label, 26),
    }


def _build_v04_coupling_ir(pe: dict[str, Any], case_id: str) -> dict[str, Any]:
    nms = pe.get("numerical_model_setup") if isinstance(pe.get("numerical_model_setup"), dict) else {}
    sw_raw = str(nms.get("software") or "FLAC3D")
    sw = _clean_text(sw_raw.split()[0] if "FLAC3D" in sw_raw or "PFC" in sw_raw else sw_raw, 16)
    m_raw = nms.get("constitutive_and_flow_models")
    if isinstance(m_raw, dict):
        vals = [_clean_text(v, 36) for v in m_raw.values() if v and "not reported" not in str(v).lower()]
        m_str = " + ".join(vals[:2]) or "Mohr-Coulomb + Darcy"
    else:
        m_str = str(m_raw or "Mohr-Coulomb + Darcy")
    models = _clean_text(m_str, 44)
    smb = pe.get("simulation_matrix_and_benchmarks") if isinstance(pe.get("simulation_matrix_and_benchmarks"), dict) else {}
    iter_rows = smb.get("immersion_iteration_evolution_36m")
    iter_hint = f"k < {len(iter_rows) * 10} 或梯度收敛" if isinstance(iter_rows, list) and len(iter_rows) > 0 else "迭代至水力梯度收敛"
    cwe = pe.get("constitutive_and_weakening_equations") if isinstance(pe.get("constitutive_and_weakening_equations"), dict) else {}
    eqs = cwe.get("equations") if isinstance(cwe.get("equations"), list) else []
    eq_sub = _sanitize_mathtext(eqs[0].get("name") if eqs and isinstance(eqs[0], dict) else "$D_c(S_w), D_\varphi(S_w), D_e(S_w)$", 52)
    cit = pe.get("citation") if isinstance(pe.get("citation"), dict) else {}
    subtitle = _clean_text(cit.get("chinese_title") or cit.get("title") or case_id, 60)

    nodes = [
        _mk_node("v_prompt", "双轨文献与参数抽提", f"目标 {case_id}", "prompt", "io"),
        _mk_node("v_theory", "软化本构与渗流方程", eq_sub or "$D_c(S_w), D_\varphi(S_w)$", "theory", "data"),
        _mk_node("v_code", f"{sw} 几何与原岩平衡", models, "code", "process"),
        _mk_node("v_flow", "Darcy-Biot 渗流反算 $S_w$", "孔隙水压与渗透率更新", "monitor", "process"),
        _mk_node("v_mech", "水浸弱化与力学重算", r"更新 $c, \varphi, E$ 并求解", "history", "process"),
        _mk_node("v_gate", "耦合迭代收敛判据", iter_hint, "post_processing", "decision"),
        _mk_node("v_plot", "弹性核与损伤演化成图", "双峰应力与核宽输出", "plot", "io"),
    ]
    edges = [
        _mk_edge("v_prompt", "v_theory", "flow", "参数约束"),
        _mk_edge("v_theory", "v_code", "flow", "脚本编译"),
        _mk_edge("v_code", "v_flow", "flow", "施加边界"),
        _mk_edge("v_flow", "v_mech", "flow", "场变量传递"),
        _mk_edge("v_mech", "v_gate", "flow", "核宽统计"),
        _mk_edge("v_gate", "v_flow", "coupling", r"未收敛 $k \leftarrow k+1$"),
        _mk_edge("v_gate", "v_plot", "flow", "收敛出图"),
    ]
    return {
        "schema_version": "1.0",
        "case_id": case_id,
        "template": "sequential_coupling_loop",
        "title": f"{case_id} 顺序耦合迭代技术路线图",
        "subtitle": subtitle,
        "modules": list(MODULES),
        "nodes": nodes,
        "edges": edges,
    }


def _extract_three_groups(pe: dict[str, Any]) -> list[str]:
    names: list[str] = []
    sgp = pe.get("specimen_geometry_and_properties") if isinstance(pe.get("specimen_geometry_and_properties"), dict) else {}
    groups = sgp.get("groups")
    if isinstance(groups, list):
        for g in groups[:3]:
            if isinstance(g, dict):
                names.append(_clean_text(g.get("state_zh") or g.get("name") or g.get("group_id") or "", 18))
            elif isinstance(g, str):
                names.append(_clean_text(g, 18))
    if not names:
        tml = pe.get("test_matrix_and_loading") if isinstance(pe.get("test_matrix_and_loading"), dict) else {}
        ig = tml.get("immersion_groups")
        if isinstance(ig, list):
            for g in ig[:3]:
                if isinstance(g, dict):
                    names.append(_clean_text(g.get("state_zh") or g.get("name") or g.get("group_id") or "", 18))
    if not names:
        wmat = pe.get("experimental_and_numerical_water_state_matrix")
        if isinstance(wmat, list):
            for g in wmat[:3]:
                if isinstance(g, dict):
                    names.append(_clean_text(g.get("state_zh") or g.get("group_id") or "", 18))
    clean = [x for x in names if x]
    while len(clean) < 3:
        clean.append(["干燥基准组", "自然含水组", "饱和水浸组"][len(clean)])
    return clean[:3]


def _build_three_stage_calib_ir(pe: dict[str, Any], case_id: str) -> dict[str, Any]:
    g1, g2, g3 = _extract_three_groups(pe)
    cit = pe.get("citation") if isinstance(pe.get("citation"), dict) else {}
    pm = pe.get("paper_metadata") if isinstance(pe.get("paper_metadata"), dict) else {}
    subtitle = _clean_text(cit.get("chinese_title") or cit.get("title") or pm.get("title_zh") or pm.get("title_en") or case_id, 60)

    nodes = [
        _mk_node("c_prompt", "试验曲线与微观卡提取", f"算例 {case_id}", "prompt", "io"),
        _mk_node("c_theory", "细观参数解耦映射", r"$E_c, \bar{\sigma}_c, \bar{c}$ 降维", "theory", "data"),
        _mk_node("c_g1", f"阶段1: {g1} 基线标定", "无水试样强度与模量匹配", "code", "process"),
        _mk_node("c_g2", f"阶段2: {g2} 弱化校验", "胶结折减系数迭代求解", "monitor", "process"),
        _mk_node("c_g3", f"阶段3: {g3} 损伤演化", "裂纹与 AE 声发射统计", "history", "process"),
        _mk_node("c_gate", "多工况误差 ≤ 2%?", r"$|\Delta \sigma_t| \leq 2$%", "post_processing", "decision"),
        _mk_node("c_plot", "盲验证与对标板成图", "ISRM 应力-应变与 AE 雷达", "plot", "io"),
    ]
    edges = [
        _mk_edge("c_prompt", "c_theory", "flow", "真值约束"),
        _mk_edge("c_theory", "c_g1", "flow", "基线参数"),
        _mk_edge("c_g1", "c_g2", "flow", "传递细观骨架"),
        _mk_edge("c_g2", "c_g3", "flow", "饱和外推"),
        _mk_edge("c_g3", "c_gate", "flow", "汇总对标"),
        _mk_edge("c_gate", "c_g1", "calibration", "基线超差调参"),
        _mk_edge("c_gate", "c_g2", "feedback", "弱化律修正"),
        _mk_edge("c_gate", "c_plot", "flow", "达标放行"),
    ]
    return {
        "schema_version": "1.0",
        "case_id": case_id,
        "template": "three_stage_calibration_loop",
        "title": f"{case_id} 三阶段解耦标定收敛路线图",
        "subtitle": subtitle,
        "modules": list(MODULES),
        "nodes": nodes,
        "edges": edges,
    }


def _build_generic_ir(pe: dict[str, Any], case_id: str) -> dict[str, Any]:
    nodes = [
        _mk_node("g_prompt", "科研任务指令解析", case_id, "prompt", "io"),
        _mk_node("g_theory", "理论本构与参数卡", "A/B/C 三级参数约束", "theory", "data"),
        _mk_node("g_code", "离散/连续脚本生成", "REA-151 静态门禁", "code", "process"),
        _mk_node("g_mon", "Headless 求解监控", "时间账本与进度探针", "monitor", "process"),
        _mk_node("g_his", "物理场与时程提取", "应力/能量/裂纹记录", "history", "data"),
        _mk_node("g_post", "后处理核验与对标", "准静态与误差门禁", "post_processing", "decision"),
        _mk_node("g_plot", "期刊级图表渲染输出", "TNR/STIX 出版规范", "plot", "io"),
    ]
    edges = [
        _mk_edge("g_prompt", "g_theory", "flow", ""),
        _mk_edge("g_theory", "g_code", "flow", ""),
        _mk_edge("g_code", "g_mon", "flow", ""),
        _mk_edge("g_mon", "g_his", "flow", ""),
        _mk_edge("g_his", "g_post", "flow", ""),
        _mk_edge("g_post", "g_theory", "feedback", "返工修正"),
        _mk_edge("g_post", "g_plot", "flow", "通过"),
    ]
    return {
        "schema_version": "1.0",
        "case_id": case_id,
        "template": "generic_seven_stage",
        "title": f"{case_id} 七模块闭环技术路线图",
        "subtitle": _clean_text(pe.get("paper_id") or case_id, 60),
        "modules": list(MODULES),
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
