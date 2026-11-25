# AGENTS.md — `itasca-geolab`

> Independent Itasca geomechanics simulation, verification, and MCP orchestration repo (`Sputnik5277/itasca-geolab`, private). Zero vendored `itasca_mcp` source code.

## Architecture & Entrypoints
- **Primary v2 control-plane kernel**: `src/geolab_v2/` (Session 1 Streamable HTTP `:19080` via `scripts/v2_supervisor_service.py`, 6 core primitives `itasca_submit / itasca_job / itasca_render / itasca_artifact / itasca_knowledge / itasca_verify`, 0 `import itasca_mcp`, Out-of-Process Supervisor + Win32 Job Object + SQLite WAL + CAS + Ephemeral GUI Render Sidecar + 3 integration shafts in `case_bridge.py` + solo-16/concurrent-8 dynamic threads + `mode="headless_numeric"` closeout + `sav_origin="replay_script"`).
- **Domain & legacy compat package**: `src/itasca_geolab/` (Block 1–6 domain engines, 57-rule `rea151_linter`, dual-host lock, read-only SQLite FTS5 unified knowledge store (**115,078 rows** incl. 1,805 upstream official JSONs + local 9.00/UDEC/FISH HTMLs + `config/verified_900_delta.json`), visual closeout gates, externalized `corpus/resources/`, plus 2-week transitional 36-tool MCP surface).
- **Backward-compat shim**: `src/itasca_personal/` transparently aliases `itasca_personal.*` -> `itasca_geolab.*` (including `python -m itasca_personal.server` and legacy tutorial/recovery scripts).
- **Upstream consumer layer**: `D:\CodexSidecars\itasca-mcp\upstream-clean` tracks pristine `yusong652/itasca-mcp` `main` (`--ff-only`) + 4 DEP-3 patches in `patches/itasca-mcp/`.
- **Bridge Patch Queue**: `patches/itasca-mcp-bridge/` (5 DEP-3 patches on `v0.6.16`; live candidate at `D:\CodexSidecars\itasca-mcp\runtime\candidates\bridge-0.6.16`, branch `lu/bridge-0.6.16`). Production route stays pinned via `runtime/MCP_PRIMARY_ROUTE.json`.
- **Live Cockpit MCP App**: `apps/itasca-cockpit/` (v5.3.0, Antigravity 5-tab read-only UI with multi-group progress board & 0-write SQLite `v2_jobs`; see `apps/itasca-cockpit/AGENTS.md` for build, 3-gate verify, and hot-refresh rules).

## Standard Commands
- **Absorb upstream `yusong652/itasca-mcp` updates (1 command)**:
  `D:\CodexSidecars\itasca-mcp\upstream\.venv\Scripts\python.exe scripts/sync_upstream.py --fetch`
- **Boundary contract check (<1s)**:
  `D:\CodexSidecars\itasca-mcp\upstream\.venv\Scripts\python.exe -m pytest tests/test_upstream_boundary_contract.py -v`
- **Core regression (20 suites, 333 tests)**:
  `D:\CodexSidecars\itasca-mcp\upstream\.venv\Scripts\python.exe -m pytest tests/test_upstream_boundary_contract.py tests/test_tool_annotations.py tests/test_s02_poteto_regression.py tests/test_wave1_reframe_fixes.py tests/test_wave2_complete_mediation.py tests/test_wave3_convergence_observability.py tests/test_audit_reachability_guards.py -q`

## Hard Guardrails
1. **Unidirectional boundary**: Never copy or vendor `src/itasca_mcp/` into this repo; never monkey-patch `_local_provider` / `_tool_manager` / bridge private `_get_registrar`. Use FastMCP `Middleware` / composition only.
2. **Never push upstream**: `yusong652/*` remotes must remain push `DISABLED`; push only to `Sputnik5277/*`.
3. **Preserve `.pth` dual wiring**: Both `upstream\.venv` and `runtime\mcp-venv` must resolve `[D:\CodexSidecars\itasca-geolab\src, D:\CodexSidecars\itasca-mcp\upstream-clean\src]`.
4. **No private monkey-patch regressions**: Keep `test_upstream_boundary_contract.py` 100% green before pushing.
- **Fast-rail CI (auto-discovering)**: `D:\CodexSidecars\itasca-mcp\upstream\.venv\Scripts\python.exe scripts/run_fast_ci.py` (**116 suites, 1,874 passed**; auto-includes all new `tests/test_*.py`, enforces `<=500L` budget, `bricks/closeout/code` anti-island gate & zero live FTS5 drift).
