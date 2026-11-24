"""Read-only, catalog-scoped P1-B source access and static references.

The catalog is trusted local configuration, never a tool argument. References
are declarations only: this module neither executes nor resolves dependencies.
No index, scanner, solver, or persistence backend is imported.
"""
from __future__ import annotations

import codecs
import json
import os
import re
import stat
import threading
from functools import lru_cache
from pathlib import Path

from .config import BASE_DIR

MAX_FILE_BYTES = 2_000_000
MAX_TEXT_CHARS = 16_000
MAX_RESPONSE_CHARS = 18_000
DEFAULT_CATALOG = BASE_DIR / "docs" / "source-relations" / "P1-B" / "catalog.json"


@lru_cache(maxsize=1)
def get_default_resolver():
    """Share the catalog cache across source tools and indexed source reads."""
    return SourceResolver()
_TEXT_SUFFIXES = {
    ".dat", ".f3dat", ".f2dat", ".p3dat", ".p2dat", ".3ddat",
    ".fis", ".f3fis", ".f2fis", ".p3fis", ".p2fis", ".txt", ".md",
    ".log", ".csv", ".json", ".xml", ".ini", ".prj", ".toml", ".yaml",
    ".yml", ".py", ".bat", ".cmd", ".ps1", ".html", ".htm", ".dvr",
    ".uddat", ".udfis", ".3dfis", ".fish", ".rst", ".rtf", ".svg",
    ".tsv", ".cfg", ".pyi", ".pyx", ".pxd", ".c", ".cc", ".cpp",
    ".cxx", ".h", ".hpp", ".js", ".ts", ".lua", ".m", ".f90",
    ".for", ".sh", ".el", ".tpl", ".tex", ".bib", ".r", ".css",
}
_COMMAND = re.compile(
    r"^\s*(?P<command>(?:system|program|model)\s+(?:call|rest(?:ore)?|save|import)"
    r"|(?:geometry|zone|block|table)\s+(?:import|export)"
    r"|call|rest(?:ore)?|save)\b\s*(?P<argument>.*)$", re.I
)


def _uncomment(line, block_end=None):
    """Strip Itasca comments outside single/double quoted path literals."""
    quote = None
    clean = []
    i = 0
    while i < len(line):
        if block_end:
            end = line.find(block_end, i)
            if end < 0:
                return "".join(clean), block_end
            i, block_end = end + len(block_end), None
            continue
        char = line[i]
        if quote:
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char in ";#" or (line[i:i + 2] == "//" and not line[:i].strip()):
            break
        elif line.startswith("/*", i) or line.startswith("<!--", i):
            xml = line.startswith("<!--", i)
            block_end = "-->" if xml else "*/"
            i += 4 if xml else 2
            clean.append(" ")
            continue
        clean.append(char)
        i += 1
    return "".join(clean), block_end


def _literal(argument):
    argument = argument.strip()
    if not argument:
        return None, "dynamic"
    if argument[0] in "\"'":
        quote = argument[0]
        end = argument.find(quote, 1)
        if end < 0:
            return None, "dynamic"
        target, tail = argument[1:end], argument[end + 1:].strip()
        # Concatenation/interpolation is FISH, not a statically known file.
        if not target or any(c in target for c in "[]@$") or tail.startswith(("+", "(", "[")):
            return None, "dynamic"
        return target, "declared"
    token = argument.split()[0]
    if any(c in argument for c in "[]@+$()=\"'"):
        return None, "dynamic"
    return token, "declared"


def extract_dependencies(text, source_path):
    """Return line-based declarations; ``relation=output`` never means input.

    Targets retain their literal spelling. Dynamic FISH expressions have a null
    target and are never guessed, expanded, searched, or executed. Project
    FileName attributes are accepted only in project/config text.
    """
    dependencies = []
    suffix = Path(source_path).suffix.lower()
    if suffix and suffix not in _TEXT_SUFFIXES:
        return dependencies
    project = suffix in {".prj", ".xml", ".ini"}
    block_end = None
    for number, raw in enumerate(text.splitlines(), 1):
        clean, block_end = _uncomment(raw, block_end)
        clean = clean.strip()
        match = _COMMAND.match(clean)
        if match:
            command = " ".join(match["command"].lower().split())
            target, status = _literal(match["argument"])
            verb = command.split()[-1]
            relation = "output" if verb in {"save", "export"} else "call" if verb == "call" else "input"
            dependencies.append({"target": target, "status": status, "relation": relation,
                                 "command": command, "line": number, "raw": raw})
        elif project:
            for match in re.finditer(r"\bFileName\s*=\s*(['\"])(.*?)\1", clean, re.I):
                target, status = _literal(match[1] + match[2] + match[1])
                dependencies.append({"target": target, "status": status, "relation": "input",
                                     "command": "FileName", "line": number, "raw": raw})
    return dependencies


