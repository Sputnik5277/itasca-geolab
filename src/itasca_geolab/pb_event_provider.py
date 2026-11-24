"""Model-aware PB event windows, shared by admitted loading lifecycles.

The Python callback receives the model-specific bond_break payload.  Counts
cover this installed window only; no DFN or old checkpoint supplies modes.
"""
from __future__ import annotations

import json
import math
import os
from numbers import Integral, Real

KEYS = ("pb_bond_break_total", "pb_bond_break_tension", "pb_bond_break_shear", "pb_bond_break_unknown")
LABELS = dict(zip(KEYS, ("本窗口断键总数", "本窗口拉伸断键数", "本窗口剪切断键数", "本窗口未分类断键数")))
CALLBACK = "_itasca_pb_event_callback"
TOKEN = "itasca_pb_event_window"
PACKET = "itasca_pb_event_closed_json"
NATIVE_KIND = "native_fish_fracture_payload_v1"
LOADING_EVENT_LIMIT = 200000
OFFICIAL = "D:/Program Files/Itasca/ItascaSoftware900/exe64/doc/common/contactmodel/linearpbond/doc/manual/cmlinearpbond.html"


def raw_value(value):
    if isinstance(value, Integral) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, Real) and not isinstance(value, (bool, int, float)):
        return float(value) if math.isfinite(value) else {"nonfinite": repr(value)}
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else {"nonfinite": repr(value)}
    return {"type": type(value).__name__, "repr": repr(value)[:160]}


def classify(model, payload):
    """Zero-based Python payload corresponds to FISH entries(1..4)."""
    if model != "linearpbond":
        return {"accepted": False, "reason": "unsupported_contact_model", "model": model}
    mode = payload[1] if len(payload) > 1 else None
    category = ("tension" if mode == 1 else "shear" if mode == 2 else "unknown") if isinstance(mode, Integral) and not isinstance(mode, bool) else "unknown"
    fields = {}
    for index, name in ((2, "failure_strength_pa"), (3, "bond_strain_energy_j")):
        value = payload[index] if len(payload) > index else None
        valid = isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value) and value >= 0
        fields[name] = {"raw": raw_value(value), "status": "available" if valid else "missing_or_invalid"}
    return {"accepted": True, "model": model, "mode_raw": raw_value(mode), "category": category,
            "payload_length": len(payload), **fields}


