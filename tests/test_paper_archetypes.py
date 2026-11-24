"""Red->green tests for TPL-01..03 paper archetype templates & FTS5 figure-template indexing."""
from __future__ import annotations

from pathlib import Path

from itasca_personal.bricks.fts_adapter import collect_parity_brick_entries, sync_parity_bricks_to_fts
from itasca_personal.knowledge import fts_store


def _make_dummy_cell(path: Path, title: str, color: str = "#1565C0") -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(2.4, 4.0), dpi=80)
    ax.set_facecolor(color)
    ax.text(0.5, 0.5, title, ha="center", va="center", color="white", fontsize=11)
    ax.set_xticks([])
    ax.set_yticks([])
    fig.tight_layout(pad=0.1)
    fig.savefig(path)
    plt.close(fig)
    return path


def test_archetype_catalog_and_fts5_searchable(tmp_path: Path) -> None:
    from itasca_personal.plot.paper_archetypes import ARCHETYPE_CATALOG

    assert {"TPL-01", "TPL-02", "TPL-03", "TPL-04", "TPL-05", "TPL-06"} <= set(ARCHETYPE_CATALOG.keys())
    pb_root = tmp_path / "pb"
    pb_root.mkdir()
    entries = collect_parity_brick_entries(parity_bricks_root=pb_root)
    ids = {e["id"] for e in entries}
    assert "TPL-02" in ids and "TPL-03" in ids

    db = tmp_path / "tpl_fts.sqlite3"
    n = sync_parity_bricks_to_fts(db_path=db, parity_bricks_root=pb_root)
    assert n >= 6
    hits = fts_store.search_fts("TPL-03 fragment", db_path=db)
    assert hits and hits[0]["id"] == "TPL-03"


def test_tpl01_tpl02_tpl03_render_valid_pngs(tmp_path: Path) -> None:
    from itasca_personal.plot.paper_archetypes import (
        render_tpl01_time_series_grid,
        render_tpl02_param_row_1xN,
        render_tpl03_curve_plus_2x2_cloud,
    )

    c1 = _make_dummy_cell(tmp_path / "c1.png", "1h", "#1E88E5")
    c2 = _make_dummy_cell(tmp_path / "c2.png", "3h", "#43A047")
    c3 = _make_dummy_cell(tmp_path / "c3.png", "5h", "#FB8C00")
    c4 = _make_dummy_cell(tmp_path / "c4.png", "10h", "#E53935")

    out1 = tmp_path / "tpl01.png"
    r1 = render_tpl01_time_series_grid(
        cells=[{"label": "1 h", "path": str(c1)}, {"label": "3 h", "path": str(c2)},
               {"label": "5 h", "path": str(c3)}, {"label": "10 h", "path": str(c4)}],
        out_png=out1, nrows=2, ncols=2, title="TPL-01 Test", shared_cbar={"vmin": 0.53, "vmax": 2.93, "label": "w (%)"},
    )
    assert r1["ok"] and out1.is_file() and out1.stat().st_size > 15_000

    out2 = tmp_path / "tpl02.png"
    r2 = render_tpl02_param_row_1xN(
        cells=[{"label": "D=1e-8", "path": str(c1)}, {"label": "D=2.5e-8", "path": str(c2)},
               {"label": "D=5e-8", "path": str(c3)}, {"label": "D=1e-7", "path": str(c4)}],
        out_png=out2, title="TPL-02 Test",
    )
    assert r2["ok"] and out2.is_file() and out2.stat().st_size > 15_000

    out3 = tmp_path / "tpl03.png"
    r3 = render_tpl03_curve_plus_2x2_cloud(
        curves=[
            {"label": "D=1e-8", "x": [0.0, 0.25, 0.49, 0.56], "y": [0.0, 18.0, 31.9, 20.0], "color": "#212121"},
            {"label": "D=1e-7", "x": [0.0, 0.22, 0.45, 0.51], "y": [0.0, 14.0, 24.6, 16.0], "color": "#2E7D32"},
        ],
        clouds=[
            {"label": "D=1e-8", "path": str(c1)}, {"label": "D=2.5e-8", "path": str(c2)},
            {"label": "D=5e-8", "path": str(c3)}, {"label": "D=1e-7", "path": str(c4)},
        ],
        out_png=out3,
        x_label="Axial Strain (%)",
        y_label="Stress (MPa)",
        title="TPL-03 Test",
    )
    assert r3["ok"] and out3.is_file() and out3.stat().st_size > 20_000


