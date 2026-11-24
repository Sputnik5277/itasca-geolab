"""Isolated contract fixtures for conservative E1 fusion and evidence capture."""

from __future__ import annotations

import importlib
import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest


@pytest.fixture
def modules(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Any, Any]:
    # Set the storage boundary before importing any E1 code; no production IO.
    monkeypatch.setenv("ITASCA_E1_TEST_ROOT", str(tmp_path))
    evidence = importlib.import_module("itasca_personal.evidence")
    envelope = importlib.import_module("itasca_personal.envelope_v2")
    return evidence, envelope


def _source(name: str, *, raw_state: str = "completed", group: str | None = None, **changes: Any) -> dict[str, Any]:
    value = {
        "queried": True,
        "status": "ok",
        "reason": None,
        "observed_at": "2026-11-02T22:00:00+08:00",
        "started_at": None,
        "ended_at": None,
        "attempts": [],
        "observation_id": f"observation-{name}",
        "target_ref": {
            "execution_id": "fixture-execution",
            "endpoint_key": "fixture-endpoint",
            "task_id": "123456",
            "window_id": "window-1",
            "binding_status": "bound",
        },
        "independence_group": group or ("bridge_task_manager" if name in {"bridge", "log"} else name),
        "complete": True,
        "raw_state": raw_state,
        "evidence_refs": [],
        "source_error": None,
        "supports": "success",
        "start_time": 1793627900,
        "end_time": 1793628000,
    }
    value.update(changes)
    return value


def _provenance(evidence: Any, raw_state: str = "completed") -> dict[str, Any]:
    result = evidence.blank_provenance()
    result["bridge"] = _source("bridge", raw_state=raw_state)
    return result


def test_placeholders_are_fixed_fresh_and_have_no_invented_times(modules: tuple[Any, Any]) -> None:
    evidence, _ = modules
    result = evidence.blank_provenance()
    assert set(result) == {"bridge", "artifact"}
    assert result["artifact"]["status"] == "missing"
    assert all(source["observed_at"] is None for source in result.values())
    result["bridge"]["attempts"].append("mutation")
    assert evidence.blank_provenance()["bridge"]["attempts"] == []


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("failed", "FAILED"),
        ("interrupted", "INTERRUPTED"),
        ("pending", "RUNNING"),
        ("running", "RUNNING"),
        ("not_found", "UNKNOWN"),
        ("new_vendor_state", "UNKNOWN"),
    ],
)
def test_registry_states(modules: tuple[Any, Any], raw: str, expected: str) -> None:
    evidence, _ = modules
    result = evidence.fuse(_provenance(evidence, raw))
    assert result["state"] == expected
    assert result["observed_task_state"] == raw
    if expected == "RUNNING":
        assert "runtime_continuity_unverified" in result["reason_codes"]


@pytest.mark.parametrize("raw", ["failed", "interrupted"])
@pytest.mark.parametrize("end_time", [None, "", False, "invalid", float("nan")])
def test_no_terminal_from_missing_or_untrusted_task_end(modules: tuple[Any, Any], raw: str, end_time: Any) -> None:
    evidence, _ = modules
    result = _provenance(evidence, raw)
    result["bridge"].update(end_time=end_time, ended_at="2026-11-02T22:00:00+08:00")
    fused = evidence.fuse(result)
    assert fused["state"] == "UNKNOWN"
    if raw == "failed":
        assert fused["failure_observed"] is True
        if end_time in (None, ""):
            assert fused["loss_status"] == "suspected"
        else:
            assert "loss_status" not in fused


