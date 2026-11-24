"""The official example-script catalog: shape, attribution, and pointer integrity.

The catalog is a pointer index over the install's ``docDataFiles`` directory --
896 official example scripts, none of them vendored. These tests pin the three
properties that make it usable as a corpus:

* the catalog is complete and self-consistent (every entry traces to a real
  file, the counts agree, no engine is invented);
* attribution is the vendor's, not guessed (an entry's ``engine_basis`` says
  whether the page title or the page-tree prefix named the engine, and a title
  label always wins over a prefix);
* the corpus is a *catalog*, not a documentation tree -- it is reachable
  through its own loader, and its own name is never accepted as a ``source``
  value. (The case catalog is the opposite call: it answers "which official
  project reproduces this", carries the .prj path the plot decoder needs, and
  is deliberately registered as ``source='cases'``. One is script bytes in a
  flat directory; the other is 460 projects with official plot definitions.)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from itasca_personal.corpus import CORPUS_RESOURCES_DIR as RESOURCES_DIR  # noqa: E402
from itasca_personal.corpus.examples import ExamplesLoader  # noqa: E402

CATALOG_DIR = RESOURCES_DIR / "examples_docs"
INDEX_PATH = CATALOG_DIR / "index.json"
MANIFEST_PATH = CATALOG_DIR / "manifest.json"

#: Every engine the catalog may name. ``_common`` and ``coupling`` are the
#: vendor's own labels for shared and cross-engine examples; they are not
#: ``software`` selector values, which is why this set is wider than
#: ``SUPPORTED_SOFTWARE``.
CATALOG_ENGINES = {"pfc", "flac", "3dec", "mpoint", "massflow", "_common", "coupling"}

#: The engines the documentation tools actually serve. A catalog engine outside
#: this set is a real product but has no command/reference corpus of its own.
SOFTWARE_ENGINES = {"pfc", "flac", "3dec", "mpoint", "massflow"}


@pytest.fixture(scope="module")
def catalog() -> dict:
    ExamplesLoader.clear_cache()
    return ExamplesLoader.load_index()


@pytest.fixture(scope="module")
def entries(catalog: dict) -> list[dict]:
    return list(catalog.get("entries") or [])


# --- shape ------------------------------------------------------------------


def test_catalog_is_committed_at_the_expected_path() -> None:
    assert INDEX_PATH.is_file()
    assert MANIFEST_PATH.is_file()
    assert INDEX_PATH.parent.name == "examples_docs"


def test_catalog_entries_are_non_empty_and_structurally_complete(entries: list[dict]) -> None:
    assert len(entries) >= 800
    required = {"file", "engine", "engine_basis", "dimension", "dialect", "page", "page_title", "install_path"}
    for entry in entries:
        missing = required - set(entry)
        assert not missing, f"{entry.get('file')} missing {missing}"
        assert entry["file"]
        assert entry["page"]
        assert entry["install_path"]


def test_catalog_summary_agrees_with_the_entries(catalog: dict, entries: list[dict]) -> None:
    summary = catalog["summary"]
    assert summary["catalog_entries"] == len(entries)
    assert summary["distinct_files"] == len({e["file"] for e in entries})
    assert summary["by_engine"] == {
        engine: sum(1 for e in entries if e["engine"] == engine)
        for engine in sorted({e["engine"] for e in entries})
    }


def test_every_engine_is_one_the_catalog_declares(entries: list[dict]) -> None:
    assert {e["engine"] for e in entries} <= CATALOG_ENGINES
    # the four engines with a documentation corpus are all present
    assert {e["engine"] for e in entries} >= SOFTWARE_ENGINES


def test_every_dimension_and_dialect_is_known(entries: list[dict]) -> None:
    assert {e["dimension"] for e in entries} <= {"2D", "3D"}
    assert {e["dialect"] for e in entries} <= {"dat", "fish", "driver"}


# --- attribution ------------------------------------------------------------


def test_engine_basis_is_recorded_and_never_guessed(entries: list[dict]) -> None:
    """An entry must say where its engine came from; content inference is not a source."""
    assert {e["engine_basis"] for e in entries} <= {"title_label", "page_prefix"}


def test_a_title_label_overrides_a_page_prefix(catalog: dict) -> None:
    """The ``common/`` tree holds pages titled for several engines.

    ``common/sel/test2d/...`` is COMMON2D, ``common/dfn/...`` is COMMON3D and
    ``common/contactmodel/hertz/...`` is PFC3D -- three different engines under
    one prefix, so the title must be what decides.
    """
    by_page: dict[str, str] = {}
    for entry in catalog["entries"]:
        by_page.setdefault(entry["page"], entry["engine"])
    assert by_page["common/sel/test2d/Beam/AxialBuckling/AxialBuckling.html"] == "_common"
    assert by_page["common/dfn/doc/dfn_manual/dfn_fish/dfn.fracture_utilities/fish_dfn.fracture.density.html"] == "_common"
    assert by_page["common/contactmodel/hertz/doc/manual/cmhertz.html"] == "pfc"
    for entry in catalog["entries"]:
        if entry["page"].startswith("common/"):
            assert entry["engine_basis"] == "title_label"


def test_coupling_examples_are_filed_as_coupling_not_as_one_engine(catalog: dict) -> None:
    coupling = [e for e in catalog["entries"] if e["engine"] == "coupling"]
    assert coupling, "the six COUPLING pages must be attributed to coupling"
    assert all(e["page"].startswith("common/docproject/source/manual/coupling/") for e in coupling)
    assert all(e["engine_basis"] == "title_label" for e in coupling)


def test_the_wad_page_is_flac(catalog: dict) -> None:
    """"zone joint geometry" is documented in the ``wad/`` tree but is FLAC3D's."""
    wad = [e for e in catalog["entries"] if e["page"].startswith("wad/")]
    assert wad and all(e["engine"] == "flac" for e in wad)