def test_pub01_dualrow_failure_matrix_and_fts5_searchable(tmp_path: Path) -> None:
    from itasca_personal.plot.paper_archetypes import ARCHETYPE_CATALOG, render_pub01_dualrow_failure_matrix

    assert "PUB-01" in ARCHETYPE_CATALOG
    pb_root = tmp_path / "pb"
    pb_root.mkdir()
    db = tmp_path / "pub01_fts.sqlite3"
    n = sync_parity_bricks_to_fts(db_path=db, parity_bricks_root=pb_root)
    assert n >= 7
    hits = fts_store.search_fts("PUB-01 translucent_crack", db_path=db)
    assert hits and hits[0]["id"] == "PUB-01"

    d1 = _make_dummy_cell(tmp_path / "d1.png", "Disp N=0", "#1E88E5")
    d2 = _make_dummy_cell(tmp_path / "d2.png", "Disp N=50", "#1565C0")
    k1 = _make_dummy_cell(tmp_path / "k1.png", "Crack N=0", "#D7CCC8")
    k2 = _make_dummy_cell(tmp_path / "k2.png", "Crack N=50", "#BCAAA4")
    out = tmp_path / "pub01.png"
    res = render_pub01_dualrow_failure_matrix(
        top_cells=[{"path": str(d1)}, {"path": str(d2)}],
        bottom_cells=[{"path": str(k1), "label": "N=0 (76.5 MPa)"}, {"path": str(k2), "label": "N=50 (64.5 MPa)"}],
        out_png=out,
        title="PUB-01 Dual-Row Test",
    )
    assert res["ok"] and res["template_id"] == "PUB-01" and out.is_file() and out.stat().st_size > 15_000


def test_tpl05_evolution_zoom_bar_and_fts5(tmp_path: Path) -> None:
    from itasca_personal.plot.paper_archetypes import ARCHETYPE_CATALOG, render_tpl05_evolution_zoom_bar

    assert ARCHETYPE_CATALOG["TPL-05"]["renderer"] == "render_tpl05_evolution_zoom_bar"
    out = tmp_path / "tpl05.png"
    res = render_tpl05_evolution_zoom_bar(
        curves=[
            {"label": "D=1e-8", "x": [0.0, 0.1, 0.5], "y": [0, 1595, 15432]},
            {"label": "D=1e-7", "x": [0.0, 0.1, 0.5], "y": [0, 5258, 19363]},
        ],
        bar_labels=["D=1e-8", "D=1e-7"],
        bar_values=[1595, 5258],
        out_png=out,
        title="TPL-05 Test",
    )
    assert res["ok"] and res["template_id"] == "TPL-05" and out.is_file() and out.stat().st_size > 20_000


def test_tpl06_energy_budget_and_fts5(tmp_path: Path) -> None:
    from itasca_personal.plot.paper_archetypes import ARCHETYPE_CATALOG, render_tpl06_energy_budget

    assert ARCHETYPE_CATALOG["TPL-06"]["renderer"] == "render_tpl06_energy_budget"
    out = tmp_path / "tpl06.png"
    res = render_tpl06_energy_budget(
        curves=[
            {"key": "boundary", "label": "E_boundary", "x": [0.0, 0.25, 0.50], "y": [0.0, 6.0, 17.7]},
            {"key": "pbstrain", "label": "E_pb_strain", "x": [0.0, 0.25, 0.50], "y": [0.0, 3.0, 6.2]},
            {"key": "slip", "label": "E_slip", "x": [0.0, 0.25, 0.50], "y": [0.0, 0.4, 3.6]},
        ],
        out_png=out,
        title="TPL-06 Test",
    )
    assert res["ok"] and res["template_id"] == "TPL-06" and out.is_file() and out.stat().st_size > 20_000
