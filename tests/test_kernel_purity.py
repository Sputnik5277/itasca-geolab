"""The kernel must stay free of things that make it untestable or environment-bound.

Ported from KKKKhazix/agent-autoloop's tests/purity.test.ts (HEAD fade2ce), where
AGENTS.md states the boundary as: the kernel only receives, sorts, dispatches and
records; it does not connect to anything and does not know any product's name.

The criteria are NOT copied verbatim, because our kernel has different legitimate
needs. His forbids reading the clock, the random source, the environment and files.
Ours must read files - verifying a SAV hash is the gate's whole job - and must know
which bridge port it is on. What we can and should forbid is the part that would
silently make behaviour depend on something invisible:

  * no network          - the kernel never talks to anything; the bridge client does
  * no clock/randomness - a gate decision must be reproducible from its inputs
  * no case names       - adding a case must not require editing the kernel
  * no product logic    - one port->product table is configuration, not a branch

Why this test rather than a comment: on 2026-11-09 seven cases turned out to be
unrenderable for three days, and nothing failed because no test asserted the
property. A boundary that only lives in prose is a boundary nobody defends.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

PERSONAL = Path(__file__).resolve().parents[1] / 'src' / 'itasca_personal'

# The files that decide, gate and record. Recipes and tools may legitimately do
# more; these three are the ones whose behaviour must be predictable.
KERNEL = ['case_workflow.py', 'case_closeout.py', 'case_render.py']

# One table mapping bridge ports to products. The kernel has to know which engine
# it drives - that is not a case branch. Anything beyond this is drift.
PRODUCT_TABLE = 'BRIDGE_PORTS'


def _source(name):
    return (PERSONAL / name).read_text(encoding='utf-8')


def _tree(name):
    return ast.parse(_source(name))


@pytest.mark.parametrize('name', KERNEL)
def test_kernel_never_opens_a_network_connection(name):
    """The kernel decides; the bridge client transports. Mixing them hides retries."""
    text = _source(name)
    for forbidden in ('urlopen', 'requests.get', 'requests.post', 'http.client',
                      'socket.create_connection', 'urllib.request'):
        assert forbidden not in text, f'{name} reaches the network via {forbidden}'


@pytest.mark.parametrize('name', KERNEL)
def test_kernel_does_not_read_the_clock_or_randomness(name):
    """A gate decision must be reproducible from its inputs alone.

    A timestamp inside the decision makes the same inputs produce different
    outcomes, which is exactly what makes a failure hard to reproduce.
    """
    text = _source(name)
    for forbidden in ('time.time(', 'time.monotonic(', 'datetime.now(',
                      'datetime.utcnow(', 'random.', 'uuid.uuid4('):
        assert forbidden not in text, f'{name} depends on {forbidden}'


@pytest.mark.parametrize('name', KERNEL)
def test_kernel_does_not_branch_on_a_case_name(name):
    """Adding a case must be a manifest entry plus a recipe, never a kernel edit."""
    text = _source(name)
    literals = re.findall(r"""==\s*['"]([a-z0-9_-]+)['"]""", text)
    cases = {p.stem for p in (PERSONAL / 'recipes').glob('*.py')}
    offenders = [value for value in literals if value in cases]
    assert not offenders, f'{name} branches on case name(s) {offenders}'


@pytest.mark.parametrize('name', KERNEL)
def test_product_names_appear_only_in_the_port_table(name):
    """A product name is allowed in BRIDGE_PORTS and nowhere else.

    Stated as a rule rather than 'zero occurrences' because the kernel genuinely
    must know which engine it drives; what it must not do is grow product-specific
    behaviour branches.
    """
    text = _source(name)
    lines = text.splitlines()
    offenders = []
    for number, line in enumerate(lines, 1):
        if not re.search(r'["\'](pfc3d|pfc2d|flac3d|3dec)["\']', line):
            continue
        if PRODUCT_TABLE in line:
            continue
        offenders.append((number, line.strip()[:70]))
    assert not offenders, f'{name} names a product outside {PRODUCT_TABLE}: {offenders}'


def test_the_three_kernel_files_exist_and_are_the_ones_we_think():
    """Guard the list itself: a renamed kernel file would silently escape all of this."""
    for name in KERNEL:
        assert (PERSONAL / name).is_file(), f'kernel file {name} is missing'


@pytest.mark.parametrize('name', KERNEL)
def test_kernel_parses_as_python(name):
    """A purity test that cannot parse the file proves nothing about it."""
    _tree(name)
