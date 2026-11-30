"""Five-term dynamic mechanical energy budget (W_b / E_strain / E_slip / E_break / E_k) & closure audit."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence


def compute_energy_budget(
    *,
    w_boundary: float,
    e_strain: float,
    e_slip: float,
    e_break: float | None = None,
    e_kinetic: float = 0.0,
    e_damp: float = 0.0,
    e_dashpot: float = 0.0,
    quasi_static_limit_pct: float = 5.0,
) -> dict[str, Any]:
    """Audit mechanical energy balance (incl. optional dashpot channel) & quasi-static E_k/E_strain."""
    wb = float(w_boundary)
    es = max(0.0, float(e_strain))
    eslip = abs(float(e_slip))
    ek = max(0.0, float(e_kinetic))
    ed = abs(float(e_damp))
    edash = abs(float(e_dashpot))

    e_break_tracked = e_break is not None
    wb_abs = abs(wb)
    accounted_wo_break = es + eslip + ek + ed + edash
    if e_break_tracked:
        ebrk = max(0.0, float(e_break))
        total_accounted = accounted_wo_break + ebrk
        residual = wb_abs - total_accounted
    else:
        ebrk = max(0.0, wb_abs - accounted_wo_break)
        total_accounted = accounted_wo_break + ebrk
        # Preserve negative energy-excess residual instead of masking unphysical over-accounting as 0.0
        residual = wb_abs - accounted_wo_break if accounted_wo_break > wb_abs else 0.0
    closure_err_pct = (100.0 * abs(residual) / max(wb_abs, 1e-12)) if wb_abs > 1e-12 else 0.0
    ekin_estrain_pct = (100.0 * ek / es) if es > 1e-12 else None
    qs_ok = (ekin_estrain_pct is not None and ekin_estrain_pct <= quasi_static_limit_pct)

    denom = max(wb_abs, total_accounted, 1e-12)
    fractions = {
        "E_strain": 100.0 * es / denom,
        "E_slip": 100.0 * eslip / denom,
        "E_break": 100.0 * ebrk / denom,
        "E_k": 100.0 * ek / denom,
        "E_damp": 100.0 * ed / denom,
        "E_dashpot": 100.0 * edash / denom,
    }
    return {
        "unit": "J",
        "W_b": wb,
        "W_b_abs": wb_abs,
        "E_strain": es,
        "E_slip": eslip,
        "E_break": ebrk,
        "E_break_source": "direct_bond_break" if e_break_tracked else "balance_residual_untracked",
        "E_k": ek,
        "E_damp": ed,
        "E_dashpot": edash,
        "total_accounted": total_accounted,
        "closure_residual_J": residual,
        "closure_error_pct": closure_err_pct,
        "ekin_estrain_pct": ekin_estrain_pct,
        "quasi_static_limit_pct": quasi_static_limit_pct,
        "quasi_static_ok": qs_ok,
        "fractions_pct": fractions,
    }


def compute_quasistatic_ek_eeb(
    stress: Sequence[float],
    ek: Sequence[float],
    eb: Sequence[float],
    *,
    main_load_frac: float = 0.20,
    min_eb_frac: float = 0.05,
    limit_pct: float = 1.0,
) -> dict[str, Any]:
    """Dual-window quasi-static Ek/Eeb(%) audit immune to 0/0 near-zero-denominator artifacts."""
    n = min(len(stress), len(ek), len(eb))
    if n == 0:
        return {"ok": False, "peak_stress": 0.0, "max_ek_eeb_main_load_pct": 0.0, "max_ek_eeb_full_pct": 0.0, "near_zero_denom_artifact": False}
    s_vals = [float(stress[i]) for i in range(n)]
    pk_idx = max(range(n), key=lambda i: s_vals[i])
    pk_s = s_vals[pk_idx]
    eb_vals = [abs(float(eb[i])) for i in range(pk_idx + 1)]
    eb_pk = max(eb_vals) if eb_vals else 0.0
    full_r: list[float] = []
    main_r: list[float] = []
    for i in range(pk_idx + 1):
        eb_i = abs(float(eb[i]))
        ek_i = max(0.0, float(ek[i]))
        if eb_i <= 1e-12:
            continue
        pct = 100.0 * ek_i / eb_i
        if s_vals[i] >= 0.05 * pk_s:
            full_r.append(pct)
        if s_vals[i] >= main_load_frac * pk_s and eb_i >= min_eb_frac * eb_pk:
            main_r.append(pct)
    m_main = round(max(main_r), 5) if main_r else 0.0
    m_full = round(max(full_r), 5) if full_r else 0.0
    artifact = bool(m_full > limit_pct and m_main <= limit_pct)
    return {
        "ok": m_main <= limit_pct and bool(main_r),
        "peak_stress": round(pk_s, 5),
        "max_ek_eeb_main_load_pct": m_main,
        "max_ek_eeb_full_pct": m_full,
        "limit_pct": limit_pct,
        "near_zero_denom_artifact": artifact,
        "n_main_points": len(main_r),
    }


def summarize_energy_suite(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate five-term energy budgets across multiple real .sav snapshots."""
    def _pick(rec: dict[str, Any], *keys: str, default: float | None = 0.0) -> float | None:
        for k in keys:
            if k in rec and rec[k] is not None:
                return float(rec[k])
        return default

    items = []
    for r in records:
        e_strain = _pick(r, "strain_energy", "E_strain", default=None)
        if e_strain is None:
            if "energy_pbstrain" in r or "strain_pb" in r or "energy_strain_linear" in r or "strain_linear" in r:
                e_strain = (
                    float(r.get("energy_strain") or r.get("energy_strain_linear") or r.get("strain_linear") or 0.0)
                    + float(r.get("energy_pbstrain") or r.get("strain_pb") or 0.0)
                )
            else:
                e_strain = float(_pick(r, "energy_strain", default=0.0) or 0.0)
        b = compute_energy_budget(
            w_boundary=float(_pick(r, "boundary_work", "W_b", "energy_boundary", "wb", default=0.0) or 0.0),
            e_strain=float(e_strain),
            e_slip=float(_pick(r, "slip_energy", "E_slip", "energy_slip", default=0.0) or 0.0),
            e_break=_pick(r, "break_energy", "E_break", "energy_break", "energy_bond_break", default=None),
            e_kinetic=float(_pick(r, "kinetic_energy", "E_k", "energy_kinetic", default=0.0) or 0.0),
            e_damp=float(_pick(r, "damp_energy", "E_damp", "energy_damp", default=0.0) or 0.0),
            e_dashpot=float(_pick(r, "dashpot_energy", "E_dashpot", "energy_dashpot", default=0.0) or 0.0),
        )
        b["case_label"] = str(r.get("case_label", "unknown"))
        items.append(b)
    return {
        "n_cases": len(items),
        "all_quasi_static_ok": all(it["quasi_static_ok"] for it in items) if items else False,
        "max_ekin_estrain_pct": max((it["ekin_estrain_pct"] or 0.0 for it in items), default=0.0),
        "max_closure_error_pct": max((it["closure_error_pct"] for it in items), default=0.0),
        "items": items,
    }


