"""Paths and safety rules for the local personal-knowledge layer.

The official Itasca documentation stays in ``itasca_mcp.knowledge``. This
module only describes the user-owned sources that may be indexed or read.
"""

from __future__ import annotations

import os
from pathlib import Path

# Machine-local data stays outside the code package, including in wheel installs.
# Keep this explicit: deriving it from __file__ would relocate production paths.
BASE_DIR = Path(r"D:\CodexSidecars\itasca-mcp\local-overlay")
KNOWLEDGE_DIR = BASE_DIR / "knowledge"
INDEX_PATH = KNOWLEDGE_DIR / "unified_search_index.json"
RECORDS_DIR = KNOWLEDGE_DIR / "records"
EXPERIENCE_LOG_PATH = RECORDS_DIR / "experience_log.jsonl"

OBSIDIAN_ROOT = Path(r"E:\Obsidian\Obsidian_\Itasca知识库")
DESKTOP_UCS_ROOT = Path(r"D:\Users\Lu\Desktop\Itasca9_GUI_UCS_20261029")
OWN_LIBRARY_ROOT = BASE_DIR.parent / "own-library"
HISTORY_DIR = BASE_DIR / "history"
RETAINED_PROJECTS_DIR = BASE_DIR / "projects"

APPROVED_ROOTS: tuple[Path, ...] = (
    KNOWLEDGE_DIR,
    OBSIDIAN_ROOT,
    DESKTOP_UCS_ROOT,
    OWN_LIBRARY_ROOT,
    HISTORY_DIR,
    RETAINED_PROJECTS_DIR,
)

DEFAULT_MAX_TEXT_BYTES = 2_000_000
DEFAULT_MAX_SEARCH_CHARS = 250_000

TEXT_EXTENSIONS = {
    ".bat",
    ".cmd",
    ".csv",
    ".dat",
    ".f2dat",
    ".f3dat",
    ".fis",
    ".html",
    ".htm",
    ".ini",
    ".json",
    ".log",
    ".md",
    ".p2dat",
    ".p2fis",
    ".p3dat",
    ".p3fis",
    ".prj",
    ".ps1",
    ".psm1",
    ".py",
    ".sh",
    ".toml",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}
IMAGE_EXTENSIONS = {".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp"}
BINARY_METADATA_EXTENSIONS = {
    ".sav",
    ".result",
    ".prj",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
}

SKIP_DIR_NAMES = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "__pycache__",
    "node_modules",
    "site-packages",
    "venv",
}
SENSITIVE_PATH_PARTS = {
    ".env",
    ".netrc",
    "credential",
    "credentials",
    "id_rsa",
    "id_ed25519",
    "license",
    "secret",
    "secrets",
    "token",
    "tokens",
}

SOFTWARE_ALIASES = {
    "flac": "flac3d",
    "flac2d": "flac2d",
    "flac3d": "flac3d",
    "pfc": "pfc",
    "pfc2d": "pfc2d",
    "pfc3d": "pfc3d",
    "3dec": "3dec",
    "udec": "udec",
}

EVIDENCE_STATUSES = (
    "tutorial_claim",
    "runtime_evidence",
    "source_code",
    "legacy_pattern",
    "unknown",
)


def normalized_path(path: str | os.PathLike[str]) -> str:
    """Return a case-normalized real path without requiring existence."""
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def path_has_parent_reference(raw_path: str) -> bool:
    """Reject explicit parent traversal before resolving a path."""
    return any(part == ".." for part in Path(raw_path).parts)


def path_has_sensitive_part(raw_path: str) -> bool:
    """Reject obvious credential/key locations by path segment."""
    parts = [part.casefold() for part in Path(raw_path).parts]
    return any(part in SENSITIVE_PATH_PARTS for part in parts)


def path_in_approved_root(raw_path: str | os.PathLike[str]) -> bool:
    """Return whether a path is inside one of the fixed approved roots."""
    candidate = normalized_path(raw_path)
    for root in APPROVED_ROOTS:
        root_path = normalized_path(root)
        try:
            if os.path.commonpath((candidate, root_path)) == root_path:
                return True
        except ValueError:
            continue
    return False


def root_label(raw_path: str | os.PathLike[str]) -> str:
    """Return the user-facing collection label for an approved path."""
    candidate = normalized_path(raw_path)
    labels = (
        (KNOWLEDGE_DIR, "local-overlay-knowledge"),
        (OBSIDIAN_ROOT, "obsidian-itasca"),
        (DESKTOP_UCS_ROOT, "desktop-itasca9-ucs"),
        (OWN_LIBRARY_ROOT, "own-library"),
        (HISTORY_DIR, "runtime-history"),
        (RETAINED_PROJECTS_DIR, "retained-projects"),
    )
    for root, label in labels:
        try:
            if os.path.commonpath((candidate, normalized_path(root))) == normalized_path(root):
                return label
        except ValueError:
            continue
    return "approved-root"


def validate_read_path(raw_path: str) -> Path:
    """Validate and resolve a path allowed for text/binary metadata reads.

    This deliberately rejects relative paths, parent traversal, symlink
    escapes, and known credential locations. The returned path is resolved.
    """
    if not raw_path or "\x00" in raw_path:
        raise ValueError("empty or invalid path")
    if path_has_parent_reference(raw_path):
        raise ValueError("parent-directory traversal is not allowed")
    if not Path(raw_path).is_absolute():
        raise ValueError("an absolute path is required")
    if path_has_sensitive_part(raw_path):
        raise ValueError("path is in a protected credential/key location")
    resolved = Path(os.path.realpath(raw_path))
    if not path_in_approved_root(resolved):
        raise ValueError("path is outside the approved knowledge roots")
    if not resolved.exists():
        raise ValueError("path does not exist")
    if not resolved.is_file():
        raise ValueError("path is not a regular file")
    return resolved


def validate_index_path(raw_path: str) -> Path:
    """Validate an indexed path using the same read boundary."""
    return validate_read_path(raw_path)


_LIVE_RECORDS_ROOT = Path(RECORDS_DIR).resolve()


def guard_pytest_live_target(path: Path) -> None:
    """Block unisolated pytest writes to live local-overlay/knowledge/records/."""
    if os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("ITASCA_ALLOW_PYTEST_LIVE_WRITEBACK") != "1":
        rp = Path(path).resolve()
        if rp == _LIVE_RECORDS_ROOT or _LIVE_RECORDS_ROOT in rp.parents:
            raise RuntimeError(f"Blocked unisolated pytest write to live records store: {rp}")
