"""M4 Three-Hook Non-Intrusive Pluggable Probes (@hook:pre_load / during_step / post_stop) & C1 Guards."""
from __future__ import annotations

import re
from typing import Any, Sequence

from .hook_probe_registry import (
    CANONICAL_PROBE_IDS,
    CRACK_INDEX_ALIGNMENT,
    PROBE_REGISTRY,
    HookProbeSpec,
    ProbeGuardError,
)

_FORBIDDEN_DURING_STEP_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "M4_HOTLOOP_FRAGMENT_COMPUTE",
        re.compile(r"\bfragment\s+compute\b", re.IGNORECASE),
        "`fragment compute` is strictly forbidden inside `@hook:during_step` (O(N) graph rebuild); move to `@hook:post_stop`.",
    ),
    (
        "M4_HOTLOOP_PYTHON_OBJECT_LIST",
        re.compile(r"\blist\s*\(\s*(?:it|itasca)\s*\.\s*(?:ball|contact|wall|zone|gridpoint)\s*\.\s*list\s*\(", re.IGNORECASE),
        "Python `list(itasca.*.list())` allocation is forbidden inside `@hook:during_step`; use `@hook:post_stop` array APIs.",
    ),
)


def get_probe(probe_id: str, engine: str, *, custom_probes: Sequence[HookProbeSpec] = ()) -> HookProbeSpec:
    eng = (engine or "").strip().lower()
    for cp in custom_probes:
        if cp.probe_id == probe_id and cp.engine == eng:
            return cp
    key = (probe_id, eng)
    if key not in PROBE_REGISTRY:
        raise ProbeGuardError(f"Unknown M4 probe {probe_id!r} for engine {eng!r}")
    return PROBE_REGISTRY[key]


def list_hook_probes() -> list[dict[str, Any]]:
    return [PROBE_REGISTRY[k].to_catalog_summary() for k in sorted(PROBE_REGISTRY)]


def _extract_declared_history_ids(lines: Sequence[str]) -> set[int]:
    ids: set[int] = set()
    for ln in lines:
        s = ln.split(";", 1)[0]
        for m in re.finditer(r"\bhistory\s+(?:id\s+(\d+)|name\s+['\"]?(\d+)['\"]?)\b", s, re.IGNORECASE):
            ids.add(int(m.group(1) or m.group(2)))
    return ids


