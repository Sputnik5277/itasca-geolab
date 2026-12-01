"""Fail-closed closeout verification gate for 1:1 5-section HTML Audit Galleries."""
from __future__ import annotations

import hashlib
import json
import math
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Sequence

from .audit_gallery_builder import (
    find_stale_done_figure_backrefs,
    has_valid_image_magic,
    validate_image_data_uri,
)
from .audit_gallery_template import (
    AUDIT_GALLERY_MANIFEST_SCHEMA,
    AUDIT_GALLERY_SCHEMA,
    REQUIRED_FIVE_SECTIONS,
)

REQUIRED_PLAYWRIGHT_VIEWPORTS = ("1440x900", "390x844")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_EVIDENCE_BODY_TAGS = frozenset({"p", "td", "li"})

TABLE_WRAP_AUDIT_JS = """
() => {
  const wraps = Array.from(document.querySelectorAll('.table-wrap')).filter(el => {
    const st = window.getComputedStyle(el);
    return st.display !== 'none' && st.visibility !== 'hidden' && el.offsetParent !== null;
  });
  const items = wraps.map((el, idx) => {
    const panel = el.closest('[data-fig-id]');
    const sw = Math.ceil(el.scrollWidth);
    const cw = Math.floor(el.clientWidth);
    return {
      fig_id: panel ? panel.getAttribute('data-fig-id') : '',
      table_index: idx,
      scrollWidth: sw,
      clientWidth: cw,
      overflow_px: Math.max(0, sw - cw),
    };
  });
  return {
    horizontal_overflow_px: Math.max(0, Math.ceil(document.documentElement.scrollWidth - window.innerWidth)),
    table_wrap_count: items.length,
    table_wrap_max_overflow_px: items.reduce((m, x) => Math.max(m, x.overflow_px), 0),
    table_wrap_overflows: items.filter(x => x.overflow_px > 0),
  };
}
"""


