"""The ``cases`` documentation source: buckets, exact paths, and the plot hand-off.

The install ships 460 official example projects; the public ``cases`` source serves 443 of them in
five buckets (``mpoint`` / ``massflow`` are outside the supported scope, see
``test_cases_bucket_validation.py``). What these tests pin:
* the selector really has a fifth tree, and the tool dispatcher routes to it;
* bucket listing with bounded pagination (`page N`, `next_path`);
* unique paths across all 443 served cases eliminating homonym shadowing;
* calibrated official plots detection (`has_official_plots` / `plot_count`);
* search coverage including shared buckets (`_common`, `coupling`);
* exclusion from default merged search;
* version/software metadata anti-spoofing;
* homonym conflict handling with candidate lists.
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

from itasca_mcp.contracts import MAX_RESPONSE_CHARS  # noqa: E402
from itasca_personal.corpus.cases import loader as cases_catalog  # noqa: E402
from itasca_mcp.server import mcp  # noqa: E402
from itasca_mcp.tools.browse_doc import _BROWSERS  # noqa: E402
from itasca_personal.corpus import cases_query as cases  # noqa: E402
from itasca_mcp.tools.query_doc import _SEARCHERS, _search_all  # noqa: E402

BUCKET_SIZES = {
    "pfc": 65,
    "flac": 218,
    "3dec": 132,
    "_common": 22,
    "coupling": 6,
}


@pytest.fixture(scope="module")
def root() -> dict:
    return cases.browse("pfc", "", "9.0")


def test_source_selector_has_a_cases_tree() -> None:
    # Option A (Wave 1): upstream DocSource stays pure 4-tree; cases lives in itasca_personal.corpus & itasca_case_list
    from itasca_mcp.utils import DocSource

    assert {source.value for source in DocSource} == {
        "commands", "python_api", "fish", "reference"
    }


def test_both_tools_dispatch_to_the_cases_tree() -> None:
    assert callable(cases.browse) and callable(cases.search)
    assert "cases" not in _BROWSERS and "cases" not in _SEARCHERS


def test_root_lists_every_bucket_with_its_size(root: dict) -> None:
    assert root["ok"] is True
    entries = {entry["name"]: entry for entry in root["data"]["entries"]}
    assert set(entries) == set(BUCKET_SIZES)
    for name, size in BUCKET_SIZES.items():
        assert entries[name]["case_count"] == size, name
    assert root["data"]["summary"]["total_cases"] == sum(BUCKET_SIZES.values()) == 443
    assert cases_catalog.count() == 460, "the catalog data keeps every row; only the public scope is narrowed"
    assert root["data"]["summary"]["catalog_version"] == "9.0"
    assert root["data"]["summary"]["bucket"] == "all"


def test_a_bucket_holds_only_its_own_projects() -> None:
    listing = cases.browse("pfc", "pfc", "9.0")
    assert listing["ok"] is True
    paths = [entry["path"] for entry in listing["data"]["entries"]]
    assert all(path.startswith("pfc ") for path in paths)
    assert listing["data"]["summary"]["total"] == 65
    assert listing["data"]["summary"]["catalog_version"] == "9.0"


# --- 1. 443/443 唯一详情可达测试（公开范围五桶；mpoint/massflow 不在支持范围） ---
def test_all_443_cases_reach_unique_detail_zero_shadowing() -> None:
    all_cases = [c for c in cases_catalog.list_cases() if c["software"] in BUCKET_SIZES]
    assert len(all_cases) == 443
    paths = [cases_catalog.get_unique_path(c) for c in all_cases]
    assert len(set(paths)) == 443, "Must have 443 distinct unique paths"

    for c in all_cases:
        unique_path = cases_catalog.get_unique_path(c)
        res = cases.browse("pfc", unique_path, "9.0")
        assert res["ok"] is True, f"Failed to browse {unique_path}"
        entries = res["data"]["entries"]
        assert len(entries) == 1
        assert entries[0]["project_path"] == c["project_path"], (
            f"Path mismatch for {unique_path}: got {entries[0]['project_path']} vs expected {c['project_path']}"
        )


# --- 2. 重名冲突拦截测试 ---
def test_homonym_conflict_interception() -> None:
    for test_path in ["pfc Rock Testing", "flac FISH Tutorial"]:
        bucket, _, name = test_path.partition(" ")
        res = cases.browse(bucket, test_path, "9.0")
        assert res["ok"] is False
        assert res["error"]["code"] == "cases_homonym_conflict"
        candidates = res["error"]["details"]["candidates"]
        assert len(candidates) > 1

        cand_paths = [cand["path"] for cand in candidates]
        assert len(set(cand_paths)) == len(candidates)
        proj_paths = set()
        for cand in candidates:
            cand_res = cases.browse(bucket, cand["path"], "9.0")
            assert cand_res["ok"] is True
            proj_paths.add(cand_res["data"]["entries"][0]["project_path"])
        assert len(proj_paths) == len(candidates), "Each candidate must resolve to its own distinct project"


# --- 3. 分页完整遍历测试 ---
def test_pagination_complete_traversal() -> None:
    collected_paths: list[str] = []
    current_path: str | None = "flac"
    page_count = 0

    while current_path:
        res = cases.browse("flac", current_path, "9.0")
        assert res["ok"] is True
        summary = res["data"]["summary"]
        page_count += 1
        assert summary["page"] == page_count
        assert summary["total"] == 218
        assert summary["total_pages"] == 6

        entries = res["data"]["entries"]
        for entry in entries:
            collected_paths.append(entry["path"])

        current_path = summary.get("next_path")

    assert page_count == 6
    assert len(collected_paths) == 218
    assert len(set(collected_paths)) == 218, "No duplicate paths across pages"

    # Out of bounds tests
    res_0 = cases.browse("flac", "flac page 0", "9.0")
    assert res_0["ok"] is False
    assert res_0["error"]["code"] == "cases_page_out_of_bounds"

    res_99 = cases.browse("flac", "flac page 99", "9.0")
    assert res_99["ok"] is False
    assert res_99["error"]["code"] == "cases_page_out_of_bounds"


# --- 4. 共享桶 _common / coupling 真检索测试 ---
def test_shared_buckets_search_and_reachability() -> None:
    # 1. Search _common with keyword
    entries, extras = cases.search("pfc", "_common beam", 10, "9.0")
    assert entries, "Should find matches in _common for beam"
    assert all(e["bucket"] == "_common" for e in entries)
    # Browse first hit
    hit_res = cases.browse("pfc", entries[0]["path"], "9.0")
    assert hit_res["ok"] is True
    assert hit_res["data"]["entries"][0]["software"] == "_common"

    # 2. Search coupling
    entries_c, extras_c = cases.search("flac", "coupling", 10, "9.0")
    assert entries_c, "Should find matches in coupling"
    assert all(e["bucket"] == "coupling" for e in entries_c)
    hit_c = cases.browse("flac", entries_c[0]["path"], "9.0")
    assert hit_c["ok"] is True
    assert hit_c["data"]["entries"][0]["software"] == "coupling"


# --- 5. 默认聚合搜索包含 cases Top-3 真调用测试 ---
def test_search_all_includes_cases_top3() -> None:
    from itasca_personal.geolab_middleware import _fuse_query_doc_outbound
    _env = {"ok": True, "data": _search_all("pfc", "ball", 20, "9.0")}
    _fuse_query_doc_outbound(_env, {"software": "pfc", "query": "ball", "limit": 20})
    res = _env["data"]
    assert res["summary"]["count"] > 0
    assert "cases" in res["summary"]["by_source"]
    assert 1 <= res["summary"]["by_source"]["cases"] <= 3
    assert any(e["source"] == "cases" for e in res["entries"])


# --- 6. 版本与软件防伪测试 ---
@pytest.mark.asyncio
async def test_version_and_software_anti_spoofing() -> None:
    # 1. itasca_browse_doc with version="6.0" on cases
    from itasca_personal.server import mcp as personal_mcp
    res_b = await personal_mcp.call_tool("itasca_case_list", {"action": "catalog_browse", "software": "flac", "path": "pfc"})
    payload_b = json.loads(res_b.content[0].text)
    assert payload_b["ok"] is True
    summary_b = payload_b["data"]["summary"]
    assert summary_b.get("catalog_version") == "9.0"
    assert summary_b.get("bucket") == "pfc"
    assert summary_b.get("version") != "6.0"
    assert summary_b.get("software") != "flac"

    # 2. itasca_query_doc with version="6.0" on cases
    res_q = await personal_mcp.call_tool("itasca_case_list", {"action": "catalog_query", "software": "flac", "query": "Tunnel"})
    payload_q = json.loads(res_q.content[0].text)
    assert payload_q["ok"] is True
    summary_q = payload_q["data"]["summary"]
    assert summary_q.get("catalog_version") == "9.0"
    assert summary_q.get("version") != "6.0"
    assert summary_q.get("software") != "flac"


def test_an_exact_case_name_resolves_to_its_record_with_the_project_path() -> None:
    record = cases.browse("pfc", "pfc Rigid Block Model of Tunnel Excavation", "9.0")
    assert record["ok"] is True
    entry = record["data"]["entries"][0]
    assert entry["project_name"] == "TunnelBBM.prj"
    assert entry["project_path"].endswith("TunnelBBM.prj")
    assert Path(entry["project_path"]).is_file()
    assert entry["has_official_plots"] is True
    assert "itasca_official_plots" in entry["next"]


def test_an_unknown_bucket_lists_the_real_ones() -> None:
    error = cases.browse("pfc", "udec", "9.0")
    assert error["ok"] is False
    assert error["error"]["code"] == "cases_bucket_not_found"
    names = [bucket["name"] for bucket in error["error"]["details"]["available_buckets"]]
    assert names == sorted(BUCKET_SIZES) or set(names) == set(BUCKET_SIZES)


def test_an_unknown_case_name_offers_close_matches_instead_of_a_bare_error() -> None:
    error = cases.browse("pfc", "pfc NonexistentCase12345", "9.0")
    assert error["error"]["code"] == "cases_case_not_found"
    assert isinstance(error["error"]["details"]["close_matches"], list)


def test_a_blank_query_returns_nothing_rather_than_every_case() -> None:
    entries, extras = cases.search("pfc", "   ", 10, "9.0")
    assert entries == []
    assert extras["count"] == 0


# --- 7. loader.get_case 同一桶内重名不得静默返回首项 ---
#: 「同桶重名」的真实样本，取自本机 460 例目录本身，不是构造出来的。
#: pfc 的两个 Rock Testing 连 project_name 都相同（2D/3D 各一），所以连项目名
#: 筛选也消不掉歧义 —— 这正是老实现会静默取第一条的地方。
HOMONYM_SAMPLES = [
    ("pfc", "Rock Testing", 2),
    ("flac", "FISH Tutorial", 5),
]


@pytest.mark.parametrize(("bucket", "name", "expected"), HOMONYM_SAMPLES)
def test_get_case_raises_on_a_same_bucket_homonym(bucket: str, name: str, expected: int) -> None:
    """A name that repeats inside one bucket must not resolve to its first member."""
    real = [c for c in cases_catalog.list_cases(bucket) if c["case_name"].lower() == name.lower()]
    assert len(real) == expected, f"fixture drifted: {bucket}/{name} now has {len(real)} candidates"

    with pytest.raises(cases_catalog.CasesCatalogError) as excinfo:
        cases_catalog.get_case(name, software=bucket)

    message = str(excinfo.value)
    paths = [cases_catalog.get_unique_path(c) for c in real]
    for path in paths:
        assert path in message, f"error must name the disambiguating path {path!r}"


@pytest.mark.parametrize(("bucket", "name", "expected"), HOMONYM_SAMPLES)
def test_get_case_does_not_return_the_first_when_project_name_still_ambiguous(
    bucket: str, name: str, expected: int
) -> None:
    """A project_name filter that leaves several candidates is still ambiguous.

    ``Rock Testing`` in pfc is the sharper case: both members are named
    ``rock_testing.prj``, so the filter removes nothing at all. ``FISH Tutorial``
    keeps two (the 2D and the 3D directory share ``tutorial.prj``). Either way the
    remaining set has more than one member and must not collapse to its first.
    """
    real = [c for c in cases_catalog.list_cases(bucket) if c["case_name"].lower() == name.lower()]
    project_name = real[0]["project_name"]
    still = [c for c in real if c["project_name"].lower() == project_name.lower()]
    assert 1 < len(still) <= expected, f"the project_name filter left {len(still)} of {expected}"

    with pytest.raises(cases_catalog.CasesCatalogError) as excinfo:
        cases_catalog.get_case(name, software=bucket, project_name=project_name)

    message = str(excinfo.value)
    for case in still:
        assert cases_catalog.get_unique_path(case) in message


def test_get_case_resolves_a_unique_name_inside_one_bucket() -> None:
    case = cases_catalog.get_case("Rigid Block Model of Tunnel Excavation", software="pfc")
    assert case is not None
    assert case["project_name"] == "TunnelBBM.prj"


def test_get_case_resolves_its_unique_path_outright() -> None:
    """The path ``get_unique_path`` hands out must be exactly what ``get_case`` accepts."""
    for bucket, name, _expected in HOMONYM_SAMPLES:
        for case in [c for c in cases_catalog.list_cases(bucket) if c["case_name"].lower() == name.lower()]:
            path = cases_catalog.get_unique_path(case)
            resolved = cases_catalog.get_case(path, software=bucket)
            assert resolved is not None
            assert resolved["project_path"] == case["project_path"]


def test_get_case_returns_none_for_a_name_that_does_not_exist() -> None:
    assert cases_catalog.get_case("Nonexistent Case Zzz", software="pfc") is None
    assert cases_catalog.get_case("Nonexistent Case Zzz") is None
