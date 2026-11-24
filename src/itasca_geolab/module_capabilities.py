"""Descriptor-backed monitor discovery and read-only, allowlisted providers.

Catalog declarations are not runtime availability. Snapshot values never acquire
invented histories; a missing symbol/object is returned as structured evidence.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path


# Semantic adapters bind official output symbols, never user-supplied code.
OUTPUTS = {
    "axial_stress_wall": ("axial_stress", "wall", "axial", "tension_positive"),
    "axial_strain_wall": ("axial_strain", "wall", "axial", "tension_positive"),
    "crack_num": ("bond_break_count", "bond_break", "scalar", "not_applicable"),
    "peak_stress": ("peak_stress", "wall", "axial", "compression_positive"),
    "axial_strain_gage": ("gage_strain", "gage_balls", "axial", "tension_positive"),
    "measure.stress": ("measurement_stress_tensor", "measure", "tensor", "tension_positive"),
}
SOURCE_ADAPTERS = Path(__file__).with_name("module_capability_sources.json")


class CapabilityError(ValueError):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code, self.details = code, details


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def discover(*, plan=None, case_id=None, dimension=None, modules_root=None):
    from .module_manifest import MODULES

    root = Path(modules_root or MODULES)
    if case_id and not re.fullmatch(r"[a-z0-9_-]+", case_id):
        raise CapabilityError("unknown_family", "Invalid family identifier")
    if dimension and dimension not in {"2d", "3d"}:
        raise CapabilityError("unsupported_dimension", "Dimension must be 2d or 3d")
    paths = [root / case_id / "modules.json"] if case_id else sorted(root.glob("*/modules.json"))
    families, capabilities = [], []
    for path in paths:
        if not path.is_file():
            continue  # A family may be declared by reviewed source adapters below.
        document = _read(path)
        family = document["case"]["id"]
        for dim, entry in document["entries"].items():
            if dimension and dim != dimension:
                continue
            cards = entry.get("monitors", {})
            families.append({"case_id": family, "dimension": dim, "product": entry["product"],
                             "descriptor": str(path), "monitor_cards": len(cards),
                             "availability": "declared" if cards else "no_monitor_descriptors"})
            matching = bool(plan and plan["selection"]["case_id"] == family and plan["selection"]["dimension"] == dim)
            for card_key, card in cards.items():
                pointer = "/entries/" + dim + "/monitors/" + card_key
                for output, symbol in card.get("outputs", {}).items():
                    alias, obj, component, sign = OUTPUTS.get(symbol, (card_key + "_" + output, "official_monitor", "scalar", "not_applicable"))
                    binding = next((v for v in plan.get("monitor_bindings", {}).values()
                                    if v.get("source_details", {}).get("fish") == symbol), None) if matching else None
                    binding_mismatch = bool(binding and (binding.get("stage") != plan["stage_id"]
                        or binding["source_details"].get("pointer") != pointer
                        or Path(binding["source_details"].get("descriptor", "")).resolve() != path.resolve()
                        or Path(binding["source_details"].get("file", "")).name != card.get("source_file")))
                    if binding and plan.get("adapter") == "rocktesting3d":
                        obj, component, sign = binding["object"], binding["component"], binding["sign"]
                    unit = card.get("units", {}).get(output, card.get("units", {}).get(symbol))
                    unit = {"dimensionless": "1"}.get(unit, unit)
                    provider = {"kind": "history", "name": binding["history_name"]} if binding else {"kind": "fish_scalar", "name": symbol}
                    status = "probe_required" if matching else "not_applicable"
                    reason = "Read-only engine observation required" if matching else "No matching checkpoint selected"
                    if symbol == "measure.stress" or symbol not in OUTPUTS:
                        provider = {"kind": "unsupported"}
                        status, reason = "provider_unimplemented", "Declared output requires a reviewed scalar/component provider"
                    if symbol == "peak_stress" and matching and plan.get("completion_policy") == "fixed_cycles":
                        status, reason = "not_tracked", "Official peak_stress is updated by loadhalt_wall; finite-cycle adapter does not call that halt function"
                    if matching and not binding and symbol in {"axial_stress_wall", "axial_strain_wall"}:
                        status, reason = "history_not_registered", "No source- and stage-bound history; stored FISH function value is not a fresh observation"
                    if matching and symbol == "axial_strain_gage":
                        status, reason = "not_applicable", "This wall UCS stage did not initialize the official gage observation system"
                    if binding_mismatch:
                        status, reason = "binding_source_mismatch", "Existing history symbol belongs to a different descriptor/card/file/stage"
                    capabilities.append({"id": alias, "case_id": family, "dimension": dim, "product": entry["product"],
                        "card": card_key, "output": output, "official_symbol": symbol,
                        "unit": unit, "sign": sign, "object": obj, "component": component,
                        "object_definition": card.get("object"), "definition": card.get("quantity"),
                        "stage": plan["stage_id"] if matching else None,
                        "sampling_kind": "history" if binding else "snapshot", "provider": provider,
                        "source": {"descriptor": str(path), "pointer": pointer + "/outputs/" + output,
                                   "file": card.get("source_file"), "references": card.get("sources", []),
                                   "physical_lines": card.get("physical_lines", [])},
                        "availability": {"status": status, "reason": reason}})
                    if binding and matching and plan.get("adapter") == "rocktesting3d":
                        # Preserve the same exact source/reference contract in
                        # checkpoint, catalog, observe artifact and Plot binding.
                        capabilities[-1]["source"] = dict(binding["source_details"])
    for index, declaration in enumerate(_read(SOURCE_ADAPTERS)["candidates"]):
        family = declaration["family"]
        if (case_id and family != case_id) or (dimension and dimension != "2d"):
            continue
        matching = bool(plan and plan["selection"]["case_id"] == family and plan["selection"]["dimension"] == "2d")
        stage_matches = bool(matching and plan["product"] == "pfc2d"
            and plan["stage_id"] == plan["selection"]["material"] + "_" + plan["selection"]["test"]
            and ".".join((plan["product"], plan["selection"]["material"], plan["selection"]["test"], "loading")) in declaration["stage"])
        # Only reviewed getters are executable; the catalog can still expose
        # other families' source-backed candidates without claiming support.
        spec = declaration["provider"]
        provider = {"kind": "unsupported"}
        if spec["id"] == "wall_getter":
            params = spec["parameters"]
            if params.get("getter") in {"disp_y", "force_contact_y"} and params.get("wall_id") in {1, 2}:
                provider = {"kind": "wall_getter", **params}
        status = "not_applicable" if not stage_matches else "probe_required" if provider["kind"] != "unsupported" else "provider_unimplemented"
        capabilities.append({"id": declaration["id"], "case_id": family, "dimension": "2d", "product": "pfc2d",
            "object": declaration["object"]["family"], "component": declaration["component"],
            "unit": declaration["unit"], "sign": declaration["sign"],
            "definition": declaration["official_source"], "stage": plan["stage_id"] if matching else None,
            "applicable_stages": declaration["stage"], "sampling_kind": "snapshot",
            "provider": provider, "source": {"descriptor": str(SOURCE_ADAPTERS), "pointer": "/candidates/" + str(index),
                "official_source": declaration["official_source"], "review": _read(SOURCE_ADAPTERS)["source_review_reference"]},
            "availability": {"status": status, "reason": "Snapshot only; source-reviewed provider must be observed in a matching stage"}})
        if not any(f["case_id"] == family and f["dimension"] == "2d" for f in families):
            families.append({"case_id": family, "dimension": "2d", "product": "pfc2d", "descriptor": str(SOURCE_ADAPTERS),
                             "availability": "source_reviewed_candidates"})
    if case_id in (None, "granular") and dimension in (None, "2d"):
        from . import granular_adapter
        capabilities.extend(granular_adapter.catalog(plan))
    if case_id in (None, "softbonded") and dimension in (None, "3d"):
        from . import softbonded_adapter
        capabilities.extend(softbonded_adapter.catalog(plan))
        families.append({"case_id": "softbonded", "dimension": "3d", "product": "pfc3d",
                         "descriptor": str(softbonded_adapter.SOURCES), "availability": "source_reviewed_candidates"})
    if case_id and not families:
        raise CapabilityError("unknown_family", "No descriptor or reviewed source adapter declares this family", case_id=case_id)
    if case_id in (None, "rocktesting") and dimension in (None, "3d"):
        from .pb_event_provider import catalog as pb_catalog
        capabilities.extend(pb_catalog(plan))
    capabilities = list({(cap["case_id"], cap["dimension"], cap["id"]): cap for cap in capabilities}.values())
    return {"schema_version": 1, "families": families, "capabilities": capabilities,
            "availability_semantics": "declaration is not measured availability; snapshot is not a recorded time series"}


def select(plan, ids):
    catalog = discover(plan=plan)
    available = {}
    for cap in catalog["capabilities"]:
        if cap["id"] not in available or (cap["case_id"] == plan["selection"]["case_id"]
                and cap["dimension"] == plan["selection"]["dimension"]):
            available[cap["id"]] = cap
    selected = {}
    for key in ids:
        if key not in available:
            raise CapabilityError("quantity_not_registered", "Quantity is not declared in the selected family", quantity=key)
        cap = available[key]
        if cap["availability"]["status"] != "probe_required":
            raise CapabilityError(cap["availability"]["status"], cap["availability"]["reason"], quantity=key)
        selected[key] = cap
    return selected


def observe(engine, capability):
    """Read SDK values only. Never register histories, call FISH, or move objects."""
    cap = capability
    provider = cap["provider"]
    before = int(engine.cycle())
    try:
        if cap["availability"]["status"] != "probe_required":
            raise CapabilityError(cap["availability"]["status"], cap["availability"]["reason"])
        kind = provider["kind"]
        if kind == "history":
            raw = engine.history.get(provider["name"])
            if len(raw) > 50000:
                raise CapabilityError("history_budget_exceeded", "History exceeds the bounded observation budget")
            rows = [[float(row[0]), float(row[1])] for row in raw if len(row) == 2]
            if len(rows) != len(raw) or not rows:
                raise CapabilityError("history_unregistered_or_empty", "History is absent, empty, or malformed")
            if any(rows[i][0] <= rows[i-1][0] for i in range(1, len(rows))):
                raise CapabilityError("invalid_history", "History sample steps must increase")
            value = rows[-1][1]
        elif kind == "wall_getter":
            wall = engine.wall.find(provider["wall_id"])
            if wall is None:
                raise CapabilityError("missing_object", "Required platen wall is absent")
            if provider["getter"] not in {"disp_y", "force_contact_y"} or provider["wall_id"] not in {1, 2}:
                raise CapabilityError("unsupported_provider", "Getter is not allowlisted")
            value = float(getattr(wall, provider["getter"])())
            rows = [[float(before), value]]
        elif kind == "fish_scalar":
            value = engine.fish.get(provider["name"])
            if isinstance(value, bool) or not isinstance(value, (float, int)):
                raise CapabilityError("symbol_unregistered", "FISH symbol is not an existing numeric scalar")
            value = float(value)
            rows = [[float(before), value]]
        else:
            raise CapabilityError("provider_unimplemented", "No reviewed provider")
        if not all(math.isfinite(x) and math.isfinite(y) for x, y in rows):
            raise CapabilityError("nonfinite_observation", "Monitor contains non-finite values")
        after = int(engine.cycle())
        if before != after:
            raise CapabilityError("model_advanced", "Model cycle changed during read-only observation")
        source = json.dumps(cap["source"], ensure_ascii=False)
        binding = {"quantity": cap["id"],
                    "component": cap["component"], "object": cap["object"], "unit": cap["unit"], "sign": cap["sign"],
                    "stage": cap["stage"], "source": source, "source_details": cap["source"],
                    "sampling_kind": cap["sampling_kind"]}
        if kind == "history":
            binding.update(history_name=provider["name"], samples=rows, registered=True)
        else:
            binding.update(value=value, cycle=before)
        return {"ok": True, "quantity": cap["id"], "sampling_kind": cap["sampling_kind"],
                "cycle": before, "value_cycle": rows[-1][0] if kind == "history" else before,
                "value": value, "binding": binding}
    except Exception as exc:
        return {"ok": False, "quantity": cap["id"], "sampling_kind": cap["sampling_kind"],
                "availability": {"status": getattr(exc, "code", "observation_unavailable"), "reason": str(exc)},
                "cycle": before}
