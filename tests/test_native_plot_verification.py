"""Real export regression plus malformed/unsupported cases; no engine calls."""

import copy
import json
from pathlib import Path

import pytest

from itasca_personal.native_plot_verification import (
    build_expected_native_plot,
    parse_native_plot,
    verify_native_plot,
)

FIXTURES = Path(__file__).parent / "fixtures" / "native_plot"


@pytest.fixture
def case():
    packet = json.loads((FIXTURES / "it20-input.json").read_text(encoding="utf-8"))
    return packet["request"], packet["context"], (FIXTURES / "it20-fixed.p2dat").read_text(encoding="utf-8")


def test_actual_it20_fixed_and_rejected(case):
    request, context, fixed = case
    before = copy.deepcopy(case)
    good = verify_native_plot(request, context, fixed)
    assert good["status"] == "passed"
    assert [len(c["series"]) for c in good["actual"]["charts"]] == [2, 1]
    rejected = (FIXTURES / "it20-rejected.p2dat").read_text(encoding="utf-8")
    bad = verify_native_plot(request, context, rejected)
    assert bad["status"] == "failed"
    assert [len(c["series"]) for c in bad["actual"]["charts"]] == [3, 2]
    assert [c["actual"] for c in bad["checks"] if c["check_id"] == "series_count"] == [3, 2]
    assert case == before


@pytest.mark.parametrize(
    "old,new,check_id",
    [
        ("history '41' name \"41\"", "history '99' name \"99\"", "history"),
        ('alias "XX"', 'alias "wrong"', "alias"),
        ("color 'blue'", "color 'red'", "explicit_color"),
        ("vs step reversed off", "vs 51 reversed off", "shared_vs"),
        ("vs step reversed off", "vs step reversed on", "shared_vs_reversed"),
        ("reversed-y off", "reversed-y on", "reversed_y"),
        ("skip 0 swap off", "skip 0 swap on", "swap"),
    ],
)
def test_semantic_mismatches(case, old, new, check_id):
    request, context, text = case
    first = text.index("plot item create chart-history")
    text = text[:first] + text[first:].replace(old, new, 1)
    report = verify_native_plot(request, context, text)
    assert report["status"] == "failed"
    assert any(c["check_id"] == check_id and c["status"] == "failed" for c in report["checks"])


def test_series_order_is_preserved(case):
    request, context, text = case
    text = text.replace("history '41' name \"41\"", "history 'temp' name \"temp\"", 1)
    text = text.replace("history '42' name \"42\"", "history '41' name \"41\"", 1)
    text = text.replace("history 'temp' name \"temp\"", "history '42' name \"42\"", 1)
    assert verify_native_plot(request, context, text)["status"] == "failed"


@pytest.mark.parametrize(
    "text,reason",
    [
        (None, "missing"),
        ("", "parse_unknown"),
        ("plot create\nplot clear\nplot item create chart-history active on ...", "parse_unknown"),
    ],
)
def test_missing_or_incomplete_never_passes(case, text, reason):
    report = verify_native_plot(case[0], case[1], text)
    assert report["status"] == "unknown"
    assert report["reason"] == reason


def test_table_is_unknown_with_supported_history_checks(case):
    request, context, text = case
    request["panels"][0]["curves"][0]["mode"] = "table"
    report = verify_native_plot(request, context, text.replace("chart-history", "chart-table", 1))
    assert report["status"] == "unknown"
    assert report["reason"] == "unsupported"
    assert any(c.get("panel_id") == "panel_2" for c in report["checks"])


@pytest.mark.parametrize("change", ["missing", "stage", "source_registration", "snapshot"])
def test_bad_source_binding_is_not_accepted(case, change):
    request, context, text = case
    key = "granular.wall.stress_xx"
    if change == "missing":
        del context["bindings"][key]
    elif change == "stage":
        context["bindings"][key]["stage"] = "other_stage"
    elif change == "snapshot":
        context["bindings"][key]["sampling_kind"] = "snapshot"
    else:
        context["bindings"][key]["source_details"]["registration_name"] = "99"
    report = verify_native_plot(request, context, text)
    assert report["status"] == "unknown"
    assert report["reason"] == "expected_invalid"


