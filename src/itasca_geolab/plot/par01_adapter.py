"""Finalized 图 3 PAR-01 dynamic N-row 3-column adapter & duplicate-SHA256 guard."""
from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from .extract_compat import load_case_context, load_condition_metrics, load_stress_strain_compat

PAR01_SKIPPED_EXPERIMENT_TYPES: tuple[str, ...] = (
    "specimen_photo", "immersion_curve", "test_apparatus", "wave_velocity",
    "method_diagram", "ct_scan", "sem_microscopy",
)


_CROP_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_CROP_KEY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("fig9_10", re.compile(r"(?:^|[^a-z0-9])fig[_-]?9[_-]10(?:$|[_\s.-])", re.IGNORECASE)),
    ("fig13", re.compile(r"(?:^|[^a-z0-9])fig[_-]?13[a-z]?(?:$|[_\s.-])", re.IGNORECASE)),
    ("fig5b", re.compile(r"(?:^|[^a-z0-9])fig[_-]?5b?(?:$|[_\s.-])", re.IGNORECASE)),
    ("fig4", re.compile(r"(?:^|[^a-z0-9])fig[_-]?4[a-z]?(?:$|[_\s.-])", re.IGNORECASE)),
    ("fig6", re.compile(r"(?:^|[^a-z0-9])fig[_-]?6[a-z]?(?:$|[_\s.-])", re.IGNORECASE)),
    ("fig7", re.compile(r"(?:^|[^a-z0-9])fig[_-]?7[a-z]?(?:$|[_\s.-])", re.IGNORECASE)),
)
_GENERIC_FIG_CROP_RE = re.compile(r"(?:^|[^a-z0-9])fig(?:ure)?[_\s.-]?(\d+[a-z]?(?:[_-]\d+[a-z]?)?)(?:$|[^a-z0-9])", re.IGNORECASE)


_PAR01_ROW_CROP_ALIASES: dict[str, tuple[str, ...]] = {
    "fig4": ("fig4", "fig4a"),
    "fig5b": ("fig5b", "fig5"),
    "fig6": ("fig6", "fig6a"),
    "fig7": ("fig7",),
    "fig9_10": ("fig9_10", "fig9a", "fig9b"),
    "fig13": ("fig13",),
}


def resolve_par01_row_crop(row_key: str, crops: Mapping[str, Path]) -> Path | None:
    """Strictly resolve paper crop for a PAR-01 row without mismatched figure substitution."""
    for alias in _PAR01_ROW_CROP_ALIASES.get(row_key, (row_key,)):
        if alias in crops:
            return crops[alias]
    return None

def discover_paper_crops(
    case_dir: Path,
    explicit_crops: Mapping[str, Any] | None = None,
) -> dict[str, Path]:
    """Auto-scan case_dir/{inputs/,outputs/,}paper_crops and merge explicit overrides."""
    discovered: dict[str, Path] = {}
    cdir = Path(case_dir)
    for crop_dir in (cdir / "inputs" / "paper_crops", cdir / "outputs" / "paper_crops", cdir / "paper_crops"):
        if not crop_dir.is_dir():
            continue
        for fp in sorted(crop_dir.iterdir(), key=lambda p: p.name.lower()):
            if not fp.is_file() or fp.suffix.lower() not in _CROP_IMG_EXTS:
                continue
            for m in _GENERIC_FIG_CROP_RE.finditer(fp.stem):
                gkey = f"fig{m.group(1).lower().replace('-', '_')}"
                discovered.setdefault(gkey, fp)
            for key, pat in _CROP_KEY_PATTERNS:
                if key not in discovered and pat.search(fp.stem):
                    discovered[key] = fp
    for k, v in (explicit_crops or {}).items():
        if v:
            discovered[str(k)] = Path(v)
    return discovered


