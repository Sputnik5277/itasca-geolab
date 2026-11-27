"""Generic single-file self-contained 1:1 5-section HTML Audit Gallery builder."""
from __future__ import annotations

import base64
import binascii
import hashlib
import html
import json
import mimetypes
import re
from pathlib import Path
from typing import Any, Sequence

from .audit_gallery_template import (
    AUDIT_GALLERY_CSS,
    AUDIT_GALLERY_INIT_JS,
    AUDIT_GALLERY_JS,
    AUDIT_GALLERY_MANIFEST_SCHEMA,
    AUDIT_GALLERY_SCHEMA,
    REQUIRED_FIVE_SECTIONS,
)

_STATUS_CLASS = {"ok": "st-ok", "pass": "st-ok", "warn": "st-warn", "mid": "st-warn", "bad": "st-bad", "fail": "st-bad"}
_GAP_CLASS = {"major": "gap-major", "high": "gap-major", "mid": "gap-mid", "warn": "gap-mid", "minor": "gap-minor", "ok": "gap-minor"}
_DATA_URI_RE = re.compile(r"^data:image/(png|jpeg|jpg|webp|gif|svg\+xml);base64,([A-Za-z0-9+/=\s]+)$")


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""), quote=True)


_FIG_NUM_TOKEN_RE = re.compile(r"(?:fig\.?\s*[_-]*)?0*(\d+[a-z]?)", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _is_figure_done(fig: dict[str, Any]) -> bool:
    if "done" in fig:
        return bool(fig["done"])
    return str(fig.get("status", "done")).strip().lower() == "done"


def _extract_fig_num_tokens(fig_id: str, label: str = "") -> list[str]:
    tokens: list[str] = []
    for raw in (label, fig_id):
        s = str(raw or "").strip()
        if not s:
            continue
        for m in _FIG_NUM_TOKEN_RE.finditer(s):
            tok = m.group(1).lower()
            if tok and tok not in tokens:
                tokens.append(tok)
    return tokens


def find_stale_done_figure_backrefs(
    panel_texts: dict[str, str],
    done_figures: Sequence[dict[str, Any]],
) -> list[dict[str, str]]:
    """Detect stale '留待...Fig. <id>' deferments in OTHER panels pointing to already done=True figures."""
    hits: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for df in done_figures:
        if not isinstance(df, dict) or not _is_figure_done(df):
            continue
        done_fid = str(df.get("fig_id") or "").strip()
        if not done_fid:
            continue
        tokens = _extract_fig_num_tokens(done_fid, str(df.get("label") or ""))
        if not tokens:
            continue
        for src_fid, txt in panel_texts.items():
            if src_fid == done_fid or not txt:
                continue
            norm_txt = re.sub(r"\s+", " ", txt)
            for tok in tokens:
                pat = re.compile(
                    rf"留待[^。；;！!？?]*?Fig\.\s*(?:[0-9A-Za-z]+(?:\s*[/,、\-–~]\s*))?0*{re.escape(tok)}(?![0-9A-Za-z])",
                    re.IGNORECASE,
                )
                m = pat.search(norm_txt)
                if m and (src_fid, done_fid) not in seen:
                    seen.add((src_fid, done_fid))
                    hits.append({
                        "source_fig_id": src_fid,
                        "target_done_fig_id": done_fid,
                        "target_num": tok,
                        "snippet": m.group(0).strip()[:80],
                    })
                    break
    return hits


def has_valid_image_magic(raw: bytes) -> bool:
    """Verify bytes match a real raster/SVG image signature (PNG, JPEG, WEBP, GIF, or SVG)."""
    if not raw or len(raw) < 8:
        return False
    if raw.startswith(b"\x89PNG\r\n\x1a\n") or raw.startswith(b"\xff\xd8\xff"):
        return True
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return True
    if raw[:4] == b"RIFF" and len(raw) >= 12 and raw[8:12] == b"WEBP":
        return True
    head = raw[:256].lstrip()
    return head.startswith((b"<svg", b"<?xml")) and b"<svg" in raw[:512].lower()


def validate_image_data_uri(uri: str) -> str:
    """Strictly validate Base64 image data URI against attribute injection and corrupt payloads."""
    s = str(uri or "").strip()
    m = _DATA_URI_RE.match(s)
    if not m:
        raise ValueError("Invalid image data_uri: must match strict data:image/<type>;base64,<b64> with no quotes/scripts")
    b64_payload = re.sub(r"\s+", "", m.group(2))
    try:
        raw = base64.b64decode(b64_payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"Invalid Base64 image payload: {exc}") from exc
    if not has_valid_image_magic(raw):
        raise ValueError("Decoded Base64 payload does not have valid PNG/JPEG/WEBP/GIF/SVG magic bytes")
    return f"data:image/{m.group(1)};base64,{b64_payload}"


def encode_image_data_uri(path: str | Path) -> str:
    """Encode a local image file as a verified self-contained Base64 data URI."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Audit gallery image not found: {p}")
    raw = p.read_bytes()
    if not has_valid_image_magic(raw):
        raise ValueError(f"Audit gallery image has invalid/empty image signature: {p}")
    mime, _ = mimetypes.guess_type(str(p))
    if not mime or not mime.startswith("image/"):
        ext = p.suffix.lower()
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".svg": "image/svg+xml"}.get(ext, "image/png")
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _resolve_img_src(item: dict[str, Any]) -> str:
    if item.get("data_uri"):
        return validate_image_data_uri(str(item["data_uri"]))
    if item.get("path"):
        return encode_image_data_uri(item["path"])
    raise ValueError("Image item must provide either 'path' or 'data_uri'")


def _render_upgrade_ledger(ledger: dict[str, Any] | None) -> str:
    if not ledger:
        return ""
    badges = "".join(f'<span class="addon-badge">{_esc(b)}</span>' for b in ledger.get("badges", []))
    boxes_html = []
    for box in ledger.get("boxes", []):
        items = "".join(f"<li>{_esc(it)}</li>" for it in box.get("items", []) if str(it).strip())
        boxes_html.append(f'<div class="addon-box"><h4>{_esc(box.get("title", ""))}</h4><ul>{items}</ul></div>')
    return (
        '<details class="addon-summary" open>'
        f'<summary>{_esc(ledger.get("summary_title", "升级与实证总账"))}{badges}</summary>'
        f'<div class="addon-grid">{"".join(boxes_html)}</div>'
        "</details>"
    )


def _render_ae_disclosure(disc: dict[str, Any] | None) -> str:
    if not disc or not str(disc.get("honest_disclosure") or "").strip():
        return ""
    return (
        '<div class="ae-disclosure-banner" data-role="ae-disclosure">'
        f'<strong>AE 口径诚实声明：</strong>{_esc(disc["honest_disclosure"])}'
        "</div>"
    )


def _render_section_body(sec_key: str, payload: Any) -> str:
    if isinstance(payload, str):
        if not payload.strip():
            raise ValueError(f"Section {sec_key!r} text payload must be non-empty")
        return f"<p>{_esc(payload)}</p>"
    if sec_key == "deconstruction" and isinstance(payload, dict):
        l_items = [str(x).strip() for x in payload.get("left_items", []) if str(x).strip()]
        r_items = [str(x).strip() for x in payload.get("right_items", []) if str(x).strip()]
        if not (l_items or r_items):
            raise ValueError("Section 'deconstruction' must include at least one non-empty item")
        left = "".join(f"<li>{_esc(x)}</li>" for x in l_items)
        right = "".join(f"<li>{_esc(x)}</li>" for x in r_items)
        return (
            '<div class="two-col-prose">'
            f'<div class="prose-block"><h4>{_esc(payload.get("left_title", "原图拆解"))}</h4><ul>{left}</ul></div>'
            f'<div class="prose-block"><h4>{_esc(payload.get("right_title", "数据诊断"))}</h4><ul>{right}</ul></div>'
            "</div>"
        )
    if sec_key == "quantitative_table" and isinstance(payload, dict):
        headers = [str(h).strip() for h in payload.get("headers", []) if str(h).strip()]
        rows = [r for r in payload.get("rows", []) if isinstance(r, (list, tuple)) and any(str(c).strip() for c in r)]
        if not headers or not rows:
            raise ValueError("Section 'quantitative_table' must have non-empty headers and at least one data row")
        ths = "".join(f"<th>{_esc(h)}</th>" for h in headers)
        trs = [f'<tr>{"".join(f"<td>{_esc(c)}</td>" for c in row)}</tr>' for row in rows]
        return f'<div class="table-wrap"><table><thead><tr>{ths}</tr></thead><tbody>{"".join(trs)}</tbody></table></div>'
    if sec_key == "trend_verdict" and isinstance(payload, list):
        valid = [it for it in payload if isinstance(it, dict) and (str(it.get("criterion", "")).strip() or str(it.get("detail", "")).strip())]
        if not valid:
            raise ValueError("Section 'trend_verdict' must contain at least one substantive entry")
        rows = []
        for it in valid:
            st = _STATUS_CLASS.get(str(it.get("status", "ok")).lower(), "st-ok")
            rows.append(
                "<tr>"
                f'<td><strong>{_esc(it.get("criterion", ""))}</strong></td>'
                f'<td><span class="status-cell {st}">{_esc(it.get("status_label", it.get("status", "PASS")))}</span></td>'
                f'<td>{_esc(it.get("detail", ""))}</td>'
                "</tr>"
            )
        return (
            '<div class="table-wrap"><table class="trend-table">'
            '<thead><tr><th>物理判据</th><th>裁定</th><th>实测依据</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>'
        )
    if sec_key == "gap_root_cause" and isinstance(payload, list):
        valid = [it for it in payload if isinstance(it, dict) and str(it.get("detail", "")).strip()]
        if not valid:
            raise ValueError("Section 'gap_root_cause' must contain at least one item with non-empty detail")
        cards = []
        for it in valid:
            cls = _GAP_CLASS.get(str(it.get("severity", "mid")).lower(), "gap-mid")
            cards.append(
                f'<div class="gap-item {cls}"><h4>{_esc(it.get("title", ""))}</h4>'
                f'<p>{_esc(it.get("detail", ""))}</p></div>'
            )
        return f'<div class="gap-list">{"".join(cards)}</div>'
    if sec_key == "mcp_boundary" and isinstance(payload, list):
        valid = [it for it in payload if isinstance(it, dict) and str(it.get("detail", "")).strip()]
        if not valid:
            raise ValueError("Section 'mcp_boundary' must contain at least one item with non-empty detail")
        rows = []
        for it in valid:
            st = _STATUS_CLASS.get(str(it.get("status", "ok")).lower(), "st-ok")
            rows.append(
                "<tr>"
                f'<td><span class="status-cell {st}">{_esc(it.get("scope", ""))}</span></td>'
                f'<td>{_esc(it.get("detail", ""))}</td>'
                "</tr>"
            )
        return (
            '<div class="table-wrap"><table class="trend-table">'
            '<thead><tr><th>治理边界</th><th>模块改造与物理说明</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>'
        )
    raw_txt = json.dumps(payload, ensure_ascii=False).strip()
    if raw_txt in ("", "{}", "[]", "null"):
        raise ValueError(f"Section {sec_key!r} payload is empty")
    return f"<p>{_esc(raw_txt)}</p>"


def _render_figure_panel(fig: dict[str, Any], *, is_first: bool) -> str:
    fig_id = _esc(fig["fig_id"])
    orig_imgs: Sequence[dict[str, Any]] = fig.get("original_images") or []
    repro_views: Sequence[dict[str, Any]] = fig.get("repro_views") or []
    if not orig_imgs:
        raise ValueError(f"Figure {fig['fig_id']!r} missing original_images")
    if not repro_views:
        raise ValueError(f"Figure {fig['fig_id']!r} missing repro_views")

    if len(orig_imgs) == 1:
        oi = orig_imgs[0]
        orig_stage = f'<img class="zoomable" data-role="original-img" src="{_esc(_resolve_img_src(oi))}" alt="{_esc(oi.get("alt", fig.get("label", "")))}">'
        orig_cap = _esc(oi.get("caption", "论文原图"))
    else:
        subs = []
        for oi in orig_imgs:
            subs.append(
                '<div class="orig-sub">'
                f'<img class="zoomable" data-role="original-img" src="{_esc(_resolve_img_src(oi))}" alt="{_esc(oi.get("alt", ""))}">'
                f'<span>{_esc(oi.get("caption", ""))}</span></div>'
            )
        orig_stage = f'<div class="orig-pair">{"".join(subs)}</div>'
        orig_cap = _esc(fig.get("original_caption", "论文原图对比"))

    seg_html = ""
    if len(repro_views) >= 2:
        btns = []
        for idx, rv in enumerate(repro_views):
            vid = _esc(rv.get("view_id", f"v{idx}"))
            btns.append(
                f'<button type="button" class="seg-btn" data-view-id="{vid}" '
                f'data-panel-title="{_esc(rv.get("panel_title", rv.get("button_label", "")))}" '
                f'data-caption="{_esc(rv.get("caption", ""))}" '
                f'aria-pressed="{"true" if idx == 0 else "false"}">{_esc(rv.get("button_label", vid))}</button>'
            )
        seg_html = f'<div class="seg-group" data-seg-group="{fig_id}">{"".join(btns)}</div>'

    repro_imgs_html = []
    for idx, rv in enumerate(repro_views):
        vid = _esc(rv.get("view_id", f"v{idx}"))
        hid = "" if idx == 0 else " hidden"
        repro_imgs_html.append(
            f'<img class="zoomable" data-role="repro-img" data-repro-for="{fig_id}" data-view-id="{vid}" '
            f'src="{_esc(_resolve_img_src(rv))}" alt="{_esc(rv.get("alt", rv.get("panel_title", "")))}"{hid}>'
        )
    first_rv = repro_views[0]

    verdict_html = ""
    if fig.get("verdict_strip"):
        items = "".join(
            '<div class="verdict-item">'
            f'<span class="verdict-label">{_esc(v.get("label", ""))}</span>'
            f'<span class="verdict-val">{_esc(v.get("value", ""))}</span>'
            f'<span class="verdict-note">{_esc(v.get("note", ""))}</span>'
            "</div>"
            for v in fig["verdict_strip"]
        )
        verdict_html = f'<div class="verdict-grid">{items}</div>'

    sections_data = fig.get("sections") or {}
    sections_html = []
    for sec_key, sec_title in REQUIRED_FIVE_SECTIONS:
        if sec_key not in sections_data or sections_data[sec_key] in (None, "", [], {}):
            raise ValueError(f"Figure {fig['fig_id']!r} missing required audit section {sec_key!r}")
        sections_html.append(
            f'<section class="audit-section" data-section-key="{sec_key}">'
            f"<h3>{_esc(sec_title)}</h3>"
            f"{_render_section_body(sec_key, sections_data[sec_key])}"
            "</section>"
        )

    fbar_html = ""
    fb = fig.get("falsification_bar")
    if isinstance(fb, dict):
        fbar_html = (
            '<div class="falsification-box" data-role="falsification-bar">'
            "<h4>反证栏（poteto 硬门禁）</h4><ul>"
            f'<li><strong>反证条件：</strong>{_esc(fb.get("falsifier", ""))}</li>'
            f'<li><strong>失败判据：</strong>{_esc(fb.get("failure_condition", ""))}</li>'
            f'<li><strong>未知与客观边界：</strong>{_esc(fb.get("unknowns", ""))}</li>'
            "</ul></div>"
        )

    panel_hidden = "" if is_first else " hidden"
    done_attr = "true" if _is_figure_done(fig) else "false"
    return (
        f'<section id="panel-{fig_id}" class="fig-panel" data-fig-id="{fig_id}" data-fig-done="{done_attr}"{panel_hidden}>'
        f'<div class="panel-head"><h2>{_esc(fig.get("label", fig_id))} · {_esc(fig.get("title", ""))}</h2>'
        f'<p class="panel-sub">{_esc(fig.get("subtitle", ""))}</p></div>'
        '<div class="compare-grid">'
        '<div class="col-box"><div class="col-bar"><span class="col-title">论文原图</span>'
        '<span class="col-meta">点击放大灯箱</span></div>'
        f'<div class="img-stage">{orig_stage}</div>'
        f'<div class="caption-note">{orig_cap}</div></div>'
        '<div class="col-box"><div class="col-bar">'
        f'<span class="col-title" data-repro-title-for="{fig_id}">{_esc(first_rv.get("panel_title", "1:1 模拟复现"))}</span>'
        f"{seg_html}</div>"
        f'<div class="img-stage">{"".join(repro_imgs_html)}</div>'
        f'<div class="caption-note" data-repro-cap-for="{fig_id}">{_esc(first_rv.get("caption", ""))}</div></div>'
        "</div>"
        f"{verdict_html}{''.join(sections_html)}{fbar_html}"
        "</section>"
    )


def build_audit_gallery_html(
    spec: dict[str, Any],
    output_html: str | Path | None = None,
    *,
    emit_manifest: str | Path | None = None,
    playwright_receipt: dict[str, Any] | None = None,
    verification_receipt: dict[str, Any] | None = None,
    allow_stale_backrefs: bool = False,
) -> dict[str, Any]:
    """Build a self-contained single-file Base64 1:1 5-section HTML audit gallery and optional closeout manifest."""
    figures = spec.get("figures") or []
    if not isinstance(figures, list) or not figures:
        raise ValueError("spec['figures'] must be a non-empty list")

    tabs, panels, fig_index, panel_texts = [], [], [], {}
    for idx, fig in enumerate(figures):
        fid = str(fig.get("fig_id") or "").strip()
        if not fid:
            raise ValueError(f"Figure at index {idx} missing non-empty 'fig_id'")
        is_done = _is_figure_done(fig)
        tabs.append(
            f'<button type="button" class="fig-tab" data-target="panel-{_esc(fid)}" '
            f'aria-selected="{"true" if idx == 0 else "false"}">'
            f'{_esc(fig.get("label", fid))}'
            f'<span class="tab-state {"tab-done" if is_done else "tab-todo"}">'
            f'{"✓" if is_done else "○"}</span></button>'
        )
        panel_html = _render_figure_panel(fig, is_first=(idx == 0))
        panels.append(panel_html)
        panel_texts[fid] = html.unescape(_HTML_TAG_RE.sub(" ", panel_html))
        fig_index.append({
            "fig_id": fid,
            "label": str(fig.get("label", fid)),
            "has_ae": bool(fig.get("has_ae", False)),
            "done": is_done,
            "status": "done" if is_done else "todo",
        })

    if not allow_stale_backrefs:
        stale_hits = find_stale_done_figure_backrefs(panel_texts, fig_index)
        if stale_hits:
            summary = "; ".join(f"{h['source_fig_id']}->Fig.{h['target_num']} ({h['snippet']})" for h in stale_hits[:5])
            raise ValueError(f"Stale backref to completed figure(s): {summary}")

    done_cnt = sum(1 for f in fig_index if f["done"])
    progress_txt = str(spec.get("progress_summary") or f"{done_cnt} / {len(figures)}")
    title_txt = str(spec.get("title") or "1:1 逐图复现精审画廊")
    case_id = str(spec.get("case_id") or "")
    engine_label = str(spec.get("engine_label") or "Itasca-GeoLab v2")

    doc = "\n".join([
        '<!DOCTYPE html>',
        '<html lang="zh-CN" class="v35-root" data-v35-theme="mist" data-v35-fs="md">',
        '<head>',
        '<meta charset="UTF-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">',
        '<meta name="color-scheme" content="light dark">',
        '<link rel="icon" href="data:,">',
        f'<meta name="geolab-audit-gallery-schema" content="{AUDIT_GALLERY_SCHEMA}">',
        f'<title>{_esc(title_txt)}</title>',
        f'<script>{AUDIT_GALLERY_INIT_JS}</script>',
        f'<style data-v35-shell>{AUDIT_GALLERY_CSS}</style>',
        '</head>',
        '<body>',
        '<header class="topbar"><div class="brand">'
        f'<h1>{_esc(title_txt)}</h1>'
        f'<span class="brand-meta">{_esc(case_id)} · {_esc(engine_label)}</span></div>'
        '<div class="topbar-right">'
        f'<div class="progress-meta">审阅进度：<strong>{_esc(progress_txt)}</strong></div>'
        '<div class="v35-ctl-group" role="group" aria-label="主题切换">'
        '<button type="button" class="v35-ctl-btn" data-set-theme="mist" aria-pressed="true">清雾</button>'
        '<button type="button" class="v35-ctl-btn" data-set-theme="paper" aria-pressed="false">暖纸</button>'
        '<button type="button" class="v35-ctl-btn" data-set-theme="dark" aria-pressed="false">深夜</button>'
        '</div>'
        '<div class="v35-ctl-group" role="group" aria-label="字号切换">'
        '<button type="button" class="v35-ctl-btn" data-set-fs="sm" aria-pressed="false">A-</button>'
        '<button type="button" class="v35-ctl-btn" data-set-fs="md" aria-pressed="true">A</button>'
        '<button type="button" class="v35-ctl-btn" data-set-fs="lg" aria-pressed="false">A+</button>'
        '</div></div></header>',
        f'<nav class="rail-wrap" aria-label="图号导航"><div class="fig-rail">{"".join(tabs)}</div></nav>',
        '<main>',
        _render_upgrade_ledger(spec.get("upgrade_ledger")),
        _render_ae_disclosure(spec.get("ae_metric_disclosure")),
        "".join(panels),
        '</main>',
        '<div id="lightbox" class="modal" role="dialog" aria-modal="true" aria-label="图片放大预览">'
        '<div class="modal-inner"><div class="modal-bar">'
        '<span id="lightbox-cap" class="modal-cap"></span>'
        '<button id="lightbox-close" type="button" class="modal-close">关闭 (Esc)</button>'
        '</div><img id="lightbox-img" src="" alt="放大预览"></div></div>',
        f'<script>{AUDIT_GALLERY_JS}</script>',
        '</body>',
        '</html>',
        '',
    ])

    raw_bytes = doc.encode("utf-8")
    html_sha = hashlib.sha256(raw_bytes).hexdigest()
    html_path_str = ""
    if output_html is not None:
        out_p = Path(output_html)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(raw_bytes)
        html_path_str = str(out_p)

    manifest_doc = {
        "schema_version": AUDIT_GALLERY_MANIFEST_SCHEMA,
        "gallery_schema": AUDIT_GALLERY_SCHEMA,
        "case_id": case_id,
        "title": title_txt,
        "html_path": html_path_str,
        "html_sha256": html_sha,
        "size_bytes": len(raw_bytes),
        "figures": fig_index,
        "has_ae_figures": any(f["has_ae"] for f in fig_index),
        "ae_metric_disclosure": spec.get("ae_metric_disclosure") or {},
        "playwright_receipt": playwright_receipt or {},
        "verification_receipt": verification_receipt or {},
    }
    if emit_manifest is not None:
        mp = Path(emit_manifest)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps(manifest_doc, indent=2, ensure_ascii=False), encoding="utf-8")

    return {
        "ok": True,
        "html": doc,
        "html_path": html_path_str,
        "html_sha256": html_sha,
        "size_bytes": len(raw_bytes),
        "figure_count": len(fig_index),
        "manifest": manifest_doc,
    }
