"""Restore-only case rendering; imported by the two registered render entries.

A case can be rendered in scope. ``evidence/render-scope.json`` holding
``{"only": [figure ids]}`` restricts a run to those figures; the workflow gate
reads the same file, so the reserved hops and the work always cover the same set.
Rows outside the scope are carried over from the previous receipt and are only
trusted when the stage SAV still hashes to what that receipt recorded. The merged
receipt keeps covering every declared figure, because closeout compares the
export list against the manifest and rejects partial coverage. With no scope file
the behaviour is exactly the historical one: every figure, every stage.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .render_scope import archive_scope, group_by_stage, read_scope, select_figures


def _export_key(entry):
    """One canonical spelling for an export path inside the receipt.

    The renderer always writes as_posix() targets, but a receipt repaired by hand
    (or by an earlier partial run) can carry the backslash form. Comparing the two
    spellings as strings makes the same file look like two figures, which is how
    softbonded reported 64 images for 54 PNGs on disk.
    """
    return Path(str(entry)).as_posix()


def _hash(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _stages_for(case):
    """Read the stage list from the registered manifest instead of hard-coding it."""
    manifest = Path(__file__).with_name('case_entrypoints.json')
    spec = json.loads(manifest.read_text(encoding='utf-8')).get(case)
    if not spec or not spec.get('stages'):
        raise ValueError(f'No registered stage list for case {case!r}; add "stages" to case_entrypoints.json')
    return list(spec['stages'])


def _recipe_module(case):
    """Import the per-case recipe module.

    The figure plan lives beside the drawing recipe, not in this router. Adding
    a case therefore means writing ``recipes/<case>.py`` and registering it; it
    never means editing this file. A missing module is an error rather than a
    silent fallback, because the old ``else`` branch made a new case inherit
    tunnelbbm's plan without anyone noticing.
    """
    import importlib
    try:
        return importlib.import_module(f'.recipes.{case}', __package__)
    except ModuleNotFoundError as exc:
        raise ValueError(
            f'No render recipe module for case {case!r}; expected itasca_geolab/recipes/{case}.py'
        ) from exc


def _figures_for(case, stage):
    """Figure plan for one stage, read from the case's recipe module."""
    module = _recipe_module(case)
    plan = getattr(module, 'figures', None)
    if plan is None:
        raise ValueError(f'recipes/{case}.py must define figures(stage)')
    return list(plan(stage))


def _pre_figures_for(case):
    """Optional hook for views that need the loaded model (e.g. computed cameras)."""
    module = _recipe_module(case)
    return getattr(module, 'pre_figures', None)


def _recipe_name_for(case, source):
    """Name of the drawing function for (case, source).

    Returns a NAME, not a callable, so the caller resolves it against the ``diag``
    object it was handed. That keeps the recipe injectable: a test can pass a
    stand-in ``diag`` and the router will still call through it. Resolving the
    callable from the module directly would bypass that seam.

    Each recipe module names its entry point with ``RECIPE`` (a callable). Cases
    that need two drawings (buttress) expose ``recipe_for(source)`` instead.
    """
    module = _recipe_module(case)
    if hasattr(module, 'recipe_for'):
        return module.recipe_for(source).__name__
    recipe = getattr(module, 'RECIPE', None)
    if recipe is None:
        raise ValueError(f'recipes/{case}.py must define RECIPE or recipe_for(source)')
    return recipe.__name__


def _resolve_recipe(diag, case, source):
    """The drawing callable for (case, source), wherever it actually lives.

    The router used to return a NAME and let the caller do ``getattr(diag, name)``,
    which only works if the forwarder re-exports that function. Seven cases
    (tunnelbbm, softbonded, sleevedtriaxial, fragmentation, bondedassembly,
    rocktesting, rocktesting3d) define their own RECIPE and were never added to
    ``gui_diag_recipes.__all__``, so every render of those cases died with
    ``module 'gui_diag_recipes' has no attribute 'diag_tunnelbbm_copy'`` - which
    is why tunnelbbm's sixteen figures were never redrawn.

    Resolution order keeps the injectable seam the tests rely on: a stand-in
    ``diag`` object that actually provides the name wins, so a test can still
    pass a fake. Only when it does not is the case module consulted directly.
    """
    name = _recipe_name_for(case, source)
    provided = getattr(diag, name, None)
    if provided is not None:
        return provided
    module = _recipe_module(case)
    direct = getattr(module, name, None)
    if direct is None:
        raise ValueError(
            f'{case}: recipe {name!r} is neither exported by the diag forwarder '
            f'nor defined in recipes/{case}.py')
    return direct


class RestoreOnly:
    """Restrict recipe commands to display operations, even after an exception.

    `command` is the only write channel, and it accepts nothing but a single
    literal plot command. Reads are forwarded untouched: a recipe that has to
    compute a camera (rockslide's ``pre_figures`` averages the block positions)
    needs the model handles, and blocking those made the guard reject a legal
    read as if it were a write.

    The distinction that matters is read vs. write, not "engine touched vs. not":
    ``it.rblock.list()`` cannot change the model, ``it.command('model solve')``
    can. Every attribute except ``command`` is delegated, so the guard still has
    no way to run a non-plot command.
    """
    def __init__(self, engine):
        self.engine = engine

    def command(self, command):
        text = command.strip()
        if (not text.lower().startswith('plot ') or any(c in text for c in '\r\n;')
                or '[' in text or ']' in text):
            raise ValueError('Render recipes may issue one literal Plot command only')
        return self.engine.command(command)

    def __getattr__(self, name):
        # Only reachable for names not defined above, i.e. everything except
        # `command` and `engine` - so reads pass through, writes still cannot.
        return getattr(self.engine, name)


