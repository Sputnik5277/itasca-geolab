"""The pre-work recital must leave a file, and the gate must notice when it does not.

The skill's section zero calls the four-part recital "not optional" and the owner
asked for it twice. Nothing enforced it: `grep -r recital src/` returned nothing,
so a case could be accepted with no recital on record and no gate would say a
word. A rule that costs attention and buys nothing is worse than no rule.

Scope is deliberate. The fifteen cases registered before 2026-11-09 never wrote
one - their recitals happened in the chat window, which is where a pre-work
declaration belongs, but they left no file. Asking them to write one now would
not recover the recital: a recital written after the work is a recollection, and
a recollection is shaped by what already happened. So the requirement starts with
the next case registered, and these tests pin both halves of that boundary.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from itasca_personal import case_closeout

MANIFEST = Path(case_closeout.__file__).with_name('case_entrypoints.json')

RECITAL = """# 复述

## 理念
从原文、源码和成熟实例中学会做；用实际结果校正理解；把所得变成下次能直接调用的能力；先复用，再改造。

## MCP 三件套
索引条数 / reference 树类数 / 门禁规则，现查。

## 六步循环
读懂官方 → 建判据 → 验初态 → 跑分支 → 对照 → 收口。本例第 2 步填 A/B/C。

## 预期表
| 项 | 值 |
| --- | --- |
| 案例名 | probe |
"""


def _spec(tmp_path, **overrides):
    solve = tmp_path / 'solve.py'
    solve.write_text('print("solve")\n', encoding='utf-8')
    spec = {'solve': str(solve), 'render': str(solve), 'work': str(tmp_path),
            'product': 'pfc3d', 'human_note': str(solve),
            'figures': [], 'pinned': {}, 'stages': []}
    spec.update(overrides)
    return spec


def test_case_without_date_is_exempt(tmp_path):
    """Every case registered before this field existed must stay accepted."""
    spec = _spec(tmp_path)
    assert case_closeout._missing_recital('probe', spec) is None


def test_case_dated_before_the_rule_is_exempt(tmp_path):
    spec = _spec(tmp_path, registered_at='2026-11-07')
    assert case_closeout._missing_recital('probe', spec) is None


def test_new_case_without_recital_is_refused(tmp_path):
    spec = _spec(tmp_path, registered_at='2026-11-09')
    problem = case_closeout._missing_recital('probe', spec)
    assert problem and 'PROMPT-RECITAL.md' in problem


def test_new_case_with_complete_recital_passes(tmp_path):
    spec = _spec(tmp_path, registered_at='2026-11-09')
    (tmp_path / 'evidence').mkdir()
    (tmp_path / 'evidence' / 'PROMPT-RECITAL.md').write_text(RECITAL, encoding='utf-8')
    assert case_closeout._missing_recital('probe', spec) is None


def test_new_case_with_partial_recital_names_the_missing_sections(tmp_path):
    spec = _spec(tmp_path, registered_at='2026-11-09')
    (tmp_path / 'evidence').mkdir()
    (tmp_path / 'evidence' / 'PROMPT-RECITAL.md').write_text('# 复述\n## 理念\n只写了理念\n',
                                                            encoding='utf-8')
    problem = case_closeout._missing_recital('probe', spec)
    assert problem and 'MCP 三件套' in problem and '预期表' in problem


def test_every_registered_case_is_currently_exempt_or_complete():
    """No registered case may be silently blocked by the new requirement.

    This is the guard against the gate turning fifteen accepted cases into
    failures the moment it was added.
    """
    manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
    blocked = {case: case_closeout._missing_recital(case, spec)
               for case, spec in manifest.items()}
    blocked = {case: why for case, why in blocked.items() if why}
    assert blocked == {}, f'registered cases blocked by the recital gate: {blocked}'