def _short(value, limit=180):
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:limit]


def _summary(value, depth=0):
    """Bound untrusted-length metadata without turning it into new evidence."""
    if isinstance(value, dict):
        if depth >= 2:
            return {"truncated": True}
        return {str(k)[:50]: _summary(v, depth + 1) for k, v in list(value.items())[:10]}
    if isinstance(value, list):
        if depth >= 2:
            return {"count": len(value), "truncated": bool(value)}
        return [_summary(v, depth + 1) for v in value[:4]]
    return _short(value)


def _size(data):
    # The ASCII-escaped representation is also bounded for MCP serializers.
    return len(json.dumps(data, ensure_ascii=True))


def _failure(status, message):
    return {"status": status, "error": message[:350]}


def _identity(info):
    # On Windows stat() and fstat() can expose different ctime semantics
    # (creation versus change time). Compare the portable file identity/stamp.
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _normalized(path):
    return os.path.normcase(os.path.abspath(path))


def _safe_path(raw):
    """Reject links/reparse components, even if the target happens to be listed."""
    if not isinstance(raw, str) or not raw or "\x00" in raw or not Path(raw).is_absolute():
        raise ValueError("catalog path must be absolute")
    path = Path(os.path.abspath(raw))
    for component in (*reversed(path.parents), path):
        info = component.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("symlink/reparse source requires a new catalog review")
    if _normalized(path.resolve(strict=True)) != _normalized(path):
        raise ValueError("resolved source differs from catalog path; review required")
    return path


def _decode(data, capped):
    if data.startswith((b"PK\x03\x04", b"MZ", b"\x89PNG", b"%PDF", b"GIF8", b"\xd0\xcf\x11\xe0", b"\xff\xd8\xff")):
        return None, None, [], "metadata_only"
    if data.startswith(codecs.BOM_UTF8):
        encodings = ["utf-8-sig"]
    elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encodings = ["utf-16"]
    elif b"\x00" in data[:256]:
        even, odd = data[:256:2], data[1:256:2]
        if even and odd and even.count(0) / len(even) > .6 and odd.count(0) / len(odd) < .2:
            encodings = ["utf-16-be"]
        elif even and odd and odd.count(0) / len(odd) > .6 and even.count(0) / len(even) < .2:
            encodings = ["utf-16-le"]
        else:
            return None, None, [], "metadata_only"
    else:
        encodings = ["utf-8", "gb18030"]
    errors = []
    for encoding in encodings:
        try:
            decoder = codecs.getincrementaldecoder(encoding)(errors="strict")
            text = decoder.decode(data, final=not capped)
            if any(ord(c) < 32 and c not in "\t\n\r\f" for c in text):
                return None, encoding, errors, "metadata_only"
            return text, encoding, errors, None
        except UnicodeError as exc:
            errors.append({"encoding": encoding, "error": str(exc)[:150]})
    return None, None, errors, "decode_error"


