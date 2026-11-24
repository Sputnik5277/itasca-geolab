"""Unified HistoryFacade managing all 5 experience substores without data loss."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import code_history, errors, patterns
from ..config import RECORDS_DIR
from ..knowledge.fts_store import search_fts
from .contracts import SUBSTORES, HistoryRecord, HistorySearch, HistorySummary
from .evolution_runs import evolution_inventory
from .experiences import save_experience


class HistoryFacade:
    """Single Block 5 doorway over errors, patterns, experiences, code_history & evolution_runs."""

    def __init__(self, records_dir: Path | None = None) -> None:
        self.records_dir = Path(records_dir) if records_dir else RECORDS_DIR

    def inventory(self) -> HistorySummary:
        counts: dict[str, int] = {}
        for sub in ("errors", "patterns", "experiences"):
            d = self.records_dir / sub
            counts[sub] = sum(1 for p in d.rglob("*.md")) if d.is_dir() else 0
        ch_dir = self.records_dir / "code_history"
        counts["code_history"] = sum(1 for p in ch_dir.rglob("*") if p.is_file()) if ch_dir.is_dir() else 0
        evo = evolution_inventory(records_dir=self.records_dir)
        counts["evolution_runs"] = int(evo["module_runs_json"]) + int(evo["evolution_ledger_lines"])
        return HistorySummary(
            records_root=str(self.records_dir),
            counts=counts,
            total_files=sum(counts.values()),
        )

    def write_record(self, rec: HistoryRecord) -> dict[str, Any]:
        if rec.substore not in SUBSTORES:
            raise ValueError(f"Invalid substore {rec.substore!r}; allowed: {SUBSTORES}")
        if rec.substore == "errors":
            return errors.record_error(
                title=rec.title,
                error_message=str(rec.extra.get("error_message") or rec.content),
                software=rec.software,
                product_version=rec.version,
                error_type=str(rec.extra.get("error_type") or "error"),
                symptom=str(rec.extra.get("symptom") or rec.content),
                cause=str(rec.extra.get("cause") or rec.content),
                recovery=str(rec.extra.get("recovery") or "See record details."),
                evidence_status=rec.evidence_status,
                tags=rec.tags,
            )
        if rec.substore == "patterns":
            import re
            safe_name = re.sub(r"[^A-Za-z0-9_]+", "_", rec.title).strip("_") or "pattern"
            return patterns.save_pattern(
                name=safe_name,
                software=rec.software,
                sim_type=str(rec.extra.get("sim_type") or "general"),
                material=str(rec.extra.get("material") or "rock"),
                model_setup=str(rec.extra.get("model_setup") or rec.content),
                contact_models=str(rec.extra.get("contact_models") or "mohr-coulomb"),
                loading_conditions=str(rec.extra.get("loading_conditions") or "consolidation"),
                parameter_reference=str(rec.extra.get("code") or rec.content),
                product_version=rec.version,
                evidence_status=rec.evidence_status,
            )
        if rec.substore == "experiences":
            return save_experience(
                title=rec.title,
                content=rec.content,
                software=rec.software,
                version=rec.version,
                evidence_status=rec.evidence_status,
                tags=rec.tags,
            )
        if rec.substore == "code_history":
            return code_history.save_code_version(
                session_id=str(rec.extra.get("session_id") or rec.title),
                code=str(rec.extra.get("code") or rec.content),
                software=rec.software,
                product_version=rec.version,
                notes=rec.title,
                evidence_status=rec.evidence_status,
            )
        from .evolution_runs import incident
        return incident.record_incident(
            case_id=str(rec.extra.get("case_id") or rec.title),
            trigger_type=str(rec.extra.get("trigger_type") or "gate_event"),
            problem=rec.content,
            machine_action=str(rec.extra.get("machine_action") or "recorded_candidate"),
        )

    def search_records(self, req: HistorySearch) -> dict[str, Any]:
        results: dict[str, Any] = {}
        if "errors" in req.substores:
            results["errors"] = errors.search_errors(req.query, software=req.software, limit=req.limit).get("results", [])
        if "patterns" in req.substores:
            results["patterns"] = patterns.query_pattern(req.query, software=req.software, limit=req.limit).get("patterns", [])
        results["fts5"] = search_fts(req.query, software=req.software, limit=req.limit)
        return {"query": req.query, "substores": list(req.substores), "results": results}
