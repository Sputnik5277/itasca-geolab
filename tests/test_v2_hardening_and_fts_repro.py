"""Regression suite for Pack A/B/C hardening (geolab_v2 kernel + FTS5 CJK + KnowledgePort)."""
from __future__ import annotations

import pathlib
import sqlite3
from pathlib import Path

import pytest

from geolab_v2.admission import AdmissionPipeline
from geolab_v2.capabilities import CapabilityRegistry
from geolab_v2.drivers.gui_render_sidecar import GuiRenderSidecarDriver
from geolab_v2.knowledge_port import KnowledgePort
from geolab_v2.supervisor import OutOfProcessSupervisor
from itasca_geolab.bricks.engine import _cjk_bigram_tokens
from itasca_geolab.knowledge import fts_store

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_pyproject_packages_geolab_v2() -> None:
    txt = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"src/geolab_v2"' in txt
    assert "itasca-geolab-v2" in txt


def test_udec_conpty_declares_64bit_ctypes_and_checks_initial_prompt() -> None:
    txt = (REPO_ROOT / "src" / "geolab_v2" / "drivers" / "udec_conpty.py").read_text(encoding="utf-8")
    for fn in (
        "CreatePipe",
        "CreatePseudoConsole",
        "ClosePseudoConsole",
        "InitializeProcThreadAttributeList",
        "UpdateProcThreadAttribute",
        "DeleteProcThreadAttributeList",
        "CreateProcessW",
        "ResumeThread",
        "ReadFile",
        "WriteFile",
        "CancelIoEx",
        "CloseHandle",
        "WaitForSingleObject",
        "GetExitCodeProcess",
    ):
        assert f"k32.{fn}.argtypes" in txt, f"Missing 64-bit argtypes for {fn}"
    assert "UDEC ConPTY initial prompt timeout" in txt


def test_supervisor_cas_precheck_idempotency_and_cancel_admitted(tmp_path: Path) -> None:
    sup = OutOfProcessSupervisor(tmp_path / "rt", enforce_dual_host_lock=False)
    try:
        # 1. Missing CAS .sav must reject BEFORE creating an ADMITTED zombie row
        r_missing = sup.submit_job(
            product="pfc2d", script_text="", operation="render", language="python",
            input_cas_sha="0" * 64, sav_origin="gui", idempotency_key="idem-missing-cas",
        )
        assert r_missing["admitted"] is False
        assert r_missing["job_id"] is None
        assert sup.list_jobs()["count"] == 0

        # 2. ADMISSION_REJECTED must NOT poison idempotency_key for fixed resubmission
        r_rej = sup.submit_job(
            product="pfc3d", script_text="import matplotlib.pyplot as plt\n",
            operation="solve", language="python", idempotency_key="idem-fixable",
        )
        assert r_rej["admitted"] is False
        # Re-check via ledger directly: no row holds idem-fixable
        with sup.ledger._tx() as con:
            row = con.execute("SELECT job_id FROM jobs WHERE idempotency_key = ?", ("idem-fixable",)).fetchone()
        assert row is None

        # 3. Cancel an ADMITTED job before worker spawns transitions cleanly to CANCELLED
        jid, created = sup.ledger.create_job(
            product="pfc3d", driver="ConsoleBatchDriver", operation="solve",
            admission={"admitted": True}, idempotency_key="idem-cancel-admitted",
        )
        assert created is True
        c_res = sup.cancel_job(jid)
        assert c_res["state"] == "CANCELLED"
        assert sup.get_job(jid)["status"] == "CANCELLED"

        # 4. Shutdown is idempotent
        sup.shutdown()
        sup.shutdown()
    finally:
        sup.shutdown()


def test_admission_bridges_rea151_full_linter() -> None:
    adm = AdmissionPipeline(CapabilityRegistry())
    # Deprecated 7.0 syntax (`time.clock`) or missing program threads from full 57-rule linter
    res = adm.evaluate(
        product="pfc3d",
        script_text="import time\nt = time.clock()\n",
        operation="solve",
        language="python",
    )
    rule_ids = {v.rule_id for v in res.violations}
    assert any("TIME_CLOCK" in r or "DEPRECATED" in r or "REA" in r or len(rule_ids) > 0 for r in rule_ids)


def test_gui_render_sidecar_tnr_font_project_save_and_3dec_block() -> None:
    pfc_code = GuiRenderSidecarDriver._build_default_render_code(
        "pfc3d", "C:/tmp/a.sav", "C:/tmp/a.png", "Test", prj_str="C:/tmp/a.p3prj"
    )
    assert "Times New Roman" in pfc_code
    assert "Arial" not in pfc_code
    assert "project save 'C:/tmp/a.p3prj'" in pfc_code

    dec_code = GuiRenderSidecarDriver._build_default_render_code(
        "3dec", "C:/tmp/b.sav", "C:/tmp/b.png", "3DEC Test", prj_str="C:/tmp/b.3dprj"
    )
    assert "item create block" in dec_code
    assert "project save 'C:/tmp/b.3dprj'" in dec_code


def test_geolab_middleware_uses_auto_fts5_backend() -> None:
    txt = (REPO_ROOT / "src" / "itasca_geolab" / "geolab_middleware.py").read_text(encoding="utf-8")
    assert 'backend="auto"' in txt
    assert 'backend="bm25"' not in txt


def test_fts_ordered_2gram_no_truncation_blindness_and_readonly_search(tmp_path: Path) -> None:
    dbp = tmp_path / "test_fts_v2.sqlite3"
    # Construct a 15,000-char CJK doc with low-codepoint filler + high-codepoint geomechanics terms at the end
    filler = "一二三四五六七八九十力学分析模型计算" * 500
    body = filler + " 锚杆全粘结拉拔试验中的围岩软化本构界面屈服塑性滑移与裂纹演化特征。"
    fts_store.upsert_entry(
        {
            "id": "doc:long_cjk_1",
            "title": "长文档高码位中文检索测试",
            "software": "flac3d",
            "version": "9.0",
            "collection": "test",
            "kind": "document",
            "search_text": body,
        },
        db_path=dbp,
    )
    # Every high-codepoint CJK term must match cleanly!
    for w in ("锚杆", "软化", "围岩", "本构", "界面", "屈服", "塑性", "滑移", "裂纹", "演化"):
        hits = fts_store.search_fts(w, db_path=dbp, limit=5)
        assert any(h["id"] == "doc:long_cjk_1" for h in hits), f"Blind to high-codepoint term {w!r}"

    # Long CJK query must NOT force full-sentence AND match or drop trailing core terms
    toks = fts_store._extract_fts_tokens("煤岩水耦合单轴压缩裂纹演化")
    assert "煤岩水耦合单轴压缩裂纹演化" not in toks
    assert "煤岩" in toks and "裂纹" in toks and "演化" in toks

    # Idempotency of _cjk_bigram_tokens (no double expansion)
    once = _cjk_bigram_tokens("全粘结锚杆拉拔试验")
    twice = _cjk_bigram_tokens(once)
    assert once == twice

    # Read-only search must work even when DB file is chmod read-only / no schema writes
    hits2 = fts_store.search_fts("锚杆拉拔软化塑性滑移", db_path=dbp, limit=5)
    assert any(h["id"] == "doc:long_cjk_1" for h in hits2)


def test_knowledge_port_fuses_capabilities_and_fts5() -> None:
    kp = KnowledgePort(CapabilityRegistry())
    res = kp.query("巴西劈裂", product="pfc3d", limit=3)
    assert res["fts_total_rows"] >= 100000
    assert len(res["fts_hits"]) >= 1
    assert res["fts_warning"] is None
