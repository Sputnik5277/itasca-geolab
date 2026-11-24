"""Personal snapshot-manifest wrapper around upstream itasca_execute_task.

Extracted out of ``src/itasca_mcp/tools/execute_task.py`` during Wave 1 decoupling
so upstream ``itasca_mcp`` carries zero reverse imports of ``itasca_geolab``.
"""
from __future__ import annotations

import asyncio
import functools
import uuid
from typing import Annotated, Any, cast
from pydantic import Field

from itasca_mcp.bridge import get_bridge_client
from itasca_mcp.bridge.context import fetch_bridge_context, with_context
from itasca_mcp.contracts import build_ok
from itasca_mcp.formatting import build_bridge_error, build_operation_error

from .contracts import build_error

def _task_context(func: Any) -> Any:
    """Keep the upstream context behaviour, except before failed preparation."""
    ordinary = with_context(func)

    @functools.wraps(func)
    async def wrapped(*args: Any, **kwargs: Any) -> dict[str, Any]:
        enabled = kwargs.get("snapshot_enabled", args[2] if len(args) > 2 else False)
        outputs = kwargs.get("output_files", args[4] if len(args) > 4 else None)
        if not enabled and outputs is None:
            return await ordinary(*args, **kwargs)
        result = cast(dict[str, Any], await func(*args, **kwargs))
        if result.get("error", {}).get("code") != "snapshot_prepare_failed":
            try:
                context = await fetch_bridge_context()
                if context:
                    result["_context"] = context
            except Exception:
                pass
        return result

    return wrapped


async def _snapshot_task(
    entry_script: str, description: str, dependencies: list[str] | None, output_files: list[str] | None = None
) -> dict[str, Any]:
    # Imports are deliberately lazy: ordinary upstream calls need no personal package.
    from itasca_mcp.config import get_bridge_config
    from itasca_geolab import audit, snapshot

    manifest_id, execution_id = str(uuid.uuid4()), str(uuid.uuid4())
    refs: list[dict[str, Any]] = []
    outputs: list[dict[str, Any]] = []
    manifest_ref: dict[str, Any] | None = None
    endpoint = ""
    try:
        endpoint = get_bridge_config().url.rstrip("/")
        manifest_ref = snapshot.prepare(entry_script, dependencies, manifest_id, refs, output_files, outputs)
        event_context = {"execution_id": execution_id, "endpoint_key": endpoint}
        if not audit.write_event(
            event_context,
            "snapshot_manifest",
            {
                "manifest_id": manifest_id,
                "manifest_ref": manifest_ref,
                "input_count": len(refs),
                "inputs": refs,
                "output_files": outputs if output_files is not None else None,
                "result_event_id": str(uuid.uuid4()) if output_files is not None else None,
            },
        ):
            raise RuntimeError("snapshot_manifest event was not committed")
    except Exception as exc:
        return build_error(
            "snapshot_prepare_failed",
            "Snapshot preparation failed; task was not submitted",
            {
                "reason": str(exc),
                "manifest_id": manifest_id,
                "execution_id": execution_id,
                "manifest_ref": manifest_ref,
                "artifacts": refs,
            },
        )

    association: dict[str, Any] = {
        "manifest_id": manifest_id,
        "execution_id": execution_id,
        "manifest_ref": manifest_ref,
        "coverage": "declared_inputs_only",
        "actual_execution_source_match": "unverified",
        "task_id": None,
        "output_files": outputs if output_files is not None else None,
    }
    context_token = snapshot.snapshot_context.set(
        snapshot.SnapshotContext(manifest_id, execution_id, endpoint, manifest_ref["path"])
    )
    failure_token = snapshot.audit_failed.set(False)

    def bind(outcome: str) -> None:
        try:
            durable = audit.write_event(
                {"execution_id": execution_id, "endpoint_key": endpoint, "task_id": association["task_id"]},
                "task_binding",
                {
                    "manifest_id": manifest_id,
                    "manifest_ref": manifest_ref,
                    "outcome": outcome,
                    "bridge_instance": association.get("bridge_instance"),
                },
            )
        except Exception:
            durable = False
        reasons = []
        if not durable:
            reasons.append("task_binding_not_persisted")
        if snapshot.audit_failed.get():
            reasons.append("execution_audit_not_persisted")
        if association.get("audit_wrapper_matched") is False:
            reasons.append("audit_wrapper_not_matched")
        association["evidence_degraded"] = bool(reasons)
        association["evidence_degraded_reasons"] = reasons
        association["submission_outcome"] = outcome

    def attach(result: dict[str, Any]) -> dict[str, Any]:
        target = result["data"] if result["ok"] else result["error"].setdefault("details", {})
        target["snapshot"] = association
        if not result["ok"]:
            target["action"] = "Inspect task and bridge state before any retry; do not automatically resend."
        return result

    try:
        try:
            client = await get_bridge_client()
        except asyncio.CancelledError:
            bind("not_submitted")
            raise
        except Exception as exc:
            bind("not_submitted")
            return attach(build_bridge_error(exc))
        association["audit_wrapper_matched"] = bool(
            str(getattr(client, "url", "")).rstrip("/") == endpoint
            and getattr(client.execute_task, "_e1_audited", False)
        )
        task_id = uuid.uuid4().hex[:6]
        association["task_id"] = task_id
        try:
            response = await client.execute_task(script_path=entry_script, description=description, task_id=task_id)
        except asyncio.CancelledError:
            bind("unknown")
            raise
        except Exception as exc:
            bind("unknown")
            return attach(build_bridge_error(exc, task_id=task_id))
        status = response.get("status") if isinstance(response, dict) else None
        message = response.get("message") if isinstance(response, dict) else None
        instance = response.get("bridge_instance") if isinstance(response, dict) else None
        association["bridge_instance"] = instance if isinstance(instance, dict) else None
        status = status if isinstance(status, str) else "unknown"
        message = message if isinstance(message, str) else ""
        bind("pending" if status == "pending" else "unknown")
        if status != "pending":
            return attach(
                build_operation_error(
                    status or "submission_failed", message or "Task submission rejected by bridge", task_id=task_id
                )
            )
        return attach(
            build_ok(
                {
                    "task_id": task_id,
                    "entry_script": entry_script,
                    "description": description,
                    "task_status": "pending",
                    "message": message or "submitted",
                }
            )
        )
    finally:
        snapshot.audit_failed.reset(failure_token)
        snapshot.snapshot_context.reset(context_token)




