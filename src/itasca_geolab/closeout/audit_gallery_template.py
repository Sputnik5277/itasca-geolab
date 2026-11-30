"""Canonical CSS, interactive JS, and 5-section schema for 1:1 HTML Audit Galleries (v3.5 Display Shell)."""
from __future__ import annotations

AUDIT_GALLERY_SCHEMA = "audit_gallery.v1"
AUDIT_GALLERY_MANIFEST_SCHEMA = "audit_gallery_manifest.v1"

REQUIRED_FIVE_SECTIONS: tuple[tuple[str, str], ...] = (
    ("deconstruction", "一、原图精读拆解 & 所需数据诊断"),
    ("quantitative_table", "二、逐点定量对比表"),
    ("trend_verdict", "三、趋势对不对？"),
    ("gap_root_cause", "四、差距到底在哪里？"),
    ("mcp_boundary", "五、MCP 治理边界裁定"),
)

AUDIT_GALLERY_INIT_JS = """(function(){try{var t=localStorage.getItem('v35_theme');if(t==='mist'||t==='paper'||t==='dark'){document.documentElement.setAttribute('data-v35-theme',t);}var fs=localStorage.getItem('v35_fs');if(fs==='sm'||fs==='md'||fs==='lg'){document.documentElement.setAttribute('data-v35-fs',fs);}}catch(e){}})();"""

