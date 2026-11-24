"""Error codes keep their legacy text and gain a domain.

The layer had 49 codes with no prefix, so ``bridge_unavailable`` and
``command_not_found`` sat in one namespace and a caller could not tell a
transport failure from a lookup failure without reading the message.

Adding domains would be a breaking change if it replaced the old strings: fifty
existing tests assert ``error["code"] == "protocol_error"`` and every agent
that branches on a code would stop matching. So the legacy value stays primary
and the canonical name is carried alongside. These tests pin both halves - the
old string must survive, and the new one must actually be present.
"""

from __future__ import annotations

import pytest

from itasca_personal.contracts import build_error, build_ok
from itasca_personal.terminology import (
    canonical_error_code,
    is_known_error_code,
    legacy_error_code,
    standardize_error,
)


@pytest.mark.parametrize(
    "legacy,canonical",
    [
        ("bridge_unavailable", "itasca_bridge_unavailable"),
        ("case_closeout_rejected", "itasca_case_closeout_rejected"),
        ("unsupported_version", "itasca_doc_unsupported_version"),
        ("command_not_found", "itasca_doc_command_not_found"),
        ("gui_job_failed", "itasca_gui_job_failed"),
        ("unknown_session", "itasca_observer_session_unknown"),
        ("personal_search_failed", "itasca_personal_search_failed"),
        ("official_plots_decode_failed", "itasca_plot_decode_failed"),
        ("submission_failed", "itasca_task_submission_failed"),
    ],
)
def test_every_sampled_code_maps_to_a_domain(legacy, canonical):
    assert canonical_error_code(legacy) == canonical
    assert canonical.startswith("itasca_")
    assert "_" in canonical[len("itasca_"):]


def test_already_canonical_code_is_left_alone():
    """A code that already carries a domain must not gain a second one."""
    assert canonical_error_code("itasca_doc_command_not_found") == "itasca_doc_command_not_found"


def test_unknown_code_is_reported_as_such_rather_than_guessed():
    """A code with no mapping must not be silently given a wrong domain."""
    assert canonical_error_code("something_we_never_saw") == "something_we_never_saw"
    assert not is_known_error_code("something_we_never_saw")
    assert is_known_error_code("bridge_unavailable")


def test_build_error_keeps_the_legacy_code_and_adds_the_canonical_one():
    """The contract callers already rely on must not change shape."""
    envelope = build_error("bridge_unavailable", "Itasca bridge unavailable")
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "bridge_unavailable"
    assert envelope["error"]["details"]["canonical_code"] == "itasca_bridge_unavailable"


def test_build_error_without_a_mapping_does_not_invent_a_canonical_code():
    envelope = build_error("brand_new_failure", "no mapping exists")
    assert envelope["error"]["code"] == "brand_new_failure"
    assert "canonical_code" not in (envelope["error"].get("details") or {})


def test_build_ok_never_carries_an_error():
    envelope = build_ok({"rows": []})
    assert envelope["ok"] is True
    assert envelope.get("error") is None


def test_standardize_error_builds_a_tool_error_with_both_spellings():
    """``standardize_error`` constructs a ToolError; it does not rewrite one."""
    error = standardize_error("unknown_session", "session not known", {"session_id": "nope"})
    assert error["code"] == "unknown_session"
    assert error["message"] == "session not known"
    assert error["details"]["session_id"] == "nope"
    assert error["details"]["canonical_code"] == "itasca_observer_session_unknown"


def test_legacy_error_code_round_trips_for_mapped_codes():
    assert legacy_error_code("itasca_doc_command_not_found") == "command_not_found"


def test_the_observer_envelope_carries_the_canonical_code_too():
    """The v2 observer path builds its envelope separately from build_error."""
    from itasca_personal.envelope_v2 import build_v2

    payload = build_v2(
        "itasca_run_status",
        ok=False,
        state="UNKNOWN",
        error={"code": "registry_unavailable", "message": "No observation available"},
    )
    assert payload["error"]["code"] == "registry_unavailable"
    assert payload["error"]["canonical_code"] == "itasca_observer_registry_unavailable"


def test_a_hand_built_gui_error_reaches_the_same_mapping():
    """gui_job used to assemble error dicts by hand, outside the shared helper.

    ``_error_envelope`` returns the inner error object, not a full envelope.
    """
    from itasca_personal.gui_job import _error_envelope

    error = _error_envelope("close_release_unconfirmed", "release not confirmed", {"job": "x"})
    assert error["code"] == "close_release_unconfirmed"
    assert error["canonical_code"].startswith("itasca_gui_")