class SourceResolver:
    """Allowlisted file IDs only. ``catalog_path`` is for trusted local callers.

    Catalog stat identity is checked on every operation; a changed catalog is
    rebuilt in memory. Source stamps are always rechecked at the time of read.
    """

    def __init__(self, catalog_path=None):
        self.catalog_path = Path(catalog_path) if catalog_path is not None else DEFAULT_CATALOG
        self._catalog_identity = None
        self._files = {}
        self._sources = {}
        self._aliases = {}
        self._entry_details = {}
        self._lock = threading.RLock()

    def _load(self):
        identity = _identity(self.catalog_path.stat())
        if identity == self._catalog_identity:
            return
        with self.catalog_path.open("r", encoding="utf-8-sig") as handle:
            catalog = json.load(handle)
            if _identity(os.fstat(handle.fileno())) != identity:
                raise ValueError("catalog changed during load; retry")
        if _identity(self.catalog_path.stat()) != identity:
            raise ValueError("catalog changed during load; retry")
        if catalog.get("schema_version") != "p1b/1":
            raise ValueError("unsupported catalog schema")
        files, sources, aliases = catalog.get("files"), catalog.get("sources"), catalog.get("entry_aliases")
        if not isinstance(files, list) or not isinstance(sources, list) or not isinstance(aliases, dict):
            raise ValueError("invalid catalog collections")
        by_file, by_source = {}, {}
        for rows, key, result in ((files, "file_id", by_file), (sources, "source_id", by_source)):
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get(key), str) or not row[key] or row[key] in result:
                    raise ValueError("invalid or duplicate catalog ID")
                result[row[key]] = row
        if any(not isinstance(v, list) or any(not isinstance(x, str) for x in v) for v in aliases.values()):
            raise ValueError("invalid entry aliases")
        self._files, self._sources, self._aliases = by_file, by_source, aliases
        self._entry_details = catalog.get("entry_details", {})
        self._catalog_identity = identity

    def _compact(self, row):
        source_ids = row.get("source_ids", [])
        dependencies = row.get("dependencies", [])
        sources = [self._sources[s] for s in source_ids if s in self._sources]
        result = {k: _short(row[k]) for k in (
            "file_id", "path", "asset_id", "read_allowed", "role", "product",
            "product_version", "parent_source_id", "variant", "evidence_status",
        ) if k in row}
        # IDs and paths must not be clipped into a different identity.
        result["file_id"] = row["file_id"]
        result["read_ref"] = {"source_file_id": row["file_id"]}
        result["source_ids"] = source_ids[:6]
        result["source_count"] = len(source_ids)
        result["sources"] = [{k: _short(s[k]) for k in (
            "source_id", "title", "product", "product_version", "parent_source_id", "role",
            "evidence_status", "variant",
        ) if k in s} for s in sources[:3]]
        for item, source in zip(result["sources"], sources):
            for key in ("runtime_evidence", "execution_evidence", "runtime_status"):
                if key in source:
                    item[key] = _summary(source[key])
        result["dependencies"] = [_summary(d) for d in dependencies[:3]]
        result["dependency_count"] = len(dependencies)
        result["dependencies_truncated"] = len(dependencies) > 3
        anchors = row.get("anchors", [])
        result["anchor_count"] = len(anchors)
        for key in ("runtime_evidence", "execution_evidence", "runtime_status"):
            if key in row:
                result[key] = _summary(row[key])
        result["metadata_truncated"] = any((len(source_ids) > 6, len(sources) > 3,
                                              len(dependencies) > 3, bool(anchors)))
        result["evidence_basis"] = "catalog_declarations_only; no execution or validation inferred"
        return result

    def list_files(self, source_id=None, entry_id=None, asset_id=None, limit=5, offset=0):
        selectors = (source_id, entry_id, asset_id)
        if (not any(s is not None for s in selectors)
                or any(s is not None and (not isinstance(s, str) or not s.strip()) for s in selectors)
                or type(limit) is not int or not 1 <= limit <= 20
                or type(offset) is not int or offset < 0):
            return _failure("invalid_request", "provide a selector, limit 1..20 and offset >= 0")
        with self._lock:
            try:
                self._load()
            except (OSError, ValueError, TypeError) as exc:
                return _failure("catalog_unavailable", str(exc))
            ids = None
            if entry_id is not None:
                ids = set(self._aliases.get(entry_id, []))
            source_files = set(self._sources.get(source_id, {}).get("file_ids", []))
            matched = [r for fid, r in self._files.items()
                       if (ids is None or fid in ids)
                       and (source_id is None or source_id in r.get("source_ids", [])
                            or fid in source_files)
                       and (asset_id is None or r.get("asset_id") == asset_id)]
            result = {"status": "ok", "total": len(matched), "offset": offset,
                      "limit": limit, "files": [], "has_more": False}
            if entry_id is not None:
                result["entry_known"] = entry_id in self._aliases
                if entry_id in self._aliases and not self._aliases[entry_id]:
                    result["warnings"] = ["known legacy identity with missing/unresolved source mappings"]
                if isinstance(self._entry_details, dict) and entry_id in self._entry_details:
                    result["entry_details"] = _summary(self._entry_details[entry_id])
            for row in matched[offset:offset + limit]:
                compact = self._compact(row)
                result["files"].append(compact)
                if _size(result) > MAX_RESPONSE_CHARS - 100:
                    result["files"].pop()
                    if not result["files"]:
                        compact = {"file_id": row["file_id"],
                                   "read_ref": {"source_file_id": row["file_id"]},
                                   "metadata_truncated": True}
                        result["files"].append(compact)
                    break
            result["returned"] = len(result["files"])
            result["next_offset"] = offset + result["returned"]
            result["has_more"] = result["next_offset"] < len(matched)
            if _size(result) > MAX_RESPONSE_CHARS:
                return _failure("catalog_invalid", "catalog ID exceeds response budget")
            return result

    def read_source(self, source_file_id, start_line=1, line_count=100):
        if (not isinstance(source_file_id, str) or not source_file_id.strip()
                or type(start_line) is not int or start_line < 1
                or type(line_count) is not int or not 1 <= line_count <= 200):
            return _failure("invalid_request", "file ID, start_line >= 1 and line_count 1..200 required")
        with self._lock:
            try:
                self._load()
            except (OSError, ValueError, TypeError) as exc:
                return _failure("catalog_unavailable", str(exc))
            row = self._files.get(source_file_id)
            if row is None:
                return _failure("not_found", "unknown source_file_id")
            if row.get("read_allowed") is not True:
                return _failure("read_denied", "catalog does not allow reading this source")
            observed = False
            try:
                path = _safe_path(row.get("path"))
                info = path.stat()
                observed = True
                stamp = row.get("stamp") or {}
                if (type(stamp.get("bytes")) is not int or type(stamp.get("mtime_ns")) is not int
                        or stamp["bytes"] != info.st_size or stamp["mtime_ns"] != info.st_mtime_ns):
                    return _failure("source_changed", "source stamp differs or is absent; recheck catalog")
                if not stat.S_ISREG(info.st_mode) or path.suffix.lower() not in _TEXT_SUFFIXES:
                    return self._metadata_result(row)
                flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
                with os.fdopen(os.open(path, flags), "rb") as handle:
                    before = os.fstat(handle.fileno())
                    if (_identity(before) != _identity(info)
                            or _identity(_safe_path(str(path)).stat()) != _identity(before)):
                        return _failure("source_changed", "source changed before open; recheck catalog")
                    data = handle.read(MAX_FILE_BYTES)
                    after = os.fstat(handle.fileno())
                if (_identity(before) != _identity(after)
                        or _identity(_safe_path(str(path)).stat()) != _identity(before)):
                    return _failure("source_changed", "source changed during read; recheck catalog")
            except FileNotFoundError:
                if observed:
                    return _failure("source_changed", "source disappeared during read; recheck catalog")
                return _failure("missing", "catalog source is missing")
            except ValueError as exc:
                return _failure("read_denied", str(exc))
            except OSError as exc:
                return _failure("read_denied", str(exc))
            capped = info.st_size > len(data)
            text, encoding, errors, failure = _decode(data, capped)
            if failure == "metadata_only":
                return self._metadata_result(row)
            if failure:
                result = _failure(failure, "strict decoding failed; no replacement characters inserted")
                result["decoding_errors"] = errors
                return result
            lines = text.splitlines()
            partial_last_line = bool(capped and text and not text.endswith(("\n", "\r")))
            result = {"status": "ok", "source_file_id": source_file_id,
                      "source_path": str(path), "line_basis": "source_file",
                      "line_start": start_line, "line_end": None,
                      "total_lines": None if capped else len(lines),
                      "total_lines_known": not capped,
                      "known_lines": len(lines) - int(partial_last_line),
                      "encoding": encoding, "decoding_errors": errors,
                      "truncation": {"file_bytes": capped, "line_limit": False,
                                     "char_limit": False, "response_limit": False},
                      "source": self._compact(row), "text": ""}
            # Read responses prioritize exact source identity and text over metadata.
            if _size(result) > 7000:
                result["source"] = {"file_id": source_file_id,
                                    "read_ref": {"source_file_id": source_file_id},
                                    "metadata_truncated": True}
            selected = lines[start_line - 1:start_line - 1 + line_count]
            result["truncation"]["line_limit"] = start_line - 1 + len(selected) < len(lines)
            rendered = []
            char_count = 0
            for number, line in enumerate(selected, start_line):
                prefix = f"{number}: "
                available = max(0, MAX_TEXT_CHARS - char_count - len(prefix) - 1)
                piece = prefix + line[:available]
                char_cut = len(line) > available
                candidate = "\n".join([*rendered, piece])
                result["text"] = candidate
                if _size(result) > MAX_RESPONSE_CHARS - 160:
                    lo, hi = 0, len(piece)
                    while lo < hi:
                        mid = (lo + hi + 1) // 2
                        result["text"] = "\n".join([*rendered, piece[:mid]])
                        if _size(result) <= MAX_RESPONSE_CHARS - 160:
                            lo = mid
                        else:
                            hi = mid - 1
                    piece = piece[:lo]
                    result["truncation"]["response_limit"] = True
                if len(piece) > len(prefix):
                    rendered.append(piece)
                    result["line_end"] = number
                elif not line and not result["truncation"]["response_limit"]:
                    rendered.append(prefix)
                    result["line_end"] = number
                char_count += len(piece) + 1
                if char_cut or char_count >= MAX_TEXT_CHARS:
                    result["truncation"]["char_limit"] = True
                if result["truncation"]["response_limit"] or result["truncation"]["char_limit"]:
                    break
            result["text"] = "\n".join(rendered)
            result["partial_last_line"] = bool(partial_last_line and result["line_end"] == len(lines))
            result["truncated"] = any(result["truncation"].values()) or start_line > 1
            if _size(result) > MAX_RESPONSE_CHARS:
                return _failure("catalog_invalid", "source identity exceeds response budget")
            return result

    def _metadata_result(self, row):
        result = {"status": "metadata_only", "error": "directory or non-text source; content not read",
                  "source": self._compact(row)}
        if _size(result) > MAX_RESPONSE_CHARS:
            return _failure("metadata_only", "metadata omitted to respect response budget")
        return result