AUDIT_GALLERY_CSS = """
  :root {
    --v35-navy: #0F2143;
    --v35-gold: #BDA566;
    --v35-gold-sm: #6E5B28;
    --bg: #DCE4E1;
    --bg-alt: #EDF3F1;
    --surface: rgba(255, 255, 255, 0.88);
    --surface-strong: rgba(237, 243, 241, 0.94);
    --glass-card: linear-gradient(145deg, rgba(255, 255, 255, 0.92) 0%, rgba(241, 247, 245, 0.86) 100%);
    --glass-rail: linear-gradient(145deg, rgba(255, 255, 255, 0.86) 0%, rgba(237, 243, 241, 0.78) 100%);
    --glass-item: linear-gradient(145deg, rgba(255, 255, 255, 0.82) 0%, rgba(242, 247, 245, 0.72) 100%);
    --topbar-bg: rgba(248, 251, 250, 0.88);
    --specular: inset 0 1.5px 1.5px 0 rgba(255, 255, 255, 0.96), inset 0 -1px 1px 0 rgba(189, 165, 102, 0.18);
    --elev-1: 0 14px 36px -12px rgba(15, 33, 67, 0.16), 0 3px 10px -2px rgba(15, 33, 67, 0.06);
    --elev-2: 0 8px 22px -8px rgba(15, 33, 67, 0.12), 0 2px 6px -1px rgba(15, 33, 67, 0.05);
    --border: rgba(15, 33, 67, 0.17);
    --border-soft: rgba(15, 33, 67, 0.10);
    --text: #1C2933;
    --text-muted: #4E5F6A;
    --title: #0F2143;
    --accent: #1A4B6E;
    --accent-soft: rgba(189, 165, 102, 0.16);
    --code-bg: rgba(15, 33, 67, 0.06);
    --ok: #15803D;
    --ok-bg: rgba(21, 128, 61, 0.11);
    --warn: #9A5B00;
    --warn-bg: rgba(180, 83, 9, 0.12);
    --bad: #B42318;
    --bad-bg: rgba(180, 35, 24, 0.11);
    --glow-op: 0.24;
    --font-sans: -apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI", sans-serif;
    --font-mono: ui-monospace, "SF Mono", SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --text-h1: 20px;
    --text-h2: 16px;
    --text-body: 14.5px;
    --text-xs: 12.5px;
    --ease: cubic-bezier(0.22, 1, 0.36, 1);
  }
  html.v35-root[data-v35-theme="mist"] { color-scheme: light; }
  html.v35-root[data-v35-theme="paper"] {
    color-scheme: light;
    --v35-gold-sm: #6E5B28;
    --bg: #EFE9DD;
    --bg-alt: #F6F1E6;
    --surface: rgba(254, 252, 247, 0.92);
    --surface-strong: rgba(245, 240, 230, 0.94);
    --glass-card: linear-gradient(145deg, rgba(254, 252, 247, 0.95) 0%, rgba(248, 244, 235, 0.90) 100%);
    --glass-rail: linear-gradient(145deg, rgba(253, 250, 244, 0.90) 0%, rgba(245, 240, 230, 0.84) 100%);
    --glass-item: linear-gradient(145deg, rgba(255, 253, 249, 0.86) 0%, rgba(247, 242, 232, 0.76) 100%);
    --topbar-bg: rgba(250, 247, 240, 0.90);
    --specular: inset 0 1.5px 1.5px 0 rgba(255, 255, 255, 0.96), inset 0 -1px 1px 0 rgba(168, 144, 96, 0.18);
    --border: rgba(60, 52, 36, 0.20);
    --border-soft: rgba(60, 52, 36, 0.12);
    --text: #222723;
    --text-muted: #57615B;
    --title: #1B241E;
    --accent: #235347;
    --code-bg: rgba(60, 52, 36, 0.07);
    --glow-op: 0.10;
  }
  html.v35-root[data-v35-theme="dark"] {
    color-scheme: dark;
    --v35-gold-sm: #D1B878;
    --bg: #0B121C;
    --bg-alt: #101A28;
    --surface: rgba(20, 31, 49, 0.88);
    --surface-strong: rgba(29, 44, 68, 0.92);
    --glass-card: linear-gradient(145deg, rgba(22, 34, 54, 0.88) 0%, rgba(13, 22, 36, 0.82) 100%);
    --glass-rail: linear-gradient(145deg, rgba(20, 31, 49, 0.86) 0%, rgba(12, 20, 33, 0.80) 100%);
    --glass-item: linear-gradient(145deg, rgba(255, 255, 255, 0.065) 0%, rgba(255, 255, 255, 0.03) 100%);
    --topbar-bg: rgba(16, 26, 40, 0.88);
    --specular: inset 0 1px 1px 0 rgba(255, 255, 255, 0.16), inset 0 -1px 1px 0 rgba(0, 0, 0, 0.45);
    --elev-1: 0 18px 44px -10px rgba(0, 0, 0, 0.55), 0 4px 14px rgba(0, 0, 0, 0.35);
    --elev-2: 0 10px 26px -8px rgba(0, 0, 0, 0.45), 0 2px 8px rgba(0, 0, 0, 0.28);
    --border: rgba(255, 255, 255, 0.18);
    --border-soft: rgba(255, 255, 255, 0.10);
    --text: #E6ECF2;
    --text-muted: #A9B8CA;
    --title: #F5F7FA;
    --accent: #D1B878;
    --code-bg: rgba(255, 255, 255, 0.08);
    --ok: #6EE7B7;
    --ok-bg: rgba(16, 185, 129, 0.18);
    --warn: #FCD34D;
    --warn-bg: rgba(245, 158, 11, 0.18);
    --bad: #FCA5A5;
    --bad-bg: rgba(239, 68, 68, 0.18);
    --glow-op: 0.22;
  }
  @media (prefers-color-scheme: dark) {
    html.v35-root:not([data-v35-theme="mist"]):not([data-v35-theme="paper"]) {
      color-scheme: dark;
      --v35-gold-sm: #D1B878;
      --bg: #0B121C;
      --bg-alt: #101A28;
      --surface: rgba(20, 31, 49, 0.88);
      --surface-strong: rgba(29, 44, 68, 0.92);
      --glass-card: linear-gradient(145deg, rgba(22, 34, 54, 0.88) 0%, rgba(13, 22, 36, 0.82) 100%);
      --glass-rail: linear-gradient(145deg, rgba(20, 31, 49, 0.86) 0%, rgba(12, 20, 33, 0.80) 100%);
      --glass-item: linear-gradient(145deg, rgba(255, 255, 255, 0.065) 0%, rgba(255, 255, 255, 0.03) 100%);
      --topbar-bg: rgba(16, 26, 40, 0.88);
      --specular: inset 0 1px 1px 0 rgba(255, 255, 255, 0.16), inset 0 -1px 1px 0 rgba(0, 0, 0, 0.45);
      --border: rgba(255, 255, 255, 0.18);
      --border-soft: rgba(255, 255, 255, 0.10);
      --text: #E6ECF2;
      --text-muted: #A9B8CA;
      --title: #F5F7FA;
      --accent: #D1B878;
      --code-bg: rgba(255, 255, 255, 0.08);
      --ok: #6EE7B7;
      --ok-bg: rgba(16, 185, 129, 0.18);
      --warn: #FCD34D;
      --warn-bg: rgba(245, 158, 11, 0.18);
      --bad: #FCA5A5;
      --bad-bg: rgba(239, 68, 68, 0.18);
      --glow-op: 0.22;
    }
  }
  html.v35-root[data-v35-fs="sm"] { --text-h1: 19px; --text-h2: 15px; --text-body: 13.5px; --text-xs: 12px; }
  html.v35-root[data-v35-fs="lg"] { --text-h1: 22px; --text-h2: 18px; --text-body: 16px; --text-xs: 13.5px; }
  * { box-sizing: border-box; }
  [hidden] { display: none !important; }
  html, body {
    margin: 0; padding: 0; background: var(--bg); color: var(--text);
    font-family: var(--font-sans); font-size: var(--text-body); line-height: 1.64;
    font-variant-numeric: tabular-nums; -webkit-font-smoothing: antialiased;
    overflow-x: clip;
  }
  body::before {
    content: ""; position: fixed; inset: 0; z-index: -1; pointer-events: none;
    background:
      radial-gradient(50vw 40vw at 4% 4%, var(--v35-navy) 0%, transparent 68%),
      radial-gradient(30vw 26vw at 99% 2%, rgba(189, 165, 102, 0.30) 0%, transparent 62%),
      radial-gradient(50vw 42vw at 88% 92%, #5A8FA8 0%, transparent 68%),
      radial-gradient(42vw 36vw at 6% 96%, #7E9F8E 0%, transparent 65%);
    opacity: var(--glow-op); filter: blur(44px);
  }
  .topbar {
    position: sticky; top: 0; z-index: 40; background: var(--topbar-bg);
    backdrop-filter: blur(18px) saturate(140%); -webkit-backdrop-filter: blur(18px) saturate(140%);
    border-bottom: 1px solid var(--border); box-shadow: var(--specular);
    padding: 10px 24px; display: flex; align-items: center; justify-content: space-between;
    gap: 12px; flex-wrap: wrap;
  }
  .brand { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; max-width: 100%; }
  .brand h1 { margin: 0; font-size: var(--text-h1); font-weight: 700; letter-spacing: -0.01em; color: var(--title); overflow-wrap: anywhere; }
  .brand-meta { font-size: var(--text-xs); color: var(--text-muted); font-family: var(--font-mono); overflow-wrap: anywhere; }
  .topbar-right { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
  .progress-meta { font-size: var(--text-xs); color: var(--text-muted); font-weight: 600; }
  .progress-meta strong { color: var(--v35-gold-sm); }
  .v35-ctl-group {
    display: inline-flex; align-items: center; gap: 2px; padding: 3px;
    border-radius: 10px; background: var(--glass-item); border: 1px solid var(--border);
  }
  .v35-ctl-btn {
    appearance: none; border: 0; background: transparent; color: var(--text-muted);
    font-family: var(--font-sans); font-size: var(--text-xs); font-weight: 600;
    padding: 4px 9px; border-radius: 7px; cursor: pointer;
    transition: opacity 160ms var(--ease), transform 160ms var(--ease);
  }
  .v35-ctl-btn:hover { color: var(--title); }
  .v35-ctl-btn[aria-pressed="true"] { background: var(--v35-navy); color: #F5F7FA; }
  html.v35-root[data-v35-theme="dark"] .v35-ctl-btn[aria-pressed="true"] { background: var(--v35-gold); color: #0F2143; }
  .rail-wrap {
    border-bottom: 1px solid var(--border-soft); background: var(--glass-rail);
    backdrop-filter: blur(14px); -webkit-backdrop-filter: blur(14px);
    padding: 8px 24px; overflow-x: auto;
  }
  .fig-rail { display: flex; gap: 6px; min-width: max-content; }
  .fig-tab {
    appearance: none; border: 1px solid transparent; background: transparent; color: var(--text-muted);
    font-family: var(--font-sans); font-size: var(--text-xs); padding: 6px 12px; border-radius: 9px;
    cursor: pointer; display: inline-flex; align-items: center; gap: 6px;
    transition: opacity 160ms var(--ease), transform 160ms var(--ease);
  }
  .fig-tab:hover { background: var(--glass-item); color: var(--title); }
  .fig-tab[aria-selected="true"] {
    background: var(--glass-card); color: var(--title); border-color: var(--v35-gold);
    box-shadow: var(--specular); font-weight: 700;
  }
  .fig-tab:focus-visible, .seg-btn:focus-visible, .v35-ctl-btn:focus-visible, .modal-close:focus-visible, summary:focus-visible {
    outline: 2px solid var(--v35-gold); outline-offset: 2px;
  }
  .tab-state { font-size: 11.5px; font-weight: 600; }
  .tab-done { color: var(--ok); }
  .tab-todo { color: var(--text-muted); }
  main { max-width: 1480px; margin: 0 auto; padding: 20px 24px 96px; }
  .panel-head { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; flex-wrap: wrap; margin-bottom: 16px; }
  .panel-head h2 { margin: 0; font-size: var(--text-h2); font-weight: 700; color: var(--title); overflow-wrap: anywhere; }
  .panel-sub { margin: 0; font-size: var(--text-xs); color: var(--text-muted); overflow-wrap: anywhere; }
  .addon-summary {
    margin: 0 0 18px 0; background: var(--glass-card); backdrop-filter: blur(16px);
    border: 1px solid var(--border); border-left: 4px solid var(--v35-gold);
    border-radius: 14px; padding: 14px 18px; color: var(--text);
    box-shadow: var(--elev-2), var(--specular);
  }
  .addon-summary summary {
    cursor: pointer; font-weight: 700; font-size: var(--text-body); color: var(--title); list-style: none;
    display: flex; flex-wrap: wrap; align-items: center; gap: 8px;
  }
  .addon-summary summary::-webkit-details-marker { display: none; }
  .addon-badge {
    display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 11.5px; font-weight: 700;
    background: var(--ok-bg); color: var(--ok); border: 1px solid var(--border);
  }
  .addon-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; margin-top: 12px; }
  .addon-box {
    background: var(--glass-item); border: 1px solid var(--border-soft);
    border-radius: 10px; padding: 10px 12px; font-size: var(--text-xs); line-height: 1.58; overflow-wrap: anywhere;
  }
  .addon-box h4 { margin: 0 0 6px 0; font-size: var(--text-body); color: var(--title); }
  .addon-box ul { margin: 0; padding-left: 16px; }
  .addon-box li { margin-bottom: 4px; }
  .ae-disclosure-banner {
    margin: 0 0 18px 0; padding: 10px 14px; border-radius: 10px;
    background: var(--warn-bg); border: 1px solid var(--border); border-left: 4px solid var(--warn);
    color: var(--warn); font-size: var(--text-xs); overflow-wrap: anywhere;
  }
  .compare-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 18px; align-items: start; margin-bottom: 24px; }
  .col-box {
    border: 1px solid var(--border); border-radius: 14px; background: var(--glass-card);
    backdrop-filter: blur(16px); box-shadow: var(--elev-1), var(--specular);
    overflow: hidden; min-width: 0;
  }
  .col-bar {
    padding: 10px 14px; background: var(--glass-rail); border-bottom: 1px solid var(--border-soft);
    display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  }
  .col-title { font-size: var(--text-body); font-weight: 700; color: var(--title); overflow-wrap: anywhere; }
  .col-meta { font-size: var(--text-xs); color: var(--text-muted); }
  .seg-group {
    display: inline-flex; background: var(--glass-item); border: 1px solid var(--border-soft);
    padding: 3px; border-radius: 8px; gap: 2px; flex-wrap: wrap; max-width: 100%;
  }
  .seg-btn {
    appearance: none; border: 0; background: transparent; color: var(--text-muted);
    font-family: var(--font-sans); font-size: var(--text-xs); font-weight: 600;
    padding: 4px 10px; border-radius: 6px; cursor: pointer; transition: opacity 160ms var(--ease);
  }
  .seg-btn[aria-pressed="true"] { background: var(--v35-navy); color: #F5F7FA; }
  html.v35-root[data-v35-theme="dark"] .seg-btn[aria-pressed="true"] { background: var(--v35-gold); color: #0F2143; }
  .img-stage { padding: 12px; background: #FFFFFF !important; color: #1C2933; display: flex; flex-direction: column; gap: 8px; }
  .orig-pair { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 10px; align-items: end; }
  .orig-sub { display: flex; flex-direction: column; align-items: center; gap: 4px; min-width: 0; background: #FFFFFF !important; }
  .img-stage img { width: 100%; height: auto; display: block; border-radius: 2px; background: #FFFFFF; }
  .zoomable { cursor: zoom-in; transition: opacity 160ms var(--ease); }
  .zoomable:hover { opacity: 0.94; }
  .caption-note {
    padding: 10px 14px 12px; border-top: 1px solid var(--border-soft); background: var(--glass-item);
    font-size: var(--text-xs); color: var(--text-muted); overflow-wrap: anywhere;
  }
  .caption-note strong { color: var(--title); }
  .audit-section {
    padding: 20px 22px; margin-top: 20px; border-radius: 16px;
    background: var(--glass-card); backdrop-filter: blur(16px);
    border: 1px solid var(--border); box-shadow: var(--elev-2), var(--specular);
  }
  .audit-section h3 { margin: 0 0 12px; font-size: var(--text-h2); font-weight: 700; color: var(--title); }
  .two-col-prose { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 24px; }
  .prose-block { min-width: 0; overflow-wrap: anywhere; }
  .prose-block h4 { margin: 0 0 8px; font-size: var(--text-body); font-weight: 700; color: var(--title); }
  .prose-block ul { margin: 0; padding-left: 18px; }
  .prose-block li { margin-bottom: 7px; }
  .verdict-grid {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 14px;
    padding: 14px 18px; background: var(--glass-card); border: 1px solid var(--border);
    border-left: 4px solid var(--v35-gold); border-radius: 14px; box-shadow: var(--elev-2), var(--specular);
    margin-bottom: 18px;
  }
  .verdict-item { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .verdict-label { font-size: var(--text-xs); color: var(--text-muted); }
  .verdict-val { font-size: var(--text-h2); font-weight: 700; color: var(--title); overflow-wrap: anywhere; }
  .verdict-note { font-size: var(--text-xs); color: var(--text-muted); overflow-wrap: anywhere; }
  .table-wrap { overflow-x: auto; max-width: 100%; margin-bottom: 16px; }
  table { width: 100%; border-collapse: collapse; font-size: var(--text-body); }
  th, td { padding: 8px 10px; border-bottom: 1px solid var(--border-soft); text-align: left; }
  thead th { background: var(--glass-rail); color: var(--text-muted); font-size: var(--text-xs); font-weight: 700; border-bottom: 1px solid var(--border); }
  .status-cell { font-size: var(--text-xs); font-weight: 700; padding: 2px 8px; border-radius: 6px; display: inline-block; white-space: nowrap; }
  .st-ok { color: var(--ok); background: var(--ok-bg); }
  .st-warn { color: var(--warn); background: var(--warn-bg); }
  .st-bad { color: var(--bad); background: var(--bad-bg); }
  .gap-list { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 14px; }
  .gap-item {
    padding: 12px 14px; background: var(--glass-item); border: 1px solid var(--border-soft);
    border-left: 3px solid var(--border); border-radius: 8px; min-width: 0; overflow-wrap: anywhere;
  }
  .gap-item.gap-major { border-left-color: var(--bad); }
  .gap-item.gap-mid { border-left-color: var(--warn); }
  .gap-item.gap-minor { border-left-color: var(--ok); }
  .gap-item h4 { margin: 0 0 6px; font-size: var(--text-body); font-weight: 700; color: var(--title); }
  .gap-item p { margin: 0 0 6px; color: var(--text-muted); }
  .falsification-box {
    margin-top: 22px; padding: 14px 18px; border-radius: 12px;
    background: var(--glass-item); border: 1px solid var(--border); border-left: 4px solid var(--v35-gold);
    font-size: var(--text-xs); overflow-wrap: anywhere;
  }
  .falsification-box h4 { margin: 0 0 6px; font-size: var(--text-body); color: var(--title); }
  .falsification-box ul { margin: 0; padding-left: 18px; }
  .falsification-box li { margin-bottom: 4px; }
  .modal {
    position: fixed; inset: 0; background: rgba(11, 18, 28, 0.86); backdrop-filter: blur(6px); z-index: 100;
    display: none; align-items: center; justify-content: center; padding: 20px;
  }
  .modal.open { display: flex; }
  .modal-inner {
    max-width: 96vw; max-height: 92vh; background: #FFFFFF; color: #1C2933;
    border-radius: 12px; border: 1px solid rgba(189, 165, 102, 0.45);
    padding: 12px; display: flex; flex-direction: column; gap: 8px;
  }
  .modal-bar { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
  .modal-cap { font-size: var(--text-xs); color: #3A4B56; font-weight: 600; overflow-wrap: anywhere; }
  .modal-close {
    appearance: none; border: 1px solid #CBD5E1; background: #F1F5F9; color: #0F2143;
    font-size: var(--text-xs); font-weight: 700; padding: 6px 12px; border-radius: 6px; cursor: pointer;
  }
  .modal img { max-width: 92vw; max-height: 82vh; width: auto; height: auto; display: block; background: #FFFFFF; }
  @media (max-width: 1024px) {
    .compare-grid, .two-col-prose, .gap-list { grid-template-columns: 1fr; }
  }
  @media (max-width: 860px) {
    .fig-tab, .seg-btn, .v35-ctl-btn, .modal-close { min-height: 44px; }
    .topbar, .rail-wrap, main { padding-left: 14px; padding-right: 14px; }
    .audit-section { padding: 16px 14px; }
    .orig-pair, .verdict-grid { grid-template-columns: 1fr; }
    .table-wrap table { table-layout: fixed; }
    .table-wrap th, .table-wrap td { padding: 6px 5px; font-size: 11px; overflow-wrap: anywhere; word-break: break-word; }
  }
  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after { animation: none !important; transition: none !important; }
  }
"""

