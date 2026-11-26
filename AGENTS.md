# AGENTS.md — `itasca-geolab`

> Independent Itasca geomechanics simulation, verification, and MCP orchestration repo (`Sputnik5277/itasca-geolab`, private). Zero vendored `itasca_mcp` source code.

## Architecture & Entrypoints
- **Active v2 Control Plane (`src/geolab_v2/`, 20 py)**: Primary Mac-to-Sim Streamable HTTP Session 1 supervisor (`http://100.68.108.108:19080/mcp`, 7 core primitives: `itasca_knowledge / itasca_verify / itasca_pipeline / itasca_submit / itasca_job / itasca_render / itasca_artifact`, 0 upstream source coupling, 3 integration shafts into Block 1/3/6, unified `trace_id` + `timing_ledger` + `decision_logs` + `lineage_events.py` 9-event bi-level inner/outer trace loop (incl. `PIPELINE_STAGE_COMPLETED`, `RENDER_COMPLETED`, `FORENSIC_TRIGGERED`), `/health` `server_epoch_ms` clock calibration & optional `parent_span_id`/`agent_id`/`module_stage` pass-through, `AdmissionPipeline` `phase_plan` + M3/M4 probe guards, 5-domain `itasca://catalog/{theory|code|monitor|postprocess|plot}` progressive disclosure, declarative `rsi_promoter.py` 4-state (`HELD/WATCH/PROMOTED/DEMOTED`) auto-promotion/cooldown + `rsi_policy.json` `approved_held` dual-track exit, read-only `115,105`-row FTS5).
- **Core Six-Module Library & Transition Standby (`src/itasca_geolab/`, 232 py)**: Shared 6-module library + legacy 36 MCP tools (2-week transition hot-standby via FastMCP 3.x + `GeolabExecutionMiddleware` + `VisibleGuiWorkflow`, `core/{paths,io_guards}.py` atomic I/O & `PYTEST_CURRENT_TEST` live isolation, M2 `bricks/theory_{workbench,eval}.py` + 5-slot `theory_to_sim_handoff.v1`, M3 `code/{slot_backbone,slot_backbone_specs,slot_backbone_flac_presets,s3_plugins,slot_compiler}.py` [6 dual-engine PFC3D+FLAC3D Gold five-slot backbones + 8 S3 plugins + line-attributed compiler + CRLF/`#48`], M4 `monitor/{hook_probes,hook_probe_registry}.py` [6 canonical / 12 dual-engine three-hook probes], M5 `plot/plot_router.py` dual-track strict `available_quantities` router, M1–M7 `closeout/{consolidator,slot_probe_consolidator,asset_packager}.py` `WATCH` writeback + FTS5 + discrete W3C PROV, 70-rule REA-151 linter (`#1-#71`, `RULE_CATALOG=70`), atomic NTFS dual-host lock, `execution/timing_span_helpers.py`, `plot/flow_*` + `plot/roadmap_*`, externalized `corpus/resources/`).
- **Backward-compat shim (`src/itasca_personal/`, 2 py)**: Transparently aliases `itasca_personal.*` -> `itasca_geolab.*` (including `python -m itasca_personal.server` and legacy tutorial/recovery scripts).
- **Upstream consumer layer**: `D:\CodexSidecars\itasca-mcp\upstream-clean` tracks pristine `yusong652/itasca-mcp` `main` (`--ff-only`) + 4 DEP-3 patches in `patches/itasca-mcp/` (absorbed atomically via staged `scripts/sync_upstream.py --fetch`).
- **Bridge Patch Queue**: `patches/itasca-mcp-bridge/` (5 DEP-3 patches on `v0.6.16`; live candidate at `D:\CodexSidecars\itasca-mcp\runtime\candidates\bridge-0.6.16`, branch `lu/bridge-0.6.16`). Production route is pinned to `0.6.16` in `runtime/MCP_PRIMARY_ROUTE.json`.
- **Live Cockpit MCP App**: `apps/itasca-cockpit/` (v5.4.3, 7 MCP tools, 64 unit tests, Antigravity 5-tab read-only UI with Story View vertical fork/return trace timeline, 9-event 7-module Asset-Lineage, resting-state catalog card, 4-state `promotion_gate` + Mac-local provenance, and roadmap preview; see `apps/itasca-cockpit/AGENTS.md` for build, unit tests, 3-gate verify, and hot-refresh rules).

## Standard Commands
- **Absorb upstream `yusong652/itasca-mcp` updates atomically (1 command)**:
  `D:\CodexSidecars\itasca-mcp\upstream\.venv\Scripts\python.exe scripts/sync_upstream.py --fetch`
- **Boundary contract check (<1s)**:
  `D:\CodexSidecars\itasca-mcp\upstream\.venv\Scripts\python.exe -m pytest tests/test_upstream_boundary_contract.py -v`
- **Core regression**:
  `D:\CodexSidecars\itasca-mcp\upstream\.venv\Scripts\python.exe -m pytest tests/test_upstream_boundary_contract.py tests/test_p0_bleedstop_regressions.py tests/test_tool_annotations.py tests/test_s02_poteto_regression.py tests/test_wave1_reframe_fixes.py tests/test_wave2_complete_mediation.py tests/test_wave3_convergence_observability.py tests/test_audit_reachability_guards.py -q`

## Hard Guardrails
1. **Unidirectional boundary**: Never copy or vendor `src/itasca_mcp/` into this repo; never monkey-patch `_local_provider` / `_tool_manager` / bridge private `_get_registrar`. Use FastMCP `Middleware` / composition only (and keep `src/geolab_v2/` at 0 upstream imports).
2. **Never push upstream**: `yusong652/*` remotes must remain push `DISABLED`; push only to `Sputnik5277/*`.
3. **Preserve `.pth` dual wiring**: Both `upstream\.venv` and `runtime\mcp-venv` must resolve `[D:\CodexSidecars\itasca-geolab\src, D:\CodexSidecars\itasca-mcp\upstream-clean\src]`.
4. **No private monkey-patch regressions**: Keep `test_upstream_boundary_contract.py` 100% green before pushing.
- **Fast-rail CI (auto-discovering)**: `D:\CodexSidecars\itasca-mcp\upstream\.venv\Scripts\python.exe scripts/run_fast_ci.py` (139 auto-discovered suites, 2,021 passed as of 2026-11-27; auto-includes all new `tests/test_*.py`, enforces `<=500L` budget, `bricks/closeout/code` anti-island gate & zero live FTS5 drift).