@pytest.mark.parametrize("raw", ["failed", "interrupted", "completed"])
@pytest.mark.parametrize(
    "start,end,reason",
    [
        (200, 100, "task_time_order_conflict"),
        (None, 100, "task_start_time_missing"),
        ("", 100, "task_start_time_missing"),
        (True, 100, "task_start_time_invalid"),
        (False, 100, "task_start_time_invalid"),
        (float("nan"), 100, "task_start_time_invalid"),
        (float("inf"), 100, "task_start_time_invalid"),
        (float("-inf"), 100, "task_start_time_invalid"),
        ("bad", 100, "task_start_time_invalid"),
        (100, True, "task_end_time_invalid"),
        (100, float("inf"), "task_end_time_invalid"),
        (100, None, "task_end_time_missing"),
        (100, "   ", "task_end_time_missing"),
        ("bad", None, "task_start_time_invalid"),
        ("2026-11-02T02:00:00", "2026-11-02T03:00:00Z", "task_start_time_invalid"),
        ("2026-11-02T02:00:00Z", "2026-11-02T03:00:00", "task_end_time_invalid"),
        ("2026-11-02T10:00:00+08:00", "2026-11-02T01:00:00Z", "task_time_order_conflict"),
        pytest.param(10**1000, 100, "task_start_time_invalid", id="oversized-integer"),
    ],
)
def test_r1_invalid_or_inverted_task_times_never_establish_terminal(
    modules: tuple[Any, Any], raw: str, start: Any, end: Any, reason: str
) -> None:
    evidence, _ = modules
    provenance = _provenance(evidence, raw)
    provenance["bridge"].update(start_time=start, end_time=end)
    if raw == "completed":
        provenance["artifact"] = _source("artifact")
    original = deepcopy(provenance)
    fused = evidence.fuse(provenance)
    assert fused["state"] == "UNKNOWN"
    assert reason in fused["reason_codes"]
    assert fused["failure_observed"] is (raw == "failed")
    if raw == "failed" and (end is None or isinstance(end, str) and not end.strip()):
        assert fused["loss_status"] == "suspected"
    else:
        assert "loss_status" not in fused
    # Do not replace bridge times with local observation times or parsed values.
    assert provenance == original


@pytest.mark.parametrize(
    "raw,expected", [("failed", "FAILED"), ("interrupted", "INTERRUPTED"), ("completed", "SUCCEEDED")]
)
@pytest.mark.parametrize(
    "start,end",
    [
        (100, 200),
        (100, 100),
        (100.25, 100.5),
        ("100", "200"),
        ("2026-11-02T10:00:00+08:00", "2026-11-02T03:00:00Z"),
        ("2026-11-02T10:00:00+08:00", "2026-11-02T02:00:00+00:00"),
        (1793584800, "2026-11-02T11:00:00+08:00"),
    ],
)
def test_r1_valid_task_times_compare_only_within_the_source(
    modules: tuple[Any, Any], raw: str, expected: str, start: Any, end: Any
) -> None:
    evidence, _ = modules
    provenance = _provenance(evidence, raw)
    provenance["bridge"].update(start_time=start, end_time=end, observed_at="1990-01-01T00:00:00+08:00")
    if raw == "completed":
        provenance["artifact"] = _source("artifact")
    assert evidence.fuse(provenance)["state"] == expected


def test_completed_requires_two_different_source_groups(modules: tuple[Any, Any]) -> None:
    evidence, _ = modules
    result = _provenance(evidence)
    assert evidence.fuse(result)["state"] == "UNKNOWN"
    result["log"] = _source("log")
    assert evidence.fuse(result)["independent_sources"] == 1
    assert evidence.fuse(result)["state"] == "UNKNOWN"
    result["artifact"] = _source("artifact")
    fused = evidence.fuse(result)
    assert fused["state"] == "SUCCEEDED"
    assert fused["independent_sources"] == 2  # Synthetic fusion, not runtime acceptance.


def test_sources_complete_requires_every_source_to_be_queried_and_complete(modules: tuple[Any, Any]) -> None:
    evidence, _ = modules
    result = _provenance(evidence)
    assert evidence.sources_complete(result) is False
    result["artifact"] = _source("artifact")
    assert evidence.sources_complete(result) is True
    assert evidence.fuse(result)["state"] == "SUCCEEDED"
    result["artifact"]["complete"] = False
    assert evidence.sources_complete(result) is False
    result["artifact"].update(complete=True, queried=False)
    assert evidence.sources_complete(result) is False


