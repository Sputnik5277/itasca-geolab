"""M2 Executable Theory Reproduction Workbench (Plot Renderer, .tab Exporter, Derivation Card & Asset Pool)."""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Sequence

from ..core.io_guards import atomic_write_json, canonical_sha256, sha256_file
from ..core.paths import PARITY_BRICKS_ROOT
from . import theory_oracle
from .theory_case_presets import build_v02_theory_workbench_inputs, build_v04_theory_workbench_inputs
from .theory_eval import (
    FIVE_SLOTS,
    TheoryAuditError,
    evaluate_theory_spec,
    safe_eval_condition,
    safe_eval_piecewise,
    validate_theory_spec,
    validate_theory_to_sim_handoff,
)

SEMANTIC_PALETTE: dict[str, str] = {
    "water_saturation": "#0072B2",
    "damage_failure": "#D55E00",
    "cohesion_strength": "#009E73",
    "dry_baseline": "#2C241B",
    "sensitivity_band": "#7B1FA2",
    "neutral_mid": "#56B4E9",
}


def _case_key(case_id: str) -> str:
    first = case_id.split("_")[0]
    if re.match(r"^[A-Za-z]\d+[A-Za-z]?$", first):
        return first.upper()
    return re.sub(r"[^A-Za-z0-9]+", "-", case_id).strip("-").upper()[:40] or "CASE"


def _resolve_plot_python() -> Path | None:
    env_py = os.environ.get("GEOLAB_PLOT_PYTHON", "").strip()
    cands = [Path(env_py)] if env_py else [
        Path(r"D:\CodexSidecars\itasca-mcp\upstream\.venv\Scripts\python.exe"),
        Path(r"C:\Users\win\AppData\Local\Programs\Python\Python312\python.exe"),
    ]
    for cand in cands:
        if cand.is_file():
            return cand
    return None


def _render_payload_in_process(payload: dict[str, Any]) -> list[dict[str, Any]]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from PIL import Image
    from ..plot.pub_font_style import apply_tnr_ticks, configure_pub_tnr_cjk_fonts

    configure_pub_tnr_cjk_fonts()
    rendered: list[dict[str, Any]] = []
    for pspec in payload["plots"]:
        fig, ax = plt.subplots(figsize=(7.2, 4.6), dpi=220, facecolor="#FFFFFF")
        ax.set_facecolor("#FCFBF8")
        for s in pspec["series"]:
            pts = s["points"]
            ax.plot(
                [p[0] for p in pts], [p[1] for p in pts],
                linestyle=s.get("linestyle", "-"), marker=s.get("marker", "o"),
                markersize=float(s.get("markersize", 5.2)), linewidth=float(s.get("linewidth", 2.0)),
                color=s.get("color", "#0072B2"), label=s["label"],
            )
        ax.set_title(pspec["title"], fontsize=12.0, fontweight="bold", pad=10, color="#1F2937")
        ax.set_xlabel(pspec["xlabel"], fontsize=10.5, color="#1F2937")
        ax.set_ylabel(pspec["ylabel"], fontsize=10.5, color="#1F2937")
        ax.grid(True, linestyle="--", alpha=0.28, color="#94A3B8")
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        if pspec.get("ylim"):
            ax.set_ylim(pspec["ylim"][0], pspec["ylim"][1])
        ax.legend(loc=pspec.get("legend_loc", "best"), frameon=True, framealpha=0.92, fontsize=9.0)
        fig.tight_layout(pad=1.2)
        apply_tnr_ticks(fig)

        out_p = Path(pspec["out_png"])
        out_p.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out_p, dpi=220)
        plt.close(fig)
        if not out_p.is_file() or out_p.stat().st_size <= 0:
            raise RuntimeError(f"THEORY_PLOT_RENDER_FAILED: empty output {out_p}")
        with Image.open(out_p) as im:
            w_px, h_px = im.size
        rendered.append({
            "plot_id": pspec["plot_id"], "title": pspec["title"], "out_png": str(out_p),
            "width_px": int(w_px), "height_px": int(h_px),
            "size_bytes": int(out_p.stat().st_size), "sha256": sha256_file(out_p),
            "eq_ids": list(pspec.get("eq_ids") or []),
        })
    return rendered