class Window:
    """One in-memory active collector; closed JSON/counters persist in SAV.

    Reinstallation is rejected. Existing tokens, including tokens restored
    from a SAV, cannot authorize a resumed window.
    """
    def __init__(self, engine, identity, *, event_budget=16):
        self.engine, self.identity = engine, dict(identity)
        if type(event_budget) is not int or not 1 <= event_budget <= LOADING_EVENT_LIMIT:
            raise ValueError("Invalid explicit PB event budget")
        self.event_budget = event_budget
        self.events, self.rejected = [], []
        self.counts = dict.fromkeys(KEYS, 0)
        self.active = False
        self.installed = False
        self.invalidated_reason = None

    def install(self):
        import __main__
        if self.installed:
            raise ValueError("Window already installed; reinstallation/resume is not supported")
        try:
            existing = self.engine.fish.get(TOKEN)
        except ValueError as exc:
            if "variable not found" not in str(exc).lower():
                raise
            existing = None
        if existing not in (None, 0, ""):
            raise ValueError("Existing/restored window cannot be overwritten or resumed")
        self.start_cycle = int(self.engine.cycle())
        self.last_cycle = self.start_cycle
        self.installed = True
        try:
            self.engine.command("[global " + TOKEN + " = '" + self.identity["window_id"] + "']\n[global " + PACKET + " = '']\n" +
                                "\n".join("[global " + key + " = 0]" for key in KEYS))
            setattr(__main__, CALLBACK, self.capture)
            self.engine.set_callback(CALLBACK, "bond_break")
        except BaseException:
            self.invalidated_reason = "PB callback installation failed"
            try:
                self.engine.remove_callback(CALLBACK, "bond_break")
            except Exception:
                pass  # A failed registration may leave nothing to remove.
            self.failure_packet = self.snapshot("installation_failed")
            try:
                self.engine.fish.set(PACKET, json.dumps(self.failure_packet, ensure_ascii=False, allow_nan=False, sort_keys=True))
            except Exception:
                pass  # The caller persists failure_packet even if FISH initialization failed.
            raise
        self.active = True
        return self

    def check_continuity(self):
        cycle = int(self.engine.cycle())
        observed = {key: self.engine.fish.get(key) for key in KEYS}
        if (self.invalidated_reason or self.engine.fish.get(TOKEN) != self.identity["window_id"]
                or observed != self.counts or cycle < self.last_cycle):
            self.invalidated_reason = "Event window continuity changed (token/counters/cycle); restore/resume is unsupported"
            raise ValueError(self.invalidated_reason)
        self.last_cycle = cycle

    def capture(self, *args):
        if not self.active:
            return
        self.check_continuity()
        payload = list(args[0]) if len(args) == 1 and hasattr(args[0], "__iter__") else list(args)
        contact = payload[0] if payload else None
        try:
            model = contact.model()
            contact_id = int(contact.id())
        except Exception as exc:
            if len(self.rejected) >= self.event_budget:
                raise ValueError("Rejected event diagnostic budget exceeded") from exc
            self.rejected.append({"cycle": int(self.engine.cycle()), "reason": "contact_model_unavailable", "error": str(exc)[:160]})
            return
        record = dict(classify(model, payload), cycle=int(self.engine.cycle()), contact_id=contact_id)
        if model == "linearpbond":
            try:
                record["pb_state_at_callback"] = raw_value(contact.prop("pb_state"))
            except Exception as exc:
                record["pb_state_at_callback"] = {"unavailable": str(exc)[:160]}
        if not record["accepted"]:
            if len(self.rejected) >= self.event_budget:
                raise ValueError("Rejected event diagnostic budget exceeded")
            self.rejected.append(record)
            return
        if len(self.events) >= self.event_budget:
            self.invalidated_reason = "PB event window budget exceeded"
            raise ValueError(self.invalidated_reason)
        self.events.append(record)
        self.counts[KEYS[0]] += 1
        self.counts["pb_bond_break_" + record["category"]] += 1
        for key, value in self.counts.items():
            self.engine.fish.set(key, value)

    def close(self, reason):
        if not self.active:
            raise ValueError("Window already closed or was never installed")
        try:
            self.check_continuity()
        except ValueError:
            pass  # Close and persist an explicitly invalidated window, never valid zero.
        self.engine.remove_callback(CALLBACK, "bond_break")
        self.active = False
        packet = self.snapshot(reason)
        self.engine.fish.set(PACKET, json.dumps(packet, ensure_ascii=False, allow_nan=False, sort_keys=True))
        return packet

    def snapshot(self, reason):
        return {"schema_version": 1, **self.identity, "engine_pid": os.getpid(), "model": "linearpbond",
                  "start_cycle": self.start_cycle, "end_cycle": int(self.engine.cycle()), "state": "invalidated" if self.invalidated_reason else "closed",
                  "continuity_error": self.invalidated_reason,
                  "close_reason": reason, "pre_window_history": "unavailable", "counts": self.counts,
                  "events": self.events, "rejected_events": self.rejected, "event_budget": self.event_budget,
                  "callback_payload": "entries(2)=mode; entries(3)=strength; entries(4)=energy", "official_source": OFFICIAL}