def _declared_figures(case):
    """The case's declared figures, read from the manifest."""
    manifest = Path(__file__).with_name('case_entrypoints.json')
    spec = json.loads(manifest.read_text(encoding='utf-8')).get(case)
    if not spec or not spec.get('figures'):
        raise ValueError(f'No registered figure list for case {case!r}')
    return list(spec['figures'])


def _stage_figure_ids(declared, stage):
    """The figure ids declared for one stage."""
    return [figure['id'] for figure in declared if figure['stage'] == stage]


def render_case(it, diag, case, root):
    root = Path(root)
    evidence, work = root / 'evidence', root / 'work'
    report = {'case_id': case, 'status': 'running', 'stages': [], 'visual_acceptance': 'pending', 'errors': []}
    receipt = evidence / 'render-receipt.json'

    # Rows the scope does not cover are carried over from the previous receipt,
    # so the merged receipt still describes every declared figure and closeout's
    # coverage check keeps passing.
    previous = {}
    if receipt.is_file():
        try:
            for old_row in json.loads(receipt.read_text(encoding='utf-8')).get('stages', []):
                if old_row.get('stage'):
                    previous[old_row['stage']] = old_row
        except (OSError, ValueError):
            previous = {}

    def persist():
        receipt.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    persist()
    rendered_ids = []
    try:
        # Stage lists live in case_entrypoints.json, not here: adding a case must
        # not require editing this router. The kernel stays product-agnostic, the
        # way an autoloop core is supposed to.
        stages = _stages_for(case)
        only = read_scope(root)
        declared = _declared_figures(case)
        scoped = group_by_stage(select_figures({'figures': declared}, only))
        for stage in stages:
            if only is not None and not scoped.get(stage):
                # Nothing for this stage in scope: keep the accepted row and do
                # not restore a model for no reason. A scope cannot invent a row
                # for a stage that was never rendered, because closeout compares
                # the export list against the manifest and would reject it.
                if stage not in previous:
                    raise RuntimeError(
                        "Render scope covers no figure of stage '" + stage +
                        "' and no previous receipt row exists; render the case fully first")
                report['stages'].append(previous[stage])
                continue
            sav = work / (stage + '.sav')
            before_hash = _hash(sav)
            it.command(f"model restore '{sav.as_posix()}'")
            cycle = it.cycle()
            row = {'stage': stage, 'cycle_before': cycle, 'sav_before': before_hash, 'exports': []}
            if only is not None and stage in previous:
                # Keep the accepted exports of figures this run does not redraw, and
                # normalise each path so a row inherited from a receipt written with
                # another spelling cannot be appended twice. softbonded ended up with
                # 64 entries for 54 files exactly this way.
                row['exports'] = [_export_key(e) for e in (previous[stage].get('exports') or [])]
            report['stages'].append(row)
            try:
                pre = _pre_figures_for(case)
                if pre is not None:
                    pre(RestoreOnly(it), diag, stage, evidence, row)
                plots = _figures_for(case, stage)
                allowed = set(scoped.get(stage) or [])
                for source, suffix, title in plots:
                    for language in ('en', 'cn'):
                        target = (evidence / (stage + '-' + suffix + '-' + language + '.png')).as_posix()
                        if only is not None and (stage + '-' + suffix + '-' + language) not in allowed:
                            continue
                        recipe = _resolve_recipe(diag, case, source)
                        outcome = recipe(RestoreOnly(it), source, '正式对照 ' + language,
                                         title, target, chinese=language == 'cn', stage=stage)
                        target = _export_key(target)
                        if target not in row['exports']:
                            row['exports'].append(target)
                        # A recipe that localises its cn track reports how. Recording
                        # it here is what lets closeout tell "the caption landed" from
                        # "the command was accepted and drew nothing" - tunnelbbm's
                        # cn figures passed every gate for a month carrying no Chinese
                        # because this return value was thrown away.
                        #
                        # Only a recipe that actually reports may be judged. Most
                        # recipes localise by a route they do not report at all
                        # (softbonded's chart branch writes Chinese axis labels), so
                        # an absent key must stay absent: flattening "did not report"
                        # and "reported None" into one None accused ten softbonded
                        # figures whose captions were plainly in the pixels.
                        if language == 'cn' and isinstance(outcome, dict) \
                                and 'cn_localised' in outcome:
                            row.setdefault('localisation', {})[target] = outcome['cn_localised']
                        rendered_ids.append(stage + '-' + suffix + '-' + language)
            finally:
                row['cycle_after'] = it.cycle()
                row['sav_after'] = _hash(sav)
                row['state_unchanged'] = row['cycle_before'] == row['cycle_after'] and row['sav_before'] == row['sav_after']
                persist()
                if not row['state_unchanged']:
                    raise RuntimeError('Render changed simulation state: ' + stage)
        report['status'] = 'completed'
    except Exception as exc:
        report['status'] = 'failed'
        report['errors'].append(str(exc))
        raise
    finally:
        persist()
        try:
            archive_scope(root, rendered_ids)
        except (OSError, ValueError):
            pass
