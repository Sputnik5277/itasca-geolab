"""MCP entrypoint that keeps upstream Itasca tools and adds personal knowledge."""

from __future__ import annotations

import asyncio

from itasca_mcp.server import main as upstream_main
from itasca_mcp.server import mcp

from .agentic_resource import register_resources as register_agentic_resources
from .audit import install_audit
from .case_closeout import register as register_case_closeout
from .case_repair import register as register_case_repair
from .case_workflow import catalog as _case_catalog
from .doc_resource import register_resources as register_doc_resources
from .gui.gui_job import register as register_gui_job
from .geolab_middleware import GeolabExecutionMiddleware
from .gui.gui_workflow import VisibleGuiWorkflow
from .modeling_recipes import register_resources as register_modeling_resources
from .module_runtime import register as register_module_runtime
from .monitor_tools import register as register_monitor_tools
from .official_plots import register as register_official_plots
from .tools import register as register_personal_tools
from .user_figure import register as register_user_figure
from .gui.udec_tools import register as register_udec_tools
from .bricks.tools import register as register_parity_bricks
from .code.calibrate_tools import register as register_calibrate_tools
from .code.console_batch import register as register_console_batch
from .workflow_inspect import register as register_workflow_inspect

install_audit()
register_personal_tools(mcp)
register_case_closeout(mcp)
register_case_repair(mcp)
register_official_plots(mcp)
register_doc_resources(mcp)
register_modeling_resources(mcp)
register_agentic_resources(mcp)
gui_lock = asyncio.Lock()
register_user_figure(mcp, gui_lock)
register_monitor_tools(mcp, gui_lock)
register_module_runtime(mcp, gui_lock)
register_workflow_inspect(mcp)
register_udec_tools(mcp)
register_parity_bricks(mcp)
register_calibrate_tools(mcp)
register_console_batch(mcp)
mcp.add_middleware(GeolabExecutionMiddleware())
mcp.add_middleware(VisibleGuiWorkflow(register_gui_job(mcp, gui_lock), gui_lock))

