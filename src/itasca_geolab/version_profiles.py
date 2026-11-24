"""Product and version compatibility profiles for the personal MCP layer.

This module is deliberately read-only. It resolves local installation hints
without starting a product, opening a GUI, or connecting to a bridge. A
resolved installation is not proof that the requested runtime is active.
"""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable


PRODUCT_ALIASES = {
    "flac": "flac3d",
    "flac3d": "flac3d",
    "pfc": "pfc",
    "pfc2d": "pfc2d",
    "pfc3d": "pfc3d",
    "3dec": "3dec",
    "trec": "3dec",
    "udec": "udec",
    "mpoint": "mpoint",
    "massflow": "massflow",
}

DOC_VERSIONS = {
    "pfc": ("6.0", "7.0", "9.0"),
    "pfc2d": ("6.0", "7.0", "9.0"),
    "pfc3d": ("6.0", "7.0", "9.0"),
    "flac3d": ("7.0", "9.0"),
    "3dec": ("7.0", "9.0"),
    # The unified upstream server does not ship UDEC command/Python docs.
    # Legacy UDEC material is tracked separately below.
    "udec": (),
    "mpoint": ("9.0",),
    "massflow": ("9.0",),
}

LEGACY_DOC_VERSIONS = {
    "udec": ("5.27",),
}

# Fixed per-product bridge ports in the deployed Codex configuration.
BRIDGE_PORTS = {
    "flac3d": (9011,),
    "pfc": (9012, 9014),
    "pfc3d": (9012,),
    "pfc2d": (9014,),
    "3dec": (9013,),
    "udec": (),
    "mpoint": (),
    "massflow": (),
}

# 9.x is the normal working version, but it is never a silent substitute for
# a requested legacy version. The policy below is consumed by search ranking
# and by future launchers; it does not start or upgrade anything by itself.
DEFAULT_VERSION_PREFERENCE = "9.0"

AUTO_UPGRADE_POLICY = {
    "enabled": False,
    "reason": (
        "Automatic upgrades can change the executable, bridge transport, and "
        "embedded Python without an explicit product/version decision."
    ),
    "launch_rule": "Resolve the exact requested version first; never auto-install or auto-upgrade.",
    "fallback_rule": "A lower or higher version may be offered only with an explicit fallback notice.",
}

# Executable names are evidence hints, not proof that a process is running.
PROCESS_PROFILES: dict[str, dict[str, tuple[str, ...]]] = {
    "flac3d": {
        "legacy_5": ("flac3d500_gui.exe", "flac3d_gui.exe"),
        "generation_6_7": ("flac3d600_gui.exe", "flac3d700_gui.exe"),
        "unified_9": ("flac3d900_gui.exe",),
    },
    "pfc": {
        "legacy_5": ("pfc2d500_gui.exe", "pfc3d500_gui.exe"),
        "generation_6_7": ("pfc2d600_gui.exe", "pfc3d600_gui.exe", "pfc2d700_gui.exe", "pfc3d700_gui.exe"),
        "unified_9": ("pfc2d900_gui.exe", "pfc3d900_gui.exe"),
    },
    "pfc2d": {
        "legacy_5": ("pfc2d500_gui.exe",),
        "generation_6_7": ("pfc2d600_gui.exe", "pfc2d700_gui.exe"),
        "unified_9": ("pfc2d900_gui.exe",),
    },
    "pfc3d": {
        "legacy_5": ("pfc3d500_gui.exe",),
        "generation_6_7": ("pfc3d600_gui.exe", "pfc3d700_gui.exe"),
        "unified_9": ("pfc3d900_gui.exe",),
    },
    "3dec": {
        "legacy_5": ("3dec520_gui.exe", "3dec500_gui.exe"),
        "generation_6_7": ("3dec600_gui.exe", "3dec700_gui.exe"),
        "unified_9": ("3dec900_gui.exe",),
    },
    "udec": {
        "legacy_5": ("udec500_gui.exe", "udec520_gui.exe"),
        "generation_6_7": ("udec600_gui.exe", "udec700_gui.exe"),
        "unified_9": (),
    },
    "mpoint": {"unified_9": ()},
    "massflow": {"unified_9": ()},
}

