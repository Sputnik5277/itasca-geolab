"""Tests for REA-151 #75 PFC9_ENERGY_BOUNDARY_WITHOUT_DISSIPATION."""
from __future__ import annotations

from itasca_geolab.code.rea151_linter import find_rea151_violations


def test_incomplete_4ch_py_with_docstring_decoy_triggers_warning() -> None:
    src = (
        '"""Docstring decoy: energy-slip energy-damp energy-dashpot."""\n'
        "e_b = it.fish.call('mech.energy', 'energy-boundary')\n"
        "e_s = it.fish.call('mech.energy', 'energy-strain')\n"
        "e_pb = it.fish.call('mech.energy', 'energy-pbstrain')\n"
        "e_k = it.fish.call('mech.energy', 'energy-kinetic')\n"
        "# energy-slip energy-damp comment decoy\n"
    )
    hits = [
        v for v in find_rea151_violations(src, filename="cyclic_4ch.py")
        if v["rule"] == "PFC9_ENERGY_BOUNDARY_WITHOUT_DISSIPATION"
    ]
    assert len(hits) == 1
    assert hits[0]["severity"] == "WARNING"
    assert "energy-slip" in hits[0]["content"]


def test_complete_7ch_py_passes_cleanly() -> None:
    src = (
        "e_b = it.fish.call('mech.energy', 'energy-boundary')\n"
        "e_s = it.fish.call('mech.energy', 'energy-strain')\n"
        "e_pb = it.fish.call('mech.energy', 'energy-pbstrain')\n"
        "e_k = it.fish.call('mech.energy', 'energy-kinetic')\n"
        "e_sl = it.fish.call('mech.energy', 'energy-slip')\n"
        "e_dp = it.fish.call('mech.energy', 'energy-dashpot')\n"
        "e_dm = it.fish.call('mech.energy', 'energy-damp')\n"
    )
    hits = [
        v for v in find_rea151_violations(src, filename="cyclic_7ch.py")
        if v["rule"] == "PFC9_ENERGY_BOUNDARY_WITHOUT_DISSIPATION"
    ]
    assert not hits


def test_incomplete_dat_triggers_warning_and_plain_dat_passes() -> None:
    bad_dat = "model energy mechanical on\nfish define log_e\n  local eb = mech.energy('energy-boundary') ; energy-slip energy-damp\nend\n"
    hits_bad = [
        v for v in find_rea151_violations(bad_dat, filename="cyclic.p2dat")
        if v["rule"] == "PFC9_ENERGY_BOUNDARY_WITHOUT_DISSIPATION"
    ]
    assert len(hits_bad) == 1

    plain_dat = "model new\nmodel solve ratio-average 1e-5 or cycles 1000\n"
    hits_plain = [
        v for v in find_rea151_violations(plain_dat, filename="plain.p2dat")
        if v["rule"] == "PFC9_ENERGY_BOUNDARY_WITHOUT_DISSIPATION"
    ]
    assert not hits_plain
