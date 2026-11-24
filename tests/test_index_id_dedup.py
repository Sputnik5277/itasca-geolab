"""build_index must repair duplicate entry IDs instead of failing the save.

Migration history: files copied from ``knowledge/`` to ``own-library/`` kept
their old ``personal:<root>:<digest>`` identity while the file walk recomputed
the same digest from the new path. Two records ended up sharing one ID, and
``_save_index_unlocked`` refused the whole document, so ``reindex`` raised
``ValueError: Index has invalid or duplicate entry IDs`` and no index could be
rebuilt at all.

The repair keeps the first holder, re-identifies later duplicates from their
own path, reports how many were reassigned, and never drops a record.
"""
import json

import pytest

from itasca_personal import index as pidx


@pytest.fixture
def roots(tmp_path, monkeypatch):
    monkeypatch.setattr(pidx, "APPROVED_ROOTS", (tmp_path,))
    return tmp_path


def _entry(entry_id, path, title="note"):
    return {
        "id": entry_id,
        "title": title,
        "local_path": str(path),
        "source_path": str(path),
        "collection": "own-library",
    }


def test_duplicate_id_is_reassigned_from_its_own_path(roots):
    first = _entry("personal:local-overlay-knowledge:abc123", roots / "a" / "case.md")
    second = _entry("personal:local-overlay-knowledge:abc123", roots / "b" / "case.md")
    entries = [first, second]

    reassigned, samples = pidx._dedupe_entry_ids(entries)

    assert reassigned == 1
    assert samples[0][0] == "personal:local-overlay-knowledge:abc123"
    assert entries[0]["id"] == "personal:local-overlay-knowledge:abc123"
    assert entries[1]["id"] != entries[0]["id"]
    assert entries[1]["id"] == pidx._path_entry_id(str(roots / "b" / "case.md"))
    assert len(entries) == 2, "no record may be dropped"


def test_ids_are_unique_and_order_is_untouched(roots):
    entries = [
        _entry("a", roots / "x" / "one.md"),
        _entry("b", roots / "y" / "two.md"),
        _entry("a", roots / "z" / "three.md"),
        _entry("c", roots / "w" / "four.md"),
    ]
    titles = [e["title"] for e in entries]

    reassigned, _ = pidx._dedupe_entry_ids(entries)

    assert reassigned == 1
    assert len({e["id"] for e in entries}) == len(entries)
    assert [e["title"] for e in entries] == titles, "order and payload stay put"
    assert entries[0]["id"] == "a" and entries[3]["id"] == "c"


def test_clean_document_reports_zero_reassignments(roots):
    entries = [_entry("a", roots / "one.md"), _entry("b", roots / "two.md")]
    reassigned, samples = pidx._dedupe_entry_ids(entries)
    assert reassigned == 0
    assert samples == []
    assert [e["id"] for e in entries] == ["a", "b"]


def test_suffixed_when_the_path_derived_id_is_already_taken(roots):
    # Records sharing one path derive the same id, so once that derived id is
    # taken the next duplicate has nowhere to go but a numeric suffix.
    same = roots / "shared" / "case.md"
    entries = [_entry("dup", same), _entry("dup", same), _entry("dup", same)]

    reassigned, samples = pidx._dedupe_entry_ids(entries)

    derived = pidx._path_entry_id(str(same))
    assert reassigned == 2
    assert entries[0]["id"] == "dup"
    assert entries[1]["id"] == derived
    assert entries[2]["id"] == f"{derived}-2"
    assert samples[1][1] == f"{derived}-2"
    assert len({e["id"] for e in entries}) == 3


def test_file_level_collision_is_what_the_repair_undoes(roots):
    # The original cause: two copies carry the same declared/frontmatter id.
    for directory in ("left", "right"):
        (roots / directory).mkdir()
        (roots / directory / "case.md").write_text(
            "---\nid: personal:local-overlay-knowledge:deadbeef\ntitle: shared\n---\n\nbody\n",
            encoding="utf-8",
        )
    built = [pidx._entry_from_file(roots / d / "case.md") for d in ("left", "right")]
    assert built[0]["id"] == built[1]["id"], "fixture must actually collide"

    reassigned, _ = pidx._dedupe_entry_ids(built)

    assert reassigned == 1
    assert built[0]["id"] != built[1]["id"]


@pytest.fixture
def save_target(tmp_path, monkeypatch):
    index_path = tmp_path / "unified_search_index.json"
    index_path.write_text(json.dumps({"entries": [{"id": "a"}]}), encoding="utf-8")
    monkeypatch.setattr(pidx, "INDEX_PATH", index_path)
    monkeypatch.setattr(pidx, "BASE_DIR", tmp_path / "overlay")
    pidx._INDEX_CACHE["stamp"] = None
    pidx._INDEX_CACHE["document"] = None
    return index_path


def test_save_refuses_duplicates_before_the_repair(save_target):
    document = {"entries": [{"id": "a"}, {"id": "a"}]}
    with pytest.raises(ValueError, match="duplicate entry IDs"):
        pidx._save_index_unlocked(document, backup=False)


def test_repaired_document_saves_and_reports_the_count(save_target, roots):
    entries = [_entry("a", roots / "one.md"), _entry("a", roots / "two.md")]
    reassigned, _ = pidx._dedupe_entry_ids(entries)
    document = {"entries": entries}

    pidx._save_index_unlocked(document, backup=False)

    pidx._INDEX_CACHE["stamp"] = None
    pidx._INDEX_CACHE["document"] = None
    saved = json.loads(save_target.read_text(encoding="utf-8"))
    assert [e["id"] for e in saved["entries"]] == [e["id"] for e in entries]
    assert reassigned == 1
