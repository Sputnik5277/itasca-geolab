# REA Cold-Rail Written Review: `monitor_backend` Write-Path Boundary

- **Date**: 2026-11-25
- **Tool**: `npx -y rea-agents@6.10.1` (`rea-native-exports`, read-only offline PE export scan)
- **Compliance**: Zero runtime injection, zero touch on `hasp_*` license binaries, zero modification of Itasca installation files.
- **Target Binaries Inspected** (`D:\Program Files\Itasca\ItascaSoftware900\exe64\`):
  - `module3dpfcpython009.dll`: `inspect-native-exports` `rc=0`, `4` PE exports.
  - `fish009.dll`: `inspect-native-exports` `rc=0`, `387` PE exports (including `fish::LocalRuntime::threadSessionCount_` atomic runtime state, `fish::List::count`, `fish::ArrayBase::totalSize`).

## Code Audit (`src/itasca_geolab/monitor_backend.py`)
1. `MonitorBackend.declare()` and `MonitorBackend.stop_criterion()` are unimplemented `Protocol` stubs (`...`) with zero MCP tool wiring and zero active callers.
2. `read_existing_script` + `validate_series` + `export_series_csv` already cover 100% of production monitoring needs cleanly without mutating solver memory or `LocalRuntime` FISH state.
3. Native FISH/DAT templates (`own-library/templates/`) already own history declaration and solve-halt criteria at script assembly time under the Zero-Intrusion Law.

## Ruling (Closed — Permanent Read-Only Boundary)
- **Decision**: Permanently keep `monitor_backend` / `monitor_tools` **Read-Only** (`read_existing_script` + `export_series_csv`).
- **Status**: `declare` and `stop_criterion` write paths are **not needed (YAGNI)** and remain Fail-Closed by architecture policy rather than an open `pending` gap. Re-opening requires a new explicit RFC + dedicated REA symbol proof for the concrete mutating API.
