"""Tier-2 deterministic freeze-thaw physical formula gate (Red-to-Green on real S-03 scripts)."""
from __future__ import annotations

import math
import re
from pathlib import Path

import pytest


def _strip_fish_comments(text: str) -> list[tuple[int, str]]:
    return [(i, re.sub(r";.*$", "", l)) for i, l in enumerate(text.splitlines(), 1)]


def evaluate_ft_script(text: str) -> dict:
    code_lines = _strip_fish_comments(text)
    joined = "\n".join(l for _, l in code_lines)
    errors = []

    has_constrained_uv = bool(
        re.search(r"\b(?:ft_pi|cal_pi)\b", joined)
        and re.search(r"\b(?:uv|u_v)\b", joined)
        and re.search(r"\bE_(?:yanshi|rock)\b", joined)
    )
    for idx, l in code_lines:
        if re.search(r"0\.09\s*\*.*\b(?:v0|v0_new|vol)\b|\b(?:v0|v0_new|vol)\b.*\*.*0\.09", l, re.I):
            if not has_constrained_uv:
                errors.append(f"L{idx}: FT-EXP-01 free-water 0.09*v0 expansion")

    dj_01 = None
    if "0.139" in joined and "0.268" in joined:
        anchors = [i for i, l in code_lines if "0.139" in l or "0.268" in l]
        lo, hi = max(1, min(anchors) - 10), min(len(code_lines), max(anchors) + 15)
        block = "\n".join(l.strip() for i, l in code_lines if lo <= i <= hi and l.strip())
        has_damping = bool(
            re.search(r"\bbr\b\s*\*\s*\(\s*1(?:\.0)?\s*-\s*ex\s*\)", block)
            or re.search(r"\(\s*1(?:\.0)?\s*-\s*ex\s*\)\s*\*\s*\bbr\b", block)
            or re.search(r"\*\s*\(\s*1(?:\.0)?\s*-\s*(?:math\.)?exp\s*\(", block)
        )
        ex = math.exp(-0.268 * 0.1)
        br = max(0.0, min(1.0, 1.0 + 0.139 * (10.0 ** (1.0 / 3.0)) * math.log((1.0 + ex) / 2.0)))
        dj_01 = br * (1.0 - ex) if has_damping else br
        if not has_damping or dj_01 > 0.08:
            errors.append(f"FT-WU-02 missing (1-ex) damping: dj(0.1C)={dj_01:.6f}")

    return {"ok": len(errors) == 0, "errors": errors, "dj_01": dj_01}


def test_rejects_free_expansion_and_missing_damping_fixture():
    bad = """
    fish define bad_ft
        ball.extra(bp, 2) = 0.09 * ft_dongzhang_factor * v0
        local dj = 1.0 + 0.139 * ((1.0 / dt)^(1.0 / 3.0)) * math.ln((1.0 + math.exp(-0.268 * dt)) / 2.0)
    end
    """
    res = evaluate_ft_script(bad)
    assert not res["ok"]
    assert len(res["errors"]) == 2
    assert res["dj_01"] > 0.99


def test_real_1121_bad_script_fails_and_orig_script_passes():
    bad_p = Path(r"D:\ItascaRuns\S03_LuMain_BlindTest_20261121\scripts\s03_02_freeze_thaw_lib.p3fis")
    good_p = Path(r"D:\CodexSidecars\itasca-mcp\own-library\cases\S03_PFC3D_Freeze_Thaw_Damage\01_ft_zero_intrusion.p3fis")
    if bad_p.is_file():
        bad_res = evaluate_ft_script(bad_p.read_text(encoding="utf-8", errors="replace"))
        assert not bad_res["ok"], "Expected 11-21 bad script to FAIL"
        assert bad_res["dj_01"] == pytest.approx(0.996014, abs=1e-4)
    if good_p.is_file():
        good_res = evaluate_ft_script(good_p.read_text(encoding="utf-8", errors="replace"))
        assert good_res["ok"], f"Expected orig script to PASS, got {good_res['errors']}"
        assert good_res["dj_01"] == pytest.approx(0.026339, abs=1e-4)
