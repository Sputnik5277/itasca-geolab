"""Shared test doubles for the execution-identity contract.

A fake bridge that goes through the audited wrapper must echo the
``request_id`` the client stamped, exactly as a compliant bridge does. These
helpers keep the fixtures honest without each test re-implementing the echo.
"""

from __future__ import annotations

from typing import Any


def echo_request_id(response: Any, message: dict[str, Any]) -> Any:
    """Return ``response`` with the protocol's ``request_id`` echoed back.

    ``message`` is the outgoing payload after the client stamped its
    ``request_id``. A real bridge echoes that value; a fake that does not is a
    protocol violation and is rejected by the contract.
    """
    if isinstance(response, dict):
        return {**response, "request_id": message.get("request_id")}
    return response
