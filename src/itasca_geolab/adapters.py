"""Pure adapters for individual existing backend rows, never query envelopes.

All five public adapters return contracts.Record (a JSON-serializable dict for
JSON inputs). id is an opaque supplied ID when present; otherwise a generated
namespace + SHA-256 identity digest. source_ids has exact entry_id/record_id/id,
aliases, and linked_ids for separately identified legacy associations. Pattern
product/name links do not collapse distinct files or product versions. raw
contains a deep copy of the full input; history versions also retain their
session under raw['session']. There is no filesystem, backend or runtime I/O.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import hashlib
import json
import re
from typing import Any

from .contracts import Record, compare_version


def _mapping(row: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(row, Mapping):
        raise TypeError('expected an individual row mapping')
    return deepcopy(dict(row))


def _first(row: Mapping[str, Any], *keys: str, default: Any = 'unknown') -> Any:
    for key in keys:
        value = row.get(key)
        if value is not None and value != '':
            return value
    return default


def _digest(namespace: str, identity: Any) -> str:
    packed = json.dumps(identity, sort_keys=True, ensure_ascii=False,
                        separators=(',', ':'), allow_nan=False)
    return namespace + ':' + hashlib.sha256(packed.encode('utf-8')).hexdigest()


def _base(row: dict[str, Any], kind: str, source: str,
          requested_version: str | None, *, history: bool = False) -> Record:
    meta = row.get('metadata') or row.get('meta') or {}
    meta = meta if isinstance(meta, Mapping) else {}
    facts = {**meta, **row}
    software = str(_first(facts, 'software', 'product')).casefold()
    software = {'flac': 'flac3d', 'trec': '3dec'}.get(software, software)
    # History's version is the code revision, never the product version.
    version = str(_first(facts, 'product_version', *(() if history else ('version',))))
    path = str(_first(facts, 'source_path', 'local_path', 'path', 'record_path',
                      'file', 'directory'))
    title = str(_first(facts, 'title', 'name', 'session'))
    source_ids = {key: deepcopy(facts.get(key)) for key in ('entry_id', 'record_id', 'id')}
    aliases = deepcopy(facts.get('aliases') or [])
    if not isinstance(aliases, list):
        aliases = [aliases]
    source_ids.update(aliases=aliases, linked_ids=[])
    supplied = _first(source_ids, 'entry_id', 'record_id', 'id', default=None)
    # Do not hash mutable retrieval scores, timestamps, best markers or bodies.
    identity = [source, kind, software, version, path, title]
    identifier = str(supplied) if supplied is not None else _digest('generated:' + kind, identity)
    scope = _first(facts, 'scope', 'evidence_scope')
    probe = (facts.get('record_role') == 'tool_probe'
             or facts.get('type') == 'acceptance_probe'
             or bool(re.search(r'(?m)^type:\s*acceptance_probe\s*$',
                               str(facts.get('search_text') or ''))))
    if probe:
        scope = 'tool_acceptance_only'
    if scope == 'as_recorded':
        scope = 'unknown'  # A placeholder is not an explicit validation scope.
    status = facts.get('source_status')
    if status is None or status == '':
        status = 'unknown'
        if facts.get('line_basis') == 'binary_metadata':
            status = 'metadata_only'
        elif type(facts.get('exists')) is bool:
            status = 'exists' if facts['exists'] else 'missing'
    relations = deepcopy(facts.get('relations') or [])
    if not isinstance(relations, list):
        relations = [relations]
    result = Record(
        id=identifier, id_basis='supplied' if supplied is not None else 'generated',
        record_type=kind, title=title, source_path=path, software=software,
        product_version=version, dimension=_first(facts, 'dimension'),
        version_basis=str(_first(facts, 'version_basis', 'version_source')),
        confidence=_first(facts, 'confidence', 'version_confidence'),
        evidence_status=_first(facts, 'evidence_status'), scope=scope,
        source_status=status, relations=relations,
        revision=_first(facts, 'revision'),
        updated_at=_first(facts, 'updated_at', 'updated', 'recorded_at', 'saved_at', 'modified_at'),
        source_ids=source_ids,
        source_score=dict(source=source, backend=str(_first(facts, 'backend')),
                          value=deepcopy(facts.get('score'))), raw=deepcopy(row),
        **compare_version(version, requested_version),
    )
    return result


def adapt_search_result(row: Mapping[str, Any], requested_version: str | None = None) -> Record:
    """Return Record for one index.search entries row; see module ID/source_ids contract."""
    copied = _mapping(row)
    return _base(copied, str(copied.get('kind') or 'unknown'), 'search', requested_version)


def adapt_pattern_result(row: Mapping[str, Any], requested_version: str | None = None) -> Record:
    """Return Record for one pattern summary or loaded pattern; IDs as module contract.

    With known product/name, linked_ids and relations carry sim-pattern:product:name.
    No-ID rows with a file/version keep generated distinct identities, because the
    legacy product/name key alone cannot distinguish multiple version files.
    """
    copied = _mapping(row)
    result = _base(copied, 'pattern', 'patterns', requested_version)
    name = copied.get('name')
    if name and result['software'] != 'unknown':
        link = f"sim-pattern:{result['software']}:{name}"
        result['source_ids']['linked_ids'].append(link)
        result['relations'].append(dict(type='legacy_pattern', target_id=link))
    return result


def adapt_error_result(row: Mapping[str, Any], requested_version: str | None = None) -> Record:
    """Return Record for one search_errors results row; IDs as module contract."""
    return _base(_mapping(row), 'error', 'errors', requested_version)


def adapt_history_session(row: Mapping[str, Any], requested_version: str | None = None) -> Record:
    """Return Record for list_sessions/get_history session; IDs as module contract.

    best_version stays only in raw. A session without an old ID is generated;
    no version row is promoted to session evidence or runtime verification.
    """
    return _base(_mapping(row), 'history_session', 'code_history', requested_version, history=True)


def adapt_history_version(session: Mapping[str, Any], row: Mapping[str, Any],
                          requested_version: str | None = None) -> Record:
    """Return Record for get_history versions row and its containing session.

    revision is row.version; product_version is explicit row/session product
    version. raw is {'session': detached session, 'row': detached row}.
    If exact software/session/positive integer revision establish the existing
    code-history SHA-1 scheme, id uses that associated old key and linked_ids
    labels the derivation; it is never inserted as a supplied entry_id. Without
    those facts a generated ID is used. Best is not runtime verification.
    """
    parent, copied = _mapping(session), _mapping(row)
    # Inherit only session identity/version context, not its validation evidence.
    context = {key: parent[key] for key in ('software', 'product_version', 'session') if key in parent}
    context.update(copied)
    revision = copied.get('version', copied.get('revision', 'unknown'))
    result = _base(context, 'history_version', 'code_history', requested_version, history=True)
    result['revision'] = deepcopy(revision)
    software, name = context.get('software'), context.get('session')
    if (software and software != 'unknown' and name
            and type(revision) is int and revision > 0):
        digest = hashlib.sha1(f'{software}|{name}'.encode('utf-8')).hexdigest()[:10]
        link = f'code-history:{digest}:v{revision:03d}'
        result['source_ids']['linked_ids'].append(link)
        if result['id_basis'] == 'generated':
            result['id'], result['id_basis'] = link, 'associated'
    elif result['id_basis'] == 'generated':
        result['id'] = _digest('generated:history_version', [
            result['software'], result['product_version'], name,
            parent.get('directory'), result['source_path'], revision])
    result['raw'] = dict(session=parent, row=copied)
    return result