def _cropped_body_digest(png_path: Path, *, top_frac: float = 0.14, bottom_frac: float = 0.96) -> tuple[str, Any] | None:
    """Hash & downsample plot body excluding top title banner so title-swapped clones cannot bypass SHA256."""
    try:
        from PIL import Image
    except Exception:
        return None
    try:
        with Image.open(png_path) as im:
            w, h = im.size
            if w < 64 or h < 64:
                return None
            y0 = max(0, int(h * top_frac))
            y1 = max(y0 + 16, int(h * bottom_frac))
            body = im.convert("RGB").crop((0, y0, w, min(h, y1))).resize((64, 64))
            arr = np.asarray(body, dtype=np.float32)
            body_sha = hashlib.sha256(arr.tobytes()).hexdigest()
            return body_sha, arr
    except Exception:
        return None


def assert_no_duplicate_sha256_outputs(
    paths: Sequence[str | Path],
    *,
    raise_on_duplicate: bool = False,
    body_mad_threshold: float = 0.5,
) -> dict[str, Any]:
    """Verify every rendered PNG path has a unique SHA256 digest and non-cloned plot body."""
    by_hash: dict[str, list[str]] = {}
    unique_paths: list[Path] = []
    for raw_p in paths:
        p = Path(raw_p)
        if not p.is_file():
            continue
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        if digest not in by_hash:
            unique_paths.append(p)
        by_hash.setdefault(digest, []).append(str(p))
    duplicates: dict[str, list[str]] = {h: ps for h, ps in by_hash.items() if len(ps) > 1}

    # Catch title-swapped clones whose top title differs slightly but plot body is identical/near-identical.
    if len(unique_paths) >= 2:
        sigs: list[tuple[Path, str, Any]] = []
        by_body: dict[str, list[str]] = {}
        for p in unique_paths:
            sig = _cropped_body_digest(p)
            if sig is None:
                continue
            bsha, arr = sig
            sigs.append((p, bsha, arr))
            by_body.setdefault(bsha, []).append(str(p))
        for bsha, ps in by_body.items():
            if len(ps) > 1:
                duplicates[f"body_clone:{bsha[:16]}"] = ps
        if len(sigs) >= 2 and body_mad_threshold > 0.0:
            assigned: set[int] = set()
            for i in range(len(sigs)):
                if i in assigned:
                    continue
                cluster = [str(sigs[i][0])]
                for j in range(i + 1, len(sigs)):
                    if j in assigned or sigs[i][1] == sigs[j][1]:
                        continue
                    mad = float(np.mean(np.abs(sigs[i][2] - sigs[j][2])))
                    if mad <= body_mad_threshold:
                        cluster.append(str(sigs[j][0]))
                        assigned.add(j)
                if len(cluster) > 1:
                    assigned.add(i)
                    duplicates[f"visual_clone:{sigs[i][1][:16]}"] = cluster

    ok = len(duplicates) == 0
    if not ok and raise_on_duplicate:
        raise ValueError(f"Duplicate SHA256 plot outputs detected: {duplicates}")
    return {"ok": ok, "duplicates": duplicates, "checked": sum(len(v) for v in by_hash.values())}


