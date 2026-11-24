# Local ITASCA GUI runtime scripts

This directory tracks the Windows ITASCA 9.0 GUI scripts used by the local fork. Launch uses the installed sibling runtime. The personal MCP server internally calls the versioned layout, task and shutdown helpers here.

The layout mirrors the installed runtime: MCP_PRIMARY_ROUTE.json belongs at its root and the files under scripts/ belong under its scripts/ directory. This snapshot assumes the existing local product installs, Python environment and Bridge 0.6.12 candidate. It does not include those dependencies, legacy launchers or runtime data.

The case plot option follows upstream execute_code behavior for bringing a named plot forward during a run. Intermediate exports still belong to the case script.

On the local Windows routes, the personal server prepares the target GUI before
`itasca_execute_code` or `itasca_execute_task`: it reuses a healthy GUI bridge or
starts the product through the installed dispatcher, checks the split layout,
then puts `MCP Live Model` in view. Failure returns `gui_preflight_failed` without
dispatching the operation. Starting the MCP server, browsing documentation, and
polling tasks do not start or rearrange the GUI. The dispatcher does not close or
replace a different product that is already open.

The initial view is not evidence of a completed case: an empty model has no
specimen to display. Task scripts still own their phase plots, histories and
exports. Use the asynchronous task tool for solves and the short code tool for
lightweight GUI commands.

For a visible case, use `itasca_gui_job` in the selected product's MCP
namespace, and keep all actions in the same MCP session:

1. `open` with an existing absolute `work_dir` returns the job ID and whether
   the job launched the GUI or reused it.
2. `execute_code` with the same ID and `code` runs a short Python snippet
   before or after the case, using the existing execution tool. Set
   `code_timeout` in seconds (default 10, maximum 20). For example, read wall
   positions before loading or inspect the final model before closing. While a
   case task is running, use status or the task interrupt tool.
3. `run` with that ID and an absolute `entry_script` starts the existing task
   runner in the background. Set `front_plot` to the exact case plot name when
   the case defines one. `status` returns the submission receipt (including
   the Bridge task ID once available) and final result. The job directory holds
   `run.json` and `final.png`; the case script owns additional model and history
   outputs. Existing task status/interrupt tools accept the Bridge task ID.
   An observation timeout does not fail the job: the receipt keeps the Bridge
   task ID and the last observed status, and the runner resumes observing the
   same task until it reaches a terminal status before the final export. A
   missing task or a failed status query is recorded as a failure; the task is
   never resubmitted.
4. `close` checks for active tasks, verifies the Bridge identity, and closes
   only a job-owned GUI, with port verification. A reused GUI is retained. If
   the job owns the GUI, use `save_project=true` on the first close to save
   a new project in its job directory before graceful exit. The receipt
   includes the saved path. For a changed model, also use `save_model=true`
   to write a separate .sav before the .prj. Alternatively,
   explicitly request `discard_unsaved` after a successful run with verified
   exports.

This job state is per MCP process; a disconnect or server restart does not
automatically close a GUI or recover the job handle. After a failed close,
do not switch products until the owned instance and port are accounted for.

After updating the checkout or the installed scripts, run
`..\runtime\mcp-venv\Scripts\python.exe scripts\local-gui-runtime\audit_routes.py`
from the checkout root (Python 3.11+). It checks the configured Codex ports,
the imported checkout, the installed script copies, and the tools and FISH
documentation served over fresh stdio connections. It compares upstream
tool schemas against an isolated copy of local mirror `main`; update that
mirror first when checking a new upstream revision. It does not open a GUI
or test an existing desktop chat's tool list.
