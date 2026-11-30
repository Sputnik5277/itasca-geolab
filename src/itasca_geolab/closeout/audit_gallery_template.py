"""Canonical v3.5 VitePress shell loader, gallery extra CSS/JS, and 5-section schema."""
from __future__ import annotations

import re
from pathlib import Path

AUDIT_GALLERY_SCHEMA = "audit_gallery.v1"
AUDIT_GALLERY_MANIFEST_SCHEMA = "audit_gallery_manifest.v1"
V35_SHELL_HTML_PATH = Path(__file__).resolve().parent / "assets" / "v35_shell.html"

REQUIRED_FIVE_SECTIONS: tuple[tuple[str, str], ...] = (
    ("deconstruction", "一、原图拆解 & 数据诊断"),
    ("quantitative_table", "二、定量对比表"),
    ("trend_verdict", "三、趋势对不对"),
    ("gap_root_cause", "四、差距在哪？"),
    ("mcp_boundary", "五、MCP 边界与治理"),
)

AUDIT_GALLERY_INIT_JS = (
    "(function(){try{var t=localStorage.getItem('v35_theme');"
    "if(t==='mist'||t==='paper'||t==='dark'){document.documentElement.setAttribute('data-v35-theme',t);}"
    "var fs=localStorage.getItem('v35_fs');"
    "if(fs==='sm'||fs==='md'||fs==='lg'){document.documentElement.setAttribute('data-v35-fs',fs);}"
    "}catch(e){}})();"
)

