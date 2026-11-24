# Terminology

One place that states what each word means on this surface, and which
similar-looking words are deliberately different.

The layer had no such document. `version` meant three different things,
`source` meant three, and a caller could not tell from the tool list which was
in play. This file is the answer; the code does not change to match it, because
renaming a parameter would break every existing call.

## Names that are deliberately shared across tools

| Name | Meaning | Notes |
| --- | --- | --- |
| `software` | Which Itasca product a query or record concerns | Four vocabularies, see below |
| `product_version` | The Itasca release a record refers to | Rejected rather than guessed when unsupported |
| `evidence_status` | How a statement is backed | `tutorial_claim` / `runtime_evidence` / `source_code` / `legacy_pattern` / `unknown` |
| `limit` | Maximum rows in one page | The ceiling differs per tool; each description states it |
| `start_line` / `line_count` | A one-based line window | Forward from the top of the file |
| `task_id` | A bridge execution id (6 hex chars) | Not the audit `execution_id` |
| `next_actions` | What to do after this response | Always in `data`, on success and on failure alike |

## Names that mean different things, and why they are not renamed

### `version` — three senses

| Tool | Sense | Type |
| --- | --- | --- |
| `itasca_personal_mark_best` | Which saved code revision is best | `int`, ≥ 1 |
| `itasca_personal_record_experience`, `record_error`, `save_code_version`, `save_pattern`, `search_errors`, `query_pattern` | The Itasca release the record is about | `str`, or `unknown` |
| `itasca_browse_doc`, `itasca_query_doc` | Which documentation tree version to read | enum, default `9.0` |

The tool-layer parameter is `product_version` for the second group; `mark_best`
uses `version` because there the word means a revision counter, not a product.
Renaming either would break callers, so the description carries the meaning.

### `source` — three senses

| Where | Sense |
| --- | --- |
| `itasca_browse_doc` / `itasca_query_doc` | Which documentation tree: `commands`, `python_api`, `fish`, `reference` |
| `itasca_personal_source_files` / `_source_read` | A declared document in the detached source catalog |
| `evidence_status` values | Where a claim came from: tutorial, this machine's run, source code, a legacy pattern |

### `session` — two senses

| Tool | Sense |
| --- | --- |
| `itasca_session_open` → `itasca_run_status` | An observer session id, held in server memory and not surviving a restart |
| `itasca_personal_code_history` → `save_code_version` / `mark_best` | A named code-version history on disk; Unicode names allowed |

### `task` — two senses

| Tool | Sense |
| --- | --- |
| `itasca_execute_task` / `check_task_status` / `list_tasks` / `interrupt_task` | One asynchronous script execution in the engine |
| `itasca_personal_task_context` | A research subject, not an execution: "triaxial", "三轴" |

## The four `software` vocabularies

Each is tied to what its store actually holds, which is why they differ.

| Vocabulary | Values | Used by |
| --- | --- | --- |
| Engine | `pfc`, `flac`, `3dec`, `mpoint`, `massflow` | `browse_doc`, `query_doc` |
| Personal knowledge | `pfc`, `pfc2d`, `pfc3d`, `flac`, `flac3d`, `3dec`, `udec` | most personal tools |
| Pattern library | `pfc2d`, `pfc3d`, `flac3d`, `3dec`, `udec` | `save_pattern`, `query_pattern` |
| Full | the above + `mpoint`, `massflow` | `version_context` |

`pfc` covers `pfc2d`/`pfc3d` and `flac` covers `flac2d`/`flac3d` in the personal
knowledge vocabulary. The pattern library has no family-level bucket, so it
rejects `pfc` and `flac`. UDEC is historical knowledge and is opt-in
everywhere (`include_udec`, default `False`).

## `include_*` — five flags, five meanings

| Flag | Meaning |
| --- | --- |
| `include_udec` | Include historical UDEC knowledge |
| `include_probes` | Include tool-acceptance probes; their `runtime_evidence` concerns the tools, not a simulation |
| `include_unknown_version` | Include entries whose version was never established |
| `include_matrix` | Include the static product/version investigation matrix |
| `include_raw_items` | Include raw payload keys for unclassified plot items |

`include_raw_items` belongs to `itasca_official_plots`; the rest belong to the
knowledge tools.

## Error codes

Codes carry a domain prefix in `details.canonical_code`, so a caller can tell a
transport failure from a lookup failure without reading the message:

`itasca_bridge_*` · `itasca_doc_*` · `itasca_case_*` · `itasca_gui_*` ·
`itasca_observer_*` · `itasca_personal_*` · `itasca_plot_*` · `itasca_task_*`

**The legacy `error.code` is unchanged and remains the primary value.** Existing
callers branch on it, and a rename would silently break them. `canonical_code`
is additive; a code with no mapping has no `canonical_code` field at all rather
than a guessed one.

`next_actions` lives in `data` on both the accepted and the rejected path, so a
caller does not need to know which branch it is in before it knows where to look.

## Output list fields

Six names exist: `entries` (docs, search), `tasks`, `results` (errors, patterns),
`items` (an integer count in `official_plots`, not a list), `images`, `evidence`
(the v2 observer's evidence array).

A standard `items` name is defined in `terminology.py` for the personal row
lists, but it is **not** wired in globally: aliasing `entries` would give the
docs tools the wrong row list, and `evidence` is the observer's own contract.
The per-tool wiring belongs with the per-tool contract work.
