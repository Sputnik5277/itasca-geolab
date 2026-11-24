"""Lower-hemisphere Schmidt equal-area stereonet pole projection & Bingham axial orientation stats."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence


def normal_to_dip_ddir(nx: float, ny: float, nz: float) -> tuple[float, float]:
    """Convert 3D fracture unit normal to geological (dip_deg in [0, 90], dip_direction_deg in [0, 360))."""
    mag = math.sqrt(nx * nx + ny * ny + nz * nz)
    if mag <= 1e-12:
        return 0.0, 0.0
    nx, ny, nz = nx / mag, ny / mag, nz / mag
    if nz < 0.0:
        nx, ny, nz = -nx, -ny, -nz
    dip_deg = math.degrees(math.acos(max(-1.0, min(1.0, nz))))
    ddir_deg = math.degrees(math.atan2(nx, ny)) % 360.0
    return dip_deg, ddir_deg


def schmidt_project_pole(dip_deg: float, dip_dir_deg: float) -> tuple[float, float]:
    """Lower-hemisphere Schmidt equal-area projection of plane pole (x=East, y=North, r <= 1)."""
    dip_rad = math.radians(max(0.0, min(90.0, float(dip_deg))))
    trend_rad = math.radians((float(dip_dir_deg) + 180.0) % 360.0)
    r = math.sqrt(2.0) * math.sin(0.5 * dip_rad)
    return r * math.sin(trend_rad), r * math.cos(trend_rad)


def _principal_axis_3x3(t: list[list[float]]) -> tuple[tuple[float, float, float], float]:
    """Deterministic power-iteration principal eigenvector & eigenvalue of PSD 3x3 orientation tensor."""
    v = [0.577350269, 0.577350269, 0.577350269]
    # Pick deterministic non-orthogonal seed from largest diagonal column
    diag = [t[0][0], t[1][1], t[2][2]]
    best = diag.index(max(diag))
    v = [0.1, 0.1, 0.1]
    v[best] = 1.0
    lam = 0.0
    for _ in range(60):
        w = [
            t[0][0] * v[0] + t[0][1] * v[1] + t[0][2] * v[2],
            t[1][0] * v[0] + t[1][1] * v[1] + t[1][2] * v[2],
            t[2][0] * v[0] + t[2][1] * v[1] + t[2][2] * v[2],
        ]
        nrm = math.sqrt(w[0] * w[0] + w[1] * w[1] + w[2] * w[2])
        if nrm <= 1e-15:
            break
        v = [w[0] / nrm, w[1] / nrm, w[2] / nrm]
        lam = nrm
    return (v[0], v[1], v[2]), lam


def compute_fisher_cluster_stats(dip_ddir_pairs: Sequence[tuple[float, float]]) -> dict[str, Any]:
    """Compute axial Bingham orientation-tensor mean pole (immune to antipodal cancellation) & concentration."""
    n = len(dip_ddir_pairs)
    if n == 0:
        return {"n_poles": 0, "mean_dip_deg": 0.0, "mean_ddir_deg": 0.0, "resultant_R": 0.0, "kappa": 0.0}
    t = [[0.0, 0.0, 0.0] for _ in range(3)]
    for dip_d, ddir_d in dip_ddir_pairs:
        dr = math.radians(max(0.0, min(90.0, float(dip_d))))
        ar = math.radians(float(ddir_d))
        vec = (math.sin(dr) * math.sin(ar), math.sin(dr) * math.cos(ar), math.cos(dr))
        for i in range(3):
            for j in range(3):
                t[i][j] += vec[i] * vec[j]
    for i in range(3):
        for j in range(3):
            t[i][j] /= n
    axis, s1 = _principal_axis_3x3(t)
    mean_dip, mean_ddir = normal_to_dip_ddir(axis[0], axis[1], axis[2])
    # Axial Fisher-equivalent concentration (s1 in [1/3, 1]; s1->1 => sharp cluster)
    kappa = (1.0 / max(1.0 - s1, 1e-6)) if n > 1 else 0.0
    return {
        "n_poles": n,
        "mean_dip_deg": mean_dip,
        "mean_ddir_deg": mean_ddir,
        "resultant_R": s1,
        "kappa": kappa,
    }


def schmidt_pole_density_grid(
    dip_ddir_pairs: Sequence[tuple[float, float]],
    *,
    n_grid: int = 61,
    bandwidth: float = 0.14,
) -> dict[str, Any]:
    """Evaluate Gaussian pole density on unit Schmidt disc (None outside unit circle)."""
    pts = [schmidt_project_pole(d, a) for d, a in dip_ddir_pairs]
    stride = max(1, len(pts) // 3000)
    sub = pts[::stride]
    w = float(stride)
    inv_2s2 = 1.0 / (2.0 * bandwidth * bandwidth)
    coords = [-1.0 + 2.0 * i / max(n_grid - 1, 1) for i in range(n_grid)]
    grid: list[list[float | None]] = []
    max_d = 0.0
    for y in coords:
        row: list[float | None] = []
        for x in coords:
            if x * x + y * y > 1.0 + 1e-9:
                row.append(None)
                continue
            val = 0.0
            for px, py in sub:
                d2 = (x - px) ** 2 + (y - py) ** 2
                if d2 < 9.0 * bandwidth * bandwidth:
                    val += w * math.exp(-d2 * inv_2s2)
            pct = (100.0 * val / max(len(pts), 1)) if pts else 0.0
            if pct > max_d:
                max_d = pct
            row.append(pct)
        grid.append(row)
    return {
        "n_poles": len(pts),
        "n_grid": n_grid,
        "coords": coords,
        "max_density": max_d,
        "grid": grid,
    }


def render_stereonet_suite(
    panels: Sequence[dict[str, Any]],
    out_png: str | Path,
    *,
    suptitle: str = "3D 裂纹 / DFN 产状下半球 Schmidt 等面积赤平极射投影与极点密度",
) -> dict[str, Any]:
    """Render 2400x1600 multi-panel Schmidt stereonet figure with balanced margins & axial Bingham mean pole."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle
    import numpy as np

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    n_p = max(1, len(panels))
    fig, axes = plt.subplots(1, n_p, figsize=(12.0, 8.0), dpi=200, squeeze=False)
    fig.suptitle(suptitle, fontsize=15, fontweight="bold", y=0.91)

    for idx, pd in enumerate(panels):
        ax = axes[0][idx]
        pairs = pd["dip_ddir_pairs"]
        label = pd.get("label", f"Set {idx + 1}")
        stats = compute_fisher_cluster_stats(pairs)
        dens = schmidt_pole_density_grid(pairs, n_grid=71, bandwidth=0.14)
        arr = np.array([[np.nan if v is None else float(v) for v in row] for row in dens["grid"]], dtype=float)
        masked = np.ma.masked_invalid(arr)
        cs = ax.contourf(dens["coords"], dens["coords"], masked, levels=8, cmap="YlOrRd", alpha=0.84)

        for dip_ring in (30.0, 60.0, 90.0):
            rr = math.sqrt(2.0) * math.sin(0.5 * math.radians(dip_ring))
            lw = 1.6 if dip_ring == 90.0 else 0.75
            ls = "-" if dip_ring == 90.0 else ":"
            ax.add_patch(Circle((0.0, 0.0), rr, fill=False, edgecolor="#222222", linewidth=lw, linestyle=ls))
        for az in range(0, 180, 45):
            ar = math.radians(az)
            ax.plot([-math.sin(ar), math.sin(ar)], [-math.cos(ar), math.cos(ar)], color="#555555", linewidth=0.6, linestyle=":")

        stride = max(1, len(pairs) // 1200)
        pts = [schmidt_project_pole(d, a) for d, a in pairs[::stride]]
        if pts:
            ax.scatter([p[0] for p in pts], [p[1] for p in pts], s=5.5, c="#1565C0", alpha=0.40, edgecolors="none")

        mx, my = schmidt_project_pole(stats["mean_dip_deg"], stats["mean_ddir_deg"])
        ax.scatter([mx], [my], s=130, marker="*", c="#111111", edgecolors="white", linewidth=0.9, zorder=10,
                   label=f"优势面 {stats['mean_ddir_deg']:.0f}°∠{stats['mean_dip_deg']:.1f}° ($S_1$={stats['resultant_R']:.2f})")

        for txt, tx, ty, ha, va in [
            ("N (0°)", 0.0, 1.10, "center", "bottom"),
            ("E (90°)", 1.11, 0.0, "left", "center"),
            ("S (180°)", 0.0, -1.10, "center", "top"),
            ("W (270°)", -1.11, 0.0, "right", "center"),
        ]:
            ax.text(tx, ty, txt, ha=ha, va=va, fontsize=8.8, fontweight="bold")

        ax.set_xlim(-1.54, 1.54)
        ax.set_ylim(-1.30, 1.30)
        ax.set_aspect("equal", adjustable="box")
        ax.axis("off")
        ax.set_title(
            f"{label}\nN={stats['n_poles']:,} | 优势产状={stats['mean_ddir_deg']:.0f}°∠{stats['mean_dip_deg']:.1f}° | κ={stats['kappa']:.1f}",
            fontsize=11.0, fontweight="bold", pad=10,
        )
        ax.legend(loc="lower center", bbox_to_anchor=(0.5, -0.07), fontsize=9.0, frameon=True)
        cb = fig.colorbar(cs, ax=ax, orientation="horizontal", fraction=0.05, pad=0.09)
        cb.set_label("极点核密度指数 (%)", fontsize=9.5)

    fig.subplots_adjust(left=0.03, right=0.97, top=0.80, bottom=0.13, wspace=0.14)
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=200)
    plt.close(fig)
    return {"path": str(out_p), "size_bytes": out_p.stat().st_size, "n_panels": len(panels)}