@pytest.mark.parametrize("binding", ["registry_only", "unbound", "stale"])
def test_unbound_or_stale_success_is_not_a_vote(modules: tuple[Any, Any], binding: str) -> None:
    evidence, _ = modules
    result = _provenance(evidence)
    result["artifact"] = _source("artifact")
    result["artifact"]["target_ref"]["binding_status"] = binding
    assert evidence.fuse(result)["state"] == "UNKNOWN"


@pytest.mark.parametrize(
    "field,value",
    [
        ("execution_id", "other-execution"),
        ("endpoint_key", "other-endpoint"),
        ("task_id", "654321"),
        ("window_id", "older-window"),
    ],
)
def test_identity_and_window_conflict(modules: tuple[Any, Any], field: str, value: str) -> None:
    evidence, _ = modules
    result = _provenance(evidence, "failed")
    result["artifact"] = _source("artifact")
    result["artifact"]["target_ref"][field] = value
    fused = evidence.fuse(result)
    assert fused["state"] == "UNKNOWN"
    assert fused["failure_observed"] is True


def test_success_artifact_cannot_cover_failure_and_explicit_conflict_preserves_failure(
    modules: tuple[Any, Any],
) -> None:
    evidence, _ = modules
    result = _provenance(evidence, "failed")
    result["artifact"] = _source("artifact")
    assert evidence.fuse(result)["state"] == "FAILED"
    result["artifact"]["status"] = "conflict"
    fused = evidence.fuse(result)
    assert fused["state"] == "UNKNOWN" and fused["failure_observed"] is True


@pytest.mark.parametrize("raw", ["running", "pending", "completed", "failed"])
def test_historical_observations_stay_unknown_and_unmodified(modules: tuple[Any, Any], raw: str) -> None:
    evidence, _ = modules
    result = _provenance(evidence, raw)
    original = deepcopy(result)
    fused = evidence.fuse(result, historical=True)
    assert fused["state"] == "UNKNOWN"
    assert fused["observed_task_state"] == raw
    assert "freshness_unverified" in fused["reason_codes"]
    assert result == original
    assert "observed_at" not in fused


def test_incomplete_or_absent_registry_never_succeeds(modules: tuple[Any, Any]) -> None:
    evidence, _ = modules
    result = _provenance(evidence)
    result["artifact"] = _source("artifact", complete=False)
    assert evidence.fuse(result)["state"] == "UNKNOWN"
    result["artifact"] = _source("artifact")
    result["bridge"]["status"] = "timeout"
    assert evidence.fuse(result)["state"] == "UNKNOWN"


def test_v2_separates_call_success_execution_and_validity(modules: tuple[Any, Any]) -> None:
    _, envelope = modules
    success = envelope.build_v2("itasca_run_status", ok=True, state="FAILED", error={"code": "ignored"})
    assert "error" not in success
    assert success["state"] == "FAILED" and success["ok"] is True
    for name in ("itasca_session_open",):
        failure = envelope.build_v2(name, ok=False, state="FAILED", execution_id="ignored")
        assert failure["state"] == "NOT_APPLICABLE" and failure["execution_id"] is None
        assert failure["error"]["code"] == "operation_failed"
        assert failure["validity"] == {"model": "unknown", "scientific": "not_evaluated"}


