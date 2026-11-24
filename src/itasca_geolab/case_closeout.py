"""Pure thin shim forwarding to itasca_geolab.closeout.{assertions,closeout_service}."""
from __future__ import annotations

import socket  # preserved for test_case_workflow / test_s02_poteto_regression monkeypatches

from .case_workflow import catalog  # preserved for monkeypatch compatibility
from .closeout import assertions as _assertions
from .closeout import closeout_service as _service
from .closeout.assertions import (
    _bilingual_collision,
    _duplicate_export,
    _missing_recital,
    _next_actions_on_reject,
    _official_composition_mismatch,
    _port_open,
    _ports_to_check,
    _unreachable_recipe,
    _unlocalised_cn,
    _validate_case_projects,
    _validate_results_summary,
    closeout,
    closeout_own_case,
)
from .closeout.closeout_service import (
    _CASE_ID_PATTERN,
    _case_ids,
    _case_summary,
    register,
    run_closeout_bundle,
)


def __getattr__(name: str):
    if hasattr(_assertions, name):
        return getattr(_assertions, name)
    if hasattr(_service, name):
        return getattr(_service, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
