from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .capabilities import CapabilityRegistry

_SOFTWARE_FAMILY_EXPAND: dict[str, tuple[str, ...]] = {
    "pfc3d": ("pfc3d", "pfc"),
    "pfc2d": ("pfc2d", "pfc"),
    "pfc": ("pfc", "pfc3d", "pfc2d"),
    "flac3d": ("flac3d", "flac"),
    "flac2d": ("flac2d", "flac"),
    "flac": ("flac", "flac3d", "flac2d"),
    "3dec": ("3dec",),
    "udec": ("udec",),
}


class KnowledgePort:
    """Unified read-only knowledge facade for geolab_v2: Capabilities + 115k+ FTS5 + 4-Store errors + 9.00 delta."""

    def __init__(
        self,
        registry: CapabilityRegistry | None = None,
        *,
        delta_path: Path | None = None,
        runtime_dir: Path | str | None = None,
        parity_bricks_dir: Path | str | None = None,
    ) -> None:
        import os
        from .rsi_promoter import DEFAULT_AUTO_RULES_PATH

        self.registry = registry or CapabilityRegistry()
        self.delta_path = delta_path or (Path(__file__).resolve().parents[2] / "config" / "verified_900_delta.json")
        self.runtime_dir = Path(runtime_dir) if runtime_dir is not None else DEFAULT_AUTO_RULES_PATH.parent
        env_pb = os.environ.get("ITASCA_PARITY_BRICKS_DIR", "").strip()
        self.parity_bricks_dir = Path(parity_bricks_dir) if parity_bricks_dir is not None else (
            Path(env_pb) if env_pb else Path(r"D:/CodexSidecars/itasca-mcp/own-library/parity-bricks")
        )

    def _recall_ch6_and_bricks(self, q: str, prod_key: str | None, lim: int) -> tuple[dict[str, Any], list[dict[str, Any]], int, list[dict[str, Any]]]:
        tokens = [t for t in q.lower().replace("_", " ").replace("-", " ").split() if len(t) >= 2]
        inv_counts: dict[str, int] = {}
        substore_hits: list[dict[str, Any]] = []
        try:
            from itasca_geolab.history.facade import HistoryFacade
            hf = HistoryFacade()
            inv = hf.inventory()
            inv_counts = dict(inv.counts)
            if tokens:
                rec_root = Path(inv.records_root)
                for sub in ("patterns", "experiences", "code_history", "evolution_runs"):
                    sdir = rec_root / sub
                    if not sdir.is_dir():
                        continue
                    for fp in sorted(sdir.rglob("*")):
                        if not fp.is_file() or fp.suffix.lower() not in (".md", ".json", ".jsonl", ".txt", ".p3dat", ".py"):
                            continue
                        try:
                            head = fp.read_text(encoding="utf-8", errors="ignore")[:3000]
                        except OSError:
                            continue
                        hay = (fp.name + " " + head).lower()
                        score = sum(1 for tok in tokens if tok in hay)
                        if prod_key and prod_key in hay:
                            score += 1
                        if score > 0:
                            substore_hits.append({
                                "id": f"{sub}/{fp.name}",
                                "substore": sub,
                                "score": score,
                                "snippet": head.replace("\n", " ")[:180],
                            })
                substore_hits.sort(key=lambda x: (-x["score"], x["id"]))
                substore_hits = substore_hits[:lim]
        except Exception:
            pass
        brick_hits: list[dict[str, Any]] = []
        bricks_total = 0
        if self.parity_bricks_dir.is_dir():
            bfiles = [p for p in sorted(self.parity_bricks_dir.rglob("*")) if p.is_file() and p.suffix.lower() in (".json", ".md")]
            bricks_total = len(bfiles)
            if tokens:
                for bp in bfiles:
                    try:
                        head = bp.read_text(encoding="utf-8", errors="ignore")[:3000]
                    except OSError:
                        continue
                    hay = (bp.name + " " + head).lower()
                    score = sum(1 for tok in tokens if tok in hay)
                    if score > 0:
                        brick_hits.append({
                            "id": bp.relative_to(self.parity_bricks_dir).as_posix(),
                            "score": score,
                            "snippet": head.replace("\n", " ")[:180],
                        })
                brick_hits.sort(key=lambda x: (-x["score"], x["id"]))
                brick_hits = brick_hits[:lim]
        return inv_counts, substore_hits, bricks_total, brick_hits

    def query(
        self,
        query: str,
        *,
        product: str | None = None,
        version_family: str | None = None,
        limit: int = 8,
    ) -> dict[str, Any]:
        q = (query or "").strip()
        q_low = q.lower()
        prod_key = product.strip().lower() if product else None
        lim = max(1, min(int(limit), 25))

        # 1. Runtime capability rules (REA-151 declarative hazards)
        rule_hits: list[dict[str, Any]] = []
        for r in self.registry.rules:
            if prod_key and prod_key not in r.get("products", []):
                continue
            if not q_low or q_low in json.dumps(r, ensure_ascii=False).lower():
                rule_hits.append(r)
        prod_info = self.registry.raw.get("products", {}).get(prod_key) if prod_key else None

        # 2. Unified 115k+ SQLite FTS5 store (pure read-only mode=ro + software family expansion)
        fts_hits: list[dict[str, Any]] = []
        fts_total_rows = 0
        fts_warning: str | None = None
        try:
            from itasca_geolab.knowledge import fts_store

            st = fts_store.stats()
            fts_total_rows = int(st.get("count") or 0)
            if q and st.get("exists"):
                sws = _SOFTWARE_FAMILY_EXPAND.get(prod_key, (prod_key,)) if prod_key else None
                fts_hits = fts_store.search_fts(
                    q,
                    softwares=sws,
                    version_family=version_family,
                    exclude_udec=(prod_key != "udec"),
                    exclude_probes=True,
                    limit=lim,
                )
        except Exception as exc:
            fts_warning = f"fts_store:{type(exc).__name__}: {exc}"

        # 3. 4-Store known error warnings
        error_warnings: list[dict[str, Any]] = []
        error_warning: str | None = None
        if q:
            try:
                from itasca_geolab import errors as personal_errors

                seen: set[str] = set()
                sw_targets = _SOFTWARE_FAMILY_EXPAND.get(prod_key, (prod_key,)) if prod_key else (None,)
                for sw in sw_targets:
                    res = personal_errors.search_errors(query=q, software=sw, limit=2)
                    for item in (res.get("results") or res.get("entries") or []) if isinstance(res, dict) else []:
                        rid = str(item.get("record_id") or item.get("entry_id") or item.get("id") or "")
                        if rid and rid in seen:
                            continue
                        if rid:
                            seen.add(rid)
                        error_warnings.append(item)
                error_warnings = error_warnings[:3]
            except Exception as exc:
                error_warning = f"personal_errors:{type(exc).__name__}: {exc}"

        # 4. Verified 9.00.184 delta provenance (if present)
        delta_meta: dict[str, Any] | None = None
        if self.delta_path.is_file():
            try:
                raw_delta = json.loads(self.delta_path.read_text(encoding="utf-8"))
                delta_meta = {
                    "verified_on": raw_delta.get("verified_on"),
                    "generated_at": raw_delta.get("generated_at"),
                    "products": list((raw_delta.get("products") or {}).keys()),
                }
            except Exception:
                delta_meta = None

        # 5. Live RSI auto-rules + failure cluster ledger strong recall
        from .rsi_signal_extract import recall_rsi_knowledge

        rsi_warnings, failure_cluster_hits = recall_rsi_knowledge(self.runtime_dir, q, prod_key, limit=min(lim, 8))
        ch6_inv, ch6_hits, bricks_total, brick_hits = self._recall_ch6_and_bricks(q, prod_key, lim=min(lim, 8))
        hydrated_fts = [str(h.get("id") or "") for h in fts_hits if h.get("id")]
        hydrated_errs = [str(e.get("record_id") or e.get("entry_id") or e.get("id") or "") for e in error_warnings if (e.get("record_id") or e.get("entry_id") or e.get("id"))]
        hydrated_rules = [str(r.get("rule_id") or "") for r in rule_hits[:12] if r.get("rule_id")]
        hydrated_rsi = [str(r.get("rule_id") or "") for r in rsi_warnings if r.get("rule_id")]
        hydrated_clusters = sorted({str(s) for h in failure_cluster_hits for s in (h.get("signals") or []) if s})
        hydrated_ch6 = [str(h["id"]) for h in ch6_hits]
        hydrated_bricks = [str(h["id"]) for h in brick_hits]
        return {
            "query": q,
            "product": prod_info,
            "matching_rules": rule_hits[:12],
            "total_rules": len(rule_hits),
            "fts_total_rows": fts_total_rows,
            "fts_hits": fts_hits,
            "known_error_warnings": error_warnings,
            "history_inventory": ch6_inv,
            "history_substore_hits": ch6_hits,
            "parity_bricks_total": bricks_total,
            "parity_brick_hits": brick_hits,
            "rsi_warnings": rsi_warnings,
            "failure_cluster_hits": failure_cluster_hits,
            "verified_900_delta": delta_meta,
            "fts_warning": fts_warning,
            "error_warning": error_warning,
            "lineage_receipt": {
                "hydrated_from": {
                    "fts_ids": hydrated_fts,
                    "error_ids": hydrated_errs,
                    "history_substore_ids": hydrated_ch6,
                    "parity_brick_ids": hydrated_bricks,
                    "capability_rule_ids": hydrated_rules,
                    "rsi_rule_ids": hydrated_rsi,
                    "failure_cluster_sigs": hydrated_clusters,
                },
                "total_hydrated": len(hydrated_fts) + len(hydrated_errs) + len(hydrated_ch6) + len(hydrated_bricks) + len(hydrated_rules) + len(hydrated_rsi),
            },
        }
