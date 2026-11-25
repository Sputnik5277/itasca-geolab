# AGENTS.md — `itasca-geolab`

> Independent Itasca geomechanics simulation, verification, and MCP orchestration repo (`Sputnik5277/itasca-geolab`, private). Zero vendored `itasca_mcp` source code.

## Architecture & Entrypoints
- **Primary package**: `src/itasca_geolab/` (36 MCP tools via FastMCP 3.x + `GeolabExecutionMiddleware` + `VisibleGuiWorkflow`, 57-rule linter, dual-host lock, FTS5 knowledge store (104,676 rows), bridge `/health` capability negotiation, dynamic thread budget, visual closeout gates, externalized `corpus/resources/`).
- **Backward-compat shim**: `src/itasca_personal/` transparently aliases `itasca_personal.*` -> `itasca_geolab.*` (including `python -m itasca_personal.server` and legacy tutorial/recovery scripts).
- **Upstream consumer layer**: `D:\CodexSidecars\itasca-mcp\upstream-clean` tracks pristine `yusong652/itasca-mcp` `main` (`--ff-only`) + 4 DEP-3 patches in `patches/itasca-mcp/`.
- **Bridge Patch Queue**: `patches/itasca-mcp-bridge/` (5 DEP-3 patches on `v0.6.16`; live candidate at `D:\CodexSidecars\itasca-mcp\runtime\candidates\bridge-0.6.16`, branch `lu/bridge-0.6.16`). Production route stays pinned via `runtime/MCP_PRIMARY_ROUTE.json`.
- **Live Cockpit MCP App**: `apps/itasca-cockpit/` (v5.2.0, Antigravity 5-tab read-only UI; see `apps/itasca-cockpit/AGENTS.md` for build, 3-gate verify, and hot-refresh rules).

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
- **Fast-rail CI (auto-discovering)**: `D:\CodexSidecars\itasca-mcp\upstream\.venv\Scripts\python.exe scripts/run_fast_ci.py` (111 suites, 1,843 passed; auto-includes all new `tests/test_*.py`, enforces `<=500L` budget, `bricks/closeout/code` anti-island gate & zero live FTS5 drift).
