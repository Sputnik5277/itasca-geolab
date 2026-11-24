"""Backward-compatible shim for Block 1 knowledge.doc_loader."""
from __future__ import annotations

from .knowledge import doc_loader as _impl
from .knowledge.doc_loader import *  # noqa: F403

__all__ = list(_impl.__all__)
_KIND_SPECS = _impl._KIND_SPECS
_KindSpec = _impl._KindSpec
_reference_categories = _impl._reference_categories
_plot_category = _impl._plot_category
_categories_for = _impl._categories_for
_category_for = _impl._category_for
_parse_key = _impl._parse_key
_category_word = _impl._category_word
_key_to_path = _impl._key_to_path
_path_to_key = _impl._path_to_key
_decode_once = _impl._decode_once
_safe_key = _impl._safe_key
_normalize_software = _impl._normalize_software
_resolve_version = _impl._resolve_version
_resolve_version_for = _impl._resolve_version_for
_sha256 = _impl._sha256
_source_for = _impl._source_for
_category_source = _impl._category_source
_resolve_pointer = _impl._resolve_pointer
_document_source = _impl._document_source
_canonical_json = _impl._canonical_json
_content_sha256 = _impl._content_sha256
_is_container_pointer = _impl._is_container_pointer
_body_pointer = _impl._body_pointer
_local_fish_manual = _impl._local_fish_manual
_resolve_category_body = _impl._resolve_category_body
_command_file_pointer = _impl._command_file_pointer
_command_name_candidates = _impl._command_name_candidates
_command_prefix = _impl._command_prefix
_version_evidence = _impl._version_evidence
_error_of = _impl._error_of
_require_ok = _impl._require_ok
_document_payload = _impl._document_payload
_canonical = _impl._canonical
_body_echo = _impl._body_echo
_reduce = _impl._reduce
_catalog_keys = _impl._catalog_keys
_actual_category = _impl._actual_category
_availability_map = _impl._availability_map
_version_status = _impl._version_status
_docs_uri = _impl._docs_uri
_catalog_entries = _impl._catalog_entries
_python_index = _impl._python_index
_coverage_for = _impl._coverage_for
_is_supported = _impl._is_supported
_count_hashed = _impl._count_hashed