async def execute_task_with_snapshot(
    entry_script: str,
    description: str = "",
    snapshot_enabled: bool = False,
    dependencies: list[str] | None = None,
    output_files: list[str] | None = None,
) -> dict[str, Any]:
    """Execute an Itasca script task with optional personal snapshot manifest."""
    if snapshot_enabled:
        return await _snapshot_task(entry_script, description, dependencies, output_files)
    if output_files is not None:
        return build_error(
            "snapshot_required_for_outputs",
            "output_files requires snapshot_enabled=True",
        )
    client = await get_bridge_client()
    task_id = str(uuid.uuid4())
    try:
        response = await client.execute_task(
            script_path=entry_script,
            description=description,
            task_id=task_id,
        )
    except Exception as exc:
        return build_bridge_error(exc, "Task submission failed")
    if response.get("status") == "error":
        return build_operation_error(response, "Task submission failed")
    data = response.get("data") if isinstance(response.get("data"), dict) else response
    return build_ok(data)


def register(mcp: Any) -> None:
    """Register personal snapshot-enabled execute_task wrapper on an isolated FastMCP instance."""
    @mcp.tool()
    @_task_context
    async def itasca_execute_task(
        entry_script: str,
        description: str,
        snapshot_enabled: Annotated[bool, Field(default=False)] = False,
        dependencies: Annotated[list[str] | None, Field(default=None)] = None,
        output_files: Annotated[list[str] | None, Field(default=None)] = None,
    ) -> dict[str, Any]:
        return await execute_task_with_snapshot(
            entry_script=entry_script,
            description=description,
            snapshot_enabled=snapshot_enabled,
            dependencies=dependencies,
            output_files=output_files,
        )