def read_closed(engine, plan):
    window = plan.get("event_window")
    if not window:
        raise ValueError("historical_events_unavailable: this plan never collected a PB window")
    if engine.fish.get(TOKEN) != window["window_id"]:
        raise ValueError("event_window_identity_mismatch")
    raw = engine.fish.get(PACKET)
    if not isinstance(raw, str) or not raw:
        raise ValueError("event_window_not_closed_or_missing")
    packet = json.loads(raw)
    if plan.get("collector_kind") == NATIVE_KIND:
        if packet.get("collector_kind") != NATIVE_KIND or "events" in packet:
            raise ValueError("native_event_packet_storage_mismatch")
        packet["events"] = native_events(engine, plan, packet)
        packet["rejected_events"] = []
    if (any(packet.get(k) != v for k, v in window.items()) or packet.get("state") != "closed"
            or packet.get("end_cycle") != int(engine.cycle()) or packet.get("engine_pid") != os.getpid()
            or packet.get("model") != "linearpbond"):
        raise ValueError("event_window_identity_mismatch")
    counts = {key: engine.fish.get(key) for key in KEYS}
    recomputed = dict.fromkeys(KEYS, 0)
    events = packet.get("events")
    budget = plan.get("event_budget", 16)
    if (type(budget) is not int or not 1 <= budget <= LOADING_EVENT_LIMIT
            or packet.get("event_budget") != budget or not isinstance(events, list) or len(events) > budget):
        raise ValueError("event_window_event_budget_mismatch")
    for event in events:
        mode = event.get("mode_raw")
        category = ("tension" if mode == 1 else "shear" if mode == 2 else "unknown") if isinstance(mode, int) and not isinstance(mode, bool) else "unknown"
        if (event.get("accepted") is not True or event.get("model") != "linearpbond"
                or event.get("category") != category or not packet["start_cycle"] <= event.get("cycle", -1) <= packet["end_cycle"]
                or (not isinstance(event.get("contact_id"), int) and not (event.get("payload_schema") == 2 and event.get("contact_id") is None and plan.get("collector_kind") == NATIVE_KIND))):
            raise ValueError("event_window_raw_event_mismatch")
        recomputed[KEYS[0]] += 1
        recomputed["pb_bond_break_" + category] += 1
    if (counts != packet["counts"] or any(isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 or int(v) != v for v in counts.values())
            or counts[KEYS[0]] != sum(counts[k] for k in KEYS[1:])
            or recomputed != counts):
        raise ValueError("event_window_counter_mismatch")
    return packet


def bindings(plan):
    return {key: {"history_name": "pb_window_" + str(i + 1), "quantity": key, "component": "scalar",
            "object": "bond_break_window", "unit": "count", "sign": "not_applicable", "stage": plan["stage_id"],
            "sampling_kind": "history", "source": OFFICIAL + "#callback-events",
            "source_details": {"descriptor": __file__, "official_source": OFFICIAL, "event_window": dict(plan["event_window"]),
                               "pre_window_history": "unavailable", "fish": key, "callback_schema": 1}}
            for i, key in enumerate(KEYS)}


def catalog(plan):
    selected = bool(plan and plan.get("selection", {}).get("case_id") == "rocktesting")
    registered = selected and bool(plan.get("event_window"))
    entries = []
    for key in KEYS:
        binding = plan["monitor_bindings"][key] if registered else None
        entries.append({"id": key, "case_id": "rocktesting", "dimension": "3d", "product": "pfc3d",
            "object": "bond_break_window", "component": "scalar", "unit": "count", "sign": "not_applicable",
            "definition": LABELS[key] + "；窗口前事件分类不可用", "stage": plan["stage_id"] if selected else None,
            "sampling_kind": "history", "provider": {"kind": "history", "name": binding["history_name"]} if binding else {"kind": "unsupported"},
            "source": binding["source_details"] if binding else {"descriptor": __file__, "official_source": OFFICIAL},
            "availability": {"status": "probe_required" if registered else "historical_events_unavailable",
                             "reason": "Source-bound installed PB window; observe must verify the closed window" if registered else "No PB mode window was recorded; old DFN labels cannot reconstruct it"}})
    return entries


NATIVE_FIELDS = ("window", "schema", "index", "cycle", "contact_id", "payload_length", "mode_type",
                 "mode_present", "mode_raw", "strength_present", "strength_raw", "energy_present", "energy_raw", "state", "model")