def guard_and_prepare_probes(
    probes: Sequence[HookProbeSpec],
    base_script: str,
    *,
    engine: str,
) -> dict[str, Any]:
    """C1 compile-time guard: auto-inject missing required_engine_flags and hard-reject slow/colliding probes."""
    base_low = base_script.lower()
    errors: list[str] = []
    auto_injected_flags: list[str] = []
    used_hids: dict[int, str] = {}
    used_files: dict[str, str] = {}

    for pr in probes:
        if pr.engine != engine:
            errors.append(f"{pr.probe_id}:ENGINE_MISMATCH({pr.engine}!={engine})")
        for fl in pr.required_engine_flags:
            if fl.lower() not in base_low and fl not in auto_injected_flags:
                # Check if probe itself already emits the flag in pre_load
                pre_txt = "\n".join(pr.hooks.get("pre_load") or ()).lower()
                if fl.lower() not in pre_txt:
                    auto_injected_flags.append(fl)

        if pr.history_interval is not None and not (10 <= int(pr.history_interval) <= 100):
            errors.append(f"{pr.probe_id}:HISTORY_INTERVAL_OUT_OF_RANGE({pr.history_interval}, allowed 10..100)")

        during_lines = pr.hooks.get("during_step") or ()
        if during_lines and pr.hook_cost_class == "ON_SCAN":
            errors.append(f"{pr.probe_id}:FORBIDDEN_ON_SCAN_IN_DURING_STEP")

        for hook_name, hlines in pr.hooks.items():
            for ln in hlines:
                code = ln.split(";", 1)[0]
                m_hi = re.search(r"\bhistory\s+interval\s+(\d+)\b", code, re.IGNORECASE)
                if m_hi and not (10 <= int(m_hi.group(1)) <= 100):
                    errors.append(f"{pr.probe_id}:HISTORY_INTERVAL_OUT_OF_RANGE({m_hi.group(1)}, allowed 10..100)")
                if hook_name == "during_step":
                    for code_id, pat, msg in _FORBIDDEN_DURING_STEP_PATTERNS:
                        if pat.search(code):
                            errors.append(f"{pr.probe_id}:{code_id}: {msg}")

        all_probe_lines = [ln for hlines in pr.hooks.values() for ln in hlines]
        hids = set(pr.history_ids) | _extract_declared_history_ids(all_probe_lines)
        for hid in sorted(hids):
            if hid in used_hids:
                errors.append(f"{pr.probe_id}:HISTORY_ID_COLLISION({hid} collides with {used_hids[hid]})")
            else:
                used_hids[hid] = pr.probe_id

        for fname in pr.output_files:
            fn_low = fname.strip().lower()
            if fn_low in used_files:
                errors.append(f"{pr.probe_id}:OUTPUT_FILE_COLLISION({fname} collides with {used_files[fn_low]})")
            else:
                used_files[fn_low] = pr.probe_id

    if errors:
        raise ProbeGuardError("; ".join(errors))

    return {
        "ok": True,
        "auto_injected_flags": auto_injected_flags,
        "reserved_history_ids": sorted(used_hids.keys()),
        "output_files": sorted(used_files.keys()),
    }


def resolve_probes_from_handoff(
    handoff: dict[str, Any] | None,
    *,
    engine: str,
    explicit_probe_ids: Sequence[str] = (),
    custom_probes: Sequence[HookProbeSpec] = (),
) -> dict[str, Any]:
    """Two-tier resolution: exact canonical probe_id OR quantity-capability auto-mapping from M2 handoff."""
    eng = (engine or "").strip().lower()
    all_eng_probes = [p for p in custom_probes if p.engine == eng] + [
        spec for (_, e), spec in sorted(PROBE_REGISTRY.items()) if e == eng
    ]
    by_id = {p.probe_id: p for p in all_eng_probes}

    chosen_ids: list[str] = []
    reasons: dict[str, list[str]] = {}

    def _add(pid: str, reason: str) -> None:
        if pid not in chosen_ids:
            chosen_ids.append(pid)
        reasons.setdefault(pid, []).append(reason)

    for pid in explicit_probe_ids:
        p = str(pid).strip()
        if not p:
            continue
        if p not in by_id:
            raise ProbeGuardError(f"Unknown explicit probe_id {p!r} for engine {eng!r}")
        _add(p, "explicitly_requested")

    requested_quantities: set[str] = set()
    if isinstance(handoff, dict):
        for item in handoff.get("required_monitor_probes") or []:
            if not isinstance(item, dict):
                continue
            raw_pid = str(item.get("probe_id") or "").strip()
            quants = [str(q).strip() for q in (item.get("quantities") or []) if str(q).strip()]
            requested_quantities.update(quants)
            if raw_pid in by_id:
                _add(raw_pid, f"handoff_direct_id:{raw_pid}")
                continue
            for q in quants:
                matched = next((pr.probe_id for pr in all_eng_probes if q in pr.provides_quantities), None)
                if matched:
                    _add(matched, f"handoff_quantity_map:{raw_pid or 'handoff'}->{q}")

    mounted = [by_id[pid] for pid in chosen_ids]
    avail_quants = sorted({q for pr in mounted for q in pr.provides_quantities})
    unfulfilled = sorted(q for q in requested_quantities if q not in avail_quants)

    return {
        "mounted_probes": mounted,
        "probe_ids": chosen_ids,
        "selection_reasons": reasons,
        "available_quantities": avail_quants,
        "requested_quantities": sorted(requested_quantities),
        "unfulfilled_quantities": unfulfilled,
    }


