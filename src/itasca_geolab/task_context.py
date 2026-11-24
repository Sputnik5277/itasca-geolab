"""Read-only task aggregation. No registration, persistence, or solver access.

Backend imports are lazy and patchable through ``_load_backend``. Counts refer
only to observed query rows, never to the complete libraries. Scores retain
their source namespace and are never ranked against other backends.
"""
from __future__ import annotations

import importlib
import json
import math
import re
from collections.abc import Mapping
from pathlib import PureWindowsPath

from . import adapters
from .contracts import compare_version

MAX_RESPONSE_CHARS = 6500
GROUPS = ('sources', 'materials', 'patterns', 'errors', 'code_versions')
PARTITIONS = ('match', 'unknown', 'mismatch', 'not_requested')
ALIASES = {'pfc': 'pfc', 'pfc2d': 'pfc2d', 'pfc3d': 'pfc3d',
           'flac': 'flac3d', 'flac3d': 'flac3d', '3dec': '3dec', 'udec': 'udec'}


def _load_backend(name):
    return importlib.import_module('.' + name, __package__)


def _text(value, length=120):
    return str(value)[:length]


def _facts(row):
    meta = row.get('metadata') or row.get('meta') or {}
    return {**(meta if isinstance(meta, Mapping) else {}), **row}


def _product(value):
    return ALIASES.get(str(value).strip().casefold(), 'unknown')


def _relevant(row, query):
    facts = _facts(row)
    text = ' '.join(str(facts.get(k) or '') for k in
                    ('session', 'title', 'name', 'label', 'notes', 'tags', 'snippet')).casefold()
    terms = re.findall(r'[^\W_]+', query.casefold(), re.UNICODE)
    terms = [t for t in terms if t not in ALIASES and not t.isnumeric()]
    return any(t in text for t in terms)


def _path_key(path):
    return str(PureWindowsPath(path)).casefold() if path != 'unknown' else None


def _group(record):
    kind = record['record_type'].casefold().replace('-', '_')
    if kind in {'pattern', 'sim_pattern'}:
        return 'patterns'
    if kind in {'error', 'error_record'}:
        return 'errors'
    if kind in {'history', 'history_session', 'history_version', 'code_history', 'code_version'}:
        return 'code_versions'
    if kind in {'source_code', 'code', 'engineering', 'engineer', 'case', 'project'}:
        return 'sources'
    return 'materials'


def _compact(record, origin, dimension, shared=False):
    ids = record['source_ids']
    # Only index rows and error rows supply verified entry IDs. An arbitrary
    # pattern metadata id or a generated/associated adapter id is not a reader ID.
    old_id = ids.get('entry_id')
    if old_id and record['id_basis'] == 'supplied' and origin in {'index', 'errors'}:
        ref = {'entry_id': old_id}
    elif record['source_path'] != 'unknown':
        ref = {'path': record['source_path']}
    else:
        ref = None
    actual_dimension = str(record['dimension']).casefold()
    dimension_match = ('not_requested' if dimension is None else
                       'match' if actual_dimension == dimension else
                       'unknown' if actual_dimension not in {'2d', '3d'} else 'mismatch')
    reference = bool(record['version_match'] in {'unknown', 'mismatch'}
                     or (dimension and dimension_match != 'match') or shared)
    score = record['source_score']['value']
    if not isinstance(score, (int, float)) or isinstance(score, bool) or not math.isfinite(score):
        score = None
    return dict(id=record['id'], id_basis=record['id_basis'], source=origin,
                type=record['record_type'], title=_text(record['title']),
                path=record['source_path'], software=record['software'],
                revision=record['revision'],
                is_best=record['raw'].get('row', {}).get('is_best')
                    if record['record_type'] == 'history_version' else None,
                version=record['product_version'], version_match=record['version_match'],
                version_match_reason=record['version_match_reason'],
                version_basis=_text(record['version_basis'], 60),
                confidence=_text(record['confidence'], 30),
                evidence=_text(record['evidence_status'], 70),
                source_status=record['source_status'],
                scope=record['scope'], reference_only=reference,
                dimension=actual_dimension, dimension_match=dimension_match,
                read_ref=ref, score=dict(source=origin,
                                        backend=record['source_score']['backend'], value=score),
                related_ids=list(dict.fromkeys(str(v) for v in
                    [ids.get('entry_id'), ids.get('record_id'), ids.get('id'),
                     *ids.get('aliases', []), *ids.get('linked_ids', [])] if v)))


def _fit(result):
    def size():
        # Default json.dumps spacing/ASCII escaping is intentionally budgeted;
        # upstream wrappers need not use our compact serialization settings.
        return len(json.dumps(result, allow_nan=False))

    if size() <= MAX_RESPONSE_CHARS:
        return result
    result['response_limited'] = True
    # Drop whole rows, never shorten paths, IDs, or version evidence.
    while size() > MAX_RESPONSE_CHARS:
        buckets = [result['groups'][g][p] for g in GROUPS for p in PARTITIONS
                   if result['groups'][g][p]]
        if not buckets:
            break
        max(buckets, key=lambda rows: (len(rows), len(json.dumps(rows[-1])))).pop()
        for group in result['groups'].values():
            group['returned_count'] = sum(len(group[p]) for p in PARTITIONS)
    while size() > MAX_RESPONSE_CHARS and result.get('overlay_900_hits'):
        result['overlay_900_hits'].pop()
        result['response_limited'] = True
    while size() > MAX_RESPONSE_CHARS and result['warnings']:
        result['warnings'].pop()
        result['warnings_limited'] = True
    return result