def native_events(engine, plan, packet):
    """Recover contemporaneous callback fields, never infer events from DFN labels."""
    events = []
    for fracture in engine.dfn.fracture.list():
        props = fracture.props()
        schema_marker = props.get("itasca_pb_schema")
        window_marker = props.get("itasca_pb_window")
        boundary = plan.get("four_event_boundary") or packet.get("four_event_boundary")
        four_range = (boundary and boundary.get("window_id") == plan["event_window"]["window_id"]
                      and int(fracture.id()) > boundary["previous_max_fracture_id"])
        legacy = (type(schema_marker) is int and schema_marker == 1
                  and window_marker == plan["event_window"]["window_id"])
        # New fractures can inherit nonzero old property values, including a
        # seemingly valid schema/window. Certified creation range takes priority.
        if four_range or not legacy:
            if not four_range:
                raise ValueError("native_event_payload_identity_mismatch")
            boundary = plan.get("four_event_boundary") or packet.get("four_event_boundary")
            required = ("mode_raw", "failure_strength", "bond_energy", "step")
            if (not boundary or boundary.get("window_id") != plan["event_window"]["window_id"]
                    or any(key not in props for key in required)
                    or int(fracture.id()) <= boundary["previous_max_fracture_id"]):
                raise ValueError("four_event_identity_or_fields_missing")
            step = props["step"]
            if (isinstance(step, bool) or not isinstance(step, (int,float)) or not math.isfinite(step)
                    or int(step) != step or not boundary["cycle"] <= step <= packet["end_cycle"]):
                raise ValueError("four_event_cycle_outside_continuation")
            record = classify("linearpbond", [None,props["mode_raw"],props["failure_strength"],props["bond_energy"]])
            record.update(payload_schema=2, payload_length=None, event_index=None, cycle=int(step),
                contact_id=None, pb_state_at_callback=None, native_mode_type=None, fracture_id=int(fracture.id()),
                unavailable_fields=["contact_id","payload_length","event_index","native_mode_type","pb_state_at_callback","per_event_window_id"],
                window_identity_basis="global_window_and_certified_continuation_range_and_payload_prefix")
            events.append(record)
            if len(events) > plan["event_budget"]: raise ValueError("native_event_budget_exceeded")
            continue
        if any("itasca_pb_" + field not in props for field in NATIVE_FIELDS):
            raise ValueError("native_event_payload_missing")
        values = {field: props["itasca_pb_" + field] for field in NATIVE_FIELDS}
        for alias, field in (("mode_raw", "mode_raw"), ("failure_strength", "strength_raw"),
                             ("bond_energy", "energy_raw"), ("step", "cycle")):
            if (alias not in props or type(props[alias]) is not type(values[field])
                    or raw_value(props[alias]) != raw_value(values[field])):
                raise ValueError("native_event_readable_alias_mismatch: " + alias)
        if (values["window"] != plan["event_window"]["window_id"] or type(values["schema"]) is not int or values["schema"] != 1
                or values["model"] != "linearpbond"):
            raise ValueError("native_event_payload_identity_mismatch")
        for key in ("index", "cycle", "contact_id", "payload_length", "mode_type"):
            value = values[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or int(value) != value:
                raise ValueError("native_event_integer_field_invalid: " + key)
            values[key] = int(value)
        length = values["payload_length"]
        if not 1 <= length <= 4:
            raise ValueError("native_event_payload_length_invalid")
        for field, index in (("mode", 2), ("strength", 3), ("energy", 4)):
            if values[field + "_present"] not in (True, False, 0, 1) or bool(values[field + "_present"]) != (length >= index):
                raise ValueError("native_event_payload_presence_mismatch")
        mode = values["mode_raw"] if length >= 2 else None
        if length >= 2 and values["mode_type"] == 1:
            if isinstance(mode, bool) or not isinstance(mode, (int, float)) or not math.isfinite(mode) or int(mode) != mode:
                raise ValueError("native_event_mode_type_mismatch")
            mode = int(mode)
        elif length >= 2 and values["mode_type"] == 2:
            if isinstance(mode, bool) or not isinstance(mode, (int, float)):
                raise ValueError("native_event_mode_type_mismatch")
            mode = float(mode)
        elif length >= 2 and values["mode_type"] == 3:
            if not isinstance(mode, str):
                raise ValueError("native_event_mode_type_mismatch")
        elif length >= 2 and values["mode_type"] == 9:
            if type(mode) is not bool:
                raise ValueError("native_event_mode_type_mismatch")
        elif length >= 2:
            # A native type outside the admitted scalar types is an explicit
            # unknown; a numeric-looking raw value cannot acquire INT semantics.
            mode = {"native_type": values["mode_type"], "raw": raw_value(mode)}
        # Fields were copied at the event into this new fracture. Its DFN name
        # has no role in mode interpretation or missing-value reconstruction.
        payload = [None, mode, values["strength_raw"], values["energy_raw"]][:length]
        record = classify("linearpbond", payload)
        if isinstance(mode, dict):
            record["mode_raw"] = mode
        events.append({**record, "event_index": values["index"], "cycle": values["cycle"],
            "contact_id": values["contact_id"], "pb_state_at_callback": raw_value(values["state"]),
            "native_mode_type": values["mode_type"], "fracture_id": int(fracture.id())})
        if len(events) > plan["event_budget"]:
            raise ValueError("native_event_budget_exceeded")
    events.sort(key=lambda event: (1,event["fracture_id"]) if event.get("payload_schema")==2 else (0,event["event_index"]))
    old = [event for event in events if event.get("payload_schema") != 2]
    if [event["event_index"] for event in old] != list(range(1,len(old)+1)):
        raise ValueError("native_event_index_gap_or_duplicate")
    if packet.get("event_count") != len(events):
        raise ValueError("native_event_count_mismatch")
    return events


class NativeFishWindow(Window):
    """Native FISH collects persistent per-fracture payloads; Python reads afterward."""
    def install(self):
        if self.installed:
            raise ValueError("Window already installed; native resume is unsupported")
        try:
            existing = self.engine.fish.get(TOKEN)
        except ValueError as exc:
            if "variable not found" not in str(exc).lower():
                raise
            existing = None
        if existing not in (None, 0, "") or self.engine.dfn.fracture.count() != 0:
            raise ValueError("Native PB collection requires an intact fresh baseline, never old DFNs")
        self.start_cycle = self.last_cycle = int(self.engine.cycle())
        self.four_boundary = {"window_id":self.identity["window_id"],"cycle":self.start_cycle,"previous_max_fracture_id":0,"previous_event_count":0}
        self.installed = True
        try:
            self.engine.command("[global " + TOKEN + " = '" + self.identity["window_id"] + "']\n[global " + PACKET + " = '']\n" +
                "\n".join("[global " + key + " = 0]" for key in KEYS) +
                "\n[global pb_window_error = '']\n[global pb_window_event_budget = " + str(self.event_budget) + "]\n[global pb_window_active = 1]")
        except BaseException:
            self.invalidated_reason = "Native FISH window initialization failed"
            self.failure_packet = self.snapshot("installation_failed")
            raise
        self.active = True
        return self

    def reopen(self, plan):
        """Continue the identical certified native window; never reset its origin."""
        from pathlib import Path
        if self.installed or plan.get("collector_kind") != NATIVE_KIND or plan.get("start_mode") != "resume":
            raise ValueError("Native continuation requires a fresh collector wrapper and certified resume plan")
        if (os.getpid() != (plan.get("resume_proof") or {}).get("engine_pid")
                or self.engine.fish.get("pb_window_active") != 0):
            raise ValueError("Native continuation requires the same idle, closed-window engine")
        prior = read_closed(self.engine, plan)
        source = plan["resume_event_artifact"]
        saved = json.loads(Path(source["path"]).read_text(encoding="utf-8"))
        import hashlib
        if hashlib.sha256(Path(source["path"]).read_bytes()).hexdigest() != source["sha256"] or saved != prior:
            raise ValueError("Native continuation changed the certified prior payload prefix")
        self.start_cycle = prior["start_cycle"]
        self.last_cycle = int(self.engine.cycle())
        self.counts = dict(prior["counts"])
        self.resume_events = prior["events"]
        self.four_boundary = plan.get("four_event_boundary") or prior.get("four_event_boundary") or {"window_id":self.identity["window_id"],"cycle":prior["end_cycle"],"previous_max_fracture_id":max((e["fracture_id"] for e in prior["events"]),default=0),"previous_event_count":len(prior["events"])}
        self.installed = True
        self.engine.fish.set(PACKET, "")
        self.engine.fish.set("pb_window_active", 1)
        self.active = True
        return self

    def check_continuity(self):
        cycle = int(self.engine.cycle())
        if self.engine.fish.get(TOKEN) != self.identity["window_id"] or cycle < self.last_cycle:
            self.invalidated_reason = "Native event window identity/cycle changed"
            raise ValueError(self.invalidated_reason)
        error = self.engine.fish.get("pb_window_error")
        if error not in (None, 0, ""):
            self.invalidated_reason = "Native event collector failed: " + str(error)
            raise ValueError(self.invalidated_reason)
        self.last_cycle = cycle

    def freeze(self):
        if not self.active:
            raise ValueError("Native event window already closed")
        self.engine.fish.set("pb_window_active", 0)

    def close(self, reason, progress=None):
        if not self.active:
            raise ValueError("Native event window already closed")
        def mark(stage, **details):
            if progress:
                progress(stage, **details)
        mark("native_close.freeze.enter")
        self.freeze()
        mark("native_close.freeze.done")
        try:
            self.check_continuity()
        except ValueError:
            pass
        counts = {key: self.engine.fish.get(key) for key in KEYS}
        if (any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 or int(v) != v for v in counts.values())
                or counts[KEYS[0]] != sum(counts[k] for k in KEYS[1:])):
            self.invalidated_reason = "Native counter schema mismatch"
            raise ValueError(self.invalidated_reason)
        self.counts = {key: int(value) for key,value in counts.items()}
        compact = {**self.snapshot(reason), "collector_kind": NATIVE_KIND, "event_count": self.counts[KEYS[0]],
                   "native_storage": "fracture.props raw fields; source callback payload, not DFN labels",
                   "four_event_boundary":getattr(self,"four_boundary",None)}
        compact.pop("events")
        compact.pop("rejected_events")
        mark("native_close.payload_read.enter", events=compact["event_count"])
        try:
            self.events = native_events(self.engine, {"event_window": self.identity, "event_budget": self.event_budget, "four_event_boundary":getattr(self,"four_boundary",None)}, compact)
            # Independently check every native category counter before certifying the packet.
            recomputed = dict.fromkeys(KEYS, 0)
            for event in self.events:
                recomputed[KEYS[0]] += 1
                recomputed["pb_bond_break_" + event["category"]] += 1
                if not self.start_cycle <= event["cycle"] <= int(self.engine.cycle()):
                    raise ValueError("Native event cycle is outside this window")
            if recomputed != self.counts:
                raise ValueError("Native payload classification differs from native history counters")
            previous = getattr(self, "resume_events", None)
            if previous is not None and self.events[:len(previous)] != previous:
                raise ValueError("Native continuation did not preserve the complete prior event payload prefix")
        except BaseException as exc:
            self.invalidated_reason = "Native payload read/validation failed: " + str(exc)
            compact.update(state="invalidated", continuity_error=self.invalidated_reason)
            self.failure_packet = compact
            self.active = False
            try:
                self.engine.fish.set(PACKET, json.dumps(compact, ensure_ascii=False, allow_nan=False, sort_keys=True))
            except Exception:
                pass
            raise
        mark("native_close.payload_read.done", events=len(self.events))
        mark("native_close.compact_packet.enter")
        self.engine.fish.set(PACKET, json.dumps(compact, ensure_ascii=False, allow_nan=False, sort_keys=True))
        self.active = False
        mark("native_close.compact_packet.done")
        return {**compact, "events": self.events, "rejected_events": []}


