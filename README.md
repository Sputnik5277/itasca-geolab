# itasca-geolab

Independent Itasca geomechanics simulation, verification, and MCP orchestration layer.

- **Zero vendored upstream source**: depends cleanly on external `yusong652/itasca-mcp` (MIT, Yusong Han & Nagisa Toyoura) via public FastMCP Middleware & server composition.
- **DEP-3 Patch Queues**: minimal upstream bugfix patches live in `patches/itasca-mcp/` (4 patches) and `patches/itasca-mcp-bridge/` (5 patches).
- **One-command upstream absorption**: run `python scripts/sync_upstream.py --fetch` to absorb `upstream/main` with `--ff-only`, replay patches, and verify boundary contract tests.
- **Backward compatibility**: `src/itasca_personal/` provides a transparent alias shim so legacy tutorial/recovery scripts and `python -m itasca_personal.server` continue to work seamlessly.