PRODUCT_NAMES = {
    "pfc": "PFC",
    "pfc2d": "PFC2D",
    "pfc3d": "PFC3D",
    "flac3d": "FLAC3D",
    "3dec": "3DEC",
    "udec": "UDEC",
    "mpoint": "MPoint",
    "massflow": "MassFlow",
}


def normalize_product(value: str) -> str:
    """Normalize a product alias and reject unsupported names."""
    key = value.strip().casefold().replace(" ", "")
    product = PRODUCT_ALIASES.get(key)
    if product is None:
        raise ValueError(
            "software must be one of: pfc, pfc2d, pfc3d, flac, flac3d, "
            "3dec, udec, mpoint, massflow"
        )
    return product


def version_family(version: str | None) -> str:
    """Classify the documented generation without implying code compatibility."""
    if not version or version == "unknown":
        return "unknown"
    match = re.match(r"^\s*(\d+)(?:\.|$)", version)
    if not match:
        return "unknown"
    major = int(match.group(1))
    if major == 5:
        return "legacy_5"
    if major in {6, 7}:
        return "generation_6_7"
    if major == 9:
        return "unified_9"
    return "unclassified"


def normalize_version(value: str | None) -> str | None:
    """Normalize a version label for public filters without inventing a patch."""
    return _normalize_version(value)


def version_key(value: str | None) -> tuple[int, ...]:
    """Comparable numeric version key; empty for unknown values."""
    return _version_key(value or "")


def version_matches(entry_version: str | None, requested: str | None) -> bool:
    """Return whether an indexed version matches an exact major/minor request."""
    left = _normalize_version(entry_version)
    right = _normalize_version(requested)
    return bool(left and right and _same_version(left, right))


def normalize_family_filter(value: str | None) -> str | None:
    """Accept user-friendly generation aliases for search filters."""
    if not value:
        return None
    key = value.strip().casefold().replace("-", "_").replace(".", "")
    aliases = {
        "5": "legacy_5",
        "5x": "legacy_5",
        "legacy5": "legacy_5",
        "6": "generation_6_7",
        "6x": "generation_6_7",
        "7": "generation_6_7",
        "7x": "generation_6_7",
        "67": "generation_6_7",
        "6_7": "generation_6_7",
        "generation67": "generation_6_7",
        "9": "unified_9",
        "9x": "unified_9",
        "unified9": "unified_9",
        "unclassified": "unclassified",
        "unknown": "unknown",
    }
    return aliases.get(key, key)


def version_preference_rank(value: str | None, preferred: str | None = None) -> int:
    """Rank preferred versions before other known versions and unknown last."""
    family = version_family(value)
    if family == "unknown":
        return 2
    if preferred and version_matches(value, preferred):
        return 0
    return 1