def probe_gallery_playwright_layout(
    html_path: str | Path,
    *,
    viewports: Sequence[str] = REQUIRED_PLAYWRIGHT_VIEWPORTS,
    screenshot_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Run headless Playwright across all tabs/viewports enforcing 0px page & .table-wrap inner overflow."""
    from playwright.sync_api import sync_playwright

    hp = Path(html_path).resolve()
    if not hp.is_file():
        raise FileNotFoundError(f"Audit gallery HTML not found: {hp}")
    shot_root = Path(screenshot_dir) if screenshot_dir else None
    if shot_root is not None:
        shot_root.mkdir(parents=True, exist_ok=True)

    receipt: dict[str, Any] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            for vp in viewports:
                w_s, h_s = str(vp).lower().split("x", 1)
                page = browser.new_page(viewport={"width": int(w_s), "height": int(h_s)})
                c_errs: list[str] = []
                p_errs: list[str] = []
                page.on("console", lambda m: c_errs.append(m.text) if m.type == "error" else None)
                page.on("pageerror", lambda e: p_errs.append(str(e)))
                page.goto(hp.as_uri(), wait_until="load")
                tabs = page.locator(".fig-tab")
                n_tabs = tabs.count()
                max_page_ovf = 0
                max_tw_ovf = 0
                tw_total = 0
                tw_clips: list[dict[str, Any]] = []
                iters = range(n_tabs) if n_tabs > 0 else range(1)
                for idx in iters:
                    if n_tabs > 0:
                        tabs.nth(idx).click()
                    res = page.evaluate(TABLE_WRAP_AUDIT_JS)
                    max_page_ovf = max(max_page_ovf, int(res["horizontal_overflow_px"]))
                    max_tw_ovf = max(max_tw_ovf, int(res["table_wrap_max_overflow_px"]))
                    tw_total += int(res["table_wrap_count"])
                    tw_clips.extend(res["table_wrap_overflows"])
                if n_tabs > 0:
                    tabs.nth(0).click()
                v35_probe = page.evaluate("""() => {
                  const out = {hasSearch: false, hasLb: false, lbWhite: true};
                  const si = document.getElementById("v35SearchInput");
                  if (si) { out.hasSearch = true; }
                  const lb = document.getElementById("v35Lb");
                  const st = document.getElementById("v35LbStage");
                  if (lb && st) {
                    out.hasLb = true;
                    out.lbWhite = getComputedStyle(st).backgroundColor === "rgb(255, 255, 255)";
                  }
                  return out;
                }""")
                shot_str = ""
                if shot_root is not None:
                    sp = shot_root / f"audit_gallery_{vp}.png"
                    page.screenshot(path=str(sp), full_page=False)
                    shot_str = str(sp)
                page.close()
                receipt[str(vp)] = {
                    "horizontal_overflow_px": max_page_ovf,
                    "table_wrap_count": tw_total,
                    "table_wrap_max_overflow_px": max_tw_ovf,
                    "table_wrap_overflows": tw_clips,
                    "console_errors": len(c_errs),
                    "page_errors": len(p_errs),
                    "screenshot": shot_str,
                    "v35_probe": v35_probe,
                }
        finally:
            browser.close()
    return receipt


class _GalleryHtmlAuditor(HTMLParser):
    """DOM inspector verifying Base64 image magic, 0 inline XSS handlers, 1:1 pairing, and substantive 5 sections."""

    def __init__(self) -> None:
        super().__init__()
        self.schema_meta: str = ""
        self.invalid_imgs: list[str] = []
        self.inline_event_handlers: list[str] = []
        self.panels: dict[str, dict[str, Any]] = {}
        self.falsification_bars: int = 0
        self.table_wrap_count: int = 0
        self.style_count: int = 0
        self.has_v35_shell: bool = False
        self.has_v35_lb: bool = False
        self.text_chunks: list[str] = []
        self._stack: list[tuple[str, str | None, str | None]] = []
        self._cur_panel: str | None = None
        self._cur_section: str | None = None
        self._in_style_or_script: bool = False
        self._body_tag_depth: int = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = dict(attrs)
        for k, _ in attrs:
            if k and k.lower().startswith("on"):
                self.inline_event_handlers.append(f"{tag}.{k}")
        if tag == "style":
            self.style_count += 1
        if tag == "script" and "data-v35-shell" in ad:
            self.has_v35_shell = True
        if ad.get("id") == "v35Lb":
            self.has_v35_lb = True
        if tag in ("style", "script"):
            self._in_style_or_script = True
        if tag in _EVIDENCE_BODY_TAGS:
            self._body_tag_depth += 1
        if tag == "meta" and ad.get("name") == "geolab-audit-gallery-schema":
            self.schema_meta = str(ad.get("content") or "")
        cls_tokens = (ad.get("class") or "").split()
        if "table-wrap" in cls_tokens:
            self.table_wrap_count += 1
        if tag == "section" and ad.get("data-fig-id"):
            fid = str(ad["data-fig-id"])
            self._cur_panel = fid
            done_val = (str(ad.get("data-fig-done") or "").strip().lower() == "true") if "data-fig-done" in ad else None
            self.panels.setdefault(
                fid,
                {"orig_imgs": 0, "repro_imgs": 0, "sections": {}, "done": done_val, "text_chunks": []},
            )
        if tag == "section" and ad.get("data-section-key") and self._cur_panel:
            skey = str(ad["data-section-key"])
            self._cur_section = skey
            self.panels[self._cur_panel]["sections"].setdefault(skey, 0)
        if ad.get("data-role") == "falsification-bar":
            self.falsification_bars += 1
        if tag == "img" and ad.get("id") not in ("lightbox-img", "v35LbImg"):
            src = str(ad.get("src") or "").strip()
            try:
                validate_image_data_uri(src)
            except ValueError as exc:
                self.invalid_imgs.append(str(exc))
            if self._cur_panel:
                role = ad.get("data-role")
                if role == "original-img":
                    self.panels[self._cur_panel]["orig_imgs"] += 1
                elif role == "repro-img":
                    self.panels[self._cur_panel]["repro_imgs"] += 1
        self._stack.append((tag, ad.get("data-fig-id"), ad.get("data-section-key")))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("style", "script"):
            self._in_style_or_script = False
        if tag in _EVIDENCE_BODY_TAGS and self._body_tag_depth > 0:
            self._body_tag_depth -= 1
        while self._stack:
            t, fid, skey = self._stack.pop()
            if skey and skey == self._cur_section:
                self._cur_section = None
            if fid and fid == self._cur_panel:
                self._cur_panel = None
            if t == tag:
                break

    def handle_data(self, data: str) -> None:
        if self._in_style_or_script:
            return
        cleaned = data.strip()
        if not cleaned:
            return
        self.text_chunks.append(cleaned)
        if self._cur_panel:
            self.panels[self._cur_panel]["text_chunks"].append(cleaned)
        if self._cur_panel and self._cur_section and self._body_tag_depth > 0:
            self.panels[self._cur_panel]["sections"][self._cur_section] += len(cleaned)


def _is_zero_int(val: Any) -> bool:
    if isinstance(val, bool):
        return False
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return False
    return math.isfinite(fv) and fv == 0.0



_GAP_SECTION_RE = re.compile(
    r"""<(section|div|article)[^>]*data-section-key=["']gap_root_cause["'][^>]*>(.*?)</\1>""",
    re.I | re.S,
)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_GAP_PLACEHOLDER_RE = re.compile(
    r"四、差距在哪[？?]?|原图对照来源|论文原图对照[：:]\s*[^\s<]+\.\w+|暂无差距分析|暂无差距|后续补充|待补充|待分析|无明显差距|注[：:]?|placeholder|TBD|TODO",
    re.I,
)


def check_gallery_gap_analysis_not_empty(raw_html: str) -> list[str]:
    """Reject 1:1 audit galleries whose gap_root_cause sections only contain bare image-source placeholders."""
    hits: list[str] = []
    for idx, m in enumerate(_GAP_SECTION_RE.finditer(raw_html or ""), 1):
        plain = _TAG_STRIP_RE.sub(" ", m.group(2))
        cleaned = _GAP_PLACEHOLDER_RE.sub("", plain)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" ：:;；,.，。")
        alpha_cnt = len(re.findall(r"[A-Za-z\u4e00-\u9fff]", cleaned))
        if len(cleaned) < 8 or alpha_cnt < 4:
            hits.append(f"GALLERY_GAP_ANALYSIS_EMPTY:section_{idx}:len={len(cleaned)}")
    return hits


