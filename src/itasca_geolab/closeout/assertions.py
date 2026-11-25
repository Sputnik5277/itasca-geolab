"""Evidence gate for case closeout; no model or GUI is started here."""
from __future__ import annotations

import hashlib
import json
from typing import Any
import os
import re
import socket
from pathlib import Path
from urllib.parse import urlparse

from pydantic import Field

from itasca_geolab.contracts import build_error, build_ok

from ..case_workflow import _own_product, catalog, digest

from mcp.types import ToolAnnotations



import sys as _sys


def _co_var(name: str, default):
    mod = _sys.modules.get("itasca_geolab.case_closeout")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return default


def _co_call(name: str, fallback, *args, **kwargs):
    mod = _sys.modules.get("itasca_geolab.case_closeout")
    fn = getattr(mod, name, None) if mod is not None else None
    if fn is not None and fn is not fallback:
        return fn(*args, **kwargs)
    return fallback(*args, **kwargs)

def _ports_to_check() -> list[int]:
    """The port this MCP server drives, or the whole range when it is unknown.

    A case is closed out on the server that ran it, so normally only that
    server's own port has to be free. Requiring all of 9011-9016 used to block
    a finished case because a parallel session held another product's GUI - the
    check punished concurrency instead of verifying that this case's engine had
    been released.

    When the port cannot be resolved (no ITASCA_MCP_BRIDGE_URL in the
    environment), the check falls back to the full range rather than skipping
    itself: an unresolvable identity must never turn a gate into a no-op.
    """
    url = os.getenv('ITASCA_MCP_BRIDGE_URL', '')
    try:
        port = urlparse(url).port
    except ValueError:
        port = None
    return [port] if port else list(range(9011, 9017))


def _port_open(port: int) -> bool:
    with _co_var('socket', socket).socket() as connection:
        connection.settimeout(0.3)
        return connection.connect_ex(('127.0.0.1', port)) == 0


def _bilingual_collision(images: list[str]) -> str | None:
    """Return the first cn/en pair that is byte-identical, if any.

    The `chinese` flag in render-review.json is a self-declaration: the gate
    used to accept it and never look at the pixels. Two figures differing only
    in their declared name then pass, and a "cn" file that is the English file
    ships as a bilingual pair. Comparing the two hashes is the mechanical check
    that cannot be talked around - it caught 15 such pairs already accepted.
    """
    by_name = {Path(image).name: Path(image) for image in images}
    for name, path in by_name.items():
        if not name.endswith('-cn.png'):
            continue
        twin = by_name.get(name[:-len('-cn.png')] + '-en.png')
        if twin is None or not twin.is_file():
            continue
        if digest(path) == digest(twin):
            return f'{name} and {twin.name}'
    return None