@pytest.mark.parametrize("length", [9000, 17000])
def test_long_multibyte_response_is_preserved_before_summary(modules: tuple[Any, Any], length: int) -> None:
    evidence, envelope = modules
    raw = "煤" * length
    source = _provenance(evidence, "failed")
    source["bridge"]["output"] = raw
    result = envelope.build_v2(
        "itasca_run_status",
        ok=True,
        state="FAILED",
        data={"provenance": source, "failure_observed": True},
        logs={"tail": raw, "complete": False, "truncated": True, "continuation": {"skip_newest": 8}},
        evidence=[{"evidence_id": str(index), "summary": raw} for index in range(12)],
    )
    index = result["data"]["evidence_index"]
    assert result["state"] == "FAILED" and result["ok"] is True
    assert len(result["evidence"]) <= 8
    assert index["total_count"] == 12 and index["inline_complete"] is False
    reference = index["source_ref"]
    assert reference["access"] == "local_operator_only"
    assert reference["capture_complete"] is True and reference["upstream_complete"] is False
    captured = json.loads(Path(reference["path"]).read_text(encoding="utf-8"))
    assert captured["logs"]["tail"] == raw
    assert len(captured["evidence"]) == 12
    assert set(result["data"]["provenance"]) == {"bridge", "artifact"}
    assert len(json.dumps(result, ensure_ascii=False, separators=(",", ":"))) <= 8000
    assert result["logs"]["continuation"] == {"skip_newest": 8}


def test_evidence_overflow_preserves_even_small_items(modules: tuple[Any, Any]) -> None:
    _, envelope = modules
    result = envelope.build_v2("itasca_run_status", ok=True, state="UNKNOWN", evidence=list(range(9)))
    index = result["data"]["evidence_index"]
    assert index["total_count"] == 9 and index["inline_complete"] is False
    assert json.loads(Path(index["source_ref"]["path"]).read_text(encoding="utf-8"))["evidence"] == list(range(9))


@pytest.mark.parametrize("tool,expected", [("itasca_run_status", "UNKNOWN")])
def test_capture_failure_is_not_success_and_retains_failure_sources(
    modules: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch, tool: str, expected: str
) -> None:
    evidence, envelope = modules

    def fail(_: object) -> None:
        raise OSError("fixture disk full")

    monkeypatch.setattr(envelope, "store_evidence", fail)
    result = envelope.build_v2(
        tool, ok=True, state="FAILED", data={"provenance": _provenance(evidence, "failed"), "raw": "x" * 17000}
    )
    assert result["ok"] is False and result["state"] == expected
    assert result["error"]["code"] == "evidence_capture_failed"
    assert result["data"]["failure_observed"] is True
    assert result["data"]["provenance"]["bridge"]["raw_state"] == "failed"
    assert set(result["data"]["provenance"]) == {"bridge", "artifact"}
    assert result["data"]["evidence_index"]["capture_complete"] is False


def test_large_adapter_dictionaries_keep_source_gaps_bounded(modules: tuple[Any, Any]) -> None:
    evidence, envelope = modules
    provenance = _provenance(evidence)
    provenance["artifact"] = _source("artifact")
    bulky = {str(index): "x" * 1000 for index in range(100)}
    provenance["bridge"]["adapter_detail"] = bulky
    provenance["bridge"]["source_error"] = {"code": "partial", "details": bulky}
    result = envelope.build_v2(
        "itasca_run_status",
        ok=True,
        state="UNKNOWN",
        data={"provenance": provenance, "reason_codes": ["single_independent_source"], "details": bulky},
        warnings=[{"code": "partial", "message": "Partial source", "details": bulky}],
        logs={"tail": "", "complete": False, "continuation": {"skip_newest": 12}},
    )
    assert len(json.dumps(result, ensure_ascii=False, separators=(",", ":"))) <= 8000
    assert result["data"]["reason_codes"] == ["single_independent_source"]
    assert set(result["data"]["provenance"]) == {"bridge", "artifact"}
    artifact = result["data"]["provenance"]["artifact"]
    assert artifact["supports"] == "success"
    assert artifact["complete"] is True
    assert artifact["target_ref"]["binding_status"] == "bound"
    assert artifact["start_time"] == 1793627900
    assert artifact["end_time"] == 1793628000
    assert result["logs"]["continuation"] == {"skip_newest": 12}
    captured = json.loads(Path(result["data"]["evidence_index"]["source_ref"]["path"]).read_text(encoding="utf-8"))
    assert captured["data"]["provenance"]["bridge"]["adapter_detail"] == bulky