def launch_policy(product: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a static launch/preflight contract without starting a product."""
    canonical = normalize_product(product)
    resolved = context or resolve_version_context(canonical)
    family = str(resolved.get("version_family") or "unknown")
    version = str(resolved.get("resolved_version") or "unknown")
    process_names = list(PROCESS_PROFILES.get(canonical, {}).get(family, ()))
    return {
        "product": canonical,
        "resolved_version": version,
        "version_family": family,
        "preferred_version": DEFAULT_VERSION_PREFERENCE,
        "prefer_9_when_available": True,
        "auto_upgrade": AUTO_UPGRADE_POLICY,
        "fallback": {
            "allowed_only_with_notice": True,
            "silent_fallback_allowed": False,
            "must_report_requested_and_resolved_versions": True,
        },
        "process_name_candidates": process_names,
        "preflight": {
            "requires_exact_version_or_explicit_fallback": True,
            "requires_existing_install_or_explicit_install_dir": True,
            "requires_live_version_handshake_before_runtime_claims": True,
            "runtime_started_this_call": False,
        },
        "notes": [
            "Executable names are hints, not live-process evidence.",
            "6.x and 7.x share a generation profile but are not interchangeable without exact verification.",
            "5.x behavior remains experimental until a live version handshake succeeds.",
        ],
    }


@dataclass(frozen=True)
class InstallCandidate:
    version: str
    family: str
    root: Path
    binary_patterns: tuple[str, ...]
    evidence: str


INSTALL_CANDIDATES: dict[str, tuple[InstallCandidate, ...]] = {
    "pfc": (
        InstallCandidate(
            "6.0",
            "generation_6_7",
            Path(r"D:\Program Files\Itasca\PFC600"),
            ("exe64/pfc*r*600*gui.exe", "exe64/pfc*600*gui.exe"),
            "legacy PFC MCP config and local installation inventory",
        ),
        InstallCandidate(
            "9.0",
            "unified_9",
            Path(r"D:\Program Files\Itasca\ItascaSoftware900"),
            ("exe64/pfc3d900_gui.exe", "exe64/pfc2d900_gui.exe"),
            "local unified installation inventory",
        ),
        InstallCandidate(
            "9.0",
            "unified_9",
            Path(r"C:\Program Files\Itasca\ItascaSoftware900"),
            ("exe64/pfc3d900_gui.exe", "exe64/pfc2d900_gui.exe"),
            "local unified installation inventory",
        ),
    ),
    "pfc3d": (
        InstallCandidate(
            "6.0",
            "generation_6_7",
            Path(r"D:\Program Files\Itasca\PFC600"),
            ("exe64/pfc3d600_gui.exe", "exe64/pfc*600*gui.exe"),
            "legacy PFC MCP config and local installation inventory",
        ),
        InstallCandidate(
            "9.0",
            "unified_9",
            Path(r"D:\Program Files\Itasca\ItascaSoftware900"),
            ("exe64/pfc3d900_gui.exe",),
            "local unified installation inventory",
        ),
        InstallCandidate(
            "9.0",
            "unified_9",
            Path(r"C:\Program Files\Itasca\ItascaSoftware900"),
            ("exe64/pfc3d900_gui.exe",),
            "local unified installation inventory",
        ),
    ),
    "pfc2d": (
        InstallCandidate(
            "6.0",
            "generation_6_7",
            Path(r"D:\Program Files\Itasca\PFC600"),
            ("exe64/pfc2d600_gui.exe", "exe64/pfc*600*gui.exe"),
            "legacy PFC MCP config and local installation inventory",
        ),
        InstallCandidate(
            "9.0",
            "unified_9",
            Path(r"D:\Program Files\Itasca\ItascaSoftware900"),
            ("exe64/pfc2d900_gui.exe",),
            "local unified installation inventory",
        ),
        InstallCandidate(
            "9.0",
            "unified_9",
            Path(r"C:\Program Files\Itasca\ItascaSoftware900"),
            ("exe64/pfc2d900_gui.exe",),
            "local unified installation inventory",
        ),
    ),
    "flac3d": (
        InstallCandidate(
            "5.0",
            "legacy_5",
            Path(r"C:\Program Files\Itasca\Flac3d500"),
            ("exe64/flac3d*_gui*.exe", "exe64/*gui*.exe"),
            "local installation inventory",
        ),
        InstallCandidate(
            "6.0",
            "generation_6_7",
            Path(r"D:\Program Files\Itasca\Flac3d600"),
            ("exe64/flac3d600_gui.exe", "exe64/*gui.exe"),
            "local installation inventory",
        ),
        InstallCandidate(
            "7.0",
            "generation_6_7",
            Path(r"D:\Program Files\Itasca\FLAC3D700"),
            ("exe64/flac3d700_gui.exe", "exe64/*gui.exe"),
            "legacy FLAC3D MCP config and local installation inventory",
        ),
        InstallCandidate(
            "9.0",
            "unified_9",
            Path(r"D:\Program Files\Itasca\ItascaSoftware900"),
            ("exe64/flac3d900_gui.exe",),
            "local unified installation inventory",
        ),
        InstallCandidate(
            "9.0",
            "unified_9",
            Path(r"C:\Program Files\Itasca\ItascaSoftware900"),
            ("exe64/flac3d900_gui.exe",),
            "local unified installation inventory",
        ),
    ),
    "3dec": (
        InstallCandidate(
            "5.2",
            "legacy_5",
            Path(r"D:\Program Files\Itasca\3DEC520"),
            ("exe64/3dec*_gui*.exe", "exe64/*gui*.exe"),
            "local installation inventory",
        ),
        InstallCandidate(
            "7.0",
            "generation_6_7",
            Path(r"D:\Program Files\Itasca\3DEC700"),
            ("exe64/3dec700_gui.exe", "exe64/*gui.exe"),
            "legacy 3DEC MCP config and local installation inventory",
        ),
        InstallCandidate(
            "9.0",
            "unified_9",
            Path(r"D:\Program Files\Itasca\ItascaSoftware900"),
            ("exe64/3dec900_gui.exe",),
            "local unified installation inventory",
        ),
        InstallCandidate(
            "9.0",
            "unified_9",
            Path(r"C:\Program Files\Itasca\ItascaSoftware900"),
            ("exe64/3dec900_gui.exe",),
            "local unified installation inventory",
        ),
    ),
    "udec": (
        InstallCandidate(
            "6.0",
            "generation_6_7",
            Path(r"D:\Program Files\Itasca\UDEC600"),
            ("exe64/udec*.exe", "Exe64/udec*.exe", "Exe64/*gui.exe"),
            "local installation inventory; runtime adaptation not established",
        ),
        InstallCandidate(
            "7.0",
            "generation_6_7",
            Path(r"D:\Program Files\Itasca\UDEC700"),
            ("Exe64/udec700_gui.exe", "Exe64/*gui.exe"),
            "legacy UDEC MCP config and local installation inventory",
        ),
        InstallCandidate(
            "7.0",
            "generation_6_7",
            Path(r"D:\Program Files\Itasca\UDEC700-old"),
            ("Exe64/udec700_gui.exe", "Exe64/*gui.exe"),
            "local rollback installation inventory",
        ),
    ),
    "mpoint": (),
    "massflow": (),
}

ENV_INSTALL_HINTS = {
    "pfc": ("PFC_INSTALL_DIR", "ITASCA_PFC_INSTALL_DIR"),
    "pfc2d": ("PFC_INSTALL_DIR", "ITASCA_PFC_INSTALL_DIR"),
    "pfc3d": ("PFC_INSTALL_DIR", "ITASCA_PFC_INSTALL_DIR"),
    "flac3d": ("FLAC3D_INSTALL_DIR", "FLAC_INSTALL_DIR", "ITASCA_FLAC_INSTALL_DIR"),
    "3dec": ("TDEC_INSTALL_DIR", "3DEC_INSTALL_DIR", "ITASCA_3DEC_INSTALL_DIR"),
    "udec": ("UDEC_INSTALL_DIR", "ITASCA_UDEC_INSTALL_DIR"),
    "mpoint": ("MPOINT_INSTALL_DIR", "ITASCA_MPOINT_INSTALL_DIR"),
    "massflow": ("MASSFLOW_INSTALL_DIR", "ITASCA_MASSFLOW_INSTALL_DIR"),
}


def _matches(pattern: str, relative: str) -> bool:
    regex = re.escape(pattern).replace(r"\*", ".*")
    return re.fullmatch(regex, relative, flags=re.IGNORECASE) is not None


def _find_binary(root: Path, patterns: Iterable[str]) -> Path | None:
    for pattern in patterns:
        for path in root.glob(pattern):
            if path.is_file():
                return path
    return None


def _candidate_result(candidate: InstallCandidate) -> dict[str, Any]:
    root_exists = candidate.root.is_dir()
    binary = _find_binary(candidate.root, candidate.binary_patterns) if root_exists else None
    return {
        "version": candidate.version,
        "family": candidate.family,
        "install_dir": str(candidate.root),
        "install_dir_exists": root_exists,
        "binary": str(binary) if binary else None,
        "binary_found": binary is not None,
        "evidence": candidate.evidence,
    }


def _version_key(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", value))


def _normalize_version(value: str | None) -> str | None:
    """Normalize a requested version without inventing a patch level."""
    if not value:
        return None
    normalized = value.strip().casefold().removeprefix("v").strip()
    if not normalized:
        return None
    if re.fullmatch(r"\d+", normalized):
        return f"{normalized}.0"
    if re.fullmatch(r"\d+(?:\.\d+)+", normalized):
        return normalized
    return normalized


_VERSION_DIR_PATTERNS = (
    re.compile(
        r"(?<![a-z0-9])(?P<product>pfc2d|pfc3d|pfc|flac3d|flac2d|3dec|udec)"
        r"[-_ ]?(?P<version>\d+(?:\.\d+)+|\d{3,4})(?![0-9])",
        flags=re.IGNORECASE,
    ),
    re.compile(
        r"(?<![a-z0-9])itascasoftware(?P<version>\d{3,4})(?![0-9])",
        flags=re.IGNORECASE,
    ),
)


def _compact_version(value: str) -> str:
    """Convert Itasca install suffixes such as 520/600/900 to 5.2/6.0/9.0."""
    if "." in value:
        return value
    if len(value) >= 3:
        major = value[:-2]
        minor = value[-2:]
        if minor.endswith("0"):
            minor = minor[:-1]
        return f"{major}.{minor or '0'}"
    return value


def _infer_from_path(path: Path, requested_product: str) -> dict[str, Any]:
    """Infer product and version from an installation path or executable name."""
    candidates = [path.name, path.parent.name, *reversed(path.parts)]
    for text in candidates:
        for pattern in _VERSION_DIR_PATTERNS:
            match = pattern.search(text)
            if not match:
                continue
            groups = match.groupdict()
            product_token = (groups.get("product") or "itasca_unified").casefold()
            inferred_product = PRODUCT_ALIASES.get(product_token, product_token)
            compatible_product = (
                inferred_product == requested_product
                or inferred_product == "itasca_unified"
                or (requested_product in {"pfc2d", "pfc3d"} and inferred_product == "pfc")
            )
            version = _normalize_version(_compact_version(groups["version"]))
            if version:
                return {
                    "version": version,
                    "product": inferred_product,
                    "compatible_with_request": compatible_product,
                    "source": "path_name",
                    "matched_text": text,
                }
    return {
        "version": None,
        "product": None,
        "compatible_with_request": None,
        "source": "not_versioned",
        "matched_text": None,
    }


def _find_explicit_binary(path: Path) -> Path | None:
    if path.is_file():
        return path
    if not path.is_dir():
        return None
    for pattern in ("exe64/*gui.exe", "Exe64/*gui.exe", "exe64/*console.exe", "Exe64/*console.exe"):
        for candidate in path.glob(pattern):
            if candidate.is_file():
                return candidate
    return None


def _same_version(left: str | None, right: str | None) -> bool:
    """Match a major/minor request against an exact patch/build version."""
    if not left or not right:
        return False
    left_key = _version_key(left)
    right_key = _version_key(right)
    if not left_key or not right_key:
        return False
    if len(left_key) == 2 and len(right_key) >= 2:
        return left_key == right_key[:2]
    if len(right_key) == 2 and len(left_key) >= 2:
        return right_key == left_key[:2]
    return left_key == right_key


def _document_support(product: str, version: str | None) -> bool:
    return bool(version and any(_same_version(version, item) for item in DOC_VERSIONS.get(product, ())))


def _python_profile(version: str | None) -> dict[str, Any]:
    family = version_family(version)
    if family == "unified_9":
        return {
            "documented_engine_python": "3.10",
            "status": "legacy_repository_observation",
            "evidence": "Legacy 9.x bridge/cache notes target Python 3.10; confirm with a live sys.version_info handshake.",
            "syntax_guard": "Python 3.10 syntax is available in documented 9.x engines.",
        }
    if family == "generation_6_7":
        return {
            "documented_engine_python": "3.6 or older",
            "status": "legacy_repository_observation",
            "evidence": "Legacy 6.x/7.x packaging notes target Python 3.6; exact patch varies by product.",
            "syntax_guard": "Avoid newer-than-3.6 syntax until the runtime reports sys.version_info.",
        }
    if family == "legacy_5":
        return {
            "documented_engine_python": "unknown",
            "status": "unverified",
            "evidence": "No verified embedded-Python contract was found for 5.x.",
            "syntax_guard": "Do not assume an embedded Python API or a specific Python version.",
        }
    return {
        "documented_engine_python": "unknown",
        "status": "unknown",
        "evidence": "No version was resolved.",
        "syntax_guard": "Probe the runtime before choosing syntax or an API route.",
    }


def _transport_profile(product: str) -> dict[str, Any]:
    ports = list(BRIDGE_PORTS.get(product, ()))
    if product == "udec":
        return {
            "mode": "independent_fish_tcp_legacy",
            "upstream_unified_tools": False,
            "bridge_ports": ports,
            "execute_code_contract": "not_established; legacy repository contains conflicting PFC Python residue",
            "execute_task_contract": "legacy UDEC repository is synchronous command submission, not pollable-task parity",
        }
    if product in {"mpoint", "massflow"}:
        return {
            "mode": "documentation_only_in_current_unified_server",
            "upstream_unified_tools": False,
            "bridge_ports": ports,
            "execute_code_contract": "not exposed by the current unified server",
            "execute_task_contract": "not exposed by the current unified server",
        }
    return {
        "mode": "itasca_http_sse_bridge",
        "upstream_unified_tools": True,
        "bridge_ports": ports,
        "execute_code_contract": "synchronous engine-main-thread Python; default 10 s and maximum 20 s",
        "execute_task_contract": "asynchronous script task with status polling and interrupt",
    }


def _runtime_evidence(product: str, candidate: dict[str, Any] | None) -> dict[str, Any]:
    bridge_url = os.environ.get("ITASCA_MCP_BRIDGE_URL")
    if product == "udec":
        return {
            "bridge_url_configured": bool(bridge_url),
            "bridge_url": bridge_url,
            "installation_detected": bool(candidate and candidate["install_dir_exists"]),
            "runtime_connected": False,
            "note": "No connection attempt was made; UDEC has no current unified bridge contract.",
        }
    return {
        "bridge_url_configured": bool(bridge_url),
        "bridge_url": bridge_url,
        "installation_detected": bool(candidate and candidate["install_dir_exists"]),
        "runtime_connected": False,
        "note": "No connection attempt was made. Installation and configured URL do not prove an active product session.",
    }


def _compatibility(product: str, family: str) -> dict[str, Any]:
    if product in {"mpoint", "massflow"}:
        return {
            "status": "documentation_only_in_current_unified_server",
            "same_as_6_7": False,
            "safe_claims": ["Only the 9.0 documentation corpus is exposed by the current unified server."],
            "prohibited_claims": ["Do not expose execution tools for this product without a separate transport contract."],
        }
    if product == "udec":
        return {
            "status": "legacy_fish_tcp_not_in_unified_server",
            "same_as_6_7": False,
            "safe_claims": [
                "UDEC uses an independent FISH/TCP bridge in the legacy repository.",
                "UDEC is not covered by the unified upstream command/API catalog.",
            ],
            "prohibited_claims": [
                "Do not equate UDEC with PFC-style embedded Python execution.",
                "Do not claim UDEC 9.x support: no 9.x installation or runtime contract was found.",
            ],
        }
    if family == "legacy_5":
        return {
            "status": "experimental_unknown",
            "same_as_6_7": False,
            "safe_claims": ["Use documented commands for the requested version when available."],
            "prohibited_claims": [
                "Do not reuse 6.x/7.x/9.x Python or bridge code merely because command names look similar.",
                "Do not call 5.x runtime support verified without a live version handshake.",
            ],
        }
    if family == "generation_6_7":
        return {
            "status": "related_generation_not_interchangeable",
            "same_as_6_7": True,
            "safe_claims": [
                "6.x and 7.x may share command patterns, but product and exact patch still gate syntax.",
            ],
            "prohibited_claims": [
                "Do not infer exact API availability or Python version from family membership alone.",
            ],
        }
    if family == "unified_9":
        return {
            "status": "unified_9_contract",
            "same_as_6_7": False,
            "safe_claims": [
                "9.x uses the current unified documentation corpus where present.",
                "Documented engine Python is 3.10 for 9+.",
            ],
            "prohibited_claims": [
                "Do not assume all products share every execution tool or add-on behavior.",
            ],
        }
    return {
        "status": "unknown",
        "same_as_6_7": None,
        "safe_claims": [],
        "prohibited_claims": ["Do not infer compatibility without a product, exact version, and evidence source."],
    }


def resolve_version_context(
    software: str,
    *,
    requested_version: str | None = None,
    install_dir: str | None = None,
) -> dict[str, Any]:
    """Resolve product/version context without launching or connecting."""
    product = normalize_product(software)
    requested = _normalize_version(requested_version)
    candidates = [_candidate_result(item) for item in INSTALL_CANDIDATES.get(product, ())]
    env_hints = [
        {"name": name, "value": os.environ.get(name)}
        for name in ENV_INSTALL_HINTS.get(product, ())
        if os.environ.get(name)
    ]

    chosen: dict[str, Any] | None = None
    resolution_source = "unresolved"
    confidence = "none"
    resolution_status = "unresolved"
    fallback_used = False
    fallback_reason: str | None = None
    explicit_inference: dict[str, Any] | None = None
    diagnostics: list[str] = []

    if install_dir:
        explicit = Path(install_dir).expanduser()
        if not explicit.is_absolute():
            raise ValueError("install_dir must be an absolute path")
        explicit_inference = _infer_from_path(explicit, product)
        inferred_version = explicit_inference["version"]
        binary = _find_explicit_binary(explicit)
        inferred_product = explicit_inference["product"]
        if (
            inferred_product
            and inferred_product != "itasca_unified"
            and inferred_product != product
            and not (product in {"pfc2d", "pfc3d"} and inferred_product == "pfc")
        ):
            diagnostics.append(
                f"install_dir product token '{inferred_product}' does not match requested '{product}'"
            )
        chosen = {
            "version": inferred_version or requested or "unknown",
            "family": version_family(inferred_version or requested),
            "install_dir": str(explicit),
            "install_dir_exists": explicit.exists(),
            "binary": str(binary) if binary else None,
            "binary_found": binary is not None,
            "evidence": "caller-provided install_dir; version inferred from path where possible",
            "version_source": explicit_inference["source"],
            "inferred_product": inferred_product,
        }
        resolution_source = "explicit_install_dir"
        if binary is not None:
            confidence = "high"
        elif inferred_version and explicit.is_dir():
            confidence = "medium"
        elif explicit.is_dir():
            confidence = "low"
        else:
            confidence = "none"
        if requested and inferred_version and not _same_version(requested, inferred_version):
            resolution_status = "requested_path_conflict"
            fallback_used = True
            fallback_reason = (
                "requested_version conflicts with the version inferred from install_dir; "
                "the inferred path version is reported as resolved"
            )
        elif inferred_version:
            resolution_status = "explicit_local_detected"
        elif requested and not _document_support(product, requested):
            resolution_status = "explicit_version_not_in_doc_catalog"
        elif requested:
            resolution_status = "explicit_version_unverified"
        else:
            resolution_status = "explicit_unknown_version"

    if chosen is None:
        existing = [item for item in candidates if item["install_dir_exists"]]
        if requested:
            matching = [item for item in existing if _same_version(item["version"], requested)]
        else:
            matching = existing
        if matching:
            chosen = max(matching, key=lambda item: (_version_key(item["version"]), item["binary_found"]))
            resolution_source = "filesystem_probe"
            confidence = "high" if chosen["binary_found"] else "medium"
            if requested and not _document_support(product, requested):
                resolution_status = "local_installation_detected_but_not_in_doc_catalog"
            else:
                resolution_status = "local_installation_detected"
        elif requested:
            documented = [item for item in candidates if _same_version(item["version"], requested)]
            if documented:
                chosen = documented[0]
                resolution_source = "documentation_catalog"
                resolution_status = "documented_not_installed"
                confidence = "none"
            else:
                resolution_source = "no_matching_evidence"
                resolution_status = (
                    "requested_version_not_detected"
                    if not _document_support(product, requested)
                    else "documented_but_not_installed"
                )
                confidence = "none"
        else:
            present = [item for item in candidates if item["install_dir_exists"]]
            if present:
                chosen = max(present, key=lambda item: (_version_key(item["version"]), item["binary_found"]))
                resolution_source = "filesystem_probe"
                confidence = "high" if chosen["binary_found"] else "medium"
                resolution_status = "local_installation_detected"

    if chosen is None and candidates and not requested:
        known = max(candidates, key=lambda item: _version_key(item["version"]))
        chosen = known
        resolution_source = "documentation_catalog"
        confidence = "none"
        resolution_status = "documented_not_installed"

    resolved_version = str(chosen["version"]) if chosen else "unknown"
    resolved_family = str(chosen["family"]) if chosen else version_family(requested)
    if chosen and requested and not _same_version(requested, resolved_version) and not fallback_used:
        fallback_used = True
        fallback_reason = "requested version was not resolved exactly; inspect resolution_status before use"
    requested_documented = _document_support(product, requested)
    requested_installed = any(
        item["install_dir_exists"] and _same_version(item["version"], requested)
        for item in candidates
    )
    if not requested:
        requested_version_status = "not_requested"
    elif requested_documented and requested_installed:
        requested_version_status = "locally_installed_and_documented"
    elif requested_installed:
        requested_version_status = "locally_installed_not_documented"
    elif requested_documented:
        requested_version_status = "documented_not_installed"
    else:
        requested_version_status = "not_detected"
    fallback = {
        "used": fallback_used,
        "reason": fallback_reason,
        "requested_version": requested,
    }

    return {
        "source_type": "personal_version_context",
        "product": product,
        "product_name": PRODUCT_NAMES.get(product, product),
        "requested_version": requested or "unknown",
        "resolved_version": resolved_version,
        "version_family": resolved_family,
        "requested_version_family": version_family(requested),
        "resolution": {
            "source": resolution_source,
            "status": resolution_status,
            "confidence": confidence,
            "fallback": fallback,
            "installation": chosen,
            "explicit_install_inference": explicit_inference,
            "environment_hints": env_hints,
            "requested_version_documented": requested_documented,
            "requested_version_locally_installed": requested_installed,
            "requested_version_status": requested_version_status,
            "diagnostics": diagnostics,
        },
        "runtime_evidence": _runtime_evidence(product, chosen),
        "contracts": {
            "doc_versions": list(DOC_VERSIONS.get(product, ())),
            "doc_catalog_source": (
                "upstream_unified_catalog" if DOC_VERSIONS.get(product) else "not_covered_by_upstream"
            ),
            "legacy_doc_versions": list(LEGACY_DOC_VERSIONS.get(product, ())),
            "python": _python_profile(resolved_version),
            "transport": _transport_profile(product),
            "compatibility": _compatibility(product, resolved_family),
        },
        "performance_policy": {
            "python_faster_than_builtin": "unverified",
            "reason": "Performance depends on call boundary, operation size, interpreter version, and warm-up state.",
            "required_benchmark": [
                "Compare equivalent operations rather than command count.",
                "Measure cold and warm runs separately.",
                "Report median and p95 latency per product and exact version.",
                "Separate single-call latency from full-model solve time.",
            ],
        },
        "investigation_status": {
            "static_catalog": "closed_for_this_product_and_catalog",
            "runtime_compatibility": "open_not_connected",
            "python_performance_claim": "unverified",
            "closure_rule": (
                "A runtime claim requires a live product/version handshake and a product-specific "
                "equivalent-operation test; directory scanning alone is insufficient."
            ),
        },
        "unknowns": [
            "Exact patch version and active runtime are not proven by a directory scan.",
            "A configured bridge URL does not prove a live connection.",
            "Product-specific Python API coverage must be checked against the selected documentation version.",
        ],
    }


def product_matrix() -> list[dict[str, Any]]:
    """Return the static evidence matrix, not a live compatibility test."""
    rows: list[dict[str, Any]] = []
    for product in ("pfc", "flac3d", "3dec", "udec", "mpoint", "massflow"):
        candidates = [_candidate_result(item) for item in INSTALL_CANDIDATES.get(product, ())]
        local_versions = sorted(
            {item["version"] for item in candidates if item["install_dir_exists"]},
            key=_version_key,
        )
        rows.append(
            {
                "product": product,
                "doc_versions": list(DOC_VERSIONS[product]),
                "legacy_doc_versions": list(LEGACY_DOC_VERSIONS.get(product, ())),
                "local_install_versions": local_versions,
                "local_install_binaries": [
                    item["binary"]
                    for item in candidates
                    if item["binary_found"]
                ],
                "transport": _transport_profile(product)["mode"],
                "bridge_ports": list(BRIDGE_PORTS.get(product, ())),
                "legacy_5": _compatibility(product, "legacy_5")["status"],
                "generation_6_7": _compatibility(product, "generation_6_7")["status"],
                "unified_9": _compatibility(product, "unified_9")["status"],
                "runtime_verified_this_call": False,
            }
        )
    return rows


def as_json(context: dict[str, Any]) -> dict[str, Any]:
    """Convert any dataclass-containing structure to JSON-compatible values."""
    return {key: asdict(value) if hasattr(value, "__dataclass_fields__") else value for key, value in context.items()}
