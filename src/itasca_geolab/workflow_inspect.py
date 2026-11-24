"""Read-only workflow navigation; delegates evidence replay to a pure reader."""

from __future__ import annotations

from .bridge_capabilities import probe_bridge_capabilities

from copy import deepcopy
from pathlib import Path
from typing import Literal

from mcp.types import ToolAnnotations
from pydantic import Field

from .workflow_evidence import InspectionError, inspect_evidence

# Behavioral recipes only. Quantity IDs/units/providers come from discover(),
# and action registration is checked against the serving FastMCP instance.
FEATURES = {
    "existing_observations": {
        "goal": "Discover and read quantities from an existing matching checkpoint",
        "tools": ["itasca_module_runtime", "itasca_history_read"],
        "preconditions": ["choose source family/branch/stage", "observation requires the owning idle job and a completed matching checkpoint"],
        "templates": [
            {"tool": "itasca_module_runtime", "arguments": {"action": "catalog", "family": "<family>"}},
            {"tool": "itasca_module_runtime", "arguments": {"action": "observe", "plan_id": "<plan_id>", "job_id": "<owning_job_id>", "quantity_ids": ["<catalog_quantity_id>"]}},
        ],
        "effects": "catalog is source-only; observe calls engine getters and writes an observations artifact; neither advances cycles",
        "observe": ["availability and source/unit/sign/object/component/stage", "history sample_count/value_cycle versus current cycle", "snapshot is one current value, never an invented history"],
        "verify": ["compare binding to official source and matching checkpoint", "inspect returned samples artifact only when necessary"],
        "sources": ["module_capabilities.py:discover/select/observe", "monitor_tools.py:read_histories"],
    },
    "native_composition": {
        "goal": "Compose existing histories/snapshots in native Plot panels without a solve",
        "tools": ["itasca_module_runtime", "itasca_case_budget"],
        "preconditions": ["source catalog selections must match plan family/branch/stage", "completed checkpoint and idle owning job", "immutable declarative composition, compatible units/signs; available render budget"],
        "templates": [
            {"tool": "itasca_module_runtime", "arguments": {"action": "catalog", "plan_id": "<plan_id>", "family": "<family>"}},
            {"tool": "itasca_module_runtime", "arguments": {"action": "render", "plan_id": "<plan_id>", "job_id": "<owning_job_id>", "composition": {
                "schema_version": 2, "plot_name": "runtime_assigns_name", "panels": [{
                    "id": "panel_1", "title": "<panel title>",
                    "axes": {"x_label": "<x label>", "y_label": "<y label>"},
                    "curves": [{"id": "curve_1", "x": "step", "y": "<history catalog id>", "mode": "history",
                                "label": "<curve label>", "y_unit": "<catalog unit>", "y_sign": "<catalog sign>"}],
                }], "model": {"items": ["<supported model family, e.g. ball>"]},
                "layout": {"kind": "curve_stack", "side": "left", "curve_fraction": 0.46, "gap": 0.03, "margin": 0.04},
                "canvas_size": [2400, 1600]}}},
            {"tool": "itasca_module_runtime", "arguments": {"action": "status", "plan_id": "<plan_id from plan/import>"}},
        ],
        "effects": "render registers a request, restores the checkpoint, consumes admission budget, creates native Plot/export files; no solve",
        "observe": ["task completed and matching stage receipt", "artifact_verification.status is separate from execution and presentation",
                    "status/observe/monitor expose historical verification maps by request or preset; current observed quantities remain separate"],
        "verify": ["read artifact_verification from the normal render receipt or status/observe/monitor",
                   "raw PFC2D9 chart-history structure covers series count/order/IDs/aliases/shared-x/multi-curve colors; legacy without a field stays unknown",
                   "Table/snapshot numerical checks use the existing numeric readback; unsupported structure stays unknown",
                   "independent final main-pane presentation is still required; reuse old accepted figures without rerendering"],
        "optional_snapshot_text_shape": {"location": "panels[].snapshot_text", "items": [
            {"quantity": "<snapshot catalog id>", "label": "<label>", "unit": "<catalog unit>", "sign": "<catalog sign>"}]},
        "sources": ["module_runtime.py:register", "module_manifest.py:register_composition/admission", "plot_composition.py"],
    },
    "terminal_presentation": {
        "goal": "Keep the correct final Plot visible after task completion and saving",
        "tools": ["itasca_gui_job"],
        "preconditions": ["same owning persistent session/job", "exact final target Plot identity from this task result"],
        "templates": [{"tool": "itasca_gui_job", "arguments": {"action": "status", "job_id": "<owning_job_id>"}}],
        "effects": "status reads session job state; terminal runner presentation changes the GUI; inspect() never does either",
        "observe": ["result_completed separately from presentation", "independent PlotPage/Display in main viewer, nonempty visible region", "save receipts plus post-save target observation"],
        "verify": ["a PNG or show success alone is insufficient", "presentation_failed allows only pass plus exact target display repair in the owning session"],
        "sources": ["gui_job.py:_execute_case/Job.view", "gui_plot.py:present_engine_plot/inspect_engine_plot"],
    },
    "recovery_diagnostics": {
        "goal": "Determine what is known after failure or uncertain dispatch before choosing another action",
        "tools": ["itasca_gui_job", "itasca_check_task_status", "itasca_case_budget"],
        "preconditions": ["preserve original task/request/generation", "do not submit again while dispatch outcome is unknown"],
        "templates": [
            {"tool": "itasca_check_task_status", "arguments": {"task_id": "<existing_task_id>", "wait_seconds": 0}},
            {"tool": "itasca_gui_job", "arguments": {"action": "status", "job_id": "<owning_job_id>"}, "provides": "live job workflow_todo, state_delta, timings, and recovery axes"},
        ],
        "id_sources": "plan_id: plan/import response; job_id: owning persistent gui_job session; execution_id: execute_task(snapshot_enabled=True); task_id: execute_task",
        "effects": "status reads Bridge/job state and may record audit observations; it is not this offline inspection tool",
        "observe": ["ok means query success, not task success", "known failed, unknown, completed but review rejected and presentation_failed differ", "HTTP alive does not establish engine/main-thread readiness"],
        "verify": ["read next_actions/canonical error and affected evidence before acting", "repair authorization does not authorize itself or reset old attempts"],
        "sources": ["gui_job.py:Job.view/register", "evidence.py:fuse", "messages.py:next_action_for_workflow", "terminology.py:canonical_error_code"],
    },
}


