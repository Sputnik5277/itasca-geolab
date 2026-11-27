"""Canonical CSS, interactive JS, and 5-section schema for 1:1 HTML Audit Galleries."""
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

AUDIT_GALLERY_CSS = """
  :root {
    --bg: #FFFFFF;
    --surface: #F6F7F9;
    --surface-strong: #EDF0F5;
    --border: #D9DFE8;
    --border-soft: #E8ECF2;
    --text: #14181F;
    --text-muted: #4B5563;
    --accent: #1D4ED8;
    --accent-soft: #EFF4FF;
    --ok: #15803D;
    --ok-bg: #ECFDF3;
    --warn: #B45309;
    --warn-bg: #FFFBEB;
    --bad: #B91C1C;
    --bad-bg: #FEF2F2;
    --font-sans: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI", sans-serif;
    --font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --text-h1: 20px;
    --text-h2: 16px;
    --text-body: 14px;
    --text-xs: 12.5px;
    --ease: cubic-bezier(0.22, 1, 0.36, 1);
  }
  * { box-sizing: border-box; }
  [hidden] { display: none !important; }
  html, body {
    margin: 0; padding: 0; background: var(--bg); color: var(--text);
    font-family: var(--font-sans); font-size: var(--text-body); line-height: 1.62;
    font-variant-numeric: tabular-nums; -webkit-font-smoothing: antialiased;
    overflow-x: clip;
  }
  .topbar {
    position: sticky; top: 0; z-index: 40; background: rgba(255, 255, 255, 0.96);
    border-bottom: 1px solid var(--border); padding: 12px 24px;
    display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap;
  }
  .brand { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; max-width: 100%; }
  .brand h1 { margin: 0; font-size: var(--text-h1); font-weight: 700; letter-spacing: -0.01em; overflow-wrap: anywhere; }
  .brand-meta { font-size: var(--text-xs); color: var(--text-muted); font-family: var(--font-mono); overflow-wrap: anywhere; }
  .progress-meta { font-size: var(--text-xs); color: var(--text-muted); font-weight: 600; }
  .progress-meta strong { color: var(--accent); }
  .rail-wrap { border-bottom: 1px solid var(--border-soft); background: var(--surface); padding: 8px 24px; overflow-x: auto; }
  .fig-rail { display: flex; gap: 6px; min-width: max-content; }
  .fig-tab {
    appearance: none; border: 1px solid transparent; background: transparent; color: var(--text-muted);
    font-family: var(--font-sans); font-size: var(--text-xs); padding: 6px 11px; border-radius: 6px;
    cursor: pointer; display: inline-flex; align-items: center; gap: 6px;
    transition: opacity 160ms var(--ease), transform 160ms var(--ease);
  }
  .fig-tab:hover { background: var(--surface-strong); color: var(--text); }
  .fig-tab[aria-selected="true"] { background: var(--bg); color: var(--accent); border-color: var(--border); font-weight: 600; }
  .fig-tab:focus-visible, .seg-btn:focus-visible, .modal-close:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .tab-state { font-size: 11.5px; font-weight: 500; }
  .tab-done { color: var(--ok); }
  .tab-todo { color: #6B7280; }
  main { max-width: 1480px; margin: 0 auto; padding: 18px 24px 48px; }
  .panel-head { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; flex-wrap: wrap; margin-bottom: 14px; }
  .panel-head h2 { margin: 0; font-size: var(--text-h2); font-weight: 700; overflow-wrap: anywhere; }
  .panel-sub { margin: 0; font-size: var(--text-xs); color: var(--text-muted); overflow-wrap: anywhere; }
  .addon-summary {
    margin: 0 0 18px 0; background: linear-gradient(135deg, rgba(15, 23, 42, 0.96), rgba(30, 41, 59, 0.92));
    border: 1px solid rgba(56, 189, 248, 0.32); border-radius: 14px; padding: 14px 18px;
    color: #e2e8f0; box-shadow: 0 8px 24px rgba(15, 23, 42, 0.16);
  }
  .addon-summary summary {
    cursor: pointer; font-weight: 700; font-size: 0.96rem; color: #7dd3fc; list-style: none;
    display: flex; flex-wrap: wrap; align-items: center; gap: 8px;
  }
  .addon-summary summary::-webkit-details-marker { display: none; }
  .addon-badge {
    display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.74rem; font-weight: 700;
    background: rgba(16, 185, 129, 0.18); color: #6ee7b7; border: 1px solid rgba(16, 185, 129, 0.4);
  }
  .addon-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; margin-top: 12px; }
  .addon-box {
    background: rgba(15, 23, 42, 0.65); border: 1px solid rgba(148, 163, 184, 0.22);
    border-radius: 10px; padding: 10px 12px; font-size: 0.84rem; line-height: 1.55; overflow-wrap: anywhere;
  }
  .addon-box h4 { margin: 0 0 6px 0; font-size: 0.88rem; color: #f8fafc; }
  .addon-box ul { margin: 0; padding-left: 16px; }
  .addon-box li { margin-bottom: 4px; }
  .ae-disclosure-banner {
    margin: 0 0 18px 0; padding: 10px 14px; border-radius: 8px;
    background: var(--warn-bg); border: 1px solid #FDE68A; color: #78350F;
    font-size: var(--text-xs); overflow-wrap: anywhere;
  }
  .compare-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 18px; align-items: start; margin-bottom: 24px; }
  .col-box { border: 1px solid var(--border); border-radius: 8px; background: var(--bg); overflow: hidden; min-width: 0; }
  .col-bar {
    padding: 9px 14px; background: var(--surface); border-bottom: 1px solid var(--border-soft);
    display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  }
  .col-title { font-size: var(--text-body); font-weight: 600; color: var(--text); overflow-wrap: anywhere; }
  .col-meta { font-size: var(--text-xs); color: var(--text-muted); }
  .seg-group { display: inline-flex; background: var(--surface-strong); padding: 2px; border-radius: 6px; gap: 2px; flex-wrap: wrap; max-width: 100%; }
  .seg-btn {
    appearance: none; border: 0; background: transparent; color: var(--text-muted);
    font-family: var(--font-sans); font-size: var(--text-xs); font-weight: 600;
    padding: 4px 10px; border-radius: 4px; cursor: pointer; transition: opacity 160ms var(--ease);
  }
  .seg-btn[aria-pressed="true"] { background: var(--bg); color: var(--accent); }
  .img-stage { padding: 12px; background: #FFFFFF; display: flex; flex-direction: column; gap: 8px; }
  .orig-pair { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 10px; align-items: end; }
  .orig-sub { display: flex; flex-direction: column; align-items: center; gap: 4px; min-width: 0; }
  .img-stage img { width: 100%; height: auto; display: block; border-radius: 2px; }
  .zoomable { cursor: zoom-in; transition: opacity 160ms var(--ease); }
  .zoomable:hover { opacity: 0.94; }
  .caption-note {
    padding: 8px 14px 11px; border-top: 1px solid var(--border-soft); background: var(--bg);
    font-size: var(--text-xs); color: var(--text-muted); overflow-wrap: anywhere;
  }
  .caption-note strong { color: var(--text); }
  .audit-section { padding-top: 22px; margin-top: 22px; border-top: 1px solid var(--border); }
  .audit-section h3 { margin: 0 0 12px; font-size: var(--text-h2); font-weight: 700; color: var(--text); }
  .two-col-prose { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 24px; }
  .prose-block { min-width: 0; overflow-wrap: anywhere; }
  .prose-block h4 { margin: 0 0 8px; font-size: var(--text-body); font-weight: 700; }
  .prose-block ul { margin: 0; padding-left: 18px; }
  .prose-block li { margin-bottom: 7px; }
  .verdict-grid {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 14px;
    padding: 14px 16px; background: var(--surface); border-radius: 6px; margin-bottom: 18px;
  }
  .verdict-item { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .verdict-label { font-size: var(--text-xs); color: var(--text-muted); }
  .verdict-val { font-size: var(--text-h2); font-weight: 700; color: var(--text); overflow-wrap: anywhere; }
  .verdict-note { font-size: var(--text-xs); color: var(--text-muted); overflow-wrap: anywhere; }
  .table-wrap { overflow-x: auto; max-width: 100%; margin-bottom: 16px; }
  table { width: 100%; border-collapse: collapse; font-size: var(--text-body); }
  th, td { padding: 8px 10px; border-bottom: 1px solid var(--border-soft); text-align: left; }
  thead th { background: var(--surface); color: var(--text-muted); font-size: var(--text-xs); font-weight: 600; border-bottom: 1px solid var(--border); }
  .status-cell { font-size: var(--text-xs); font-weight: 700; padding: 2px 7px; border-radius: 4px; display: inline-block; white-space: nowrap; }
  .st-ok { color: var(--ok); background: var(--ok-bg); }
  .st-warn { color: var(--warn); background: var(--warn-bg); }
  .st-bad { color: var(--bad); background: var(--bad-bg); }
  .gap-list { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 18px; }
  .gap-item { padding-left: 12px; border-left: 3px solid var(--border); min-width: 0; overflow-wrap: anywhere; }
  .gap-item.gap-major { border-left-color: var(--bad); }
  .gap-item.gap-mid { border-left-color: var(--warn); }
  .gap-item.gap-minor { border-left-color: var(--ok); }
  .gap-item h4 { margin: 0 0 6px; font-size: var(--text-body); font-weight: 700; }
  .gap-item p { margin: 0 0 6px; color: var(--text-muted); }
  .falsification-box {
    margin-top: 22px; padding: 12px 16px; border-radius: 8px;
    background: var(--surface); border: 1px solid var(--border); font-size: var(--text-xs);
    overflow-wrap: anywhere;
  }
  .falsification-box h4 { margin: 0 0 6px; font-size: var(--text-body); color: var(--text); }
  .falsification-box ul { margin: 0; padding-left: 18px; }
  .falsification-box li { margin-bottom: 4px; }
  .modal {
    position: fixed; inset: 0; background: rgba(15, 23, 42, 0.84); z-index: 100;
    display: none; align-items: center; justify-content: center; padding: 20px;
  }
  .modal.open { display: flex; }
  .modal-inner {
    max-width: 96vw; max-height: 92vh; background: #FFFFFF; border-radius: 8px;
    padding: 12px; display: flex; flex-direction: column; gap: 8px;
  }
  .modal-bar { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
  .modal-cap { font-size: var(--text-xs); color: var(--text-muted); font-weight: 600; overflow-wrap: anywhere; }
  .modal-close {
    appearance: none; border: 1px solid var(--border); background: var(--surface); color: var(--text);
    font-size: var(--text-xs); font-weight: 600; padding: 4px 10px; border-radius: 4px; cursor: pointer;
  }
  .modal img { max-width: 92vw; max-height: 82vh; width: auto; height: auto; display: block; }
  @media (max-width: 1024px) {
    .compare-grid, .two-col-prose, .gap-list { grid-template-columns: 1fr; }
  }
  @media (max-width: 600px) {
    .topbar, .rail-wrap, main { padding-left: 14px; padding-right: 14px; }
    .orig-pair, .verdict-grid { grid-template-columns: 1fr; }
  }
  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after { animation: none !important; transition: none !important; }
  }
"""

AUDIT_GALLERY_JS = """
  (function () {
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