def _render_theory_plots(
    spec: dict[str, Any], eval_res: dict[str, Any], plots_dir: Path, *, force_subprocess: bool = False
) -> list[dict[str, Any]]:
    plot_defs = list(spec.get("plots") or [])
    if not plot_defs:
        raise RuntimeError("THEORY_PLOT_RENDER_FAILED: theory_spec.plots is empty")

    palette_cycle = [
        SEMANTIC_PALETTE["water_saturation"], SEMANTIC_PALETTE["damage_failure"],
        SEMANTIC_PALETTE["cohesion_strength"], SEMANTIC_PALETTE["dry_baseline"], SEMANTIC_PALETTE["sensitivity_band"],
    ]
    payload_plots: list[dict[str, Any]] = []
    for p_idx, pdef in enumerate(plot_defs):
        series_list: list[dict[str, Any]] = []
        eq_ids: list[str] = []
        for s_idx, sdef in enumerate(pdef.get("series") or []):
            eid = str(sdef["eq_id"])
            eq_res = eval_res["equations"].get(eid)
            if not eq_res or not eq_res.get("points"):
                raise RuntimeError(f"THEORY_PLOT_RENDER_FAILED: equation {eid!r} has no sweep points")
            col = SEMANTIC_PALETTE.get(str(sdef.get("semantic") or ""), palette_cycle[s_idx % len(palette_cycle)])
            series_list.append({
                "label": str(sdef.get("label") or eq_res["name"]), "points": eq_res["points"],
                "color": str(sdef.get("color") or col), "linestyle": str(sdef.get("linestyle") or "-"),
                "marker": str(sdef.get("marker") or ("o" if s_idx == 0 else "s")),
            })
            eq_ids.append(eid)
        fname = str(pdef.get("filename") or f"theory_fig_{p_idx + 1:02d}.png")
        payload_plots.append({
            "plot_id": str(pdef.get("plot_id") or f"THEORY-FIG-{p_idx + 1:02d}"),
            "title": str(pdef["title"]), "xlabel": str(pdef["xlabel"]), "ylabel": str(pdef["ylabel"]),
            "legend_loc": str(pdef.get("legend_loc") or "best"), "ylim": pdef.get("ylim"),
            "out_png": str(plots_dir / fname), "series": series_list, "eq_ids": eq_ids,
        })

    payload = {"plots": payload_plots}
    if not force_subprocess:
        try:
            return _render_payload_in_process(payload)
        except ImportError:
            pass

    plot_py = _resolve_plot_python()
    if plot_py is None:
        raise RuntimeError("THEORY_PLOT_RENDER_FAILED: matplotlib unavailable and no valid GEOLAB_PLOT_PYTHON found")
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
        json.dump(payload, tf, ensure_ascii=False)
        payload_path = Path(tf.name)
    out_meta_path = payload_path.with_suffix(".out.json")
    try:
        env = dict(os.environ)
        src_root = str(Path(__file__).resolve().parents[2])
        env["PYTHONPATH"] = src_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        cp = subprocess.run(
            [str(plot_py), "-X", "utf8", "-m", "itasca_geolab.bricks.theory_workbench", "--render-payload", str(payload_path), "--out-meta", str(out_meta_path)],
            capture_output=True, text=True, env=env, timeout=60,
        )
        if cp.returncode != 0 or not out_meta_path.is_file():
            raise RuntimeError(f"THEORY_PLOT_RENDER_FAILED: subprocess rc={cp.returncode}: {cp.stderr.strip() or cp.stdout.strip()}")
        meta = json.loads(out_meta_path.read_text(encoding="utf-8"))
        for item in meta:
            op = Path(item["out_png"])
            if not op.is_file() or op.stat().st_size <= 0:
                raise RuntimeError(f"THEORY_PLOT_RENDER_FAILED: subprocess left missing/empty PNG {op}")
        return meta
    finally:
        payload_path.unlink(missing_ok=True)
        out_meta_path.unlink(missing_ok=True)


