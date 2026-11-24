"""P0-3 regression tests: automatic render-review.json PENDING stub & closeout_own_case hard gate."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from itasca_personal.closeout.assertions import closeout_own_case
from itasca_personal.plot.figure_render import _attach_t1_visual_contract


def test_render_review_stub_blocks_closeout_until_native_read_file_pass(tmp_path: Path) -> None:
    # Build minimal valid own-case layout
    case_dir = tmp_path / "case_demo"
    plots = case_dir / "outputs" / "plots"
    ev = case_dir / "evidence"
    plots.mkdir(parents=True)
    ev.mkdir(parents=True)
    (case_dir / "outputs" / "results_summary.json").write_text('{"ok": true}', encoding="utf-8")
    (ev / "autoloop-closeout.json").write_text('{"status": "ready"}', encoding="utf-8")
    png = plots / "panel_grid_demo.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 128)
    png.with_suffix(".p3prj").write_text("dummy", encoding="utf-8")

    # Simulate panel_grid attaching T1 visual contract -> auto writes PENDING_NATIVE_READ_FILE stub
    payload = {"output_path": str(png)}
    _attach_t1_visual_contract(
        payload,
        png,
        preset="panel_grid",
        content={"preset": "panel_grid", "colorbar": {"min": 0.0, "max": 80.0, "unit": "MPa"}},
    )
    assert payload["t1_visual_review_contract"]["preset"] == "panel_grid"
    assert payload["t1_visual_review_contract"]["status"] == "PENDING_NATIVE_READ_FILE"

    review_p = ev / "render-review.json"
    assert review_p.is_file()
    doc = json.loads(review_p.read_text(encoding="utf-8"))
    assert doc["user_figures"][png.name]["status"] == "PENDING_NATIVE_READ_FILE"
    assert doc["user_figures"][png.name]["preset"] == "panel_grid"

    # RED: closeout_own_case MUST block while PENDING_NATIVE_READ_FILE
    with pytest.raises(ValueError, match="Visual review gate blocked closeout"):
        closeout_own_case(case_dir)

    # RED: BLOCKING_FAIL must also block
    doc["user_figures"][png.name]["status"] = "BLOCKING_FAIL"
    review_p.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="BLOCKING_FAIL"):
        closeout_own_case(case_dir)

    # GREEN: once audited PASS via native read_file, closeout_own_case passes
    doc["user_figures"][png.name]["status"] = "PASS"
    review_p.write_text(json.dumps(doc), encoding="utf-8")
    res = closeout_own_case(case_dir)
    assert res["accepted"] is True
