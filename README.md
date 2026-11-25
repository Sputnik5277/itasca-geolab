# itasca-geolab

Independent Itasca geomechanics simulation, verification, and MCP orchestration layer.

- **Active `geolab_v2` Control Plane (`src/geolab_v2/`)**: Session 1 Streamable HTTP supervisor (`:19080`) exposing 6 core primitives (`itasca_knowledge / itasca_verify / itasca_submit / itasca_job / itasca_render / itasca_artifact`), progressive-disclosure `itasca://catalog/{domain}` resources, unified `trace_id` + `timing_ledger` spans (`/health` `server_epoch_ms` clock calibration & `parent_span_id` pass-through), `FLOW-01/02` v3 adaptive-floor & `FLOW-ADAPTIVE` roadmap renderer (`scripts/render_roadmap_ir.py`), automated 3-state `rsi_promoter.py` (`dryrun/warn/deny` + cooldown), 0 upstream source coupling, and a read-only `115,078`-row FTS5 store.
- **Zero vendored upstream source**: legacy 36-tool transition standby (`src/itasca_geolab/`) depends cleanly on external `yusong652/itasca-mcp` (MIT, Yusong Han & Nagisa Toyoura) via public FastMCP Middleware & server composition.
- **DEP-3 Patch Queues**: minimal upstream bugfix patches live in `patches/itasca-mcp/` (4 patches) and `patches/itasca-mcp-bridge/` (5 patches).
- **One-command atomic upstream absorption**: run `python scripts/sync_upstream.py --fetch` to pre-stage patches in an isolated clone, absorb `upstream/main` with `--ff-only`, replay patches atomically, and verify boundary contract tests.
- **Backward compatibility**: `src/itasca_personal/` provides a transparent alias shim so legacy tutorial/recovery scripts and `python -m itasca_personal.server` continue to work seamlessly.
- **Antigravity Live Cockpit App**: `apps/itasca-cockpit/` (v5.3.0, 7 MCP tools) provides the 0-Token read-only 5-tab MCP App UI (Compute Pulse + multi-level agent trace waterfall, Cases with 7-module Asset-Lineage / rework invalidation / roadmap preview, Parity Audit with 4-state `promotion_gate` & cross-Run provenance, 115K+ FTS5, and `19080`+`SSH` Bidirectional Flow Topology).