def _find_orphan_gallery_html(base_dir: Path) -> list[Path]:
    out_dir = base_dir / "outputs"
    if not out_dir.is_dir():
        return []
    return [p for p in sorted(out_dir.glob("*.html")) if "audit_gallery" in p.name.lower()]


def evaluate_audit_gallery_closeout(
    case_dir_or_manifest: str | Path,
    *,
    require_present: bool = False,
    verify_screenshot_files: bool = True,
    expected_case_id: str | None = None,
) -> dict[str, Any]:
    """Fail-closed mechanical gate for 1:1 5-section HTML Audit Gallery closeout."""
    p = Path(case_dir_or_manifest)
    manifest_p = p if p.suffix.lower() == ".json" else (p / "outputs" / "audit_gallery_manifest.json")
    base_dir = manifest_p.parent.parent if manifest_p.parent.name == "outputs" else manifest_p.parent

    if not manifest_p.is_file():
        orphans = _find_orphan_gallery_html(base_dir)
        if orphans:
            return {
                "checked": True,
                "ok": False,
                "vetoed": True,
                "violations": [f"audit_gallery_manifest_missing_for_existing_html:{orphans[0].name}"],
            }
        if require_present:
            return {"checked": True, "ok": False, "vetoed": True, "violations": ["audit_gallery_manifest_missing"]}
        return {"checked": False, "ok": True, "vetoed": False, "violations": []}

    violations: list[str] = []
    try:
        man = json.loads(manifest_p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"checked": True, "ok": False, "vetoed": True, "violations": [f"audit_gallery_manifest_parse_error:{exc}"]}

    if man.get("schema_version") != AUDIT_GALLERY_MANIFEST_SCHEMA:
        violations.append(f"invalid_manifest_schema:{man.get('schema_version')!r}")
    if expected_case_id and str(man.get("case_id") or "").strip() != str(expected_case_id).strip():
        violations.append(f"manifest_case_id_mismatch:expected={expected_case_id!r},actual={man.get('case_id')!r}")

    raw_html_p = str(man.get("html_path") or "").strip()
    html_p = Path(raw_html_p) if raw_html_p else (base_dir / "outputs" / "audit_gallery.html")
    if not html_p.is_absolute():
        html_p = base_dir / html_p
    if not html_p.is_file():
        violations.append(f"audit_gallery_html_missing:{html_p}")
        return {"checked": True, "ok": False, "vetoed": True, "violations": violations}

    raw_bytes = html_p.read_bytes()
    actual_sha = hashlib.sha256(raw_bytes).hexdigest()
    expected_sha = str(man.get("html_sha256") or "").strip().lower()
    if not _SHA256_RE.match(expected_sha):
        violations.append("audit_gallery_html_sha256_missing_or_malformed")
    elif actual_sha != expected_sha:
        violations.append("audit_gallery_html_sha256_mismatch")

    raw_text = raw_bytes.decode("utf-8", errors="replace")
    violations.extend(check_gallery_gap_analysis_not_empty(raw_text))
    auditor = _GalleryHtmlAuditor()
    auditor.feed(raw_text)
    if "【替换标题】" in raw_text:
        violations.append("unreplaced_template_placeholder_in_html")
    if auditor.has_v35_shell and auditor.style_count < 2:
        violations.append(f"v35_shell_style_truncated:style_count={auditor.style_count}<2")
    if auditor.has_v35_shell and not auditor.has_v35_lb:
        violations.append("v35_shell_missing_lightbox_v35Lb")
    if auditor.schema_meta != AUDIT_GALLERY_SCHEMA:
        violations.append(f"missing_or_invalid_html_schema_meta:{auditor.schema_meta!r}")
    if auditor.inline_event_handlers:
        violations.append(f"inline_event_handlers_forbidden:{auditor.inline_event_handlers[:3]}")
    if auditor.invalid_imgs:
        violations.append(f"invalid_or_non_base64_images:{len(auditor.invalid_imgs)}")
    if auditor.falsification_bars < 1:
        violations.append("missing_falsification_bar_in_html")

    figures = man.get("figures") or []
    if not isinstance(figures, list) or not figures:
        violations.append("manifest_figures_empty")
    req_sec_keys = [k for k, _ in REQUIRED_FIVE_SECTIONS]
    for fig in figures:
        fid = str(fig.get("fig_id") or "")
        p_info = auditor.panels.get(fid)
        if not p_info:
            violations.append(f"missing_figure_panel:{fid}")
            continue
        if p_info["orig_imgs"] < 1:
            violations.append(f"missing_original_image:{fid}")
        if p_info["repro_imgs"] < 1:
            violations.append(f"missing_repro_image:{fid}")
        for sk in req_sec_keys:
            if p_info["sections"].get(sk, 0) <= 0:
                violations.append(f"missing_or_empty_section_body:{fid}:{sk}")

    done_figs: list[dict[str, Any]] = []
    for fig in figures:
        if not isinstance(fig, dict):
            continue
        fid = str(fig.get("fig_id") or "").strip()
        if "done" in fig:
            is_done = bool(fig["done"])
        elif "status" in fig:
            is_done = str(fig.get("status") or "").strip().lower() == "done"
        elif fid in auditor.panels and auditor.panels[fid].get("done") is not None:
            is_done = bool(auditor.panels[fid]["done"])
        else:
            is_done = True
        done_figs.append({"fig_id": fid, "label": str(fig.get("label") or fid), "done": is_done})
    panel_texts = {fid: " ".join(info.get("text_chunks") or []) for fid, info in auditor.panels.items()}
    for hit in find_stale_done_figure_backrefs(panel_texts, done_figs):
        violations.append(
            f"stale_done_fig_backref:{hit['source_fig_id']}->Fig.{hit['target_num']}:{hit['snippet']}"
        )

    has_ae = bool(man.get("has_ae_figures")) or any(bool(f.get("has_ae")) for f in figures if isinstance(f, dict))
    if has_ae:
        disc = man.get("ae_metric_disclosure") or {}
        if disc.get("no_crack_count_as_45db_ringdown") is not True:
            violations.append("ae_disclosure_missing_no_crack_count_as_45db_ringdown")
        if disc.get("distinguishes_per_crack_vs_cluster") is not True:
            violations.append("ae_disclosure_missing_per_crack_vs_cluster_distinction")
        if not str(disc.get("honest_disclosure") or "").strip():
            violations.append("ae_disclosure_honest_text_empty")
        full_lower = " ".join(auditor.text_chunks).lower()
        if "45 db" not in full_lower and "45db" not in full_lower:
            violations.append("ae_html_missing_45db_boundary_disclosure")
        if "m0" not in full_lower and "m_0" not in full_lower:
            violations.append("ae_html_missing_m0_metric_distinction")

    pw = man.get("playwright_receipt") or {}
    for vp in REQUIRED_PLAYWRIGHT_VIEWPORTS:
        vp_rec = pw.get(vp)
        if not isinstance(vp_rec, dict):
            violations.append(f"playwright_missing_viewport:{vp}")
            continue
        if not _is_zero_int(vp_rec.get("horizontal_overflow_px")):
            violations.append(f"playwright_horizontal_overflow_nonzero:{vp}:{vp_rec.get('horizontal_overflow_px')!r}")
        tw_ovf = vp_rec.get("table_wrap_max_overflow_px", vp_rec.get("table_wrap_overflow_px"))
        tw_items = vp_rec.get("table_wrap_overflows")
        tw_cnt = vp_rec.get("table_wrap_count")
        if auditor.table_wrap_count > 0 and tw_ovf is None:
            violations.append(f"playwright_table_wrap_overflow_missing:{vp}")
        if auditor.table_wrap_count > 0 and tw_cnt is not None:
            if isinstance(tw_cnt, bool) or not isinstance(tw_cnt, int) or tw_cnt < auditor.table_wrap_count:
                violations.append(f"playwright_table_wrap_coverage_insufficient:{vp}:{tw_cnt!r}<{auditor.table_wrap_count}")
        if tw_ovf is not None and not _is_zero_int(tw_ovf):
            violations.append(f"playwright_table_wrap_overflow_nonzero:{vp}:{tw_ovf!r}")
        if tw_items is not None:
            if not isinstance(tw_items, list):
                violations.append(f"playwright_table_wrap_overflows_invalid:{vp}")
            else:
                for it in tw_items:
                    if isinstance(it, dict):
                        sw = it.get("scrollWidth", it.get("scroll_width"))
                        cw = it.get("clientWidth", it.get("client_width"))
                        ov = it.get("overflow_px")
                        clipped = (
                            (sw is not None and cw is not None and float(sw) > float(cw))
                            or (ov is not None and not _is_zero_int(ov))
                            or (sw is None and cw is None and ov is None)
                        )
                        if clipped:
                            violations.append(
                                f"playwright_table_wrap_clipped:{vp}:{it.get('fig_id', '')}:{sw}>{cw}"
                            )
                    else:
                        violations.append(f"playwright_table_wrap_clipped:{vp}:{it!r}")
        if not _is_zero_int(vp_rec.get("console_errors")):
            violations.append(f"playwright_console_errors_nonzero:{vp}:{vp_rec.get('console_errors')!r}")
        if not _is_zero_int(vp_rec.get("page_errors")):
            violations.append(f"playwright_page_errors_nonzero:{vp}:{vp_rec.get('page_errors')!r}")
        shot = str(vp_rec.get("screenshot") or "").strip()
        if not shot:
            violations.append(f"playwright_screenshot_missing:{vp}")
        elif verify_screenshot_files:
            sp = Path(shot) if Path(shot).is_absolute() else (base_dir / shot)
            if not sp.is_file() or not has_valid_image_magic(sp.read_bytes()):
                violations.append(f"playwright_screenshot_invalid_image:{vp}:{shot}")

    vr = man.get("verification_receipt") or {}
    if str(vr.get("status") or "").upper() != "PASS" or not _is_zero_int(vr.get("fail_count")):
        violations.append(
            f"verification_receipt_not_strict_pass:status={vr.get('status')!r},fail_count={vr.get('fail_count')!r}"
        )

    ok = not violations
    return {
        "checked": True,
        "ok": ok,
        "vetoed": not ok,
        "figure_count": len(figures),
        "html_sha256": actual_sha,
        "violations": violations,
    }
