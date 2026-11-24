"""On-demand IT-19/IT-23 contract for `itasca_module_runtime` (progressive disclosure from server.py)."""
from __future__ import annotations

MODULE_RUNTIME_CONTRACT: str = """
Module execution: itasca_module_runtime(action='plan', work_dir=<isolated absolute directory>)
consumes the official descriptor and consumer assembly without contacting the engine.
SoftBonded PFC3D supports only plan(case_id='softbonded', dimension='3d',
code_stage='restore_import', source_checkpoint=<existing SAV>, source_branch='triax-p10000',
work_dir=<isolated directory>) followed by action='restore' on the same plan/job.
This is a tracked restore of an existing final checkpoint; run/solve is forbidden.
Six raw stress/strain histories are certified through three explicit XX/YY/ZZ pairs.
The supported native 3D composition preserves source system/camera and adds one ZZ
history inset; Pa and tension-positive signs stay explicit. New process loading,
native artifact structure and final GUI visibility require their own evidence.
IT23 semantic_selection explains the actual source-bound selection: declared_plan
projects frozen plan bindings; observe uses the actual selected quantities; render
uses its exact immutable variant and returns render_request. Explicit status(request_id)
validates that frozen request without selecting today's catalog. Missing/corrupt
historical declarations become locally unknown, not a replacement selection. Snapshot
quantities cannot be promoted to histories or Table time series. This is structured
selection validation, not an arbitrary natural-language parser or proof of measured availability.
Observe writes full samples to a uniquely bound observation artifact and emits only
a short reference through stdout, so the existing response-size limit cannot split
its JSON. action='observe', observation_ref=<exact file in this run>, quantity_ids=<exact
set> reads an existing packet without any engine call. Legacy history-only packets
must match this run/stage/branch/checkpoint and all source/history/sample bindings;
they remain historical with live_current=unknown. Schema-1 engine identity is only
verified against an independent bridge instance for the current call; historical
self-reported PIDs are unverified. Samples stay in the artifact, summaries return
all selected quantities, sample_count/last_sample and the exact samples_artifact.
Recovery is attached to data.recovery or error.details.recovery, preserving the
legacy/canonical error and execution/presentation/artifact axes. It reports dispatch
identity, failure phase and separately scoped model/GUI/file impacts. not_dispatched
is control-flow evidence, not a measured unchanged model. Restore-local comparisons
exclude the restore itself. Unknown never authorizes resubmission. next_actions give
real tool arguments, conditions, effects and authorization, with automatic=false;
they are recommendations only. Use the original owning session for GUI job actions.
Display repair is only pass plus the exact retained final target after completed
execution and presentation_failed; it does not solve/restore/export. Different current
job evidence stays separate from an explicitly selected historical request. Source
drift never permits rewriting old pins, resetting budgets or automatic rebinding.
Normal render exports now record artifact_verification separately from execution
completion and final presentation. The checker consumes the frozen pre-compiler
request and source bindings, not compiled commands. PFC2D9 chart-history structure
is supported; Table/snapshot numerical readback stays in its existing path. status,
observe and monitor expose historical verification maps keyed by request/preset;
legacy records without the field stay unknown. A failed/unknown artifact check
never retries work or skips the final target display.
Currently registered: rocktesting / 2d / parallel_bonded / ucs, fixed_cycles only.
Granular can also import an existing verified checkpoint without solving:
action='import_checkpoint' needs source_checkpoint/source_branch, isolated work_dir,
reviewed official ball/wall assembly_path, actual same-PID restore_receipt,
inspection_ref with observed history labels/samples and historical provenance_ref, plus job_id.
The import receipt records origin=existing_checkpoint, validated_import and no initialization
or new solve. It must not be called a solve receipt. Granular identity uses four named vessel
walls; branch source registrations determine each history's meaning, including swapped 51/52
and different strain formulas in Biaxial versus LoadUnload. Its free compositions use the same
registry/compiler/task/terminal-display chain. Read-only observations report model cycle and
value_cycle separately: a stored history's last sample may precede the current model cycle.
Restore the exact copied project/input bundle in the isolated import directory; keep the
official originals pinned and untouched. PFC refuses protected Program Files working directories.
For native chart-history, put each alias/width/color in its initial create segment. A later
item modify history command appends another series; do not use it to select an existing series.
Actual exported native series counts/aliases/colors and the visible result need verification.
Discover source-backed quantities with action='catalog' (optional plan_id/family).
Declarations and measured availability are separate; unsupported providers and mismatched
families/stages are explicit. action='observe', plan_id, job_id, quantity_ids reads existing
histories or allowlisted SDK snapshots without registering histories or advancing the model.
An instantaneous snapshot has sampling_kind='snapshot' and value/cycle/source/unit/sign/object/component/stage, never
invented past samples. Current new snapshot providers include official Rock Testing platen
displacement/contact force getters; Granular source mappings are discoverable but unavailable
in a Rock Testing SAV; imported matching Granular histories are available after validation.
History identity includes its official source/card/stage, not just its ID.
For a free native composition, action='render', plan_id, job_id, composition=<declarative spec>:
schema_version=2 panels contain curves and optional snapshot_text; context.bindings is generated
from catalog selections. No Python/FISH/Plot command strings are accepted. Runtime registers
an immutable semantic request_id and isolated output. Reuse by request_id; status(plan_id)
includes composition receipts. Semantic identity includes quantities, unit/sign conversions,
panel content/layout and excludes Plot/internal curve names and output paths. Under the current
IT-19 scope, a meaningful new request has TTL2 per unchanged SAV generation/request; old preset
and repair attempts remain. Only a durable known task failure may use its explicit second
attempt; an uncertain dispatch or completed result/display failure is never resubmitted.
Then run(plan_id), poll status(plan_id), monitor(plan_id) when idle, and render(plan_id)
for native restore-only output. Resume uses a new plan(start_mode='resume', checkpoint=<prior plan_id>)
and a fresh job-owned GUI with no previous execution; an attached or used instance is rejected
before dispatch. Named render presets may reuse an idle completed or attached job:
stress_cracks_raw is dynamic raw Pa; stress_strain_mpa_snapshot is render-only, positive
compression and native Table data [-strain, -stress_Pa*1e-6] with numeric CSV readback.
Both presets consume the same SAV generation's render allowance, not separate budgets.
Keep a persistent server session; run returns asynchronously. A failed/uncertain phase is not retried.
Restore must display the current model immediately. A tracked module task derives its final Plot
from that task's result, presents it after task completion, then independently observes its actual
PlotPage/PlotDisplay in the main viewer. result_completed and presentation are separate; a display
failure is presentation_failed and only pass+the exact final front_plot may repair that display
without another solve/render attempt. After final SAV/PRJ saves keep the final Plot and GUI open
when requested; do not close its necessary parent driver. Source edits do not hot-reload an existing
server. Current supported paths and evidence: local-overlay/docs/PERSONAL_KNOWLEDGE_ACCESS.md.
Finite-cycle success is runtime-adapter evidence, not a complete official UCS strength result.
""".strip()