def test_controlled_store_json_uuid_and_no_serialization_false_success(
    modules: tuple[Any, Any], tmp_path: Path
) -> None:
    evidence, _ = modules
    payload = {"opaque_path": "E:/do-not-probe/original.sav", "value": "煤"}
    reference = evidence.store_evidence(payload)
    path = Path(reference["path"])
    assert path.parent == tmp_path / "e1-evidence"
    assert UUID(reference["evidence_id"]).version == 4
    assert json.loads(path.read_text(encoding="utf-8")) == payload
    with pytest.raises(TypeError):
        evidence.store_evidence({"not_json": object()})


@pytest.mark.parametrize("bad", ["E:/forbidden", "D:/allowed/../escape", "\\\\server\\share\\folder"])
def test_rejected_roots_are_lexical_before_any_stat(
    modules: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    evidence, _ = modules

    def forbidden_stat(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("lexically rejected path must not be probed")

    monkeypatch.setattr(Path, "lstat", forbidden_stat)
    monkeypatch.setattr(Path, "stat", forbidden_stat)
    with pytest.raises(ValueError, match="local absolute"):
        evidence.store_evidence({}, root=Path(bad))


def test_reparse_parent_is_rejected_without_following_target(
    modules: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    evidence, _ = modules
    ledger = importlib.import_module("itasca_personal.ledger")
    directory = tmp_path / "e1-evidence"
    directory.mkdir()
    original = Path.lstat

    def reparse(path: Path, *args: Any, **kwargs: Any) -> Any:
        result = original(path, *args, **kwargs)
        if path == directory:

            class ReparseStat:
                st_mode = result.st_mode
                st_file_attributes = 0x400

            return ReparseStat()
        return result

    monkeypatch.setattr(Path, "lstat", reparse)
    with pytest.raises(ValueError, match="reparse"):
        evidence.store_evidence({})
    assert ledger.data_root() == tmp_path


def test_atomic_publication_failure_does_not_return_a_reference(
    modules: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    evidence, _ = modules

    def fail_link(*args: Any, **kwargs: Any) -> None:
        raise OSError("fixture publish failure")

    monkeypatch.setattr(os, "link", fail_link)
    with pytest.raises(OSError, match="publish failure"):
        evidence.store_evidence({"received": True})
    assert list((tmp_path / "e1-evidence").glob("*.json")) == []
    assert len(list((tmp_path / "e1-evidence").glob(".*.tmp"))) == 1


def test_registered_reference_metadata_reports_missing_capture(modules: tuple[Any, Any]) -> None:
    evidence, _ = modules
    reference = evidence.store_evidence({"received": "fixture"})
    assert evidence.check_reference(reference)["status"] == "ok"
    Path(reference["path"]).unlink()
    checked = evidence.check_reference(reference)
    assert checked["status"] == "missing" and checked["capture_complete"] is False


@pytest.mark.parametrize("path", ["E:/forbidden/file.json", "D:/allowed/../file.json", "\\\\server\\share\\file.json"])
def test_reference_path_mismatch_rejected_before_stat(
    modules: tuple[Any, Any],
    monkeypatch: pytest.MonkeyPatch,
    path: str,
) -> None:
    evidence, _ = modules
    reference = evidence.store_evidence({})

    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("mismatching reference was probed")

    monkeypatch.setattr(Path, "lstat", forbidden)
    assert evidence.check_reference({**reference, "path": path})["status"] == "unbound"


def test_r1_nonfinite_time_failure_envelope_is_still_valid_json(modules: tuple[Any, Any]) -> None:
    evidence, envelope = modules
    provenance = _provenance(evidence, "failed")
    provenance["bridge"]["start_time"] = float("nan")
    result = envelope.build_v2(
        "itasca_run_status", ok=True, state="UNKNOWN", data={"provenance": provenance, "failure_observed": True}
    )
    assert result["ok"] is False and result["error"]["code"] == "evidence_capture_failed"
    json.dumps(result, allow_nan=False)
    assert result["data"]["failure_observed"] is True