def render_energy_budget_figure(
    suite: dict[str, Any],
    out_png: str | Path,
    *,
    title: str = "五项动态机械能收支账本与准静态守恒诊断（真实 .sav 独立 Console 抽数）",
) -> dict[str, Any]:
    """Render 2400x1600 2-panel five-term energy budget & E_k/E_strain quasi-static diagnostic plot."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    items = suite["items"]
    labels = [it["case_label"] for it in items]
    xs = list(range(len(items)))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.0, 8.0), dpi=200)
    fig.suptitle(title, fontsize=15, fontweight="bold", y=0.96)

    # Panel A: Normalized 100% stacked 5-term mechanical energy shares
    terms = [
        ("E_strain", "弹性能 E_strain", "#1565C0"),
        ("E_slip", "滑移耗能 E_slip", "#EF6C00"),
        ("E_break", "断裂/残差能 E_break", "#8E24AA"),
        ("E_damp", "阻尼耗能 E_damp", "#2E7D32"),
        ("E_k", "动能 E_k", "#C62828"),
    ]
    bottoms = [0.0] * len(items)
    for key, leg, col in terms:
        vals = [it["fractions_pct"][key] for it in items]
        ax1.bar(xs, vals, bottom=bottoms, width=0.58, label=leg, color=col, edgecolor="white", linewidth=0.6)
        bottoms = [b + v for b, v in zip(bottoms, vals)]
    for i, it in enumerate(items):
        val_wb = it["W_b_abs"]
        tag = f"{val_wb:.0f} J" if val_wb >= 50 else f"{val_wb:.2f} J"
        ax1.text(i, 101.8, tag, ha="center", va="bottom", fontsize=8.8, fontweight="bold", color="#222222")
    ax1.set_xticks(xs)
    ax1.set_xticklabels(labels, rotation=20, ha="right", fontsize=10.5)
    ax1.set_ylim(0, 114)
    ax1.set_ylabel(r"能量占比 (% of $|W_b|$)", fontsize=11.5)
    ax1.set_title(r"(a) 五项机械能分项收支占比（顶注 $|W_b|$ 绝对量）", fontsize=12.5, pad=8)
    ax1.legend(loc="upper center", bbox_to_anchor=(0.5, -0.20), ncol=3, frameon=True, fontsize=9.5)
    ax1.grid(axis="y", linestyle="--", alpha=0.35)

    # Panel B: Quasi-static ratio E_k / E_strain (%) vs 5% hard gate (log scale)
    ek_ratios = [max(it["ekin_estrain_pct"] or 1e-6, 1e-6) for it in items]
    colors = ["#2E7D32" if it["quasi_static_ok"] else "#C62828" for it in items]
    bars = ax2.bar(xs, ek_ratios, width=0.55, color=colors, edgecolor="#222222", linewidth=0.7)
    ax2.axhline(5.0, color="#C62828", linestyle="--", linewidth=1.8, label="准静态硬门禁 5.0%")
    ax2.set_yscale("log")
    y_top = max(max(ek_ratios) * 35.0, 50.0)
    ax2.set_ylim(1e-6, y_top)
    for bar, it in zip(bars, items):
        val = it["ekin_estrain_pct"]
        txt = f"{val:.4f}%" if val is not None and val < 0.1 else (f"{val:.3f}%" if val is not None else "N/A")
        ax2.text(bar.get_x() + bar.get_width() / 2.0, bar.get_height() * 1.25, txt,
                 ha="center", va="bottom", fontsize=9.5, fontweight="bold")
    ax2.set_xticks(xs)
    ax2.set_xticklabels(labels, rotation=20, ha="right", fontsize=10.5)
    ax2.set_ylabel(r"准静态动能比 $E_k / E_{\mathrm{strain}}$ (% · 对数轴)", fontsize=11.5)
    ax2.set_title(
        f"(b) 准静态守恒审计（最大 $E_k/E_s$ = {suite['max_ekin_estrain_pct']:.3f}%）",
        fontsize=13, pad=8,
    )
    ax2.legend(loc="upper right", frameon=True, fontsize=10.5)
    ax2.grid(axis="y", which="both", linestyle="--", alpha=0.35)

    fig.subplots_adjust(left=0.08, right=0.97, top=0.87, bottom=0.25, wspace=0.25)
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=200)
    plt.close(fig)
    return {"path": str(out_p), "size_bytes": out_p.stat().st_size, "n_cases": len(items)}


def compute_closed_loop_dissipation_rate(
    start_state: dict[str, float],
    end_state: dict[str, float],
    *,
    level_label: str = "L1",
    min_delta_wb_j: float = 1e-9,
) -> dict[str, Any]:
    """Compute same-stress-level closed-loop dissipation rate (eliminates failure-duration truncation bias)."""
    def _get_es(st: dict[str, float]) -> float:
        if "strain_energy" in st and st["strain_energy"] is not None:
            return float(st["strain_energy"])
        return float(st.get("strain_linear", 0.0)) + float(st.get("strain_pb", 0.0))

    try:
        wb0, wb1 = float(start_state["boundary_work"]), float(end_state["boundary_work"])
        es0, es1 = _get_es(start_state), _get_es(end_state)
        ek0, ek1 = float(start_state.get("kinetic_energy", 0.0)), float(end_state.get("kinetic_energy", 0.0))
    except (KeyError, TypeError, ValueError) as exc:
        return {"ok": False, "level": level_label, "reason": f"MISSING_OR_INVALID_FIELD:{exc}"}

    core_vals = (wb0, wb1, es0, es1, ek0, ek1)
    if not all(math.isfinite(v) for v in core_vals):
        return {"ok": False, "level": level_label, "reason": "NON_FINITE_ENERGY"}

    delta_wb = wb1 - wb0
    if delta_wb <= float(min_delta_wb_j):
        return {
            "ok": False,
            "level": level_label,
            "delta_boundary_work_J": delta_wb,
            "reason": "NON_POSITIVE_LOOP_WORK",
        }

    delta_es = es1 - es0
    delta_ek = ek1 - ek0
    delta_diss_residual = delta_wb - delta_es - delta_ek
    diss_rate_pct = 100.0 * delta_diss_residual / delta_wb

    explicit_keys = ("slip_energy", "damp_energy", "dashpot_energy")
    has_explicit = all(k in start_state and k in end_state for k in explicit_keys)
    explicit_block: dict[str, Any] = {"explicit_channels_complete": has_explicit}
    if has_explicit:
        d_vals = {k: float(end_state[k]) - float(start_state[k]) for k in explicit_keys}
        if not all(math.isfinite(v) for v in d_vals.values()):
            return {"ok": False, "level": level_label, "reason": "NON_FINITE_EXPLICIT_DISSIPATION"}
        d_exp = sum(d_vals.values())
        explicit_block.update({
            "delta_slip_J": d_vals["slip_energy"],
            "delta_damp_J": d_vals["damp_energy"],
            "delta_dashpot_J": d_vals["dashpot_energy"],
            "delta_dissipation_explicit_J": d_exp,
            "explicit_dissipation_rate_pct": 100.0 * d_exp / delta_wb,
            "unallocated_residual_J": delta_diss_residual - d_exp,
        })

    return {
        "ok": True,
        "level": level_label,
        "delta_boundary_work_J": delta_wb,
        "delta_strain_energy_J": delta_es,
        "delta_kinetic_energy_J": delta_ek,
        "delta_dissipation_residual_J": delta_diss_residual,
        "dissipation_rate_pct": diss_rate_pct,
        **explicit_block,
    }