def task_context(query, software=None, product_version=None, dimension=None,
                 limit=2, include_udec=False, backend='auto'):
    """Return compact JSON dict; invalid requests raise ValueError before I/O.

    ``limit`` caps each group's version partition. Discovery and exact-version
    queries are bounded samples, not exhaustive searches. Pattern keyword
    matching uses the original query; index retains its existing BM25 expansion.
    """
    if not isinstance(query, str) or not query.strip():
        raise ValueError('query must be a nonempty string')
    if software is not None and (not isinstance(software, str) or
                                software.strip().casefold() not in ALIASES):
        raise ValueError('software must be pfc/pfc2d/pfc3d/flac/flac3d/3dec/udec')
    wanted = _product(software) if software is not None else None
    compare_version('unknown', product_version)
    if dimension not in (None, '2d', '3d'):
        raise ValueError('dimension must be 2d or 3d')
    if type(limit) is not int or not 1 <= limit <= 3:
        raise ValueError('limit must be an integer in 1..3')
    if backend not in {'auto', 'bm25', 'weighted'}:
        raise ValueError('backend must be auto/bm25/weighted')
    if type(include_udec) is not bool:
        raise ValueError('include_udec must be boolean')
    if wanted == 'udec' and not include_udec:
        raise ValueError('software=udec is excluded unless include_udec=true')

    result = dict(status='ok', partial=False, response_limited=False,
                  groups={g: {**{p: [] for p in PARTITIONS}, 'observed_count': 0,
                              'returned_count': 0} for g in GROUPS},
                  summary={}, warnings=[], next_actions=[],
                  count_scope='observed_query_rows_only')
    warnings = result['warnings']
    warnings.append('Bounded discovery; no full-library completeness claim. '
                    'Patterns use original query only; index keeps existing BM25 expansion.')
    if wanted == 'pfc2d':
        warnings.append('routing: pfc2d also queries shared pfc3d patterns; '
                        'shared results are reference_only, not validated 2d matches.')
    seen = {g: [] for g in GROUPS}

    def warn(source, context, exc):
        result['partial'] = True
        warnings.append(f'{source}/{context}: {type(exc).__name__}: {_text(exc, 170)}')
        result['summary'][source]['failures'] += 1

    def accept(row, source, adapter, session=None, shared=False):
        result['summary'][source]['observed_count'] += 1
        try:
            if not isinstance(row, Mapping):
                raise TypeError('row must be a mapping')
            facts = _facts(row)
            product = _product(facts.get('software', facts.get('product')))
            if product == 'udec' and not include_udec:
                return
            if wanted and product != 'unknown':
                allowed = {wanted}
                if wanted == 'pfc':
                    allowed |= {'pfc2d', 'pfc3d'}
                if shared:
                    allowed.add('pfc3d')
                if product not in allowed:
                    return
            record = (adapter(session, row, product_version) if session is not None
                      else adapter(row, product_version))
            if _group(record) == 'code_versions' and source == 'index' and not _relevant(row, query):
                return
            item = _compact(record, source, dimension, shared)
            if wanted and record['software'] == 'unknown':
                item['reference_only'] = True
            group = _group(record)
            result['groups'][group]['observed_count'] += 1
            key = _path_key(item['path'])
            for previous in seen[group]:
                previous_key = _path_key(previous['path'])
                # A shared legacy name/key cannot collapse original and revised
                # files. Prefer concrete path identity whenever both are known.
                same = (key == previous_key if key and previous_key else
                        item['id_basis'] == previous['id_basis'] == 'supplied'
                        and item['id'] == previous['id'])
                same_context = all(previous[k] == item[k] for k in
                                   ('software', 'version', 'scope', 'evidence', 'source_status',
                                    'dimension', 'reference_only'))
                if same and same_context:
                    previous['related_ids'] = list(dict.fromkeys(
                        previous['related_ids'] + [item['id']] + item['related_ids']))
                    return
            seen[group].append(item)
        except Exception as exc:
            warn(source, 'row', exc)

    def call(source, label, callback, field=None, adapter=None, shared=False):
        summary = result['summary'][source]
        summary['calls'] += 1
        try:
            response = callback()
            if field is None:
                return response
            if not isinstance(response, Mapping):
                raise TypeError('expected query envelope')
            if response.get('status') == 'failed' or response.get('error_code') or response.get('error'):
                raise ValueError(_text(response.get('message') or response.get('error') or response.get('error_code')))
            rows = response.get(field)
            if not isinstance(rows, list):
                raise TypeError(f'expected {field} list')
            summary['successes'] += 1
            for row in rows:
                accept(row, source, adapter, shared=shared)
        except Exception as exc:
            warn(source, label, exc)
        return None

    for source in ('index', 'patterns', 'errors', 'code_history'):
        result['summary'][source] = dict(status='pending', calls=0, successes=0,
                                         failures=0, observed_count=0)
        try:
            module = _load_backend(source)
        except Exception as exc:
            warn(source, 'load', exc)
            continue
        if source == 'code_history':
            sessions = call(source, 'list_sessions', module.list_sessions)
            if sessions is None:
                continue
            if not isinstance(sessions, list):
                warn(source, 'list_sessions', TypeError('expected session list'))
                continue
            result['summary'][source]['successes'] += 1
            for session in sessions:
                try:
                    if not isinstance(session, Mapping):
                        raise TypeError('session must be a mapping')
                    facts = _facts(session)
                    product = _product(facts.get('software'))
                    if product == 'udec' and not include_udec:
                        continue
                    if wanted and product not in ({'pfc', 'pfc2d', 'pfc3d'} if wanted == 'pfc' else {wanted}):
                        continue
                    history = call(source, _text(session.get('session')),
                                   lambda s=session: module.get_history(s['session'], software=product))
                    if history is None:
                        continue
                    if not isinstance(history, Mapping) or not isinstance(history.get('versions'), list):
                        raise TypeError('expected history with versions list')
                    result['summary'][source]['successes'] += 1
                    session_match = _relevant(session, query) or _relevant(history, query)
                    for version in history['versions']:
                        if not isinstance(version, Mapping):
                            warn(source, 'version', TypeError('version must be a mapping'))
                            continue
                        if not session_match and not _relevant(version, query):
                            continue
                        row = dict(version)
                        file = row.get('file')
                        if file and history.get('directory'):
                            row['path'] = str(PureWindowsPath(history['directory']) / file)
                            row.pop('file', None)
                        accept(row, source, adapters.adapt_history_version, session=history)
                except Exception as exc:
                    warn(source, 'session', exc)
            continue
        versions = [product_version, None] if product_version is not None else [None]
        products = [wanted]
        if source == 'patterns' and wanted == 'pfc2d':
            products.append('pfc3d')
        # Generic pfc is a family filter only in index, not in legacy libraries.
        if source != 'index' and wanted == 'pfc':
            products = ['pfc', 'pfc2d', 'pfc3d']
        for product in products:
            for version in versions:
                kwargs = dict(query=query, software=product, product_version=version, limit=50)
                if source == 'index':
                    kwargs.update(backend=backend, include_udec=include_udec,
                                  include_unknown_version=True)
                    function, field, adapter = module.search, 'entries', adapters.adapt_search_result
                elif source == 'patterns':
                    function, field, adapter = module.query_pattern, 'results', adapters.adapt_pattern_result
                else:
                    function, field, adapter = module.search_errors, 'results', adapters.adapt_error_result
                call(source, f'{product or "all"}/{version or "discovery"}',
                     lambda f=function, k=kwargs: f(**k), field, adapter,
                     shared=source == 'patterns' and wanted == 'pfc2d' and product == 'pfc3d')

    for summary in result['summary'].values():
        summary['status'] = ('partial' if summary['successes'] else 'failed') if summary['failures'] else 'ok'
    if all(s['status'] == 'failed' for s in result['summary'].values()):
        result['status'] = 'failed'
    elif result['partial']:
        result['status'] = 'partial'
    for name, items in seen.items():
        group = result['groups'][name]
        for partition in PARTITIONS:
            candidates = [r for r in items if r['version_match'] == partition]
            group[partition] = candidates[:limit]
            if len(candidates) > limit:
                result['response_limited'] = True
        group['returned_count'] = sum(len(group[p]) for p in PARTITIONS)
    if not any(seen.values()):
        result['next_actions'] = ['补充主题相关资料或检索词；另行调研对应产品版本的官方文档。']
        if result['status'] == 'ok':
            result['status'] = 'empty'
    try:
        from .knowledge.doc900_overlay import search_overlay as _search_overlay
        raw_ov = _search_overlay(query, limit=min(max(limit * 2, 3), 6), max_files_per_domain=40)
        result['overlay_900_hits'] = [
            {
                'domain': h.get('domain'),
                'title': h.get('title'),
                'path': h.get('path'),
                'score': h.get('score'),
                'snippet': _text(h.get('snippet') or '', 140),
                'evidence_status': h.get('evidence_status', 'documented_local_900'),
            }
            for h in raw_ov[:6]
        ]
    except Exception as exc:
        result['overlay_900_hits'] = []
        warnings.append(f'overlay_900/search: {type(exc).__name__}: {_text(exc, 120)}')
    try:
        from .knowledge.fts_store import stats as _fts_stats
        result['fts5_count'] = int(_fts_stats().get('count', 0))
    except Exception as exc:
        result['fts5_count'] = 0
        warnings.append(f'fts5/stats: {type(exc).__name__}: {_text(exc, 120)}')
    return _fit(result)
