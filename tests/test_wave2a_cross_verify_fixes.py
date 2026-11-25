"""Wave 2A regression suite locking all 9 /cross-verify P0/P1 fixes."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from geolab_v2.case_bridge import mirror_job_outputs_to_case, run_v2_case_closeout
from geolab_v2.ledger import DurableLedger
from geolab_v2.lineage_events import emit_lineage_event, extract_intake_used_ids, read_case_lineage_events
from itasca_geolab.closeout.bronze_silver import classify_case_scripts
from itasca_geolab.closeout.consolidator import run_m1_to_m7_case_consolidation
from itasca_geolab.closeout.contracts import CloseoutInput
from itasca_geolab.closeout.contrastive_distiller import distill_case_artifacts
from itasca_geolab.code.case_feedback_ingestor import ingest_case_to_parity_feedback
from itasca_geolab.core.paths import OWN_LIBRARY_ROOT

V02_SRC = OWN_LIBRARY_ROOT / "cases" / "V02_Ding2026_JRMGE_Imbibition"
V04_SRC = OWN_LIBRARY_ROOT / "cases" / "V04_Shi2024_SciRep_WaterPillar"


def test_p0_lineage_events_no_cross_case_like_poisoning(tmp_path: Path) -> None:
    db_p = tmp_path / "wf.sqlite3"
    led = DurableLedger(db_p)
    emit_lineage_event(
        event_type="INTAKE_HYDRATED",
        payload={"fts_ids": ["foreign_leak"]},
        trace_id="other-trace",
        case_id="CaseAB",
        ledger=led,
    )
    emit_lineage_event(
        event_type="INTAKE_HYDRATED",
        payload={"fts_ids": ["wanted_doc"]},
        trace_id="wanted-trace",
        case_id="CaseA",
        ledger=led,
    )
    case_a = tmp_path / "cases" / "CaseA"
    case_a.mkdir(parents=True)
    evs_trace = read_case_lineage_events(case_a, db_path=db_p, trace_ids=["wanted-trace"])
    assert extract_intake_used_ids(evs_trace) == ["wanted_doc"]

    evs_all = read_case_lineage_events(case_a, db_path=db_p)
    assert extract_intake_used_ids(evs_all) == ["wanted_doc"]


def test_p0_pytest_guards_block_mirror_and_feedback_live_writes(tmp_path: Path) -> None:
    mir = mirror_job_outputs_to_case(
        case_id="V04_Shi2024_SciRep_WaterPillar",
        job_id="job-test-guard",
        product="flac3d",
        operation="solve",
        produced_files={},
        cas_hashes={},
    )
    assert mir.get("skipped_pytest_isolation") is True

    fake_case = tmp_path / "FakeCase"
    (fake_case / "outputs").mkdir(parents=True)
    (fake_case / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "FakeCase", "accepted": True, "product": "pfc3d"}),
        encoding="utf-8",
    )
    res = ingest_case_to_parity_feedback(fake_case)
    assert res["ok"] is False and res["reason"] == "pytest_live_target_blocked"


def test_p0_failed_sole_script_is_bronze_not_silver(tmp_path: Path) -> None:
    cdir = tmp_path / "FailedOnlyCase"
    (cdir / "scripts").mkdir(parents=True)
    (cdir / "scripts" / "solver.py").write_text("print('hi')\n", encoding="utf-8")
    db_p = tmp_path / "wf.sqlite3"
    led = DurableLedger(db_p)
    con = led._connect(readonly=False)
    try:
        con.execute(
            "INSERT INTO jobs (job_id, trace_id, product, driver, operation, status, idempotency_key, case_id, admission_json, created_at, updated_at) "
            "VALUES ('j1', 't1', 'pfc3d', 'console', 'solve', 'FAILED', 'solver', 'FailedOnlyCase', '{}', 1.0, 1.0)"
        )
        con.commit()
    finally:
        con.close()
    cls = classify_case_scripts(cdir, db_path=db_p)
    assert cls["silver_scripts"] == []
    assert cls["bronze_scripts"] == ["scripts/solver.py"]
    assert cls["tiers_by_script"]["scripts/solver.py"] == "BRONZE"
    assert cls["classification_reasons"]["scripts/solver.py"] == "only_failed_jobs_no_winner"


def test_p0_consolidator_does_not_swallow_fts_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cdir = tmp_path / "FtsErrCase"
    (cdir / "outputs").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "scripts").mkdir(parents=True)
    (cdir / "scripts" / "run_demo.py").write_text("print(1)\n", encoding="utf-8")
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "FtsErrCase", "accepted": True, "product": "pfc3d"}),
        encoding="utf-8",
    )

    import itasca_geolab.closeout.consolidator as cons_mod
    def _boom(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(cons_mod, "upsert_case_feedback_card_to_fts", _boom)
    from itasca_geolab import errors as err_mod, patterns as pat_mod
    monkeypatch.setattr(pat_mod, "PATTERNS_DIR", tmp_path / "patterns")
    monkeypatch.setattr(err_mod, "ERRORS_DIR", tmp_path / "errors")
    pb_root = tmp_path / "pb"
    pb_root.mkdir()
    receipts = run_m1_to_m7_case_consolidation(
        CloseoutInput(case_id="FtsErrCase", case_dir=str(cdir), product="pfc3d", write_back=True),
        pb_root=pb_root,
        fts_db=tmp_path / "fts.sqlite3",
        db_path=None,
        ro_crate_info=None,
    )
    m3 = next(r for r in receipts if r.substore == "cases_feedback")
    assert m3.status == "PARTIAL_FTS_FAILED"
    assert m3.fts_synced is False
    assert "OperationalError" in (m3.fts_error or "")


def test_p1_multi_case_id_prefix_no_collision(tmp_path: Path) -> None:
    for cid in ("Paper2025_dry", "Paper2025_wet"):
        cdir = tmp_path / cid
        (cdir / "outputs").mkdir(parents=True)
        (cdir / "outputs" / "paper_extraction.json").write_text(
            json.dumps({
                "paper_id": "PPC-2025-Test",
                "dual_track_discrepancies": [{
                    "id": "DISC-01",
                    "nominal_in_paper": f"wrong_{cid}",
                    "physically_corrected": f"fixed_{cid}",
                    "reason": "unit fix",
                }],
            }),
            encoding="utf-8",
        )
    d1 = distill_case_artifacts(tmp_path / "Paper2025_dry")
    d2 = distill_case_artifacts(tmp_path / "Paper2025_wet")
    e1 = d1["errata_cards"][0]["errata_id"]
    e2 = d2["errata_cards"][0]["errata_id"]
    assert e1 != e2
    assert "DRY" in e1 and "WET" in e2


def test_p1_v02_nested_errata_and_v04_atomic_prov_and_dedup_events(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if not V02_SRC.is_dir() or not V04_SRC.is_dir():
        pytest.skip("V02/V04 own-library fixtures absent")

    # 1. V02 nested ocr_and_paper_discrepancies extraction
    v02_dir = tmp_path / "cases" / "V02_Ding2026_JRMGE_Imbibition"
    (v02_dir / "outputs").mkdir(parents=True)
    (v02_dir / "outputs" / "paper_extraction.json").write_text(
        (V02_SRC / "outputs" / "paper_extraction.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    d_v02 = distill_case_artifacts(v02_dir)
    assert len(d_v02["errata_cards"]) >= 4

    # 2. V04 closeout: paper_id fallback, atomic prov:wasDerivedFrom (no commas), dedup trace_id
    v04_dir = tmp_path / "cases" / "V04_Shi2024_SciRep_WaterPillar"
    for sub in ("outputs", "evidence", "scripts"):
        (v04_dir / sub).mkdir(parents=True, exist_ok=True)
    for rel in ("outputs/results_summary.json", "outputs/paper_extraction.json", "evidence/autoloop-closeout.json"):
        src_f = V04_SRC / rel
        if src_f.is_file():
            (v04_dir / rel).write_text(src_f.read_text(encoding="utf-8"), encoding="utf-8")
    from itasca_geolab import errors as err_mod, patterns as pat_mod
    monkeypatch.setattr(pat_mod, "PATTERNS_DIR", tmp_path / "patterns")
    monkeypatch.setattr(err_mod, "ERRORS_DIR", tmp_path / "errors")
    pb_root = tmp_path / "pb"
    pb_root.mkdir()
    fts_db = tmp_path / "fts.sqlite3"
    db_p = tmp_path / "wf.sqlite3"

    res1 = run_v2_case_closeout(
        "V04_Shi2024_SciRep_WaterPillar",
        mode="headless_numeric",
        write_back=True,
        cases_root=tmp_path / "cases",
        parity_bricks_root=pb_root,
        fts_db_path=fts_db,
        db_path=db_p,
    )
    assert res1["accepted"] is True
    rc = json.loads((v04_dir / "ro-crate-metadata.json").read_text(encoding="utf-8"))
    ds = next(x for x in rc["@graph"] if x.get("@id") == "./")
    assert ds["paper_id"] == "PPC-2024-Shi-SciRep-WaterPillar"
    derived = [x["@id"] for x in ds["prov:wasDerivedFrom"]]
    assert all("," not in did for did in derived), f"Comma-joined @id found: {derived}"
    assert "ERRATA-V04-DISC-03" in derived

    # 2nd closeout without trace_id must not create duplicate CLOSEOUT_CONSOLIDATED rows
    res2 = run_v2_case_closeout(
        "V04_Shi2024_SciRep_WaterPillar",
        mode="headless_numeric",
        write_back=True,
        cases_root=tmp_path / "cases",
        parity_bricks_root=pb_root,
        fts_db_path=fts_db,
        db_path=db_p,
    )
    assert res2["accepted"] is True
    ev_lines = [
        json.loads(l)
        for l in (v04_dir / "evidence" / "lineage-events.jsonl").read_text(encoding="utf-8").splitlines()
        if l.strip()
    ]
    assert sum(1 for e in ev_lines if e.get("event_type") == "CLOSEOUT_CONSOLIDATED") == 1


def test_knowledge_import_does_not_require_fastmcp() -> None:
    repo_src = Path(__file__).resolve().parents[1] / "src"
    code = (
        f"import sys; sys.path.insert(0, {str(repo_src)!r}); "
        "sys.modules['fastmcp'] = None; "
        "import itasca_geolab.knowledge as k; "
        "from itasca_geolab.bricks import theory_oracle; "
        "assert 'doc_loader' not in sys.modules"
    )
    cp = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert cp.returncode == 0, cp.stderr