# Override top-screen instructions with the 4-layer Feature Map dual entrypoints
# and the single mandatory mainline (Code -> Plot -> Monitor -> Closeout) so
# agents never start from upstream's bare itasca_execute_code description.
_UPSTREAM_INSTRUCTIONS = (mcp.instructions or "").strip()
mcp.instructions = """[TOP-PRIORITY MASTER DIRECTIVE: Itasca 4-Layer Feature Map & Mandatory Mainline]

I. Four-Layer Feature Map Dual Entrypoints & Three Engineering Laws:
- Dual Entrypoints (read-only; NEVER edit Obsidian on sim): `E:\\Obsidian\\Obsidian_\\Itasca知识库\\CLAUDE.md` + `00-总索引.md` (Four-Layer Feature Map SSOT).
- Three Engineering Laws:
  1) 因果定界与阶段解耦: decouple core physical solver convergence from post-solve callbacks/presentation/exports; never discard a converged model due to a post-solve UI fault.
  2) 零侵入纯原生求解: forbid Python outer `model cycle` loops, mid-cycle JSON dumps, or heavy topological recomputation in the mechanical loop; persist state in native properties (`fracture.prop`, histories/tables) and read after halt.
  3) 案发现场物理隔离: on any host crash (`Qt5Core.dll` / `0xc0000005` / `SIGSEGV`), isolate dumps/logs/snapshots immediately; never blind-retry.

II. Single Mandatory Mainline (Code -> Plot -> Monitor -> Closeout):
1) 检索先行: Call `itasca_personal_task_context` / `itasca_query_doc` (auto-fuses 104k SQLite FTS5 v2 (`personal_bm25_top3`), 4-Store `known_error_warnings`, 443 official `cases` Top-3, and 16 official recipes `matched_official_recipes`).
2) Code 模块: `itasca_module_runtime` is dedicated to manifest-bound restore/observe modules (such as `softbonded`); all {case_count} modular official recipes (15 legacy + expanded, `src/itasca_geolab/recipes/*.py`) are matched via `itasca_personal_task_context` / `itasca_query_doc` and executed via `itasca_gui_job`; custom S/A/B/C cases MUST run via `itasca_gui_job(action='open' -> 'run')` applying `own-library/templates/` native FISH servo & DFN templates; NEVER bare-call `itasca_execute_code` for Python outer cycle loops.
3) Monitor 模块: Poll and read via `itasca_gui_job(action='status')` and `itasca_history_read` (read-only).
4) Plot 模块: MUST use `itasca_user_figure(preset='rock_mode_b')` Lego slots (built-in `(0,0)` origin prepend, P98 color scale truncation, dual-entity separation, synchronous `.p3prj` save verified by `decode_project_plots` & `verify_native_plot`); visual review MUST NOT use `magpie-vision` — 100% use native `read_file` to inspect figures.
5) Closeout 进化: MUST run `itasca_case_closeout` (verifying non-zero stress/energy conservation, no DEGRADED summary, 100% PNG `render-review.json` sha256 coverage & `.p3prj/.f3prj/.3dprj/.udprj`) and write back to the 4-Store.
6) Parity Bricks / 标定 / 无头并发 / 时间账本 (lu/main 36-tool closure):
   - `itasca_parity_bricks(validate|search|inspect_paper_card|compose_check|emit_skeleton|sync_fts)`: 查/验/拼装双栖积木（已接通 SQLite FTS5 BM25 含 `MON-01-3D` / `write_p3dat_crlf` / `R-Mw` / `CFC-*`）并强过 REA-151 57 条静态门禁；
   - `itasca_calibrate(evaluate|propose)`: 确定性多目标标定（支持 `locked_params` A 级锁参 `delta==0`、holdout 隔离、3 轮 `FUSE_ESCALATE` 与 `scaling_disclosure`）；
   - `itasca_console_batch(plan|run|status|extract_sav|analyze_wave_m1)`: Tier-1 LPT 动态核数并发调度、SHA256 续跑守卫、每 `.sav` 独立无头抽数（`extract_profile="energy"|"wave_m1"|"coupled_m1"`）与一键离线分析出图 `action="analyze_wave_m1"`（内置原生 3c 顺序门禁、`timing_ledger` 与 Block 4 孤球/裂纹快照）；
   - `plot/paper_archetypes` (`TPL-01..06` 顶刊一图一模板养料库，已入 FTS5) + `monitor/` & `plot/` Wave M1 高级监测出图套件（**原生 GUI 优先，外部 Python 仅做多工况拼图/三行对标板与统计反演**；经 `itasca_console_batch(action="analyze_wave_m1", extract_dirs=[...], study_preset=...)` 后台全算含 AE + 前台精选 `<=2` 张连续对比图，0 `np.random`）：2D/3D 接触玫瑰图与 Kanatani $a_c$、Rothenburg SFF ($a_c/a_n/a_t$) + Thornton 机械配位数 $C_M$/滑移率 $S$、3D 矩张量 AE + Shi-Bolt $b$ 值/零随机 RA-AF、球位移开度错动+掩膜 KDE、ISRM 压正主应力十字架、Schmidt+Bingham 赤平投影与五项机械能账本；
   - `execution/timing_ledger`: 贯穿 `gui_job` / `console_batch` / `user_figure` / `closeout` 的全阶段耗时账本（`evidence/timing-ledger.jsonl`）并经 `envelope_v2` `data.timing` 透传；
   - `itasca_workflow_inspect(action="self_harness_audit") [autoloop+e1-ledger+bridge_capabilities+RO-Crate/PF]` + Pipe-3 `cases_feedback` 自动回流：收官 `PASS` 自动沉淀 `CFC-*.json` 并实时同步 FTS5，收工前可零副作用一键运行零假阳性失败聚类、Signal Quality Gate 与真实墙钟对比卡。

Mandatory Mainline (Code -> Plot -> Monitor, zero GUI restart):
1. Code: Official modules must run via itasca_module_runtime; custom S-cases must run via itasca_gui_job(open -> run) guarded by case_workflow AST/shlex checks (matplotlib/PIL/Qt/splitDockWidget/smoothjoint type+activate are blocked).
2. Plot (Live + Postsolve): Use live_plot_preset='3cloud' on run when applicable; adjust camera/colors/layout directly on the already-open GUI via itasca_gui_job(action='execute_code' | 'plot_sav') — NEVER close and reopen PFC3D to adjust views. Export 2400x1600 final figures via itasca_user_figure(model_source={'kind':'sav', 'path':'<abs.sav>'}) only.
3. Monitor: On completion, inspect recommended_next_tools (itasca_history_read + itasca_user_figure) and workflow_recovery axes; never treat exit code 0 as physical pass. HARD BAN: during any active `itasca_gui_job(action='run')` solve, NEVER concurrently call `itasca_check_task_status` or `itasca_list_tasks` (triggers `Qt5Core.dll+0x1f2ef9` GUI bridge crash).
""".replace("{case_count}", str(len(_case_catalog()))) + """
Module execution (`itasca_module_runtime`): supports `plan` -> `run`/`restore`/`import_checkpoint` -> `status`/`observe`/`render` in an isolated `work_dir` for manifest-bound modules (`softbonded`, `rocktesting`, `granular`).
Full IT-19/IT-23 semantic-selection, recovery, artifact-verification, and render-preset contract lives on-demand in `itasca_geolab.module_runtime_contract` (`MODULE_RUNTIME_CONTRACT`) and `itasca_workflow_inspect(action='features')`; load only when operating `itasca_module_runtime`.

Personal knowledge layer (this install adds tools beyond upstream's seven).

- Start with itasca_workflow_inspect(action='features', feature_id='native_composition')
  for source-backed quantity discovery, prerequisites, pending call templates and
  verification recipes. action='evidence', evidence_root=<explicit work evidence directory>
  reads the existing IT19/20 handoff and exact task/stage references offline. It never
  calls Bridge/GUI or writes evidence/budgets. Historical execution, presentation,
  native verification records and manual review references stay separate;
  live_current remains unknown. This does not dispatch the suggested next actions.

- Find the user's own material with itasca_personal_search. It is bilingual:
  Chinese queries work (for example 锚索怎么上色 or 三轴压缩), but ALWAYS pass a
  software filter - an unfiltered query scans every entry and is 10-90x slower.
  Read a hit with itasca_personal_read(entry_id=...).
- Check evidence_status before trusting a note: runtime_evidence means this
  machine observed the run, and record_role=tool_probe means the evidence is
  about the tools, not the simulation. Unknown means nobody established it.
- Separate stores, each grown only by its own writer: structured errors
  (itasca_personal_record_error / _search_errors), simulation patterns
  (itasca_personal_save_pattern / _query_pattern), code versions
  (itasca_personal_save_code_version / _code_history / _mark_best). Writing to
  one does not make a record visible to the others.
- Version context: itasca_personal_version_context resolves what this machine
  actually has installed. Call it before itasca_browse_doc / itasca_query_doc,
  whose documentation version defaults to 9.0 regardless of the local install.
- Case workflow: itasca_case_list shows every registered case with its solve and
  render entry scripts. itasca_gui_job(action='open'|'run'|'status'|'close'|'execute_code')
  drives a visible GUI job. While a GUI job is open ('ready' or 'completed'), run
  short snippets via itasca_gui_job(action='execute_code', job_id=..., code=...)
  rather than standalone itasca_execute_code; read-only tools (itasca_history_read,
  itasca_user_figure, itasca_gui_job(action='status')) work directly alongside an
  active job. Sequential tool calls made one-by-one within a turn may appear
  merged into one assistant block in gateway history replay — that is normal
  protocol packing, not concurrent execution; never reset a model ('model new')
  over merged history blocks. itasca_case_closeout(case_id=...) rejects incomplete
  image review, stale records or an open engine port, and returns next_actions
  naming the exact file to fix. itasca_case_budget reads the per-figure render
  allowance before you submit; itasca_case_repair records an owner's repair
  authorization when that allowance is spent - it cannot self-authorize.
- Direct documentation resources (MCP Resources):
  Read authoritative documentation pages or bounded catalogs without CLI latency via:
    itasca://docs/{software}/{version}/{kind}/{doc_key}
    itasca://catalog/{software}/{version}/{kind}
    itasca://catalog/{software}/{version}/{kind}/{page}
  where kind is commands, constitutive, fish, python, or plot.
- Agentic guidebooks (docs/agentic/, MCP Resources):
  19 top-level operational specifications guide autonomous simulation and figure
  generation. Read the catalog (name, bytes, sha256) via itasca://guides/agentic and
  one guide via itasca://guides/agentic/{name}, for example
  itasca://guides/agentic/itasca-figure-cookbook.zh-CN.md (plotting recipes) and
  itasca://guides/agentic/figure-layout-spec.md (GUI DPI & panel alignment).
  Also there: figure-archetypes.md (composition archetypes) and engine-facts.md
  (hard operational boundaries). Available only in a source checkout.
- Existing histories (read-only): itasca_history_read(names=[...], x_name='step', export_path=optional .csv)
  returns real x/y series from itasca.history.get, never declares a history or runs cycles. Units are only
  what you pass in y_units. Empty, mismatched or non-finite series return an error instead of a file.
- Official case recipes (src/itasca_geolab/recipes/*.py):
  16 modular case recipes (tunnelbbm, softbonded, rocktesting, rocktesting3d,
  bondedassembly, pullout, brazilian, buttress, fragmentation, granulometry,
  restitution, rockslide, shearpull, sleevedtriaxial, slidingwedge, arraystrength)
  provide verified multi-stage simulation entry points and figure definitions.
- FISH event callbacks & constitutive modeling recipes (modeling_recipes.py, MCP Resources):
  Read the catalog via itasca://recipes/modeling or fetch plug-and-play boilerplate via
  itasca://recipes/modeling/{recipe_name} where recipe_name is:
    custom_fish_contact_model  (multithreaded fish operator + contact_create callback)
    event_moving_boundary      (contact_activated & contact_delete callbacks)
    tunnel_excavation_template (BBM tunnel excavation, DFN & Weibull stress relief)
- Six-Module Architecture (lu/main):
  * Block 1 `itasca_geolab.knowledge`: SQLite FTS5 + 6-domain 9.0/UDEC overlay + recipes/profiles
  * Block 2 `itasca_geolab.code`: REA151+V9 preflight_gate + workflow_runner + ConPTY UDEC + GUI/Console + code.calibrate_3pass (3-pass calibration) + code.cpp_plugin_brick (V9 ABI/<=0.1% V&V); live-plot check: scripts/verify_live_plot.py
  * Block 3 `itasca_geolab.plot`: Slot A-D figure_spec/figure_render + slot_validator (0 orphan, ISRM)
  * Block 4 `itasca_geolab.monitor`: PB crack classifier + live-refresh telemetry & anomaly guard
  * Block 5 `itasca_geolab.history`: Unified 5-substore HistoryFacade (errors/patterns/experiences/code_history/evolution_runs)
  * Block 6 `itasca_geolab.closeout`: Physics closeout assertions + PASS/FAIL bidirectional writeback
- Subagent Model Discipline (Cross-Host Mandatory):
  * Flash (`Model="flash"` / `flash_lite`) is strictly restricted to read-only file/line-number scanning and directory indexing (`TypeName="research"`), or browser UI operation (`TypeName="browser"`).
  * NEVER dispatch `TypeName="self"` with Flash, and NEVER use Flash for rock-mechanics derivations, C++ plugin migration/edits, code authoring, or physics acceptance verification; always use `Model="inherit"` or execute directly in the main Orchestrator.
- Paper/Note-to-Simulation Auto-Supervisor Protocol (Layer 1 Trigger; full SOP in `itasca-mcp-ops` / `itasca-case-loop` skills):
  * On any paper, Obsidian note, or URL reproduction task (scrape external URL to local note first), spawn 1 persistent `sim-verifier` subagent (`Model="inherit"`, audit-only: may write `evidence/verifier-audit.md`, NEVER edit business scripts or `upstream`) at step 0 and reuse the SAME `conversationId` via `send_message` across all stages.
  * `sim-verifier` owns 4 duties (from DK.04 929-step Watchdog architecture): (1) lock paper/note quantitative baselines, (2) run `sim_verifier_gate.py` + 57-rule `rea151_linter.py` and visually verify 2400x1600 native PNGs via `read_file`, (3) keep full trial history + write post-mortem patterns to Block 5 `HistoryFacade`, (4) trip 3-round fuse on repeated failure.
  * Compute & Template Defaults (i9-13900K measured): use `own-library/templates/`, `program threads 16` (solo) or `itasca_console_batch` (batch, dynamic 4x8/6x5 budget), quasi-static `history interval 10~100`, post-solve `*array` extraction.
  * Closeout Gate: report completion to Lulu ONLY after `sim-verifier` passes all mechanical gates (`exit 0`) and confirms paper/note parity.
- Everything here returns {ok, data | error{code, message, details}} like the
  upstream tools. Prefer the error's action or next_actions over retrying.
""" + ("\n\n" + _UPSTREAM_INSTRUCTIONS if _UPSTREAM_INSTRUCTIONS else "")


def main() -> None:
    """Run the upstream server with the personal tools registered."""
    upstream_main()


if __name__ == "__main__":
    main()