AUDIT_GALLERY_JS = """
  (function () {
    const root = document.documentElement;
    const themeBtns = Array.from(document.querySelectorAll('[data-set-theme]'));
    const fsBtns = Array.from(document.querySelectorAll('[data-set-fs]'));
    function applyTheme(t, persist) {
      if (t !== 'mist' && t !== 'paper' && t !== 'dark') t = 'mist';
      root.setAttribute('data-v35-theme', t);
      themeBtns.forEach(b => b.setAttribute('aria-pressed', b.getAttribute('data-set-theme') === t ? 'true' : 'false'));
      if (persist) { try { localStorage.setItem('v35_theme', t); } catch (e) {} }
    }
    function applyFs(fs, persist) {
      if (fs !== 'sm' && fs !== 'md' && fs !== 'lg') fs = 'md';
      root.setAttribute('data-v35-fs', fs);
      fsBtns.forEach(b => b.setAttribute('aria-pressed', b.getAttribute('data-set-fs') === fs ? 'true' : 'false'));
      if (persist) { try { localStorage.setItem('v35_fs', fs); } catch (e) {} }
    }
    applyTheme(root.getAttribute('data-v35-theme') || 'mist', false);
    applyFs(root.getAttribute('data-v35-fs') || 'md', false);
    themeBtns.forEach(b => b.addEventListener('click', () => applyTheme(b.getAttribute('data-set-theme'), true)));
    fsBtns.forEach(b => b.addEventListener('click', () => applyFs(b.getAttribute('data-set-fs'), true)));

    const tabs = Array.from(document.querySelectorAll('.fig-tab'));
    const panels = Array.from(document.querySelectorAll('.fig-panel'));
    function activateTab(tab) {
      tabs.forEach(t => t.setAttribute('aria-selected', t === tab ? 'true' : 'false'));
      const targetId = tab.getAttribute('data-target');
      panels.forEach(p => { p.hidden = (p.id !== targetId); });
    }
    tabs.forEach(tab => {
      tab.addEventListener('click', () => activateTab(tab));
      tab.addEventListener('keydown', e => {
        const i = tabs.indexOf(tab);
        if (e.key === 'ArrowRight') { e.preventDefault(); const n = tabs[(i + 1) % tabs.length]; n.focus(); activateTab(n); }
        if (e.key === 'ArrowLeft')  { e.preventDefault(); const p = tabs[(i - 1 + tabs.length) % tabs.length]; p.focus(); activateTab(p); }
      });
    });

    document.querySelectorAll('[data-seg-group]').forEach(group => {
      const figId = group.getAttribute('data-seg-group');
      const btns = Array.from(group.querySelectorAll('.seg-btn'));
      const imgs = Array.from(document.querySelectorAll('[data-repro-for="' + figId + '"]'));
      const titleEl = document.querySelector('[data-repro-title-for="' + figId + '"]');
      const capEl = document.querySelector('[data-repro-cap-for="' + figId + '"]');
      function selectView(viewId) {
        btns.forEach(b => {
          const active = b.getAttribute('data-view-id') === viewId;
          b.setAttribute('aria-pressed', active ? 'true' : 'false');
          if (active && titleEl && b.getAttribute('data-panel-title')) {
            titleEl.textContent = b.getAttribute('data-panel-title');
          }
          if (active && capEl && b.getAttribute('data-caption') !== null) {
            capEl.textContent = b.getAttribute('data-caption');
          }
        });
        imgs.forEach(img => { img.hidden = (img.getAttribute('data-view-id') !== viewId); });
      }
      btns.forEach(b => b.addEventListener('click', () => selectView(b.getAttribute('data-view-id'))));
    });

    const modal = document.getElementById('lightbox');
    const modalImg = document.getElementById('lightbox-img');
    const modalCap = document.getElementById('lightbox-cap');
    const modalClose = document.getElementById('lightbox-close');
    function closeModal() { if (modal) modal.classList.remove('open'); }
    document.querySelectorAll('.zoomable').forEach(img => {
      img.addEventListener('click', () => {
        if (!modal || !modalImg) return;
        modalImg.src = img.src;
        if (modalCap) modalCap.textContent = img.alt || '高清预览';
        modal.classList.add('open');
        if (modalClose) modalClose.focus();
      });
    });
    if (modalClose) modalClose.addEventListener('click', closeModal);
    if (modal) modal.addEventListener('click', e => { if (e.target === modal) closeModal(); });
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && modal && modal.classList.contains('open')) closeModal(); });
  })();
"""