def feature_map(feature_id=None, family=None):
    if feature_id is not None and feature_id not in FEATURES:
        raise InspectionError("unknown_feature", "Choose one of: " + ", ".join(FEATURES))
    selected = [feature_id] if feature_id else list(FEATURES)
    result = {"schema_version": 1, "scope": "source_navigation", "features": [
        {"feature_id": key, **deepcopy(FEATURES[key]), "template_status": "requires_placeholder_substitution; never executed by inspect"}
        for key in selected], "live_current": "unknown",
        "resources": ["itasca://guides/agentic", "itasca://recipes/modeling", "itasca://catalog/{software}/{version}/{kind}"],
        "existing_case_index": {"tool": "itasca_case_list", "effects": "registered case entries only"}}
    if feature_id in {"existing_observations", "native_composition"} or family:
        from .module_capabilities import discover

        catalog = discover(case_id=family, dimension="2d")
        capabilities = catalog["capabilities"]
        result["quantity_catalog"] = {
            "source": "module_capabilities.discover", "count": len(capabilities), "dimension": "2d",
            "families": catalog.get("families", []),
            "items": [{key: cap.get(key) for key in ("id", "case_id", "sampling_kind", "unit", "sign", "stage", "availability", "definition", "object", "component", "source", "applicable_stages")}
                      for cap in capabilities[:32]], "complete": len(capabilities) <= 32,
            "continuation": {"tool": "itasca_module_runtime", "arguments": {"action": "catalog", "family": family or "<family>"}},
            "semantics": catalog["availability_semantics"],
        }
    return result