def _render_derivation_card_md(
    spec: dict[str, Any], eval_res: dict[str, Any], handoff: dict[str, Any], tab_refs: dict[str, str], plots_meta: list[dict[str, Any]],
) -> str:
    lines = [
        f"# M2 Theory Derivation & Dimensional Audit Card — `{spec['case_id']}`", "",
        f"- **Paper ID**: `{spec.get('paper_id') or 'N/A'}` | **Title**: {spec.get('title') or spec['case_id']}",
        f"- **Audit Verdict**: `{'PASS' if eval_res['ok'] else 'FAIL'}` | **Equations Checked**: {len(eval_res['equations'])}", "",
        "## 1. Variables, Units & Magnitude Bounds",
        "| Variable | Unit | Physical Bounds | Value |", "| :--- | :--- | :--- | :--- |",
    ]
    consts = spec.get("constants") or {}
    for vname, vmeta in sorted((spec.get("variables") or {}).items()):
        lines.append(f"| `{vname}` | `{vmeta['unit']}` | `{vmeta['physical_bounds']}` | `{consts.get(vname, 'sweep/field')}` |")
    lines.extend(["", "## 2. Governing Equations & Assertion Checks", "| Eq ID | Name | Unit | Bounds | Status | `.tab` Ref |", "| :--- | :--- | :--- | :--- | :--- | :--- |"])
    for eq in spec.get("equations") or []:
        eid = str(eq["eq_id"])
        er = eval_res["equations"].get(eid, {})
        lines.append(f"| `{eid}` | {eq.get('name', eid)} | `{eq.get('output_unit', '-')}` | `{eq.get('physical_bounds')}` | **{'PASS' if er.get('passed') else 'FAIL'}** | `{tab_refs.get(eid, '-')}` |")
    lines.extend(["", "## 3. Linked Literature Errata (3-Tier Stand-Off)", ""])
    for lk in spec.get("errata_links") or []:
        lines.append(f"- **`{lk.get('errata_id')}`** [`{lk.get('evidence_tier')}`]: Forbidden=`{lk.get('forbidden_nominal_formula', '')}` -> Corrected=`{lk.get('corrected_formula', '')}`")
    lines.extend(["", "## 4. Theory -> Simulation 5-Slot Handoff & M4 Probes", ""])
    for slot_name in FIVE_SLOTS:
        items = (handoff.get("slots") or {}).get(slot_name) or []
        lines.append(f"- **`{slot_name}`**: " + "; ".join(f"[{it['tier']}] {it['param']} -> {it['engine_bindings']}" for it in items))
    lines.append(f"- **Pending Tier-C Calibration**: `{handoff.get('pending_c_tier_calibration')}`")
    lines.append(f"- **Required M4 Monitor Probes**: `{[p['probe_id'] for p in handoff.get('required_monitor_probes') or []]}`")
    lines.extend(["", "## 5. Rendered Theory Plots", ""])
    for pm in plots_meta:
        lines.append(f"- `{pm['plot_id']}`: `{Path(pm['out_png']).name}` ({pm['width_px']}x{pm['height_px']} px, {pm['size_bytes']} B)")
    return "\n".join(lines) + "\n"


