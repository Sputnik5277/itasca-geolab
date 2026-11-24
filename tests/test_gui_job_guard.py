"""P2-2 regression tests: resident GUI ownership protection guard (Batch 4B Pitfall 9)."""
from __future__ import annotations

from itasca_personal.gui_job import should_dispatch_gui_stop


def test_resident_gui_never_stopped_when_reused_or_kept_open() -> None:
    # Reused external resident GUI -> MUST NOT dispatch stop
    allow, reason = should_dispatch_gui_stop({"started": False, "port": 9012}, keep_gui_open=False)
    assert allow is False
    assert reason == "reused_external_resident_gui"

    # Owned GUI explicitly requested to stay open -> MUST NOT dispatch stop
    allow2, reason2 = should_dispatch_gui_stop({"started": True, "port": 9012}, keep_gui_open=True)
    assert allow2 is False
    assert reason2 == "kept_open_by_request"

    # Owned GUI with default keep_gui_open=False -> stop allowed
    allow3, reason3 = should_dispatch_gui_stop({"started": True, "port": 9012}, keep_gui_open=False)
    assert allow3 is True
    assert reason3 == "owned_gui_stop_allowed"