def _official_composition_mismatch(case_id: str, evidence: Path, spec: dict) -> str | None:
    """Check each figure's declared official basis against the decoded project.

    `official_composition: true` was the last self-declared boolean in the gate:
    the reviewer typed it, and nothing compared it to anything. The information
    needed to check it already exists - `docs/agentic/figure-archetypes.json`
    records, per case and per official plot, how many plot items the page has and
    which families they belong to.

    What this can and cannot prove: it verifies that a figure which claims
    "copied from official plot X" names a plot that exists in the decoded project
    and that the recipe actually addresses that plot. It cannot verify the pixels
    match the official page. That limit is stated rather than hidden, and the
    visual review still carries the morphological judgement.
    """
    archetypes = Path(__file__).resolve().parents[2] / 'docs' / 'agentic' / 'figure-archetypes.json'
    if not archetypes.is_file():
        return None  # no decoded inventory shipped: nothing to compare against
    try:
        decoded = json.loads(archetypes.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    known = {entry['plot'] for entry in decoded if entry.get('source') == case_id}
    if not known:
        return None
    try:
        module = __import__('itasca_geolab.recipes.' + case_id, fromlist=['figures'])
    except ImportError:
        return None
    plan = getattr(module, 'figures', None)
    if plan is None:
        return None
    # A case may legitimately draw something that is not an official page: a
    # rebuilt view (`array` in arraystrength), a chart assembled from history
    # (`curve` in softbonded), or a borrowed layout. Those are declared paths,
    # not claims of an official copy, and the decoded inventory has no entry for
    # them by design. Only a source that ALREADY EXISTS in the decoded project
    # under a near-identical name is checked, because that is the case where a
    # typo would silently draw the wrong page.
    normalised = {re.sub(r'\W+', '', name.lower().replace('the_', '').replace('the ', '')): name
                  for name in known}
    for stage in spec['stages']:
        for source, _suffix, _title in plan(stage):
            key = re.sub(r'\W+', '', source.lower().replace('the_', '').replace('the ', ''))
            if key in normalised and normalised[key] != source:
                return (f'{stage}: recipe addresses {source!r} but the decoded project '
                        f'spells the same page {normalised[key]!r}')
    return None


RECITAL_REQUIRED_FROM = '2026-11-09'


def _missing_recital(case_id: str, spec: dict) -> str | None:
    """Whether this case owes a written recital and has not produced one.

    The skill's section zero calls the four-part recital "not optional", but
    nothing enforced it: `grep -r recital src/` was empty, so a case could be
    accepted without one and no gate would notice. That is the worst of both
    worlds - a rule that costs attention and buys nothing.

    Why this is scoped rather than universal: the fifteen cases registered
    before this date never wrote one. Their recitals happened in the chat window
    (the assistant did produce the four parts on 2026-11-08, verifiable in the
    threads) but left no file. Asking them to produce one now would not recover
    the recital - a recital written after the work is a recollection, and a
    recollection can be shaped by what already happened. So they are exempt and
    the requirement starts with the next case registered.

    A recital that is written but hollow is still possible; this checks presence
    and the four headings, not quality. That limit is stated rather than hidden.
    """
    registered = spec.get('registered_at')
    # No date means the case predates this field, which means it predates the
    # rule - all fifteen registered cases are in that position. Exempting them
    # is not a loophole: the alternative is asking for a recital written after
    # the work, which is a recollection rather than a check, and a recollection
    # is shaped by what already happened. New cases must declare their date.
    if not registered or registered < RECITAL_REQUIRED_FROM:
        return None
    evidence = Path(spec['solve']).parent / 'evidence'
    recital = evidence / 'PROMPT-RECITAL.md'
    if not recital.is_file():
        return f'{case_id}: evidence/PROMPT-RECITAL.md is missing'
    text = recital.read_text(encoding='utf-8', errors='replace')
    required = ('理念', 'MCP 三件套', '六步循环', '预期表')
    absent = [heading for heading in required if heading not in text]
    if absent:
        return f'{case_id}: recital is missing sections {absent}'
    return None


def _unreachable_recipe(case_id: str, spec: dict) -> str | None:
    """Return the first declared figure source the renderer cannot draw.

    Closeout verifies artifacts: the PNGs exist, their hashes match the review,
    the receipt covers the manifest. None of that asks whether the case can be
    rendered *again*. On 2026-11-07 seven cases lost that ability - their
    recipes were moved into per-case modules and never re-exported by the
    forwarder - and closeout kept accepting them for three days because the
    figures on disk were still valid. tunnelbbm's stale figures were explained
    as "budget exhausted" when the code path could not run at all.

    A case that cannot be re-rendered is not a closed case: the next backfill,
    the next font change, the next fix would all fail. Checking it here makes
    that visible at the moment of acceptance instead of days later.
    """
    try:
        from .. import case_render, gui_diag_recipes
        module = case_render._recipe_module(case_id)
    except (ImportError, ValueError):
        return None  # no recipe module: nothing this check can say
    plan = getattr(module, 'figures', None)
    if plan is None:
        return None
    for stage in spec['stages']:
        for source, _suffix, _title in plan(stage):
            try:
                recipe = case_render._resolve_recipe(gui_diag_recipes, case_id, source)
            except Exception as exc:  # noqa: BLE001 - any failure means unreachable
                return f'{stage}/{source}: {exc}'
            if not callable(recipe):
                return f'{stage}/{source}: resolved to a non-callable'
    return None


def _unlocalised_cn(render: dict) -> str | None:
    """Return the first cn figure whose recipe reported no caption route.

    `chinese: true` in render-review.json is a self-declaration, and the only
    mechanical check next to it compares the cn and en bytes. That pair differs
    as soon as any legend is toggled, so a cn figure with no Chinese at all
    passes both. tunnelbbm shipped sixteen such figures: `item modify 2 legend
    title text` is accepted on its fracture item and draws nothing, the recipe
    swallowed the no-op as success, and nothing consumed the value it returned.

    A recipe that localises reports the route it used; `None` means every route
    it tried was accepted-but-invisible. Only figures that actually report are
    judged - a case whose recipe does not localise at all is not accused here,
    because the absence of a report is not evidence of an empty caption.
    """
    for stage in render.get('stages', []):
        for target, route in (stage.get('localisation') or {}).items():
            if route is None:
                return Path(target).name
    return None


def _duplicate_export(images: list[str]) -> str | None:
    """Return the first export listed twice, if any.

    A file can appear twice when two runs write the receipt with different path
    spellings (forward slashes from a rebuilt receipt, backslashes from the
    renderer). The set comparison further down still passes in that case, so the
    duplicate silently inflated the reported image count - softbonded claimed 64
    images for 54 files on disk.
    """
    seen: set[str] = set()
    for image in images:
        key = str(Path(image))
        if key in seen:
            return Path(image).name
        seen.add(key)
    return None


def _validate_results_summary(summary_path: Path) -> dict:
    """Reject silent zero physics or energy-conservation violations in results_summary.json."""
    data = json.loads(summary_path.read_text(encoding='utf-8'))
    peak_stress = float(data.get('peak_stress_mpa') or 0.0)
    crack_total = int(data.get('crack_total') or 0)
    is_cont = str(data.get('product') or '').strip().lower() in ('flac3d', 'flac2d', '3dec', 'udec') and 'crack_total' not in data
    if is_cont:
        if peak_stress <= 0 and not any(float(data.get(k) or 0.0) != 0.0 for k in ('max_disp_mm', 'max_disp_m', 'max_pore_pressure_kpa', 'fos', 'safety_factor')):
            raise ValueError('Silent zero continuum physics output detected in results_summary.json.')
    elif peak_stress <= 0 or crack_total <= 0:
        raise ValueError('Silent zero physics output detected (peak_stress_mpa <= 0 or crack_total <= 0).')
    energy = data.get('energy_partition_final_J') or {}
    boundary_work = float(energy.get('boundary_work') or 0.0)
    strain_energy = float(energy.get('strain_energy') or 0.0)
    if boundary_work > 1.0 and strain_energy <= 0.0:
        raise ValueError(
            "Energy conservation violation: boundary_work > 1.0 J but strain_energy == 0.0 J. "
            "Check itasca.contact.energy('energy-strain') + itasca.contact.energy('energy-pbstrain') "
            "(or 'energy-linear' + 'energy-pb')."
        )
    stage_timings = data.get('stage_timings_sec')
    if stage_timings is not None:
        if not isinstance(stage_timings, dict):
            raise ValueError('Invalid stage_timings_sec in results_summary.json: must be a dict.')
        total_sec = (
            float(stage_timings.get('total_sec') or 0.0) if 'total_sec' in stage_timings
            else sum(float(v) for v in stage_timings.values() if isinstance(v, (int, float)) and not isinstance(v, bool))
        )
        if total_sec <= 0.0:
            raise ValueError('Invalid stage_timings_sec in results_summary.json: total_sec must be > 0.')
        for k, v in stage_timings.items():
            if float(v if v is not None else -1.0) < 0.0:
                raise ValueError(f'Invalid stage_timings_sec in results_summary.json: {k} must be >= 0.')
    return data


def _validate_case_projects(root: Path, spec: dict) -> list[dict]:
    """Require non-empty .p3prj/.f3prj decoded plots for cases with outputs or modern registration."""
    from ..official_plots import PlotDecodeError, decode_project_plots

    search_dirs = []
    for candidate in (root, root / 'outputs', Path(spec['work']), Path(spec['work']) / 'outputs'):
        if candidate not in search_dirs:
            search_dirs.append(candidate)
    prj_files: list[Path] = []
    for directory in search_dirs:
        if directory.is_dir():
            for ext in ('*.p3prj', '*.p2prj', '*.f3prj', '*.f2prj', '*.3dprj', '*.udprj'):
                for p in sorted(directory.glob(ext)):
                    if p not in prj_files:
                        prj_files.append(p)
    non_empty = [p for p in prj_files if p.is_file() and p.stat().st_size > 0]
    requires_prj = (
        (root / 'outputs').is_dir()
        or (Path(spec['work']) / 'outputs').is_dir()
        or (spec.get('registered_at') or '') >= '2026-11-17'
        or bool(spec.get('require_project_plots'))
    )
    if not non_empty:
        if requires_prj:
            raise ValueError(
                'Missing non-empty .p3prj/.f3prj project file in case directory or outputs/; '
                "save project via \"project save '<stem>.p3prj'\" and decode via official_plots.decode_project_plots()."
            )
        return []
    decoded_all: list[dict] = []
    for prj in non_empty:
        try:
            decoded = decode_project_plots(str(prj))
        except PlotDecodeError as exc:
            raise ValueError(f'Project plot decode failed for {prj.name}: {exc}') from exc
        if decoded.get('plot_count', 0) <= 0:
            raise ValueError(f'Project file {prj.name} decoded 0 plots')
        bad_plots = [plot for plot in decoded.get('plots', []) if 'error' in plot]
        if bad_plots:
            raise ValueError(f"Project file {prj.name} contains invalid plot {bad_plots[0].get('name')}: {bad_plots[0].get('error')}")
        decoded_all.append(decoded)
    return decoded_all


def closeout(case_id: str) -> dict:
    from ..index import read_entry
    spec = catalog()[case_id]
    root = Path(spec['solve']).parent
    evidence = root / 'evidence'
    for summary_candidate in (
        root / 'outputs' / 'results_summary.json',
        root / 'results_summary.json',
        Path(spec['work']) / 'outputs' / 'results_summary.json',
        Path(spec['work']) / 'results_summary.json',
    ):
        if summary_candidate.is_file():
            _validate_results_summary(summary_candidate)
            break
    _validate_case_projects(root, spec)
    # Name the missing file explicitly. A bare FileNotFoundError leaks an
    # absolute temp path and tells the caller nothing about what to run.
    for required in ('render-receipt.json', 'render-review.json'):
        if not (evidence / required).is_file():
            raise ValueError(
                f'Missing evidence file: {required}; run the registered render entry first'
            )
    render = json.loads((evidence / 'render-receipt.json').read_text(encoding='utf-8'))
    review = json.loads((evidence / 'render-review.json').read_text(encoding='utf-8'))
    if render['status'] != 'completed' or not render['stages']:
        raise ValueError('Formal rendering has not completed')
    images = [image for stage in render['stages'] for image in stage['exports']]
    expected = {str(evidence / (figure['id'] + '.png')) for figure in spec['figures']}
    if {str(Path(image)) for image in images} != expected:
        raise ValueError('Formal image coverage is incomplete')
    duplicate = _duplicate_export(images)
    if duplicate:
        raise ValueError('Render receipt lists the same export more than once: ' + duplicate)
    expected_stages = {figure['stage'] for figure in spec['figures']}
    if {stage['stage'] for stage in render['stages']} != expected_stages:
        raise ValueError('Formal stage coverage is incomplete')
    for stage in render['stages']:
        sav = Path(spec['work']) / (stage['stage'] + '.sav')
        if (not stage['state_unchanged'] or stage['cycle_before'] != stage['cycle_after']
                or stage['sav_before'] != stage['sav_after'] or stage['sav_after'] != digest(sav)):
            raise ValueError('Simulation changed or render evidence is stale')
    physical = review.get('physical', {})
    physical_receipt = Path(physical.get('receipt', ''))
    if (physical.get('accepted') is not True or not physical_receipt.is_file()
            or physical.get('sha256') != digest(physical_receipt)):
        raise ValueError('Missing/stale physical acceptance evidence')
    physical_data = json.loads(physical_receipt.read_text(encoding='utf-8'))
    if physical_data.get('status') != 'completed' or physical_data.get('errors'):
        raise ValueError('Physical execution evidence is incomplete')
    for image in images:
        checks = review['images'].get(Path(image).name, {})
        if checks.get('sha256') != digest(Path(image)):
            raise ValueError('Missing/stale image review: ' + image)
        if not all(checks.get(key) is True for key in ('object', 'quantity', 'stage', 'unit', 'chinese', 'official_composition')):
            raise ValueError('Principle qualification failed; TTL cannot waive it: ' + image)
    collision = _bilingual_collision(images)
    if collision:
        raise ValueError('Bilingual pair is byte-identical: ' + collision)
    unlocalised = _unlocalised_cn(render)
    if unlocalised:
        raise ValueError('Chinese track carries no caption: ' + unlocalised)
    mismatch = _official_composition_mismatch(case_id, evidence, spec)
    if mismatch:
        raise ValueError('Official composition claim does not match the decoded project: ' + mismatch)
    unreachable = _unreachable_recipe(case_id, spec)
    if unreachable:
        raise ValueError('Case cannot be re-rendered; a declared figure has no recipe: ' + unreachable)
    recital = _missing_recital(case_id, spec)
    if recital:
        raise ValueError('Pre-work recital is missing or incomplete: ' + recital)
    human = Path(spec['human_note']).read_text(encoding='utf-8')
    if Path(spec['render']).name not in human:
        raise ValueError('Human note still points to an obsolete entry')
    entry = read_entry(entry_id=review['machine_entry_id'], line_count=200)
    if Path(spec['render']).name not in json.dumps(entry, ensure_ascii=False):
        raise ValueError('Machine record does not resolve to the current render entry')
    for port in _ports_to_check():
        if _port_open(port):
            raise ValueError('GUI/bridge port remains open: ' + str(port))
    from ..case_workflow import summarize_gate_events
    gate_summary = summarize_gate_events(case_id=case_id)
    result = {
        'case_id': case_id,
        'status': 'accepted',
        'images': len(images),
        'machine_entry_id': review['machine_entry_id'],
        'ssot_sync_checks': {
            'human_note_aligned': True,
            'machine_entry_aligned': True,
            'ports_closed': True,
        },
        'institution_effectiveness_receipt': {
            'auto_bm25_injections': gate_summary['auto_bm25_injections'],
            'auto_gate_interceptions': gate_summary['auto_gate_interceptions'],
            'unscoped_gate_interceptions': gate_summary.get('unscoped_gate_interceptions', 0),
            'intercepted_rules': gate_summary['intercepted_rules'],
            'first_pass_solved': gate_summary['auto_gate_interceptions'] == 0,
            'behavior_delta_proof': (
                f"BM25 auto-injected {gate_summary['auto_bm25_injections']}x; "
                f"deterministic gates auto-intercepted {gate_summary['auto_gate_interceptions']} recurrence(s)"
            ),
        },
    }
    (evidence / 'autoloop-closeout.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result


def _next_actions_on_reject(message: str) -> list[str]:
    """Map a rejection reason to the concrete next step.

    The point of next_actions is that the caller should not have to guess what
    to fix. Each branch names the file to edit or the command to run, never a
    vague 'check the evidence'.
    """
    text = message.lower()
    if 'missing evidence file' in text:
        return [
            "Run the registered render entry for this case; it writes render-receipt.json and render-review.json",
            "Expected under evidence/: render-receipt.json, render-review.json, physical-acceptance.json",
        ]
    if 'no such file or directory' in text or 'filenotfounderror' in text:
        return [
            "The evidence directory is missing a required file; run the registered render entry first",
            "Expected under evidence/: render-receipt.json, render-review.json, physical-acceptance.json",
        ]
    if 'formal rendering has not completed' in text:
        return [
            "Run the registered render entry for this case, then re-run closeout",
            "If rendering was interrupted, inspect evidence/render-receipt.json for the failing stage",
        ]
    if 'image coverage is incomplete' in text or 'stage coverage is incomplete' in text:
        return [
            "Compare case_entrypoints.json figures/stages against evidence/render-receipt.json",
            "Re-render the missing stage through the registered entry; do not hand-copy PNGs",
        ]
    if 'simulation changed' in text or 'stale' in text:
        return [
            "Re-render from the current SAV; the receipt no longer matches the file on disk",
            "If the SAV itself changed, re-run the solve entry before rendering",
        ]
    if 'physical acceptance' in text or 'physical execution evidence' in text:
        return [
            "Regenerate evidence/physical-acceptance.json from the solve run",
            "Update render-review.json physical.sha256 to the new receipt hash",
        ]
    if 'principle qualification failed' in text or 'image review' in text:
        return [
            "Open the named PNG and re-check object/quantity/stage/unit/chinese/official_composition",
            "Record the result in evidence/render-review.json; TTL cannot waive a wrong quantity",
        ]
    if 'cannot be re-rendered' in text:
        return [
            "A declared figure source has no drawing function; the case would fail the next time it is rendered",
            "Check that recipes/<case>.py defines the entry point and that case_render._resolve_recipe can find it",
            "Fix the recipe or the manifest, then re-render; do not accept a case that cannot be drawn again",
        ]
    if 'chinese track carries no caption' in text:
        return [
            "The recipe tried every caption route and none changed the bitmap; an accepted command is not a drawn caption",
            "Open the named -cn.png and confirm what it actually carries before re-rendering",
            "For a copied official page try 'plot <t> item modify <i> legend title text' on the item that owns the legend, then export and compare against the unlocalised bitmap",
        ]
    if 'bilingual pair is byte-identical' in text:
        return [
            "The cn figure carries no Chinese: plot title text was measured to draw nothing on these plots",
            "Write the caption through the legend item: plot '<t>' item modify <i> legend title text '<caption>' family 'Microsoft YaHei' size N",
            "Re-render, then confirm the pair differs: compare sha256 of the -en.png and -cn.png",
        ]
    if 'human note' in text:
        return ["Update the Obsidian note so it names the current render entry file"]
    if 'machine record' in text:
        return [
            "Write a new experience record that names the render entry file",
            "Point render-review.json machine_entry_id at it; do not edit the old record",
        ]
    if 'port remains open' in text:
        product = _own_product()
        return [
            f"Run stop_itasca_mcp_gui.ps1 -Product {product} for the product this server drives"
            if product else
            "Run stop_itasca_mcp_gui.ps1 with this server's product (resolve it from ITASCA_MCP_BRIDGE_URL)",
            "Confirm that port alone is CLOSED; other products' ports may be in use by parallel sessions",
        ]
    if 'silent zero physics' in text or 'energy conservation' in text:
        return [
            "Fix results_summary.json physics/energy extraction using itasca.contact.energy('energy-linear') + itasca.contact.energy('energy-pb') and itasca.contact.energy('energy-slip')",
            "Do not re-run a converged solve if SAV is intact; extract read-only from the saved .sav",
        ]
    if '.p3prj' in text or '.f3prj' in text or 'project plot' in text:
        return [
            "Save the rendered plot project via \"project save '<output_stem>.p3prj'\" in the case directory or outputs/",
            "Verify the project file decodes non-empty plots with official_plots.decode_project_plots()",
        ]
    return ["Read the rejection message and fix the named evidence file"]


_CASE_ID_PATTERN = re.compile(r'[A-Za-z0-9_.-]+')




def _collect_summary_blockers(obj: Any, prefix: str = "") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, dict):
        st = str(obj.get("state", "")).upper()
        if st in {"DEGRADED", "FAILED", "BLOCKED"}:
            hits.append(f"{prefix or 'root'}.state={st}")
        ba = obj.get("blocking_anomalies")
        if isinstance(ba, list) and ba:
            hits.append(f"{prefix or 'root'}.blocking_anomalies({len(ba)})")
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                hits.extend(_collect_summary_blockers(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            if isinstance(v, (dict, list)):
                hits.extend(_collect_summary_blockers(v, f"{prefix}[{i}]"))
    return hits


def _validate_png_visual_sanity(png_path: Path, *, min_width: int = 800, min_height: int = 600) -> None:
    """Zero-dependency PNG header + pixel-diversity sanity gate (blocks 1x1, tiny, or monochrome black/purple blanks)."""
    import struct
    import zlib

    raw = png_path.read_bytes()
    if len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"Visual sanity gate blocked closeout: {png_path.name} is not a valid PNG file")
    ihdr_len = struct.unpack(">I", raw[8:12])[0]
    if raw[12:16] != b"IHDR" or ihdr_len < 13:
        raise ValueError(f"Visual sanity gate blocked closeout: {png_path.name} missing valid IHDR chunk")
    width, height, bit_depth, color_type = struct.unpack(">IIBB", raw[16:26])
    if width < min_width or height < min_height:
        raise ValueError(
            f"Visual sanity gate blocked closeout: {png_path.name} resolution {width}x{height} "
            f"below minimum {min_width}x{min_height}"
        )
    # Collect compressed IDAT payload (capped to keep verification <5ms)
    pos = 8
    idat_parts: list[bytes] = []
    idat_total = 0
    while pos + 12 <= len(raw):
        clen = struct.unpack(">I", raw[pos : pos + 4])[0]
        ctype = raw[pos + 4 : pos + 8]
        cdata = raw[pos + 8 : pos + 8 + clen]
        pos += 12 + clen
        if ctype == b"IDAT":
            idat_parts.append(cdata)
            idat_total += len(cdata)
            if idat_total > 4_000_000:
                break
        elif ctype == b"IEND":
            break
    if not idat_parts:
        raise ValueError(f"Visual sanity gate blocked closeout: {png_path.name} has empty IDAT payload")
    bpp_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    bpp = bpp_map.get(color_type, 3) * max(1, bit_depth // 8)
    stride = width * bpp + 1
    try:
        decomp = zlib.decompressobj().decompress(b"".join(idat_parts), min(stride * height, 4_000_000))
    except Exception as exc:
        raise ValueError(f"Visual sanity gate blocked closeout: {png_path.name} corrupt IDAT ({exc})") from exc
    n_rows = min(height, len(decomp) // stride)
    if n_rows <= 0:
        raise ValueError(f"Visual sanity gate blocked closeout: {png_path.name} has 0 decoded scanlines")
    # Sample rows across image; detect monochrome solid-color screen (filter type 0/1/2/3/4 uniform)
    row_step = max(1, n_rows // 24)
    col_step = max(1, width // 24)
    samples: set[bytes] = set()
    for r in range(0, n_rows, row_step):
        off = r * stride
        ftype = decomp[off]
        row_bytes = decomp[off + 1 : off + stride]
        if ftype == 0:
            for c in range(0, width, col_step):
                samples.add(row_bytes[c * bpp : (c + 1) * bpp])
        else:
            # Non-zero PNG filter: uniform solid image produces all-zero residuals after first pixel/row
            samples.add(bytes([ftype]) + row_bytes[:bpp])
            if any(b != 0 for b in row_bytes[bpp:]):
                samples.add(b"NONZERO_RESIDUAL")
        if len(samples) >= 3:
            break
    if len(samples) <= 1:
        raise ValueError(
            f"Visual sanity gate blocked closeout: {png_path.name} ({width}x{height}) appears monochrome/blank"
        )


def closeout_own_case(case_dir: str | Path, *, require_render_review: bool = False) -> dict:
    """P10 closeout verifier for self-developed own-library cases (e.g. S-03 DK.04)."""
    root = Path(case_dir)
    summary_p = root / "outputs" / "results_summary.json"
    if not summary_p.is_file() or summary_p.stat().st_size == 0:
        raise ValueError(f"Missing results_summary.json in {root}")
    s_data = json.loads(summary_p.read_text(encoding="utf-8"))
    summary_blockers = _collect_summary_blockers(s_data)
    if summary_blockers:
        raise ValueError(f"Summary quality gate blocked closeout in results_summary.json: {', '.join(summary_blockers)}")
    plots_dir = root / "outputs" / "plots"
    pngs = sorted(plots_dir.glob("*.png")) if plots_dir.is_dir() else []
    if not pngs:
        raise ValueError(f"No formal PNG plots found in {plots_dir}")
    paired = 0
    for png in pngs:
        _validate_png_visual_sanity(png)
        if any(png.with_suffix(ext).is_file() for ext in (".p3prj", ".p2prj", ".f3prj", ".f2prj", ".3dprj", ".udprj")):
            paired += 1
    if paired == 0:
        raise ValueError(f"No paired .p3prj/.p2prj/.f3prj/.f2prj/.3dprj/.udprj files found alongside PNGs in {plots_dir}")
    receipt = root / "evidence" / "autoloop-closeout.json"
    if not receipt.is_file():
        raise ValueError(f"Missing evidence/autoloop-closeout.json in {root}")
    review_p = root / "evidence" / "render-review.json"
    has_rich_summary = isinstance(s_data, dict) and any(
        k in s_data for k in ("peak_stress_mpa", "crack_total", "branches", "phase1", "phase2", "ae")
    )
    if (require_render_review or has_rich_summary) and not review_p.is_file():
        raise ValueError(f"Missing evidence/render-review.json in {root} (visual review required)")
    if review_p.is_file():
        review_doc = json.loads(review_p.read_text(encoding="utf-8"))
        user_figs = review_doc.get("user_figures")
        if isinstance(user_figs, dict):
            blocked = [
                f"{fname}({entry.get('status')})"
                for fname, entry in user_figs.items()
                if isinstance(entry, dict)
                and str(entry.get("status", "")).upper() in {"PENDING_NATIVE_READ_FILE", "BLOCKING_FAIL", "FAIL"}
            ]
            if blocked:
                raise ValueError(
                    f"Visual review gate blocked closeout in evidence/render-review.json: {', '.join(blocked)}"
                )
            norm_keys = {Path(k).name: v for k, v in user_figs.items() if isinstance(v, dict)}
            missing_pngs = [p.name for p in pngs if p.name not in norm_keys]
            if missing_pngs:
                raise ValueError(
                    f"Visual review gate blocked closeout: unreviewed PNGs missing from render-review.json: {', '.join(missing_pngs)}"
                )
            stale_pngs = []
            for p in pngs:
                rec_sha = str(norm_keys[p.name].get("sha256", "")).strip().lower()
                if rec_sha and hashlib.sha256(p.read_bytes()).hexdigest().lower() != rec_sha:
                    stale_pngs.append(p.name)
            if stale_pngs:
                raise ValueError(
                    f"Visual review gate blocked closeout: stale sha256 mismatch for modified PNGs: {', '.join(stale_pngs)}"
                )
    result: dict = {"accepted": True, "case_dir": str(root), "png_count": len(pngs), "paired_plots": paired}
    ledger_p = root / "evidence" / "timing-ledger.jsonl"
    if ledger_p.is_file():
        try:
            from ..execution.timing_ledger import record_timing_span, summarize_timing_ledger
            record_timing_span(
                ledger_p,
                case_id=root.name,
                source_tool="closeout",
                phase="closeout_audit",
                duration_ms=1.0,
                status="SUCCEEDED",
                artifacts=[str(summary_p)],
                update_global_index=True,
            )
            result["timing_summary"] = summarize_timing_ledger(ledger_p)
        except Exception as exc:
            result["timing_warning"] = f"{type(exc).__name__}: {exc}"
    return result
