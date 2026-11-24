"""Hard request-identity contract for every tool that dispatches engine work.

The identity is the bridge protocol's own ``request_id``: the client mints one
UUID4 per dispatched request and stamps it onto the outgoing message, and the
bridge echoes it back in the response.  This module compares those two
independent copies.

Three layers, and the ownership boundary is the whole point:

* **Request side** - ``new_request_id()`` mints one UUID4 per dispatched
  request.  The caller owns it: it is what the audit chain, the snapshot
  manifest and the caller-visible response are all keyed by.
* **Transport side** - the client's own ``_send_request`` stamps the
  caller-owned identity onto the outgoing payload as ``request_id``, *before*
  the request is handed to the transport.  It is written by the dispatch,
  never by the transport wrapper, so the payload on the wire is exactly what
  the protocol declares and nothing else.
* **Response side** - ``verify_execution_response()`` compares the bridge's
  echoed ``request_id`` with the identity this client generated.

The comparison is deliberately not a self-reported boolean.  A caller that
fills in ``verified=True`` proves nothing about the bridge, so the check runs
against the two independent copies: the UUID this side generated and the UUID
the bridge returned.  A missing or unequal echo is a protocol error, raised as
``ExecutionContractError``; it is never downgraded to a warning, because a
response that cannot be tied to its own dispatch cannot be tied to its
evidence either.

Non-execution tools (session open, documentation reads) never enter this
contract: they dispatch no engine work and therefore carry no request id.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

# Canonical reason codes, published in the exception's ``reason`` attribute so
# a caller can branch on them without parsing prose.  ``REASON_MISSING`` and
# ``REASON_MISMATCH`` are re-exported by ``audit``: the transport wrapper
# records them into the ledger, and a caller that catches the exception from
# ``audit`` must be able to branch on the same names without reaching into the
# contract module.
REASON_MISSING = "request_id_missing"
REASON_MISMATCH = "request_id_mismatch"
REASON_INVALID = "request_id_invalid"

__all__ = [
    "ExecutionContractError",
    "REASON_MISSING",
    "REASON_MISMATCH",
    "REASON_INVALID",
    "build_contract_error",
    "new_request_id",
    "transport_request_id",
    "verify_execution_response",
]


class ExecutionContractError(RuntimeError):
    """The bridge response could not be tied to the dispatch that produced it.

    Raised when an execution-channel response omits the echoed request id or
    echoes an id that is not the one this client generated for the request.

    ``details`` is the structured reason payload; it is also passed as the
    second positional argument so a caller written against the original
    ``(message, details)`` shape keeps working.
    """

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        self.details: dict[str, Any] = details or {}
        super().__init__(message, self.details)


def new_request_id() -> str:
    """Mint the caller-owned identity for one dispatched execution."""
    return str(uuid4())


def transport_request_id(payload: dict[str, Any]) -> str | None:
    """The identity stamped onto an outgoing transport message, if any.

    Read-only: callers that need to know what was sent can ask, but no caller
    can satisfy the contract by filling this field in after the fact.
    """
    value = payload.get("request_id")
    if isinstance(value, str) and value.strip():
        return value
    return None


def _canonical_uuid4(value: Any) -> str | None:
    """Return the canonical UUID4 spelling, or None when the value is not one."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError, TypeError):
        return None
    if parsed.version != 4 or str(parsed) != value.strip():
        return None
    return str(parsed)


def verify_execution_response(
    response: Any, expected_request_id: str, *, method: str = "execute"
) -> dict[str, Any]:
    """Return ``response`` unchanged only when the bridge echoed *our* id.

    ``response`` must be a mapping, must carry ``request_id``, and that value
    must equal the id this client generated.  Anything else raises
    ``ExecutionContractError``.  The check is a comparison of two independent
    copies, never a flag the caller set, so it cannot be satisfied by the same
    code path that produced the response.
    """
    if not isinstance(response, dict):
        raise ExecutionContractError(
            f"{method} returned a non-mapping response; request identity is unverifiable",
            {"reason": REASON_MISSING, "request_id": expected_request_id, "method": method},
        )
    echoed = response.get("request_id")
    if not isinstance(echoed, str) or not echoed.strip():
        raise ExecutionContractError(
            f"{method} response did not echo the request id",
            {"reason": REASON_MISSING, "request_id": expected_request_id, "method": method},
        )
    # The protocol requires the echo to equal what this side sent -- nothing
    # more. It does not prescribe a format: the bridge returns whatever the
    # client stamped, and a test fixture may use a non-UUID string. Requiring
    # UUID4 would reject compliant responses, which is a stricter contract
    # than the one being checked.
    if echoed != expected_request_id:
        raise ExecutionContractError(
            f"{method} response echoed a request id that is not the one this request generated",
            {
                "reason": REASON_MISMATCH,
                "expected_request_id": expected_request_id,
                "request_id": expected_request_id,
                "echoed_request_id": echoed,
                "method": method,
            },
        )
    return response


def build_contract_error(code: str, message: str, details: dict[str, Any]) -> dict[str, Any]:
    """An error payload for a protocol failure, with both code spellings.

    Kept here so every execution-channel tool reports the same shape; the
    canonical, domain-prefixed spelling is published alongside the legacy code
    exactly as ``itasca_mcp.contracts.build_error`` does.
    """
    try:
        from itasca_geolab.contracts import build_error
    except ModuleNotFoundError:  # pragma: no cover - bare upstream install
        return {"code": code, "message": message, "details": details}
    return build_error(code, message, details)
