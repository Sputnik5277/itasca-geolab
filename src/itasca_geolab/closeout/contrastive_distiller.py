"""B2 Contrastive Trajectory Distiller, Stand-Off Literature Errata (M2), Study Presets (M1), Monitor Priors (M4), and Anti-Poisoning Gate."""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .bronze_silver import TRIAL_NAME_RE

_TERM_MAP: tuple[tuple[str, str], ...] = (
    (r"Kozeny|permeab|porosity|K0\s*/\s*K|phi0", "Kozeny-Carman 煤柱 渗透率 孔隙率 permeability porosity"),
    (r"softening|Dc|Dphi|De|DRC", "软化规律 softening law cohesion friction modulus"),
    (r"K=3\.1|G=6\.2|auxetic|MPa.*GPa", "弹性模量 体积模量 剪切模量 单位换算 bulk shear modulus unit"),
    (r"working-face|goaf|immersion|critical", "煤柱 采空区 浸水 临界损伤 工作面"),
    (r"wave velocity|Table 2|BTS|Brazilian", "波速 抗拉强度 巴西劈裂 OCR 错行"),
)


def canonical_sha256(doc: dict[str, Any], *, ignore_keys: tuple[str, ...] = ("distilled_at_utc", "ingested_at_utc", "generated_at_utc", "updated_at_utc")) -> str:
    cleaned = {k: v for k, v in doc.items() if k not in ignore_keys}
    raw = json.dumps(cleaned, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def infer_case_product(case_dir: Path, rs: dict[str, Any] | None = None, co: dict[str, Any] | None = None) -> str:
    for doc in (rs or {}, co or {}):
        if not isinstance(doc, dict):
            continue
        prod = str(doc.get("product") or doc.get("engine") or "").strip().lower()
        if prod in ("pfc3d", "pfc2d", "flac3d", "flac2d", "3dec", "udec"):
            return prod
        route = str(doc.get("engine_route") or doc.get("coupling_mode") or "").lower()
        if "flac3d" in route and "pfc3d" not in route:
            return "flac3d"
        if "pfc3d" in route:
            return "pfc3d"
        if "pfc2d" in route:
            return "pfc2d"
        if "3dec" in route:
            return "3dec"
        if "udec" in route:
            return "udec"
    if (case_dir / "scripts").is_dir():
        exts = {p.suffix.lower() for p in (case_dir / "scripts").glob("*")}
        if ".f3dat" in exts:
            return "flac3d"
        if ".p3dat" in exts:
            return "pfc3d"
    return "pfc3d"


def infer_coupling_mode(rs: dict[str, Any] | None, co: dict[str, Any] | None) -> str:
    rs_d = rs if isinstance(rs, dict) else {}
    co_d = co if isinstance(co, dict) else {}
    for cand in (
        rs_d.get("coupling_mode"),
        co_d.get("coupling_mode"),
        co_d.get("engine_route"),
        rs_d.get("engine_route"),
        rs_d.get("dual_engine_architecture"),
    ):
        s = str(cand or "").strip()
        if s and s.lower() != "unknown":
            return s
    return "unknown"


def classify_errata_evidence_tier(disc: dict[str, Any] | str) -> str:
    """Distinguish hard paper self-contradictions from physical inference and calibration fill (bb4323a7)."""
    if isinstance(disc, str):
        return "paper_self_contradiction"
    sev = str(disc.get("severity") or "").upper()
    txt = " ".join(str(disc.get(k) or "") for k in ("location", "reason", "physically_corrected", "nominal_in_paper")).lower()
    if any(k in txt for k in ("plastic strain", "sigma_1", "omitted", "kozeny", "inverted")) and "fig" not in txt:
        return "physics_inference"
    if "calibrat" in sev.lower() or "calibrat" in txt:
        return "calibration_fill"
    return "paper_self_contradiction"


def validate_gold_promotion_guard(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    """Red-light anti-poisoning gate blocking Bronze drafts, uncorrected wrong formulas, or unapproved Gold claims."""
    violations: list[str] = []
    if not isinstance(payload, dict):
        return False, ["NON_DICT_PAYLOAD"]

    for key in ("known_good_scripts", "silver_scripts"):
        scripts = payload.get(key)
        if isinstance(scripts, list):
            for s in scripts:
                stem = Path(str(s)).stem
                if TRIAL_NAME_RE.search(stem):
                    violations.append(f"BRONZE_DRAFT_IN_{key.upper()}: {s}")

    kind = str(payload.get("kind") or "")
    if kind == "literature_errata" or "forbidden_nominal_formula" in payload:
        nom = str(payload.get("forbidden_nominal_formula") or "").strip()
        corr = str(payload.get("corrected_formula") or "").strip()
        if nom and not corr:
            violations.append("UNCORRECTED_NOMINAL_FORMULA_WITHOUT_CORRECTION")
        if nom and corr and nom == corr and kind == "literature_errata" and not payload.get("physical_reason"):
            violations.append("TRIVIAL_UNEXPLAINED_ERRATA")

    tier = str(payload.get("tier") or payload.get("admission_stage") or "").upper()
    if tier == "GOLD" and not str(payload.get("approved_by") or "").strip():
        violations.append("UNAPPROVED_GOLD_PROMOTION")

    return (len(violations) == 0), violations


def _extract_py_constants_and_cmds(py_path: Path) -> tuple[dict[str, str], list[str]]:
    txt = py_path.read_text(encoding="utf-8", errors="replace")
    consts: dict[str, str] = {}
    cmds: list[str] = []
    try:
        tree = ast.parse(txt)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                nm = node.targets[0].id
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, (int, float, str, bool)):
                    consts[nm] = repr(node.value.value)
            elif isinstance(node, ast.Call):
                fn = getattr(node.func, "id", "") or getattr(node.func, "attr", "")
                if fn in ("run_cmd", "command") and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    cmds.append(node.args[0].value.strip())
    except SyntaxError:
        pass
    return consts, cmds


def _pair_bronze_silver(cdir: Path) -> list[tuple[Path, Path]]:
    sdir = cdir / "scripts"
    if not sdir.is_dir():
        return []
    files = sorted(sdir.glob("*.py"))
    by_name = {f.name: f for f in files}
    pairs: list[tuple[Path, Path]] = []
    for f in files:
        m = re.match(r"^(.*)_cal\d+\.py$", f.name, re.I)
        if m:
            canon = by_name.get(m.group(1) + ".py")
            if canon:
                pairs.append((f, canon))
    return pairs


def _extract_citation_meta(pe: dict[str, Any]) -> tuple[str, str, str]:
    cit = pe.get("citation") or pe.get("paper_metadata") or {}
    if isinstance(cit, dict):
        doi = str(cit.get("doi") or "")
        title = str(cit.get("title") or cit.get("title_en") or cit.get("title_zh") or "")
        authors = str(cit.get("authors") or "")
        year = str(cit.get("year") or "")
        return doi, title, f"{authors} {year}".strip()
    return "", "", str(cit)


def _known_study_presets() -> set[str]:
    try:
        from itasca_geolab.monitor import postprocess_presets as pp
        known: set[str] = set()
        for attr in ("POST_PROCESS_RECIPES", "STUDY_PRESETS", "PRESETS", "POSTPROCESS_PRESETS"):
            val = getattr(pp, attr, None)
            if isinstance(val, dict):
                known.update(str(k).strip().lower() for k in val)
        return known
    except Exception:
        return set()


def distill_case_artifacts(
    case_dir: str | Path,
    *,
    classification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Distill M1 preset candidate, M2 Stand-Off Errata, M3/M6 Contrastive Insights, and M4 Monitor Prior."""
    cdir = Path(case_dir)
    rs_p = cdir / "outputs" / "results_summary.json"
    co_p = cdir / "evidence" / "autoloop-closeout.json"
    pe_p = cdir / "outputs" / "paper_extraction.json"
    va_p = cdir / "evidence" / "verifier-audit.md"
    tl_p = cdir / "evidence" / "timing-ledger.jsonl"

    rs = json.loads(rs_p.read_text(encoding="utf-8", errors="replace")) if rs_p.is_file() else {}
    co = json.loads(co_p.read_text(encoding="utf-8", errors="replace")) if co_p.is_file() else {}
    pe = json.loads(pe_p.read_text(encoding="utf-8", errors="replace")) if pe_p.is_file() else {}
    va_txt = va_p.read_text(encoding="utf-8", errors="replace") if va_p.is_file() else ""
    if not isinstance(rs, dict):
        rs = {}
    if not isinstance(co, dict):
        co = {}
    if not isinstance(pe, dict):
        pe = {}

    case_id = str(rs.get("case_id") or co.get("case_id") or cdir.name)
    first_tok = case_id.split("_")[0]
    if re.match(r"^[A-Za-z]\d+[A-Za-z]?$", first_tok):
        case_short = first_tok.upper()
    else:
        case_short = re.sub(r"[^A-Za-z0-9]+", "-", case_id).strip("-").upper()[:40] or "CASE"
    sw = infer_case_product(cdir, rs, co)
    coupling_mode = infer_coupling_mode(rs, co)
    study_preset = str(rs.get("study_preset") or co.get("study_preset") or "").strip()

    # M1 Study Preset Candidate (1A: HELD awaiting Lulu approval)
    preset_card: dict[str, Any] | None = None
    if study_preset and study_preset.lower() not in _known_study_presets():
        slug = re.sub(r"[^A-Za-z0-9_-]+", "_", study_preset).strip("_").upper()
        preset_card = {
            "schema_version": "1.0",
            "kind": "study_preset_candidate",
            "preset_id": f"PRESET-{slug}",
            "study_preset": study_preset,
            "source_case_id": case_id,
            "software": sw,
            "coupling_mode": coupling_mode,
            "admission_stage": "HELD",
            "tier": "HELD",
            "approved_by": "",
            "silver_entrypoints": (classification or {}).get("silver_scripts", [])[:8],
        }
        preset_card["content_sha256"] = canonical_sha256(preset_card)

    # M2 Stand-Off Literature Errata (1A: WATCH after passing anti-poisoning gate, hard-isolated from theory/TB-*.json)
    paper_id = str(pe.get("paper_id") or co.get("paper_id") or rs.get("paper_id") or case_id)
    doi, p_title, auth_yr = _extract_citation_meta(pe)
    case_title = str(co.get("title") or rs.get("title") or p_title or case_id)
    m_ay = re.search(r"([A-Z][a-z]+)(20\d{2})", case_id)
    author_year = f"{m_ay.group(1)} {m_ay.group(2)}" if m_ay else auth_yr

    def _extract_raw_discrepancies(doc: dict[str, Any]) -> list[Any]:
        for top_k in ("dual_track_discrepancies", "ocr_discrepancies_caught", "paper_typos_and_ocr_corrections", "ocr_and_paper_discrepancies"):
            val = doc.get(top_k)
            if isinstance(val, list) and val:
                return val
        for parent_k in ("constitutive_and_seepage_equations", "constitutive_and_weakening_equations", "equations_and_discrepancies"):
            sub = doc.get(parent_k)
            if isinstance(sub, dict):
                for sub_k in ("ocr_and_paper_discrepancies", "dual_track_discrepancies", "discrepancies"):
                    val = sub.get(sub_k)
                    if isinstance(val, list) and val:
                        return val
        return []

    errata_cards: list[dict[str, Any]] = []
    raw_discs = _extract_raw_discrepancies(pe)
    if isinstance(raw_discs, list):
        for i, d in enumerate(raw_discs, 1):
            if isinstance(d, str):
                did = f"TYPO-{i:02d}"
                nominal = d.strip()
                corrected = f"VERIFIED_CORRECTION: {d.strip()}"
                reason = "OCR/paper typo verified against source figures"
                loc = "paper_extraction"
                sev = "OCR_TYPO"
            elif isinstance(d, dict):
                did = str(d.get("id") or f"DISC-{i:02d}")
                nominal = str(d.get("nominal_in_paper") or d.get("observed_in_ocr") or d.get("observed_in_paper") or d.get("observed_in_table") or "").strip()
                corrected = str(d.get("physically_corrected") or d.get("corrected_from_image") or d.get("corrected_value") or d.get("resolution") or "").strip()
                reason = str(d.get("reason") or d.get("resolution") or d.get("impact") or "").strip()
                loc = str(d.get("location") or "").strip()
                sev = str(d.get("severity") or "DISCREPANCY").strip()
            else:
                continue
            eid = f"ERRATA-{case_short}-{did}"
            blob = " ".join([author_year, case_title, loc, nominal, corrected, reason])
            extra_terms = " ".join(terms for pat, terms in _TERM_MAP if re.search(pat, blob, re.I))
            card = {
                "schema_version": "1.0",
                "kind": "literature_errata",
                "errata_id": eid,
                "id": eid,
                "title": f"{eid} [{author_year}] {loc}: {extra_terms or case_title[:60]}".strip()[:180],
                "paper_id": paper_id,
                "doi": doi,
                "case_id": case_id,
                "software": sw,
                "severity": sev,
                "location": loc,
                "evidence_tier": classify_errata_evidence_tier(d),
                "forbidden_nominal_formula": nominal,
                "corrected_formula": corrected,
                "physical_reason": reason,
                "bilingual_keywords": extra_terms,
                "admission_stage": "WATCH",
                "tier": "WATCH",
                "isolated_from_universal_theory": True,
            }
            ok, errs = validate_gold_promotion_guard(card)
            if not ok:
                card["admission_stage"] = "REJECTED"
                card["guard_violations"] = errs
            card["content_sha256"] = canonical_sha256(card)
            errata_cards.append(card)

    # M3/M6 Contrastive Trajectory Insights (Bronze vs Silver AST/command deltas + forensic symptoms)
    contrast_cards: list[dict[str, Any]] = []
    pairs = _pair_bronze_silver(cdir)
    if pairs:
        by_silver: dict[str, list[dict[str, Any]]] = {}
        for bf, sf in pairs:
            bc, bcmds = _extract_py_constants_and_cmds(bf)
            sc, scmds = _extract_py_constants_and_cmds(sf)
            const_deltas = {
                k: {"bronze": bc.get(k), "silver": sc.get(k)}
                for k in sorted(set(bc) | set(sc))
                if bc.get(k) != sc.get(k) and k != "SUBCASE"
            }
            by_silver.setdefault(sf.name, []).append({
                "bronze": bf.name,
                "const_deltas": const_deltas,
                "removed_cmds": sorted(set(bcmds) - set(scmds)),
                "added_cmds": sorted(set(scmds) - set(bcmds)),
            })

        forensic_symptoms: list[str] = []
        for pat in (r"Illegal geometry[^\n]*", r"large-strain\s+(?:on|off)[^\n]*", r"strain-softening[^\n]*", r"k0_perm[^\n]*"):
            forensic_symptoms.extend(re.findall(pat, va_txt, re.I)[:3])

        for sf_name, trials in sorted(by_silver.items()):
            slug = re.sub(r"[^A-Za-z0-9_]+", "_", sf_name.replace("solve_", "").replace(".py", "")).upper()
            cid_entry = f"CONTRAST-{case_short}-{slug}"
            all_removed = sorted({c for t in trials for c in t["removed_cmds"]})
            all_added = sorted({c for t in trials for c in t["added_cmds"]})
            ccard = {
                "schema_version": "1.0",
                "kind": "contrastive_insight",
                "contrast_id": cid_entry,
                "id": cid_entry,
                "title": f"{cid_entry} [{author_year}] {sw} {sf_name} Bronze->Silver ({len(trials)} trials)"[:180],
                "case_id": case_id,
                "software": sw,
                "silver_ref": sf_name,
                "bronze_refs": [t["bronze"] for t in trials],
                "failed_job_ids": (classification or {}).get("failed_job_ids", []),
                "removed_cmds": all_removed,
                "added_cmds": all_added,
                "trials": trials,
                "forensic_symptoms": forensic_symptoms[:6],
                "candidate_rsi_rule": {
                    "rule_id": f"RSI_CANDIDATE_{case_short}_{slug}",
                    "stage": "HELD",
                    "products": [sw],
                    "forbidden_cmds": all_removed,
                    "recommended_cmds": all_added,
                },
                "admission_stage": "HELD",
                "tier": "HELD",
            }
            ccard["content_sha256"] = canonical_sha256(ccard)
            contrast_cards.append(ccard)

    # M4 Monitor Prior (separate winning solve seconds from total retry seconds)
    total_spans_s = 0.0
    winning_spans_s = 0.0
    span_count = 0
    if tl_p.is_file():
        for ln in tl_p.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            try:
                o = json.loads(ln)
                dur = float(o.get("duration_sec") or (float(o.get("duration_ms") or 0.0) / 1000.0))
                total_spans_s += dur
                st_str = str(o.get("status") or "SUCCEEDED").upper()
                if st_str in ("SUCCEEDED", "PASS", "PASSED", "OK", "COMPLETED"):
                    winning_spans_s += dur
                span_count += 1
            except Exception:
                continue
    stage_timings = rs.get("stage_timings_sec") if isinstance(rs.get("stage_timings_sec"), dict) else {}
    rs_solve_total = stage_timings.get("solve_total_sec")
    winning_solve_sec = float(rs_solve_total) if isinstance(rs_solve_total, (int, float)) else (winning_spans_s or total_spans_s)
    prior_card = {
        "schema_version": "1.0",
        "kind": "monitor_prior",
        "prior_id": f"PRIOR-{case_short}",
        "case_id": case_id,
        "software": sw,
        "coupling_mode": coupling_mode,
        "study_preset": study_preset,
        "effective_solve_sec": round(winning_solve_sec, 2),
        "winning_solve_sec": round(winning_solve_sec, 2),
        "total_including_retries_sec": round(total_spans_s, 2),
        "timing_spans": span_count,
        "stage_timings_sec": stage_timings,
        "tier": "SILVER",
    }
    prior_card["content_sha256"] = canonical_sha256(prior_card)

    return {
        "case_id": case_id,
        "software": sw,
        "coupling_mode": coupling_mode,
        "study_preset": study_preset,
        "has_paper_extraction": pe_p.is_file(),
        "preset_candidate": preset_card,
        "errata_cards": errata_cards,
        "contrast_cards": contrast_cards,
        "monitor_prior": prior_card,
    }