def check_m3_m4_script_guards(script_text: str, *, product: str = "") -> list[dict[str, Any]]:
    """Script-level static gate for M3/M4 invariants (called by slot_compiler and AdmissionPipeline)."""
    if not script_text:
        return []
    violations: list[dict[str, Any]] = []
    lines = script_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    low_full = "\n".join(ln.split(";", 1)[0].lower() for ln in lines)

    seen_hids: dict[int, int] = {}
    in_during_hook = False
    is_dynamic = bool(re.search(r"\bmodel\s+(?:configure\s+dynamic|dynamic\s+active\s+on)\b", low_full))

    for idx, raw_ln in enumerate(lines, 1):
        stripped = raw_ln.strip()
        if re.match(r"^;\s*\[BEGIN:M4_during_step:", stripped, re.IGNORECASE) or stripped.lower() == "@hook:during_step":
            in_during_hook = True
            continue
        if re.match(r"^;\s*\[END:M4_during_step:", stripped, re.IGNORECASE):
            in_during_hook = False
            continue

        code = raw_ln.split(";", 1)[0]
        if not code.strip():
            continue

        if in_during_hook:
            for code_id, pat, msg in _FORBIDDEN_DURING_STEP_PATTERNS:
                if pat.search(code):
                    violations.append({
                        "rule_id": code_id,
                        "severity": "CRITICAL",
                        "line": idx,
                        "message": msg,
                        "remediation": "Move heavy operation to @hook:post_stop.",
                    })

        if not is_dynamic:
            m_hi = re.search(r"\bhistory\s+interval\s+(\d+)\b", code, re.IGNORECASE)
            if m_hi and not (10 <= int(m_hi.group(1)) <= 100):
                violations.append({
                    "rule_id": "M4_QUASISTATIC_HISTORY_INTERVAL",
                    "severity": "CRITICAL",
                    "line": idx,
                    "message": f"Quasi-static history interval {m_hi.group(1)} outside [10, 100].",
                    "remediation": "Set `history interval` in [10, 100] (dynamic wave simulations exempt).",
                })

        for m_hid in re.finditer(r"\bhistory\s+(?:id\s+(\d+)|name\s+['\"]?(\d+)['\"]?)\b", code, re.IGNORECASE):
            hid = int(m_hid.group(1) or m_hid.group(2))
            if hid in seen_hids:
                violations.append({
                    "rule_id": "M4_HISTORY_ID_COLLISION",
                    "severity": "CRITICAL",
                    "line": idx,
                    "message": f"Duplicate `history id {hid}` (previously declared at line {seen_hids[hid]}).",
                    "remediation": "Assign disjoint history ID ranges per M4 probe.",
                })
            else:
                seen_hids[hid] = idx

        if re.search(r"\bhistory\b[^\n]*\benergy-", code, re.IGNORECASE) and not (
        "model energy mechanical on" in low_full
        or "zone mechanical energy active true" in low_full
        or "zone mechanical energy active on" in low_full
    ):
            violations.append({
                "rule_id": "M4_MISSING_ENERGY_SWITCH",
                "severity": "CRITICAL",
                "line": idx,
                "message": "Energy history declared without `model energy mechanical on`.",
                "remediation": "Enable `model energy mechanical on` inside `@hook:pre_load`.",
            })

        if re.match(r"^\s*(?:ball|zone)\s+delete\b", code, re.IGNORECASE) and not re.search(r"\brange\b", code, re.IGNORECASE):
            violations.append({
                "rule_id": "M3_UNSCOPED_DELETE_NO_RANGE",
                "severity": "CRITICAL",
                "line": idx,
                "message": "Unscoped `ball delete` / `zone delete` without `range` risks wiping entire specimen.",
                "remediation": "Always specify an explicit `range` (e.g. `range group '...' slot '...'`).",
            })

    return violations
