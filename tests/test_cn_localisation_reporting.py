"""An unreported caption route must not be confused with a failed one.

``case_closeout._unlocalised_cn`` rejects a cn figure whose recipe reported no
caption route, and it says why in its own docstring: "a case whose recipe does
not localise at all is not accused here, because the absence of a report is not
evidence of an empty caption."

The renderer used to break that contract before closeout ever saw it, by
flattening the two cases into one value:

    row['localisation'][target] = outcome.get('cn_localised')   # absent -> None

so a recipe that localised silently (softbonded's chart branch writes Chinese
axis labels and reports nothing) looked exactly like one that tried every route
and saw each accepted-but-invisible. Ten softbonded figures were rejected that
way on 2026-11-09 while their captions were plainly in the pixels.

The rule these tests pin: **only an explicit report is recorded, and only an
explicit None is condemned.**
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from itasca_personal.case_closeout import _unlocalised_cn  # noqa: E402


def _record_localisation(outcome):
    """The renderer's rule, isolated: what gets written into the receipt."""
    recorded = {}
    if isinstance(outcome, dict) and "cn_localised" in outcome:
        recorded["fig.png"] = outcome["cn_localised"]
    return recorded


def test_silent_recipe_records_nothing():
    """A recipe that localises without reporting leaves no entry at all."""
    assert _record_localisation({"recipe": "x", "source": "y"}) == {}


def test_silent_recipe_is_not_accused_by_closeout():
    """No entry means no accusation - the docstring's stated contract."""
    render = {"stages": [{"localisation": _record_localisation({"recipe": "x"})}]}
    assert _unlocalised_cn(render) is None


def test_explicit_none_is_still_condemned():
    """A recipe that tried every route and saw each invisible must be caught."""
    recorded = _record_localisation({"recipe": "x", "cn_localised": None})
    assert recorded == {"fig.png": None}
    render = {"stages": [{"localisation": recorded}]}
    assert _unlocalised_cn(render) == "fig.png"


def test_explicit_route_passes():
    recorded = _record_localisation({"recipe": "x", "cn_localised": "legend item 2: 标题"})
    render = {"stages": [{"localisation": recorded}]}
    assert _unlocalised_cn(render) is None


def test_renderer_no_longer_flattens_absence_into_none():
    """Guard the source: the receipt must be written from the raw key, not .get()."""
    source = (SRC / "itasca_personal" / "case_render.py").read_text(encoding="utf-8")
    assert "outcome.get('cn_localised')" not in source, (
        "case_render flattens 'did not report' into None again; closeout will "
        "accuse every recipe that localises without reporting")
    assert "'cn_localised' in outcome" in source