def _load_par01_case(sub: Path, cid: str, meta: Mapping[str, Any], *, case_dir: Path | None = None) -> dict[str, Any] | None:
    metrics = load_condition_metrics(sub, cid, meta, case_dir=case_dir)
    ss = load_stress_strain_compat(sub, metrics, case_dir=case_dir)
    if ss is None:
        return None
    eps = (ss["strain"] * 100.0).tolist()
    sig = ss["stress_mpa"].tolist()
    w_pct = float(metrics.get("omega_pct", 0.0) or 0.0)
    sig_pk = float(metrics.get("peak_sigma_t_mpa", max(sig)))
    exp_pk = float(metrics.get("target_sigma_t_mpa", sig_pk))

    ae_m0 = []
    if (sub / "ae_events.csv").is_file():
        with (sub / "ae_events.csv").open("r", encoding="utf-8") as fh:
            ae_m0 = [float(r.get("m0", 0.0)) for r in csv.DictReader(fh)]
    sum_m0 = float(sum(ae_m0)) if ae_m0 else 0.0
    mean_m0 = float(np.mean(ae_m0)) if ae_m0 else 0.0

    ages_ms, cum_e, t_r, r_curve, r_end, p90_x, lat_pct = None, None, None, None, 0.0, 0.0, 0.0
    if (sub / "cracks_dfn.csv").is_file():
        ages, rads, ops, slps, xs_c, zs_c = [], [], [], [], [], []
        lat = 0
        with (sub / "cracks_dfn.csv").open("r", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                ages.append(float(r.get("age", 0.0)))
                rads.append(float(r.get("radius", 0.001)))
                ops.append(float(r.get("opening", 0.0)))
                slps.append(float(r.get("slip", 0.0)))
                x, z = float(r["x"]), float(r["z"])
                xs_c.append(x); zs_c.append(z)
                if abs(x) > 0.008:
                    lat += 1
        if ages:
            ages_arr = np.asarray(ages); rads_arr = np.asarray(rads)
            ops_arr = np.asarray(ops); slps_arr = np.asarray(slps)
            ord_i = np.argsort(ages_arr)
            ages_ms = ages_arr[ord_i] * 1000.0
            raw_e = (rads_arr[ord_i] ** 2) * np.hypot(ops_arr[ord_i], slps_arr[ord_i])
            target_sum = sum_m0 if sum_m0 > 0 else max(float(raw_e.sum()), 1e-12)
            e_scaled = raw_e * (target_sum / max(float(raw_e.sum()), 1e-30))
            cum_e = np.cumsum(e_scaled)
            cum_n = np.arange(1, len(ages_ms) + 1, dtype=float)
            mask_r = cum_n >= min(15, max(2, len(cum_n) // 5))
            t_r = ages_ms[mask_r]
            r_vals = (cum_n[mask_r] / np.maximum(cum_e[mask_r], 1e-12)) / 100.0
            idx_r = np.unique(np.linspace(0, len(t_r) - 1, min(50, len(t_r)), dtype=int))
            t_r, r_curve = t_r[idx_r], r_vals[idx_r]
            r_end = float(cum_n[-1] / max(target_sum, 1e-12) / 100.0)
            xs_arr, zs_arr = np.asarray(xs_c), np.asarray(zs_c)
            cen = np.abs(xs_arr[np.abs(zs_arr) < 0.021]) * 1000.0
            p90_x = float(np.percentile(cen, 90)) if len(cen) else 0.0
            lat_pct = lat / max(len(xs_arr), 1) * 100.0

    return {
        "cid": cid, "w": w_pct, "sig_pk": sig_pk, "exp_pk": exp_pk,
        "err_pct": (sig_pk - exp_pk) / max(exp_pk, 1e-9) * 100.0,
        "sj_broken": int(metrics.get("sj_broken", 0)),
        "sj_pct": float(metrics.get("sj_broken_pct", 0.0)),
        "eps": np.asarray(eps), "sig": np.asarray(sig),
        "n_ae": len(ae_m0), "sum_m0": sum_m0, "mean_m0": mean_m0,
        "ages_ms": ages_ms, "cum_e": cum_e, "t_max_ms": float(ages_ms[-1]) if ages_ms is not None and len(ages_ms) else 1.0,
        "t_r": t_r, "r_curve": r_curve, "r_end": r_end,
        "p90_x": p90_x, "lat_pct": lat_pct,
    }


def _col1_crop_or_card(ax: Any, crop_path: Path | None, card_title: str, card_lines: Sequence[str], title: str) -> None:
    if crop_path is not None and crop_path.is_file():
        from PIL import Image

        ax.imshow(np.asarray(Image.open(crop_path).convert("RGB")))
        ax.set_xticks([]); ax.set_yticks([])
    else:
        ax.set_facecolor("#f8fafc"); ax.set_xticks([]); ax.set_yticks([])
        ax.text(0.5, 0.65, card_title, transform=ax.transAxes, ha="center", va="center", fontsize=10.5, fontweight="bold", color="#1e3a8a")
        ax.text(0.5, 0.36, "\n".join(card_lines), transform=ax.transAxes, ha="center", va="center", fontsize=8.8, color="#334155")
    ax.set_title(title, fontsize=10.8, fontweight="bold", color="#0f172a", pad=6)


def is_han2022_coal_case(
    crops: Mapping[str, Path],
    items: Sequence[Mapping[str, Any]],
    spec: Mapping[str, Any] | None = None,
) -> bool:
    """Strictly distinguish Han2022 coal cleat cases from generic multi-paper cases."""
    fam = str((spec or {}).get("paper_family") or "").strip().lower()
    if fam == "han2022":
        return True
    if fam and fam != "han2022":
        return False
    if any(int(d.get("sj_broken", 0) or 0) > 0 for d in items):
        return True
    if "fig4" in crops and "fig5b" in crops:
        return True
    han_hits = sum(1 for k in ("fig4", "fig5b", "fig6", "fig7", "fig9_10") if k in crops)
    return han_hits >= 2


def render_par01_dynamic_from_extract(
    case_dir: Path,
    out_png: Path,
    *,
    conds: Sequence[tuple[str, Path, Mapping[str, Any]]],
    title: str = "",
    p_spec: Mapping[str, Any] | None = None,
) -> Path | None:
    """Render dynamic N-row x 3-col PAR-01 parity board (zero dumbbell scores)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    items = [d for cid, sub, meta in conds if (d := _load_par01_case(sub, cid, meta, case_dir=case_dir)) is not None]
    if not items:
        return None
    spec = dict(p_spec or {})
    crops = discover_paper_crops(case_dir, spec.get("paper_crops"))
    is_han_crops = is_han2022_coal_case(crops, items, spec)
    if not is_han_crops:
        has_generic = any(k in crops for k in ("fig3a", "fig8", "fig9", "fig11", "fig12", "fig13a", "fig14", "fig15", "fig16")) or any((sub / "load_energy.csv").is_file() or (sub / "contacts.csv").is_file() for _, sub, _ in conds)
        if has_generic:
            from .par01_generic_rows import render_generic_par01_board
            return render_generic_par01_board(case_dir, out_png, items=items, conds=conds, crops=crops, title=title, col1_fn=_col1_crop_or_card)

    row_keys: list[str] = ["fig4", "fig5b"]
    if any(d["ages_ms"] is not None and d["sum_m0"] > 0 for d in items):
        row_keys.extend(["fig6", "fig7"])
    if any(d["p90_x"] > 0 for d in items):
        row_keys.append("fig9_10")
    if any(d["sj_broken"] > 0 for d in items) or (is_han_crops and "fig13" in crops):
        row_keys.append("fig13")

    nrows = len(row_keys)
    fig = plt.figure(figsize=(21.5, 5.1 * nrows + 2.5), dpi=165, facecolor="#FFFFFF")
    fig.suptitle(title or f"图 3 · PAR-01（动态 {nrows} 行版）：{case_dir.name} 全量可复现图 1:1 三列对标看板", fontsize=18.5, fontweight="bold", color="#0f172a", y=0.982)
    gs = fig.add_gridspec(nrows, 3, left=0.075, right=0.97, top=0.935, bottom=0.055, hspace=0.33, wspace=0.23, width_ratios=[1.0, 1.06, 1.0])

    pal = ["#111827", "#dc2626", "#2563eb", "#c026d3", "#15803d", "#d97706"]
    x_i = np.arange(len(items)); bw = 0.36
    ws = [d["w"] for d in items]; sim_v = [d["sig_pk"] for d in items]; exp_v = [d["exp_pk"] for d in items]

    for r_idx, rk in enumerate(row_keys):
        if rk == "fig4":
            _col1_crop_or_card(fig.add_subplot(gs[r_idx, 0]), resolve_par01_row_crop("fig4", crops), "参考基准 · 宏观应力-应变", [f"试验峰值: {exp_v[0]:.2f} → {exp_v[-1]:.2f} MPa"], "Row 1 · Fig. 4 基准应力-应变" if is_han_crops else "Row 1 · 宏观应力-应变曲线")
            ax2 = fig.add_subplot(gs[r_idx, 1])
            for j, d in enumerate(items):
                ax2.plot(d["eps"], d["sig"], color=pal[j % len(pal)], lw=2.1, label=f"{d['cid']} (w={d['w']:.2f}%, {d['sig_pk']:.3f} MPa)")
            ax2.set_title("本机复现：抗拉应力-应变曲线", fontsize=10.8, fontweight="bold"); ax2.grid(True, ls="--", alpha=0.35); ax2.legend(loc="upper left", fontsize=8.0)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            ax3.bar(x_i - bw / 2, exp_v, width=bw, color="#94a3b8", label="基准峰值"); ax3.bar(x_i + bw / 2, sim_v, width=bw, color="#2563eb", label="PFC3D 实测")
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_title("定量对比：峰强幅值对撞", fontsize=10.8, fontweight="bold"); ax3.legend(fontsize=8.0)

        elif rk == "fig5b":
            _col1_crop_or_card(fig.add_subplot(gs[r_idx, 0]), resolve_par01_row_crop("fig5b", crops), "参考基准 · 抗拉强度衰减律", ["指数弱化对比基准"], "Row 2 · Fig. 5(b) 强度衰减" if is_han_crops else "Row 2 · 强度随含水率衰减与误差")
            ax2 = fig.add_subplot(gs[r_idx, 1])
            ax2.plot(ws, sim_v, "o-", color="#dc2626", lw=2.1, label="PFC3D 复现")
            ax2.scatter(ws, exp_v, marker="s", s=55, facecolor="none", edgecolor="#0f172a", label="基准均值")
            ax2.set_title("本机复现：σ_t 随含水率演化", fontsize=10.8, fontweight="bold"); ax2.grid(True, ls="--", alpha=0.35); ax2.legend(fontsize=8.0)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            errs = [abs(d["err_pct"]) for d in items]
            ax3.axhspan(0, 20, color="#fef9c3", alpha=0.55, label="帕累托容差 (≤20%)")
            ax3.plot(x_i, errs, "o-", color="#7c2d12", lw=2.1)
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_ylim(0, max(25.0, max(errs) * 1.25))
            ax3.set_title(f"误差判定：全组 ≤ {max(errs):.1f}% (均值 {np.mean(errs):.1f}%)", fontsize=10.8, fontweight="bold"); ax3.grid(True, ls="--", alpha=0.3)

        elif rk == "fig6":
            _col1_crop_or_card(fig.add_subplot(gs[r_idx, 0]), resolve_par01_row_crop("fig6", crops), "参考基准 · 应力-AE 时序", ["干态临峰突发 vs 饱和提前分散"], "Row 3 · Fig. 6 应力-AE 时序" if is_han_crops else "Row 3 · 应力-AE 能量释放时序")
            gs_sub = gs[r_idx, 1].subgridspec(2, 1, hspace=0.42)
            t_lim = max(d["t_max_ms"] for d in items) * 1.05
            for si, d in enumerate([items[0], items[-1]]):
                axs = fig.add_subplot(gs_sub[si, 0])
                axs.plot(np.linspace(0.0, d["t_max_ms"], len(d["sig"])), d["sig"], color="#111827", lw=1.9, label="σ_t")
                axs.set_xlim(0, t_lim); axs.set_title(f"{d['cid']} (ΣM0={d['sum_m0']:.1f} N·m)", fontsize=9.2, fontweight="bold")
                if d["ages_ms"] is not None and len(d["ages_ms"]) >= 2:
                    axc = axs.twinx()
                    cnts, edg = np.histogram(d["ages_ms"], bins=40)
                    axc.bar(0.5 * (edg[:-1] + edg[1:]), cnts, width=(edg[1] - edg[0]) * 0.85, color="#15803d", alpha=0.65)
                    axc.set_yscale("symlog", linthresh=5.0)
                    axm = axs.twinx(); axm.spines["right"].set_position(("outward", 34))
                    axm.plot(d["ages_ms"], d["cum_e"], "--", color="#dc2626", lw=1.7)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            ax3.bar(x_i, [d["sum_m0"] for d in items], width=0.5, color="#3b82f6", alpha=0.85)
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_title("定量对比：累计 ΣM0 衰减", fontsize=10.8, fontweight="bold")

        elif rk == "fig7":
            _col1_crop_or_card(fig.add_subplot(gs[r_idx, 0]), resolve_par01_row_crop("fig7", crops), "参考基准 · AE R(t) 时序", ["高含水率 → 高低能事件比 R(t)"], "Row 4 · Fig. 7 AE R(t) 曲线" if is_han_crops else "Row 4 · AE 事件率比 R(t) 演化")
            ax2 = fig.add_subplot(gs[r_idx, 1])
            for j, d in enumerate(items):
                if d["t_r"] is not None:
                    ax2.plot(d["t_r"], d["r_curve"], color=pal[j % len(pal)], lw=2.0, label=f"{d['cid']} (终值 {d['r_end']:.2f})")
            ax2.set_title("本机复现：R(t)=N_crack(t)/ΣM0(t) 时序曲线", fontsize=10.8, fontweight="bold"); ax2.grid(True, ls="--", alpha=0.35); ax2.legend(fontsize=8.0)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            r_ends = [d["r_end"] for d in items]
            r_norm = [v / max(r_ends[0], 1e-9) for v in r_ends]
            ax3.bar(x_i, r_norm, width=0.5, color="#0d9488", alpha=0.85); ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items])
            ax3.set_title("定量对比：归一化 R(w)/R(0)", fontsize=10.8, fontweight="bold")

        elif rk == "fig9_10":
            _col1_crop_or_card(fig.add_subplot(gs[r_idx, 0]), resolve_par01_row_crop("fig9_10", crops) or crops.get("fig12"), "参考基准 · 裂纹扩展空间分布", ["中心主裂纹 → 分叉扩宽分布"], "Row 5 · Fig. 9–10 裂纹复杂度" if is_han_crops else "Row 5 · 断裂带半宽与大偏转占比")
            ax2 = fig.add_subplot(gs[r_idx, 1])
            ax2.plot(ws, [d["p90_x"] for d in items], "o-", color="#b45309", lw=2.1, label="断裂带半宽 P90|x| (mm)")
            ax2.set_title("本机复现：断裂带半宽演化", fontsize=10.8, fontweight="bold"); ax2.grid(True, ls="--", alpha=0.35); ax2.legend(fontsize=8.0)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            ax3.bar(x_i, [d["lat_pct"] for d in items], width=0.5, color="#d97706", alpha=0.85)
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_title("定量对比：大偏转裂纹占比 |x|>8mm", fontsize=10.8, fontweight="bold")

        elif rk == "fig13":
            _col1_crop_or_card(fig.add_subplot(gs[r_idx, 0]), resolve_par01_row_crop("fig13", crops), "参考基准 · 弱面偏转机理", ["干穿基质 → 湿沿割理拱形偏转"], "Row 6 · Fig. 13 偏转机理" if is_han_crops else "Row 6 · 裂纹偏转与弱面响应")
            ax2 = fig.add_subplot(gs[r_idx, 1])
            ax2.plot(ws, [d["sj_pct"] for d in items], "s-", color="#7c3aed", lw=2.1, label="弱面断键占比 (%)")
            ax2.set_title("本机复现：割理/层理弱面破断占比", fontsize=10.8, fontweight="bold"); ax2.grid(True, ls="--", alpha=0.35); ax2.legend(fontsize=8.0)
            ax3 = fig.add_subplot(gs[r_idx, 2])
            ax3.bar(x_i, [d["sj_broken"] for d in items], width=0.5, color="#8b5cf6", alpha=0.85)
            ax3.set_xticks(x_i); ax3.set_xticklabels([d["cid"] for d in items]); ax3.set_title("机制定量证据：弱面 SJ 破断数", fontsize=10.8, fontweight="bold")

    fig.text(0.5, 0.018, "注脚：仅纳入可由 DEM 数值复现的结果图，纯实验/实物照/CT/SEM 跳过不凑假图（严禁主观评分哑铃图）。", ha="center", va="center", fontsize=9.2, color="#475569")
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=165, facecolor="#FFFFFF")
    plt.close(fig)
    return out_png