# --- pointer integrity ------------------------------------------------------


def test_every_entry_traces_to_a_real_install_file(entries: list[dict]) -> None:
    """Each pointer must resolve; this machine has the 9.0 install."""
    missing = [e["file"] for e in entries if ExamplesLoader.resolve(e) is None]
    assert not missing, f"{len(missing)} entries do not resolve: {missing[:5]}"


def test_entry_file_names_are_unique(entries: list[dict]) -> None:
    names = [e["file"] for e in entries]
    assert len(names) == len(set(names))


def test_loader_verify_reports_a_clean_catalog() -> None:
    report = ExamplesLoader.verify(check_install=True)
    assert report["ok"], report["problems"]
    assert report["entries"] == report["distinct_files"]
    assert report["missing_install_paths"] == 0


def test_manifest_records_the_install_the_catalog_was_built_from(catalog: dict) -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert manifest["install_root"] == catalog["install_root"]
    assert manifest["map_sha256"] == catalog["map_sha256"]
    assert manifest["catalog_entries"] == catalog["summary"]["catalog_entries"]
    assert manifest["by_engine"] == catalog["summary"]["by_engine"]


# --- loader behaviour -------------------------------------------------------


def test_loader_answers_by_engine_and_by_page(entries: list[dict]) -> None:
    flac = ExamplesLoader.by_engine("flac")
    assert flac and all(e["engine"] == "flac" for e in flac)
    assert len(flac) == sum(1 for e in entries if e["engine"] == "flac")

    page = entries[0]["page"]
    assert {e["file"] for e in ExamplesLoader.by_page(page)} == {e["file"] for e in entries if e["page"] == page}


def test_loader_get_is_a_name_lookup() -> None:
    entry = ExamplesLoader.get("AdvancingLinedTunnel.dat")
    assert entry is not None
    assert entry["engine"] == "3dec"
    assert ExamplesLoader.get("no-such-file.dat") is None


def test_loader_search_finds_a_named_script() -> None:
    hits = ExamplesLoader.search("tunnel", limit=5)
    assert hits
    names = {h["file"] for h in hits}
    assert "AdvancingLinedTunnel.dat" in names
    assert all("tunnel" in (h["file"] + h["page_title"] + h["page"]).casefold() for h in hits)


def test_loader_search_can_be_scoped_to_one_engine(entries: list[dict]) -> None:
    hits = ExamplesLoader.search("compression", engine="3dec", limit=20)
    assert hits
    assert all(h["engine"] == "3dec" for h in hits)


def test_a_missing_query_returns_nothing_rather_than_everything() -> None:
    assert ExamplesLoader.search("") == []
    assert ExamplesLoader.search("zzzz-not-a-script-name") == []


# --- the catalog is not a fifth documentation tree ---------------------------


def test_the_script_catalog_is_not_registered_as_a_documentation_source() -> None:
    """Scripts are a flat pointer index; they are not browsable by path, so they get no source value.

    ``cases`` is a different corpus and does have one, on purpose. This test only
    guards the decision made here: the 896-script catalog stays out of the selector
    until someone registers a browse/search pair for it.
    """
    from itasca_mcp.utils import DocSource

    assert "examples" not in {source.value for source in DocSource}


def test_catalog_does_not_touch_the_existing_corpora(catalog: dict) -> None:
    """A new corpus directory must not change any existing tree's index or counts."""
    assert Path(catalog["install_root"]).parts[:3] == ("D:\\", "Program Files", "Itasca")
    from itasca_mcp.knowledge.config import RESOURCES_DIR as UPSTREAM_RESOURCES_DIR
    for software in sorted(SOFTWARE_ENGINES):
        for tree in ("command_docs", "fish_docs", "python_sdk_docs", "references"):
            assert (UPSTREAM_RESOURCES_DIR / software / tree).exists(), f"{software}/{tree} vanished"
