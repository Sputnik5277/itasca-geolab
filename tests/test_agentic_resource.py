"""Agentic guide resources: top-level whitelist, byte/sha fidelity, traversal refusal, graceful absence.

Expected values come from the disk in the test (``os.listdir`` / ``hashlib``), not from the module under test.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP

from itasca_personal import agentic_resource
from itasca_personal.doc_resource import ResourceError

REPO_ROOT = Path(__file__).resolve().parents[1]
GUIDES = REPO_ROOT / "docs" / "agentic"
COOKBOOK = "itasca-figure-cookbook.zh-CN.md"


def _disk_top_level() -> list[str]:
    return sorted(n for n in os.listdir(GUIDES) if (GUIDES / n).is_file() and n.endswith((".md", ".json")))


def test_catalog_counts_top_level_files_only():
    expected = _disk_top_level()
    assert len(expected) == 19  # the number server.py's instructions state
    cat = agentic_resource.list_guides()
    assert cat["uri"] == "itasca://guides/agentic"
    assert cat["available"] is True
    assert cat["count"] == 19 == len(cat["guides"])
    assert [g["name"] for g in cat["guides"]] == expected
    assert not any("/" in g["name"] for g in cat["guides"])  # figure-audit/figure-audit.json is not listed
    for g in cat["guides"]:
        raw = (GUIDES / g["name"]).read_bytes()
        assert g["bytes"] == len(raw) > 0
        assert g["sha256"] == hashlib.sha256(raw).hexdigest()
        assert g["uri"] == f"itasca://guides/agentic/{g['name']}"


def test_cookbook_bytes_and_sha_match_disk():
    raw = (GUIDES / COOKBOOK).read_bytes()
    assert len(raw) == 39305
    got = agentic_resource.read_guide(COOKBOOK)
    assert got["bytes"] == 39305 == len(raw)
    assert got["sha256"] == hashlib.sha256(raw).hexdigest()
    assert got["text"] == raw.decode("utf-8")
    assert got["uri"] == f"itasca://guides/agentic/{COOKBOOK}" and got["name"] == COOKBOOK


@pytest.mark.parametrize(
    "name",
    ["../x", "..", "%2e%2e", "%2e%2e/x", "figure-audit/figure-audit.json", "figure-audit",
     "no-such-guide.md", "", "..\\x", "/etc/passwd", COOKBOOK + "/", None, 7],
)
def test_unknown_or_hostile_names_raise_resource_error(name):
    with pytest.raises(ResourceError):
        agentic_resource.read_guide(name)


def test_missing_directory_degrades_gracefully(monkeypatch, tmp_path):
    monkeypatch.setattr(agentic_resource, "_guides_dir", lambda: tmp_path / "does-not-exist")
    assert agentic_resource.list_guides() == {
        "uri": "itasca://guides/agentic", "available": False, "count": 0, "guides": [],
    }
    with pytest.raises(ResourceError):
        agentic_resource.read_guide(COOKBOOK)


def test_listing_is_not_recursive_and_filters_suffix(monkeypatch, tmp_path):
    (tmp_path / "a.md").write_text("A", encoding="utf-8")
    (tmp_path / "b.json").write_text("{}", encoding="utf-8")
    (tmp_path / "c.txt").write_text("no", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "d.md").write_text("no", encoding="utf-8")
    monkeypatch.setattr(agentic_resource, "_guides_dir", lambda: tmp_path)
    assert [g["name"] for g in agentic_resource.list_guides()["guides"]] == ["a.md", "b.json"]
    with pytest.raises(ResourceError):
        agentic_resource.read_guide("sub/d.md")
    with pytest.raises(ResourceError):
        agentic_resource.read_guide("c.txt")


@pytest.mark.asyncio
async def test_resources_over_a_real_fastmcp_client():
    server = FastMCP("agentic-resource-test")
    agentic_resource.register_resources(server)
    async with Client(server) as client:
        cat = json.loads((await client.read_resource("itasca://guides/agentic"))[0].text)
        assert cat["count"] == 19
        doc = json.loads((await client.read_resource(f"itasca://guides/agentic/{COOKBOOK}"))[0].text)
        assert doc["sha256"] == hashlib.sha256((GUIDES / COOKBOOK).read_bytes()).hexdigest()
        with pytest.raises(Exception):
            await client.read_resource("itasca://guides/agentic/figure-audit%2Ffigure-audit.json")
        with pytest.raises(Exception):
            await client.read_resource("itasca://guides/agentic/nope.md")
