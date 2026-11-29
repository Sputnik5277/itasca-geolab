"""Red->green tests for M1/M2 PFC9 FISH syntax & ISRM platen Fz sign rules."""
from __future__ import annotations

from itasca_geolab.code.rea151_linter import find_rea151_violations


def _rules(text: str, filename: str = "case.p3dat") -> set[str]:
    return {v["rule"] for v in find_rea151_violations(text, filename=filename)}


def test_pfc9_fish_file_write_list_str_red_to_green() -> None:
    bad = "model new\nfish define f\n  file.write(fp, list(txt))\nend\n"
    good = "model new\nfish define f\n  file.write(fp, list.append(list, txt))\nend\n"
    assert "REA_PFC9_FILE_WRITE_LIST_STR" in _rules(bad)
    assert "REA_PFC9_FILE_WRITE_LIST_STR" not in _rules(good)


def test_pfc9_fish_before_model_new_red_to_green() -> None:
    bad = "fish define helper\n  local a = 1\nend\nmodel new\n@helper\n"
    good = "model new\nfish define helper\n  local a = 1\nend\n@helper\n"
    assert "REA_PFC9_FISH_BEFORE_MODEL_NEW" in _rules(bad)
    assert "REA_PFC9_FISH_BEFORE_MODEL_NEW" not in _rules(good)


def test_pfc9_dup_local_in_fish_red_to_green() -> None:
    bad = "model new\nfish define scan\n  loop foreach local bp ball.list\n  end_loop\n  loop foreach local bp ball.list\n  end_loop\nend\n"
    good = "model new\nfish define scan\n  loop foreach local bp ball.list\n  end_loop\n  loop foreach local bp2 ball.list\n  end_loop\nend\n"
    assert "REA_PFC9_DUP_LOCAL_IN_FISH" in _rules(bad)
    assert "REA_PFC9_DUP_LOCAL_IN_FISH" not in _rules(good)


def test_pfc3d_platen_fz_same_sign_sum_red_to_green() -> None:
    bad = "model new\nfish define s\n  local fz = 0.5 * (wall.force.contact.z(wt) + wall.force.contact.z(wb))\nend\n"
    good = "model new\nfish define s\n  local fz = 0.5 * (wall.force.contact.z(wt) - wall.force.contact.z(wb))\nend\n"
    assert "REA_PFC3D_PLATEN_FZ_SAME_SIGN_SUM" in _rules(bad)
    assert "REA_PFC3D_PLATEN_FZ_SAME_SIGN_SUM" not in _rules(good)
