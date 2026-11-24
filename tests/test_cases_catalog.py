"""The catalog of the install's official example projects.

Every assertion here is about the catalog as a *binding*: it lists cases, each
entry names a project file, and that file exists. A catalog that pointed at an
install that had moved would be worse than no catalog, so ``verify_paths`` is
tested directly rather than assumed.
"""

from __future__ import annotations

import json
import pathlib

import pytest

from itasca_personal.corpus.cases import (
    CasesCatalogError,
    count,
    get_case,
    list_cases,
    search,
    verify_paths,
)

CATALOG = (
    pathlib.Path(__file__).resolve().parent.parent
    / "src/itasca_geolab/corpus/resources/cases_docs/index.json"
)


def test_catalog_file_exists() -> None:
    assert CATALOG.is_file(), f"missing catalog: {CATALOG}"


def test_catalog_declares_a_version() -> None:
    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    assert data["version"] == "1.0"


def test_every_entry_has_a_name_and_a_dimension() -> None:
    for case in list_cases():
        assert case["case_name"], case
        assert case["dimension"] in {"2D", "3D"}, case


def test_every_entry_carries_the_vendor_product_label() -> None:
    """The label is the vendor's own; an entry without one was parsed wrong."""
    missing = [c["case_name"] for c in list_cases() if not c["product_label"]]
    assert not missing, f"entries without a product label: {missing[:5]}"


def test_software_is_one_of_the_declared_values() -> None:
    allowed = {"pfc", "flac", "3dec", "massflow", "mpoint", "_common", "coupling"}
    for case in list_cases():
        assert case["software"] in allowed, case


def test_shared_and_coupled_examples_are_not_forced_into_an_engine() -> None:
    """``COMMON*`` and ``COUPLING`` are not engines; they must stay distinct."""
    common = [c for c in list_cases() if c["software"] == "_common"]
    coupling = [c for c in list_cases() if c["software"] == "coupling"]
    assert common, "no _common examples catalogued"
    assert coupling, "no coupling examples catalogued"
    assert all(c["product_label"].startswith("COMMON") for c in common)
    assert all(c["product_label"] == "COUPLING" for c in coupling)


def test_every_project_file_is_present_on_disk() -> None:
    present, missing = verify_paths()
    assert missing == 0, f"{missing} catalogued projects are not on disk"
    assert present == count()


def test_hidden_plots_is_counted_not_merely_detected() -> None:
    """A present-but-empty ``HiddenPlots`` section is not a plot.

    The first version of this test checked only that the key appeared, which
    passed for all 460 cases -- including the 68 whose section is ``[ ]``. A
    rendering workflow reading those would find nothing to render and have no
    way to tell that from a case that stores no plots on purpose.
    """
    empty = [c["case_name"] for c in list_cases() if not c["hidden_plots_found"]]
    assert len(empty) == 68, f"expected 68 cases with an empty section, got {len(empty)}"
    counted = [c for c in list_cases() if c.get("hidden_plots_count", 0) > 0]
    assert len(counted) == 392, f"expected 392 cases with plots, got {len(counted)}"
    assert all(c["hidden_plots_count"] >= 1 for c in counted)


def test_empty_sections_are_reported_not_hidden() -> None:
    """The catalog must let a caller tell the two apart."""
    sample = next(c for c in list_cases() if not c["hidden_plots_found"])
    assert sample["hidden_plots_count"] == 0
    assert sample["project_path"], "the project is still there; only the section is empty"


def test_filtering_by_software_is_exact() -> None:
    """An unknown engine returns nothing, not everything."""
    assert list_cases(software="no-such-engine") == []
    for software in ("pfc", "flac", "3dec"):
        rows = list_cases(software=software)
        assert rows
        assert all(c["software"] == software for c in rows)


def test_filtering_by_dimension_is_exact() -> None:
    assert list_cases(dimension="4D") == []
    two_d = list_cases(dimension="2D")
    three_d = list_cases(dimension="3D")
    assert two_d and three_d
    assert len(two_d) + len(three_d) == count()


def test_get_case_disambiguates_by_software() -> None:
    """``Boundary Conditions`` exists in both 3DEC and FLAC3D, one case per bucket.

    ``software`` picks the engine's record; the two buckets must not collapse into
    one. (The sample was ``Analytical Thermal Formulation``, which also appears in
    both buckets but five times *inside* each one - that name is ambiguous even
    with ``software`` given, so it now raises instead of silently taking the first.)
    """
    three = get_case("Boundary Conditions", software="3dec")
    flac = get_case("Boundary Conditions", software="flac")
    assert three is not None and flac is not None
    assert three["software"] == "3dec"
    assert flac["software"] == "flac"
    assert three["dimension"] == "3D"
    assert three["project_path"] != flac["project_path"]


def test_search_requires_every_term() -> None:
    """A term that matches nothing scores nothing.

    Dropping it would let a nonsense query return the whole catalog.
    """
    nonsense = search("zzzz-not-a-real-case-name")
    assert nonsense == []
    real = search("brazilian")
    assert real, "searching 'brazilian' found nothing"
    assert all("brazilian" in c["case_name"].lower() for c in real)


def test_search_is_case_insensitive() -> None:
    lower = search("brazilian test")
    upper = search("BRAZILIAN TEST")
    assert lower == upper


def test_cases_with_more_than_one_project_are_recorded() -> None:
    """Some case directories hold several projects; the count must show it."""
    multi = [c for c in list_cases() if c["prj_count"] > 1]
    assert multi, "no case reported more than one project"
    assert all(c["prj_count"] >= 2 for c in multi)


def test_missing_catalog_raises_a_named_error(tmp_path, monkeypatch) -> None:
    """A caller should be able to tell 'no catalog' from 'empty catalog'."""
    from itasca_personal.corpus.cases import loader

    monkeypatch.setattr(loader, "CASES_DIR", tmp_path)
    with pytest.raises(CasesCatalogError):
        loader.count()