AUDIT_GALLERY_EXTRA_CSS = """
  :root {
    --v35-navy: #0F2143;
    --v35-gold: #BDA566;
    --v35-gold-sm: #6E5B28;
    --surface: var(--v35-glass-card, rgba(255, 255, 255, 0.90));
    --glass-card: var(--v35-glass-card, linear-gradient(145deg, rgba(255,255,255,.92), rgba(241,247,245,.86)));
    --glass-item: var(--v35-glass-item, linear-gradient(145deg, rgba(255,255,255,.82), rgba(242,247,245,.72)));
    --specular: var(--v35-specular, inset 0 1px 1px rgba(255,255,255,.9));
    --elev-1: var(--v35-elev-1, 0 12px 32px -12px rgba(15,33,67,.16));
    --elev-2: var(--v35-elev-2, 0 6px 18px -8px rgba(15,33,67,.12));
    --border: var(--v35-border, rgba(15,33,67,.17));
    --border-soft: var(--v35-divider, rgba(15,33,67,.10));
    --text: var(--v35-ink, #1C2933);
    --text-muted: var(--v35-mut, #4E5F6A);
    --title: var(--v35-title, #0F2143);
    --accent: var(--v35-link, #1A4B6E);
    --code-bg: var(--v35-code-bg, rgba(15,33,67,.06));
    --ok: #15803D;
    --ok-bg: rgba(21, 128, 61, 0.11);
    --warn: #9A5B00;
    --warn-bg: rgba(180, 83, 9, 0.12);
    --bad: #B42318;
    --bad-bg: rgba(180, 35, 24, 0.11);
    --text-h1: 20px;
    --text-h2: 16px;
    --text-body: 14.5px;
    --text-xs: 12.5px;
    --ease: cubic-bezier(0.22, 1, 0.36, 1);
  }
  html.v35-root[data-v35-theme="dark"] {
    --ok: #6EE7B7; --ok-bg: rgba(16, 185, 129, 0.18);
    --warn: #FCD34D; --warn-bg: rgba(245, 158, 11, 0.18);
    --bad: #FCA5A5; --bad-bg: rgba(239, 68, 68, 0.18);
  }
  [hidden] { display: none !important; }
  body.v35-active .v35-main { max-width: 1220px !important; padding-bottom: 96px !important; }
  .rail-wrap {
    margin: 14px 0 18px; padding: 8px 10px; border-radius: 14px;
    border: 1px solid var(--border-soft); background: var(--v35-glass-rail, var(--glass-item));
    box-shadow: var(--elev-2); overflow-x: auto;
  }
  .fig-rail { display: flex; gap: 6px; min-width: max-content; }
  .fig-tab {
    appearance: none; border: 1px solid transparent; background: transparent; color: var(--text-muted);
    font-family: var(--v35-sans, sans-serif); font-size: var(--text-xs); padding: 6px 12px; border-radius: 9px;
    cursor: pointer; display: inline-flex; align-items: center; gap: 6px;
    transition: opacity 160ms var(--ease), transform 160ms var(--ease);
  }
  .fig-tab:hover { background: var(--glass-item); color: var(--title); }
  .fig-tab[aria-selected="true"] {
    background: var(--glass-card); color: var(--title); border-color: var(--v35-gold);
    box-shadow: var(--specular); font-weight: 700;
  }
  .tab-state { font-size: 11px; padding: 1px 6px; border-radius: 999px; font-weight: 700; }
  .tab-done { background: var(--ok-bg); color: var(--ok); }
  .tab-todo { background: var(--warn-bg); color: var(--warn); }
  .addon-summary {
    margin-bottom: 18px; background: var(--glass-card); border: 1px solid var(--border);
    border-radius: 14px; box-shadow: var(--elev-2); padding: 12px 16px;
  }
  .addon-summary summary {
    cursor: pointer; list-style: none; display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
    font-weight: 700; font-size: var(--text-body); color: var(--title);
  }
  .addon-badge {
    display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700;
    background: var(--ok-bg); color: var(--ok);
  }
  .addon-grid {
    margin-top: 12px; display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px;
  }
  .addon-box {
    background: var(--glass-item); border: 1px solid var(--border-soft); border-radius: 10px;
    padding: 10px 12px; font-size: var(--text-xs); overflow-wrap: anywhere;
  }
  .addon-box h4 { margin: 0 0 6px; font-size: var(--text-xs); color: var(--title); }
  .addon-box ul { margin: 0; padding-left: 16px; }
  .ae-disclosure-banner {
    margin-top: 12px; padding: 12px 16px; border-radius: 12px;
    background: var(--warn-bg); border: 1px solid var(--v35-gold); color: var(--text);
    font-size: var(--text-xs); overflow-wrap: anywhere;
  }
  .panel-head { margin-bottom: 14px; }
  .panel-head h2 { margin: 0 0 4px; font-size: var(--text-h2); font-weight: 700; color: var(--title); overflow-wrap: anywhere; }
  .panel-sub { margin: 0; font-size: var(--text-xs); color: var(--text-muted); overflow-wrap: anywhere; }
  .compare-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; margin-bottom: 18px; }
  .col-box {
    background: var(--glass-card); border: 1px solid var(--border); border-radius: 14px;
    padding: 12px; box-shadow: var(--elev-1); display: flex; flex-direction: column; min-width: 0;
  }
  .col-bar { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; }
  .col-title { font-size: var(--text-xs); font-weight: 700; color: var(--title); }
  .col-meta { font-size: 11px; color: var(--text-muted); }
  .seg-group { display: inline-flex; gap: 4px; padding: 2px; border-radius: 8px; background: var(--glass-item); border: 1px solid var(--border-soft); }
  .seg-btn {
    appearance: none; border: 0; background: transparent; color: var(--text-muted);
    font-size: 11.5px; font-weight: 600; padding: 4px 10px; border-radius: 6px; cursor: pointer;
  }
  .seg-btn[aria-pressed="true"] { background: var(--v35-navy); color: #F5F7FA; }
  html.v35-root[data-v35-theme="dark"] .seg-btn[aria-pressed="true"] { background: var(--v35-gold); color: #0F2143; }
  .img-stage {
    background: #FFFFFF !important; border: 1px solid var(--border-soft); border-radius: 10px; padding: 8px;
    display: flex; align-items: center; justify-content: center; min-height: 220px; overflow: hidden;
  }
  .img-stage img {
    max-width: 100%; max-height: 460px; width: auto; height: auto; display: block;
    object-fit: contain; cursor: zoom-in; background: #FFFFFF;
  }
  .orig-pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; width: 100%; }
  .orig-sub { display: flex; flex-direction: column; align-items: center; gap: 4px; }
  .orig-sub span { font-size: 11px; color: #3A4B56; font-weight: 600; text-align: center; }
  .caption-note { margin-top: 8px; font-size: var(--text-xs); color: var(--text-muted); overflow-wrap: anywhere; }
  .verdict-grid {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-bottom: 18px;
  }
  .verdict-item {
    background: var(--glass-item); border: 1px solid var(--border); border-radius: 12px;
    padding: 12px 14px; display: flex; flex-direction: column; gap: 4px;
  }
  .verdict-label { font-size: 11px; font-weight: 700; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.04em; }
  .verdict-val { font-size: 18px; font-weight: 700; color: var(--title); }
  .verdict-note { font-size: var(--text-xs); color: var(--text-muted); overflow-wrap: anywhere; }
  .audit-section {
    background: var(--glass-card); border: 1px solid var(--border); border-radius: 14px;
    padding: 16px 20px; margin-top: 16px; box-shadow: var(--elev-2);
  }
  .audit-section h3 { margin: 0 0 10px; font-size: var(--text-body); font-weight: 700; color: var(--title); }
  .two-col-prose { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
  .prose-block {
    background: var(--glass-item); border: 1px solid var(--border-soft); border-radius: 10px;
    padding: 12px 14px; min-width: 0; overflow-wrap: anywhere;
  }
  .prose-block h4 { margin: 0 0 8px; font-size: var(--text-xs); font-weight: 700; color: var(--title); }
  .prose-block ul { margin: 0; padding-left: 18px; font-size: var(--text-xs); }
  .prose-block li { margin-bottom: 4px; }
  .table-wrap { width: 100%; max-width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; }
  .trend-table { width: 100%; border-collapse: collapse; font-size: var(--text-xs); }
  .trend-table th, .trend-table td {
    padding: 8px 10px; border-bottom: 1px solid var(--border-soft); text-align: left; vertical-align: top;
    overflow-wrap: anywhere;
  }
  .trend-table th { font-weight: 700; color: var(--title); background: var(--glass-item); }
  .status-cell { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; }
  .st-ok { background: var(--ok-bg); color: var(--ok); }
  .st-warn { background: var(--warn-bg); color: var(--warn); }
  .st-bad { background: var(--bad-bg); color: var(--bad); }
  .gap-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .gap-item {
    padding: 12px 14px; background: var(--glass-item); border: 1px solid var(--border-soft);
    border-left: 3px solid var(--border); border-radius: 8px; min-width: 0; overflow-wrap: anywhere;
  }
  .gap-item.gap-major { border-left-color: var(--bad); }
  .gap-item.gap-mid { border-left-color: var(--warn); }
  .gap-item.gap-minor { border-left-color: var(--ok); }
  .gap-item h4 { margin: 0 0 6px; font-size: var(--text-body); font-weight: 700; color: var(--title); }
  .gap-item p { margin: 0 0 6px; color: var(--text-muted); font-size: var(--text-xs); }
  .falsification-box {
    margin-top: 18px; padding: 14px 18px; border-radius: 12px;
    background: var(--glass-item); border: 1px solid var(--border); border-left: 4px solid var(--v35-gold);
    font-size: var(--text-xs); overflow-wrap: anywhere;
  }
  .falsification-box h4 { margin: 0 0 6px; font-size: var(--text-body); color: var(--title); }
  .falsification-box ul { margin: 0; padding-left: 18px; }
  .falsification-box li { margin-bottom: 4px; }
  @media (max-width: 1024px) { .compare-grid, .two-col-prose, .gap-list { grid-template-columns: 1fr; } }
  @media (max-width: 860px) {
    .fig-tab, .seg-btn, .v35-seg, .v35-btn, .v35-lb-btn { min-height: 44px; }
    .audit-section { padding: 14px 12px; }
    .orig-pair, .verdict-grid { grid-template-columns: 1fr; }
    .table-wrap table { table-layout: fixed; }
    .table-wrap th, .table-wrap td { padding: 6px 5px; font-size: 11px; overflow-wrap: anywhere; word-break: break-word; }
  }
"""

