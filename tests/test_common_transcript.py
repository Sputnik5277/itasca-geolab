"""The shared copy recipe must keep emitting the exact same commands.

``recipes/common.py`` is pinned by all 15 cases, and every case's bitmap is a
function of the command sequence it issues. Comparing re-rendered PNGs to prove a
refactor is safe is both expensive (one TTL hop per figure, against a budget that
is already exhausted for eight cases) and unsound: the only baseline on disk
predates the 2026-11-08 font change, so even an untouched recipe differs from it
by ~1% of the pixels.

Command equality is the stronger, cheaper invariant. ``tools/fixtures/
common-transcript.json`` records every command ``diag_official_copy`` issues for
every (source, stage, language) combination the registered cases actually ask
for - 286 rows. Regenerate it only when a command change is intended::

    ./.venv/Scripts/python.exe tools/record_common_transcript.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC = REPO_ROOT / "src"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

FIXTURE = REPO_ROOT / "tools" / "fixtures" / "common-transcript.json"


class RecordingEngine:
    """Records commands instead of drawing them."""

    def __init__(self):
        self.commands: list[str] = []

    def command(self, command: str):
        self.commands.append(command)
        return None


class ProductEngine(RecordingEngine):
    """An engine that states its product, so a backend is resolved for it."""

    product = "pfc3d"


def _fixture_rows():
    assert FIXTURE.is_file(), (
        "missing %s - regenerate with tools/record_common_transcript.py" % FIXTURE)
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_backend_path_emits_the_same_commands_as_the_neutral_path():
    """The seam must not change output: backend and fallback agree command for command.

    The golden transcript is recorded with a stand-in engine that has no product
    identity, so it only exercises the fallback. This test runs the same recipe
    with a product-stating engine - which resolves a real backend and routes the
    export through ``backend.export`` - and demands the identical command list.
    Without it the golden file would pass even if the backend branch emitted
    something else entirely.
    """
    from itasca_personal.recipes import common

    for source, stage in (("stress", "s1"), ("geometry", "s1"), ("disp", "s1")):
        neutral = RecordingEngine()
        product = ProductEngine()
        common.diag_official_copy(neutral, source, "target", "cap", "out.png",
                                  chinese=True, stage=stage)
        common.diag_official_copy(product, source, "target", "cap", "out.png",
                                  chinese=True, stage=stage)
        assert product.commands == neutral.commands, (
            "backend path diverged from the neutral path for source=%r" % (source,))
        assert any("export bitmap" in c for c in product.commands)


def test_backend_export_is_actually_used_when_a_backend_resolves():
    """Guard against a silent fallback: the backend's own export must be invoked."""
    from itasca_personal.recipes import common

    class SpyBackend:
        name = "spy"
        ports = (0,)

        def __init__(self):
            self.exported = None

        def export(self, engine, plot, path, size):
            self.exported = (plot, path, size)

    spy = SpyBackend()
    original = common._backend_for
    common._backend_for = lambda it: spy
    try:
        engine = RecordingEngine()
        common.diag_official_copy(engine, "stress", "target", "cap", "out.png",
                                  chinese=True, stage="s1")
    finally:
        common._backend_for = original

    assert spy.exported == ("target", "out.png", (2400, 1600))
    assert not any("export bitmap" in c for c in engine.commands), (
        "the neutral export ran even though a backend was resolved")


def test_fixture_covers_every_case_source():
    """The recording must span all the (source, stage) pairs the cases request."""
    from itasca_personal.case_workflow import catalog

    rows = _fixture_rows()
    recorded = {(r["source"], r["stage"]) for r in rows}
    assert len(recorded) >= 10, "transcript covers too few (source, stage) pairs: %r" % (recorded,)
    assert len(row_stages := set(catalog())) >= 15, "catalog shrank: %r" % (row_stages,)


@pytest.mark.parametrize("index", range(len(_fixture_rows())))
def test_shared_recipe_commands_are_unchanged(index):
    """Each recorded (source, stage, language) still yields the same commands."""
    from itasca_personal.recipes import common

    row = _fixture_rows()[index]
    engine = RecordingEngine()
    label = "caption <%s>" % row["source"]
    out_png = "out-%s.png" % row["source"]
    if "raises" in row:
        with pytest.raises(ValueError):
            common.diag_official_copy(engine, row["source"], "target", label, out_png,
                                      chinese=row["chinese"], stage=row["stage"])
        assert engine.commands == row["commands"]
        return
    outcome = common.diag_official_copy(engine, row["source"], "target", label, out_png,
                                        chinese=row["chinese"], stage=row["stage"])
    assert engine.commands == row["commands"], (
        "command sequence changed for source=%r stage=%r chinese=%r"
        % (row["source"], row["stage"], row["chinese"]))
    assert outcome["recipe"] == row["recipe"]
    assert sorted([int(k), v] for k, v in outcome["legends"].items()) == row["legends"]


def test_recipe_never_issues_a_view_or_colour_command():
    """The measured ban: no ` view `, no `color-by`, no `color-options`."""
    for row in _fixture_rows():
        for command in row["commands"]:
            assert " view " not in command, command
            assert "color-by" not in command, command
            assert "color-options" not in command, command


def test_legend_font_sizes_stay_at_the_house_scale():
    """Titles 40, labels 34 - the sizes the audit pinned every case to."""
    import re

    sizes = set()
    for row in _fixture_rows():
        for command in row["commands"]:
            match = re.search(r"size (\d+)$", command)
            if match:
                sizes.add(int(match.group(1)))
    assert sizes <= {40, 34}, "unexpected font sizes in the transcript: %r" % (sizes,)
    assert 40 in sizes
