"""Regression & AST-reachability gate tests for Wave M1 + Block 4 MCP wiring (A1)."""
from __future__ import annotations

import ast
import csv
import json
import math
import re
from collections import deque
from pathlib import Path

from itasca_personal.code.console_batch import run_console_batch_action

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"


def _seed_extract_dir(base: Path) -> Path:
    """Create a realistic extract_sav(extract_profile='wave_m1') output fixture."""
    base.mkdir(parents=True, exist_ok=True)
    # 1) cracks_dfn.csv (real sav_extractor columns, 24 cracks across 2 time clusters)
    with (base / "cracks_dfn.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["x", "y", "z", "nx", "ny", "nz", "dip", "ddir", "radius", "opening", "slip", "mode", "age", "dfn_name"])
        for i in range(24):
            ang = (i / 24.0) * math.pi
            nx, ny, nz = math.cos(ang) * 0.7, math.sin(ang) * 0.7, 0.714
            mode = "tension" if i % 3 != 0 else "shear"
            w.writerow([
                0.004 * (i % 6), 0.002 * (i % 4), 0.010 + 0.003 * (i // 3),
                round(nx, 5), round(ny, 5), round(nz, 5),
                45.0, (i * 15.0) % 360.0,
                0.0018 + 0.0001 * (i % 4),
                1.2e-5 if mode == "tension" else 2.0e-6,
                2.5e-6 if mode == "tension" else 1.8e-5,
                mode,
                round(0.01 + 0.02 * i, 5),
                "crack_pb_ten" if mode == "tension" else "crack_pb_shr",
            ])

    # 2) contacts.csv (real sav_extractor columns, 36 contacts)
    with (base / "contacts.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["x", "y", "z", "nx", "ny", "nz", "fn", "fs", "fsx", "fsy", "fsz", "bonded", "slip", "b1_id", "b2_id"])
        for i in range(36):
            th = (i / 36.0) * 2.0 * math.pi
            ph = (i % 6) * 0.25
            nx, ny, nz = math.sin(ph) * math.cos(th), math.sin(ph) * math.sin(th), math.cos(ph)
            fn = 50.0 + 15.0 * (i % 5)
            fs = 8.0 + 2.0 * (i % 4)
            w.writerow([
                0.0, 0.0, 0.02, round(nx, 5), round(ny, 5), round(nz, 5),
                fn, fs, fs * 0.7, fs * 0.7, 0.0,
                1 if i % 4 else 0, 1 if i % 5 == 0 else 0, i + 1, i + 2,
            ])

    # 3) energies.json
    energies = {
        "boundary_work": 12.5,
        "strain_energy": 6.2,
        "slip_energy": 3.1,
        "break_energy": 1.8,
        "kinetic_energy": 0.05,
        "damp_energy": 1.35,
    }
    (base / "energies.json").write_text(json.dumps(energies, indent=2), encoding="utf-8")

    # 4) measures.csv
    with (base / "measures.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "x", "y", "z", "radius", "sxx", "syy", "szz", "sxy", "sxz", "syz", "porosity", "coord"])
        for idx, (mx, mz) in enumerate([(-0.01, -0.01), (0.01, -0.01), (-0.01, 0.01), (0.01, 0.01)], 1):
            w.writerow([idx, mx, 0.0, mz, 0.008, -2.5e6, -2.0e6, -18.0e6, 0.0, 1.2e6, 0.0, 0.22, 6.4])

    # 5) wave_m1_manifest.json (with 0 orphan balls)
    manifest = {
        "n_balls": 500,
        "bounds_m": [-0.025, 0.025, -0.025, 0.025, -0.05, 0.05],
        "mean_ball_radius_m": 0.0015,
        "n_contacts_exported": 36,
        "n_contacts_total": 36,
        "n_balls_c0": 0,
        "n_balls_c1": 2,
        "coord_hist": {"0": 0, "1": 2, "6": 498},
        "n_cracks": 24,
        "n_measures": 4,
        "contacts_csv": str(base / "contacts.csv"),
        "cracks_csv": str(base / "cracks_dfn.csv"),
        "measures_csv": str(base / "measures.csv"),
        "energies_json": str(base / "energies.json"),
    }
    (base / "wave_m1_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return base


def _write_render_review(path: Path, status: str = "VERIFIED - PASS") -> Path:
    doc = {
        "user_figures": {
            "native_3c": {"path": "figures/case_native_3c_2curve.png", "status": status},
        }
    }
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return path


def test_monitor_subpackage_100pct_reachable_from_mcp_server() -> None:
    """Anti-island mechanical gate: every module in itasca_personal.monitor must be reachable from server.py."""
    all_mods: dict[str, Path] = {}
    for pkg in ("itasca_personal", "itasca_mcp"):
        for fp in (SRC_ROOT / pkg).rglob("*.py"):
            if "__pycache__" in fp.parts:
                continue
            rel = fp.relative_to(SRC_ROOT).as_posix()
            mod = rel[:-12].replace("/", ".") if rel.endswith("/__init__.py") else rel[:-3].replace("/", ".")
            all_mods[mod] = fp

    graph: dict[str, set[str]] = {}
    for mod, fp in all_mods.items():
        src = fp.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(src, filename=str(fp))
        is_pkg = fp.name == "__init__.py"
        pkg_parts = mod.split(".") if is_pkg else mod.split(".")[:-1]
        deps: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    deps.add(a.name)
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    up = node.level - 1
                    base = pkg_parts[: len(pkg_parts) - up] if up < len(pkg_parts) else []
                    prefix = ".".join(base + ([node.module] if node.module else []))
                else:
                    prefix = node.module or ""
                if prefix:
                    deps.add(prefix)
                for a in node.names:
                    if a.name != "*":
                        cand = f"{prefix}.{a.name}" if prefix else a.name
                        if cand in all_mods:
                            deps.add(cand)
        for m in re.finditer(r"itasca_personal(?:\.[a-zA-Z0-9_]+)+", src):
            if m.group(0) in all_mods:
                deps.add(m.group(0))
        graph[mod] = {d for d in deps if d in all_mods}

    # Strict BFS skipping blind __init__.py re-exports so __init__-only exports never fake wiring.
    seen = {"itasca_personal.server"}
    q = deque(["itasca_personal.server"])
    while q:
        cur = q.popleft()
        if all_mods[cur].name == "__init__.py" and cur.startswith("itasca_personal."):
            continue
        for nxt in graph.get(cur, ()):
            if nxt not in seen:
                seen.add(nxt)
                q.append(nxt)

    monitor_mods = sorted(
        m for m in all_mods
        if m.startswith("itasca_personal.monitor.") and all_mods[m].name != "__init__.py"
    )
    unreachable = [m for m in monitor_mods if m not in seen]
    assert not unreachable, f"Unwired monitor/ island modules detected: {unreachable}"


def test_analyze_wave_m1_blocks_plots_without_verified_native_3c(tmp_path: Path) -> None:
    """Native 3c order gate: render_plots=True without verified native 3c must fail closed."""
    ext = _seed_extract_dir(tmp_path / "ext")
    bad_rr = _write_render_review(tmp_path / "render-review.json", status="PENDING_NATIVE_READ_FILE")
    res = run_console_batch_action(
        action="analyze_wave_m1",
        extract_dir=str(ext),
        out_dir=str(tmp_path / "out_blocked"),
        modules=["ae"],
        render_plots=True,
        render_review_path=str(bad_rr),
        require_native_3c=True,
    )
    assert res["ok"] is False
    assert res["error"]["code"] == "missing_verified_native_3c_2curve"


def test_analyze_wave_m1_numeric_only_allows_ae_and_telemetry_without_3c(tmp_path: Path) -> None:
    """render_plots=False runs AE inversion + Block 4 pb_classifier/telemetry without requiring native 3c."""
    ext = _seed_extract_dir(tmp_path / "ext")
    out1 = tmp_path / "out1"
    out2 = tmp_path / "out2"
    r1 = run_console_batch_action(
        action="analyze_wave_m1",
        extract_dir=str(ext),
        out_dir=str(out1),
        modules=["ae"],
        render_plots=False,
        case_label="S0_dry",
    )
    r2 = run_console_batch_action(
        action="analyze_wave_m1",
        extract_dir=str(ext),
        out_dir=str(out2),
        modules=["ae"],
        render_plots=False,
        case_label="S0_dry",
    )
    assert r1["ok"] is True and r1["state"] == "SUCCEEDED"
    assert (out1 / "ae_events.csv").is_file()
    assert (out1 / "wave_m1_analysis_summary.json").is_file()
    ae1 = r1["data"]["modules"]["ae"]
    ae2 = r2["data"]["modules"]["ae"]
    assert ae1["n_events"] > 0
    assert ae1["n_events"] == ae2["n_events"]
    assert ae1["aki_mle"]["b_value"] == ae2["aki_mle"]["b_value"]
    assert ae1["ra_af"]["tensile_pct"] == ae2["ra_af"]["tensile_pct"]
    # Block 4 monitor snapshot + pb_classifier wired
    snap = r1["data"]["monitor_snapshot"]
    assert snap["crack_summary"]["pb_bond_break_total"] == 24
    assert snap["crack_summary"]["pb_bond_break_tension"] == 16
    assert snap["crack_summary"]["pb_bond_break_shear"] == 8
    assert snap["anomalies"] == []


def test_analyze_wave_m1_full_suite_renders_with_verified_native_3c(tmp_path: Path) -> None:
    """Full Wave M1 suite (ae/rose_3d/sff/energy/kde/stereonet/crosshair) renders real PNGs when 3c PASS."""
    ext = _seed_extract_dir(tmp_path / "ext")
    rr = _write_render_review(tmp_path / "render-review.json", status="VERIFIED - PASS")
    out = tmp_path / "out_full"
    res = run_console_batch_action(
        action="analyze_wave_m1",
        extract_dir=str(ext),
        out_dir=str(out),
        modules=["ae", "rose_3d", "sff", "energy", "kde", "stereonet", "crosshair"],
        render_plots=True,
        render_review_path=str(rr),
        require_native_3c=True,
        case_label="S100_sat",
    )
    assert res["ok"] is True, res
    data = res["data"]
    assert set(data["modules"].keys()) == {"ae", "rose_3d", "sff", "energy", "kde", "stereonet", "crosshair"}
    assert len(data["rendered_pngs"]) == 7
    for p in data["rendered_pngs"]:
        fp = Path(p)
        assert fp.is_file() and fp.stat().st_size > 10_000, f"Invalid PNG: {p}"
    assert "moment_tensor_ae" in data["monitor_modules_used"]
    assert "ae_diagnostics_plot" in data["plot_modules_used"]
    assert data.get("timing") is not None and data["timing"].get("phase") == "post_analysis"


def test_cold_start_mcp_server_registers_analyze_wave_m1() -> None:
    """Verify cold-start MCP server import has zero circular imports and exposes analyze_wave_m1."""
    import asyncio
    from itasca_personal import server as srv

    tools = asyncio.run(srv.mcp.list_tools())
    cb = next(t for t in tools if t.name == "itasca_console_batch")
    props = cb.parameters.get("properties", {})
    assert "analyze_wave_m1" in props["action"].get("enum", [])
    assert all(bool(v.get("description")) for v in props.values())


def test_analyze_wave_m1_zero_cracks_returns_honest_empty_without_crash(tmp_path: Path) -> None:
    """PROBE A guard: existing 0-crack cracks_dfn.csv must return honest zero_cracks state, never FileNotFoundError."""
    ext = tmp_path / "ext_zero"
    ext.mkdir()
    (ext / "cracks_dfn.csv").write_text(
        "x,y,z,nx,ny,nz,dip,ddir,radius,opening,slip,mode,age,dfn_name\n",
        encoding="utf-8",
    )
    out = tmp_path / "out_zero"
    res = run_console_batch_action(
        action="analyze_wave_m1",
        extract_dir=str(ext),
        out_dir=str(out),
        modules=["ae", "kde", "stereonet"],
        render_plots=False,
        case_label="S0_elastic",
    )
    assert res["ok"] is True, res
    ae = res["data"]["modules"]["ae"]
    assert ae["status"] == "zero_cracks" and ae["n_events"] == 0
    assert (out / "ae_events.csv").is_file()
    assert res["data"]["modules"]["kde"]["status"] == "zero_cracks"
    assert res["data"]["modules"]["stereonet"]["status"] == "zero_cracks"