AUDIT_GALLERY_JS = """
  (function () {
    const tabs = Array.from(document.querySelectorAll('.fig-tab'));
    const panels = Array.from(document.querySelectorAll('.fig-panel'));
    function fallbackActivate(targetId) {
      panels.forEach(p => { p.hidden = (p.id !== targetId); });
      tabs.forEach(b => b.setAttribute('aria-selected', b.getAttribute('data-target') === targetId ? 'true' : 'false'));
    }
    tabs.forEach(b => b.addEventListener('click', () => {
      const targetId = b.getAttribute('data-target');
      if (typeof window.__v35ActivatePanel === 'function') {
        window.__v35ActivatePanel(targetId, { noScroll: true });
      } else {
        fallbackActivate(targetId);
      }
    }));

    document.querySelectorAll('.seg-group').forEach(grp => {
      const figId = grp.getAttribute('data-seg-group');
      const btns = Array.from(grp.querySelectorAll('.seg-btn'));
      const imgs = Array.from(document.querySelectorAll('[data-repro-for="' + figId + '"]'));
      const titleEl = document.querySelector('[data-repro-title-for="' + figId + '"]');
      const capEl = document.querySelector('[data-repro-cap-for="' + figId + '"]');
      btns.forEach(btn => btn.addEventListener('click', () => {
        const vid = btn.getAttribute('data-view-id');
        btns.forEach(x => x.setAttribute('aria-pressed', x === btn ? 'true' : 'false'));
        imgs.forEach(im => { im.hidden = (im.getAttribute('data-view-id') !== vid); });
        if (titleEl && btn.getAttribute('data-panel-title')) titleEl.textContent = btn.getAttribute('data-panel-title');
        if (capEl && btn.getAttribute('data-caption')) capEl.textContent = btn.getAttribute('data-caption');
      }));
    });
  })();
"""


def load_v35_shell_template() -> str:
    """Read the canonical v3.5 VitePress static HTML shell from closeout/assets/v35_shell.html."""
    if not V35_SHELL_HTML_PATH.is_file():
        raise FileNotFoundError(f"Missing v3.5 shell template asset: {V35_SHELL_HTML_PATH}")
    return V35_SHELL_HTML_PATH.read_text(encoding="utf-8")


def _extract_shell_styles() -> str:
    raw = load_v35_shell_template()
    blocks = re.findall(r"<style[^>]*>(.*?)</style>", raw, flags=re.S)
    return "\n".join(blocks)


AUDIT_GALLERY_CSS = _extract_shell_styles() + "\n" + AUDIT_GALLERY_EXTRA_CSS