def native_fracture_source(text):
    """Extend only the isolated, corrected official add_crack callback."""
    anchor = "    local contact    = entries(1)\n    local mode       = entries(2)"
    if text.count(anchor) != 1 or text.count("    local fnew = fracture.create(dfn,arg)") != 1:
        raise ValueError("Native PB callback source anchors changed")
    preamble = """    global pb_window_active, pb_window_error, pb_window_event_budget
    global pb_bond_break_total, pb_bond_break_tension, pb_bond_break_shear, pb_bond_break_unknown
    global itasca_pb_event_window
    if pb_window_active # 1 then
        pb_window_error = 'PB event outside active native window'
        system.error = pb_window_error
    endif
    if type(entries) # 5 then
        pb_window_error = 'PB event payload is not an array'
        system.error = pb_window_error
    endif
    local payload_length = array.size(entries,1)
    if payload_length # 4 then
        pb_window_error = 'Four-field capture requires the complete official PB payload'
        system.error = pb_window_error
    endif
    if payload_length > 4 then
        pb_window_error = 'PB event exceeds reviewed four-field schema'
        system.error = pb_window_error
    endif
    if pb_bond_break_total >= pb_window_event_budget then
        pb_window_error = 'Native PB event budget exceeded'
        system.error = pb_window_error
    endif
    local contact = entries(1)
    if contact.model(contact) # 'linearpbond' then
        pb_window_error = 'Native PB event has unsupported contact model'
        system.error = pb_window_error
    endif
    local mode = 0
    local native_strength = 0
    local native_energy = 0
    if payload_length >= 2 then
        mode = entries(2)
    endif
    if payload_length >= 3 then
        native_strength = entries(3)
    endif
    if payload_length >= 4 then
        native_energy = entries(4)
    endif
    local native_category = 0
    if type(mode) = 1 then
        if mode = 1 then
            native_category = 1
        else if mode = 2 then
            native_category = 2
        endif
    endif"""
    text = text.replace(anchor, preamble)
    text = text.replace("    if mode = 1 then ", "    if native_category = 1 then ").replace("    else if mode = 2 then", "    else if native_category = 2 then")
    # The latter replacement also touches the inserted classification branch;
    # its raw-mode test must remain raw mode, not native_category.
    text = text.replace("        else if native_category = 2 then\n            native_category = 2", "        else if mode = 2 then\n            native_category = 2")
    metadata = """
    fracture.prop(fnew,'itasca_pb_window') = itasca_pb_event_window
    fracture.prop(fnew,'itasca_pb_schema') = 1
    fracture.prop(fnew,'itasca_pb_index') = pb_bond_break_total + 1
    fracture.prop(fnew,'itasca_pb_cycle') = global.step
    fracture.prop(fnew,'itasca_pb_contact_id') = contact.id(contact)
    fracture.prop(fnew,'itasca_pb_payload_length') = payload_length
    fracture.prop(fnew,'itasca_pb_mode_type') = type(mode)
    fracture.prop(fnew,'itasca_pb_mode_present') = (payload_length >= 2)
    fracture.prop(fnew,'itasca_pb_mode_raw') = mode
    fracture.prop(fnew,'itasca_pb_strength_present') = (payload_length >= 3)
    fracture.prop(fnew,'itasca_pb_strength_raw') = native_strength
    fracture.prop(fnew,'itasca_pb_energy_present') = (payload_length >= 4)
    fracture.prop(fnew,'itasca_pb_energy_raw') = native_energy
    fracture.prop(fnew,'itasca_pb_state') = contact.prop(contact,'pb_state')
    fracture.prop(fnew,'itasca_pb_model') = contact.model(contact)
    fracture.prop(fnew,'mode_raw') = mode
    fracture.prop(fnew,'failure_strength') = native_strength
    fracture.prop(fnew,'bond_energy') = native_energy
    fracture.prop(fnew,'step') = global.step
    pb_bond_break_total += 1
    if native_category = 1 then
        pb_bond_break_tension += 1
    else if native_category = 2 then
        pb_bond_break_shear += 1
    else
        pb_bond_break_unknown += 1
    endif"""
    generated = text.replace("    local fnew = fracture.create(dfn,arg)", "    local fnew = fracture.create(dfn,arg)" + metadata)
    return "\n".join(line for line in generated.splitlines() if not line.lstrip().startswith("fracture.prop(fnew,'itasca_pb_")) + "\n"


def validate_ucs_payload(packet):
    """A classified UCS completion requires the complete official PB payload."""
    if packet["counts"][KEYS[3]] != 0:
        raise ValueError("UCS native PB completion requires zero unknown modes")
    for event in packet["events"]:
        legacy_complete = event.get("payload_length") == 4 and event.get("native_mode_type") == 1
        four_complete = event.get("payload_schema") == 2 and event.get("contact_id") is None and type(event.get("mode_raw")) is int
        if (not (legacy_complete or four_complete)
                or event.get("category") not in {"tension", "shear"}
                or event.get("failure_strength_pa", {}).get("status") != "available"
                or event.get("bond_strain_energy_j", {}).get("status") != "available"):
            raise ValueError("UCS native PB completion requires complete mode/strength/energy fields")