def test_unsupported_product_and_no_compiler_dependency(case):
    request, context, text = case
    context["product"] = "pfc3d"
    assert verify_native_plot(request, context, text)["reason"] == "unsupported"
    assert parse_native_plot(text, product="flac3d")["status"] == "unknown"


def test_single_color_is_observed_not_required(case):
    request, context, text = case
    report = verify_native_plot(request, context, text.replace("color 'cyan'", "color 'magenta'"))
    assert report["status"] == "passed"
    assert report["actual"]["charts"][1]["series"][0]["color"] == "magenta"
    assert report["expected"]["charts"][1]["series"][0]["color"] is None


def test_expected_is_not_changed_by_compiled_outputs(case):
    request, context, _ = case
    expected = build_expected_native_plot(request, context)
    context.update(commands=["fake"], quantity_map=[{"history_name": "99"}], curve_bindings=[{"color": "wrong"}])
    assert build_expected_native_plot(request, context) == expected


def test_chart_order_missing_chart_and_trailing_truncation(case):
    request, context, text = case
    pos = text.index("plot item create chart-history")
    second = text.index("plot item create chart-history", pos + 1)
    swapped = text[:pos] + text[second:] + text[pos:second]
    assert verify_native_plot(request, context, swapped)["status"] == "failed"
    assert verify_native_plot(request, context, text[:second])["status"] == "failed"
    assert verify_native_plot(request, context, text[:-15])["status"] == "unknown"


def test_legacy_request_and_bound_shared_history(case):
    request, context, text = case
    panels = request.pop("panels")
    request["schema_version"] = 1
    request["curves"] = panels[1]["curves"]
    # A hand-authored source binding and corresponding native Vs syntax, rather
    # than a compiler-produced expected result.
    strain = copy.deepcopy(context["bindings"]["granular.strain.volume"])
    strain.update(quantity="strain_xx", history_name="51")
    strain["source_details"]["registration_name"] = "51"
    context["bindings"]["strain_xx"] = strain
    request["curves"][0]["x"] = "strain_xx"
    first = text.index("plot item create chart-history")
    second = text.index("plot item create chart-history", first + 1)
    native = text[:first] + text[second:].replace("vs step reversed off", "vs 51 reversed off")
    report = verify_native_plot(request, context, native)
    assert report["status"] == "passed"
    assert report["actual"]["charts"][0]["vs"] == "51"


def test_unrecognized_or_multiple_export_programs_are_unknown(case):
    request, context, text = case
    for native in (text + "\nplot create\n", text.replace("style-line width", "style-mystery width", 1)):
        report = verify_native_plot(request, context, native)
        assert report["status"] == "unknown"
        assert report["reason"] == "parse_unknown"


@pytest.mark.parametrize("verb", ["modify", "delete"])
def test_indented_command_program_is_unknown(case, verb):
    request, context, text = case
    command = f"  plot item {verb} 3 history '41' ...\n"
    text = text.replace("    begin 0", command + "    begin 0", 1)
    report = verify_native_plot(request, context, text)
    assert report["status"] == "unknown"
    assert report["reason"] == "parse_unknown"


def test_indented_native_export_uses_same_block_boundaries(case):
    request, context, text = case
    text = "\n".join("  " + row if row.startswith("plot ") else row for row in text.splitlines())
    assert verify_native_plot(request, context, text)["status"] == "passed"


@pytest.mark.parametrize("name,wanted", [("it20-fixed.p2dat", "passed"), ("it20-rejected.p2dat", "failed")])
def test_raw_byte_decode_windows_newlines(case, name, wanted):
    request, context, _ = case
    raw = (FIXTURES / name).read_bytes()
    assert b"\r\n" in raw
    native = raw.decode("utf-8-sig")
    assert verify_native_plot(request, context, native)["status"] == wanted
    assert verify_native_plot(request, context, native.replace("\r\n", "\r"))["status"] == wanted