def register(mcp):
    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                         idempotentHint=True, openWorldHint=False))
    async def itasca_workflow_inspect(
        action: Literal["features", "evidence", "self_harness_audit"] = Field(..., description="Inspection mode: 'features' lists navigation templates; 'evidence' replays an IT19/20 evidence bundle offline; 'self_harness_audit' runs read-only deterministic failure clustering, Signal Quality Gate & wall-clock timing audit."),
        feature_id: str | None = Field(None, description="Optional feature key filter (only valid when action='features')."),
        family: str | None = Field(None, description="Optional module/source family filter (only valid when action='features')."),
        evidence_root: str | None = Field(None, description="Explicit IT19/20 evidence directory under work root containing final-state/handoff.json (required when action='evidence')."),
        scan_paths: list[str] | None = Field(None, description="action=self_harness_audit: optional list of log/TSV/transcript paths to scan for zero-false-positive failure clusters."),
        timing_ledgers: list[str] | None = Field(None, description="action=self_harness_audit: optional list of timing-ledger.jsonl paths to compute wall-clock vs effective-solve visibility."),
        proposal_text: str | None = Field(None, description="action=self_harness_audit: optional candidate fix proposal evaluated by the deterministic Signal Quality Gate."),
        auto_discover_work_root: str | None = Field(None, description="action=self_harness_audit: optional work directory root for auto-discovering recent timing ledgers/logs when scan_paths & timing_ledgers are omitted."),
    ) -> dict:
        """Navigate existing tools, replay IT19/20 evidence offline, or run read-only RSI failure-cluster & timing audit.

        Never contacts Bridge/GUI, dispatches code, creates plans, or writes
        evidence/registries/budgets. features returns pending templates, not
        executable requests. evidence_root must be an explicit directory below
        this installation's work root, with final-state/handoff.json. Replay
        does not establish current state or machine-verify manual acceptance.
        """
        try:
            if action == "features":
                if evidence_root is not None or scan_paths is not None or timing_ledgers is not None or proposal_text is not None:
                    raise InspectionError("invalid_inspection_arguments", "only feature_id/family are valid for action=features")
                data = feature_map(feature_id, family)
                for feature in data["features"]:
                    feature["registered_in_this_handler"] = {name: await mcp.get_tool(name) is not None for name in feature["tools"]}
            elif action == "self_harness_audit":
                if evidence_root is not None or feature_id is not None or family is not None:
                    raise InspectionError("invalid_inspection_arguments", "feature_id/family/evidence_root are not valid for action=self_harness_audit")
                from .code.self_harness_audit import run_self_harness_audit
                data = run_self_harness_audit(
                    scan_paths=scan_paths,
                    timing_ledgers=timing_ledgers,
                    proposal_text=proposal_text,
                    auto_discover_work_root=auto_discover_work_root,
                )
            else:
                if not evidence_root or feature_id is not None or family is not None or scan_paths is not None or timing_ledgers is not None:
                    raise InspectionError("invalid_inspection_arguments", "evidence needs only an explicit evidence_root")
                data = inspect_evidence(evidence_root)
            data["inspection_implementation"] = str(Path(__file__).resolve())
            return {"ok": True, "data": data}
        except (InspectionError, OSError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
            return {"ok": False, "error": {"code": getattr(exc, "code", "workflow_inspection_failed"),
                "message": str(exc) or type(exc).__name__, "details": {
                    "action": action, "dispatched": False,
                    "next_actions": [{"action": "correct_reference_or_selector", "automatic": False,
                                      "precondition": "use a supported feature or an explicit IT19/20 evidence root; no execution was sent"}]}}}


def inspect_bridge_capabilities(bridge_url: str = "http://127.0.0.1:9012") -> dict:
    """Read-only helper exposing negotiated bridge /health capabilities."""
    return probe_bridge_capabilities(bridge_url).to_dict()