def run_theory_workbench(
    spec: dict[str, Any], *, case_dir: str | Path, handoff_spec: dict[str, Any],
    parity_bricks_root: str | Path | None = None, fts_db_path: str | Path | None = None,
    write_back: bool = False, force_subprocess_plot: bool = False, strict: bool = True,
) -> dict[str, Any]:
    """Execute M2 theory audit, export .tab & publication plots, emit 5-slot handoff & gallery manifest."""
    cdir = Path(case_dir)
    eval_res = evaluate_theory_spec(spec)
    if not eval_res["ok"]:
        if strict:
            raise TheoryAuditError("; ".join(eval_res["violations"]))
        return {"ok": False, "violations": eval_res["violations"]}

    theory_dir = cdir / "outputs" / "theory"
    plots_dir = theory_dir / "plots"
    theory_dir.mkdir(parents=True, exist_ok=True)
    plots_dir.mkdir(parents=True, exist_ok=True)

    tab_refs: dict[str, str] = {}
    for eid, eq_res in eval_res["equations"].items():
        if eq_res.get("points"):
            tname = re.sub(r"[^A-Za-z0-9_]+", "_", eid).lower()
            tab_p = theory_oracle.export_oracle_pfc9_tab(theory_dir / f"{tname}.tab", eq_res["points"], table_name=tname)
            tab_refs[eid] = f"outputs/theory/{tab_p.name}"

    plots_meta = _render_theory_plots(spec, eval_res, plots_dir, force_subprocess=force_subprocess_plot)

    handoff = dict(handoff_spec)
    handoff["schema_version"] = "theory_to_sim_handoff.v1"
    handoff.setdefault("case_id", spec["case_id"])
    handoff.setdefault("paper_id", spec.get("paper_id") or "")
    handoff["theory_tab_refs"] = tab_refs
    h_errs = validate_theory_to_sim_handoff(handoff)
    if h_errs:
        raise TheoryAuditError("; ".join(h_errs))
    handoff["content_sha256"] = canonical_sha256(handoff)

    spec_doc = dict(spec)
    spec_doc["audit_passed"] = True
    spec_doc["content_sha256"] = canonical_sha256(spec_doc)

    card_path = theory_dir / "derivation_card.md"
    card_md = _render_derivation_card_md(spec_doc, eval_res, handoff, tab_refs, plots_meta)
    if not card_path.is_file() or card_path.read_text(encoding="utf-8", errors="replace") != card_md:
        card_path.write_text(card_md, encoding="utf-8", newline="\n")

    spec_path = theory_dir / "theory_spec.json"
    handoff_path = theory_dir / "theory_to_sim_handoff.json"
    atomic_write_json(spec_path, spec_doc, idempotent=True, guard_live=False)
    atomic_write_json(handoff_path, handoff, idempotent=True, guard_live=False)

    gallery_manifest = {
        "schema_version": "gallery_theory_manifest.v1",
        "category": "Theory",
        "case_id": spec["case_id"],
        "paper_id": spec.get("paper_id") or "",
        "derivation_card_rel": "outputs/theory/derivation_card.md",
        "theory_spec_rel": "outputs/theory/theory_spec.json",
        "handoff_rel": "outputs/theory/theory_to_sim_handoff.json",
        "style_contract": "pub_tnr_stix_semantic_okabe_ito",
        "items": [
            {
                "plot_id": pm["plot_id"], "title": pm["title"], "category": "Theory",
                "png_rel": f"outputs/theory/plots/{Path(pm['out_png']).name}", "png_sha256": pm["sha256"],
                "width_px": pm["width_px"], "height_px": pm["height_px"],
                "tab_refs": [tab_refs[eid] for eid in pm["eq_ids"] if eid in tab_refs],
            }
            for pm in plots_meta
        ],
    }
    gallery_manifest["content_sha256"] = canonical_sha256(gallery_manifest)
    gallery_path = theory_dir / "gallery_theory_manifest.json"
    atomic_write_json(gallery_path, gallery_manifest, idempotent=True, guard_live=False)

    bundle_info: dict[str, Any] | None = None
    if write_back:
        pb_root = Path(parity_bricks_root) if parity_bricks_root is not None else PARITY_BRICKS_ROOT
        from ..core.io_guards import validate_live_writeback_provenance
        from ..core.paths import OWN_LIBRARY_ROOT
        pb_res = pb_root.resolve()
        own_res = OWN_LIBRARY_ROOT.resolve()
        enforce_prov = (not os.environ.get("PYTEST_CURRENT_TEST")) or (os.environ.get("ITASCA_ENFORCE_PROVENANCE_GATE") == "1")
        if enforce_prov and (pb_res == own_res or own_res in pb_res.parents or os.environ.get("ITASCA_ENFORCE_PROVENANCE_GATE") == "1"):
            prov_ok, prov_reason = validate_live_writeback_provenance(str(spec.get("case_id") or ""), case_dir=cdir, spec=spec)
            if not prov_ok:
                raise ValueError(f"PROVENANCE_REJECTED: live theory write_back blocked ({prov_reason})")
        bundle_id = f"TBUNDLE-{_case_key(str(spec['case_id']))}"
        bundle_path = pb_root / "theory_bundles" / f"{bundle_id}.json"
        bundle_doc = {
            "schema_version": "theory_bundle.v1", "kind": "theory_bundle", "bundle_id": bundle_id, "id": bundle_id,
            "case_id": spec["case_id"], "paper_id": spec.get("paper_id") or "",
            "title": f"{bundle_id} {spec.get('title') or spec['case_id']}",
            "software": ",".join(handoff.get("engines") or ["flac3d"]),
            "equations_count": len(eval_res["equations"]), "tab_refs": tab_refs,
            "errata_ids": [str(lk.get("errata_id")) for lk in (spec.get("errata_links") or []) if lk.get("errata_id")],
            "pending_c_tier_calibration": handoff.get("pending_c_tier_calibration") or [],
            "required_monitor_probes": [p["probe_id"] for p in handoff.get("required_monitor_probes") or []],
            "theory_spec_sha256": sha256_file(spec_path), "handoff_sha256": sha256_file(handoff_path),
            "distilled_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        bundle_doc["content_sha256"] = canonical_sha256(bundle_doc)
        sha, changed = atomic_write_json(bundle_path, bundle_doc, idempotent=True, guard_live=True)
        fts_synced, fts_error = False, None
        if sha is not None:
            try:
                from .fts_adapter import upsert_theory_bundle_to_fts
                upsert_theory_bundle_to_fts(bundle_path, db_path=fts_db_path)
                fts_synced = True
            except Exception as exc:
                fts_error = f"{type(exc).__name__}: {exc}"
        bundle_info = {"bundle_id": bundle_id, "bundle_path": str(bundle_path), "sha256": sha, "changed": changed, "fts_synced": fts_synced, "fts_error": fts_error}

    return {
        "ok": True, "case_id": spec["case_id"],
        "derivation_card_path": str(card_path), "theory_spec_path": str(spec_path),
        "handoff_path": str(handoff_path), "gallery_manifest_path": str(gallery_path),
        "tab_paths": {k: str(cdir / v) for k, v in tab_refs.items()}, "plots": plots_meta, "bundle": bundle_info,
    }


def _cli_main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Subprocess theory plot renderer")
    parser.add_argument("--render-payload", required=True)
    parser.add_argument("--out-meta", required=True)
    args = parser.parse_args(list(argv) if argv is not None else None)
    payload = json.loads(Path(args.render_payload).read_text(encoding="utf-8"))
    meta = _render_payload_in_process(payload)
    Path(args.out_meta).write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
