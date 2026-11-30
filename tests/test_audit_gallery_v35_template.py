"""Red->Green verification for v3.5 VitePress Display Shell in Audit Gallery Builder & Template."""
from __future__ import annotations

import base64
import re
from pathlib import Path

from itasca_geolab.closeout.audit_gallery_builder import build_audit_gallery_html
from itasca_geolab.closeout.audit_gallery_gate import evaluate_audit_gallery_closeout
from itasca_geolab.closeout.audit_gallery_template import AUDIT_GALLERY_CSS, AUDIT_GALLERY_EXTRA_CSS, AUDIT_GALLERY_JS

_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)


def _sample_spec(tmp_path: Path) -> dict:
    orig = tmp_path / "orig.png"
    repro = tmp_path / "repro.png"
    orig.write_bytes(_PNG_1X1)
    repro.write_bytes(_PNG_1X1)
    return {
        "case_id": "SMOKE_V35_TPL",
        "title": "Smoke v3.5 Audit Gallery",
        "engine_label": "FLAC3D + PFC3D 9.00.184",
        "figures": [
            {
                "fig_id": "fig4",
                "label": "Fig. 4",
                "title": "Fig. 4 Test",
                "done": True,
                "original_images": [{"path": str(orig), "caption": "Original"}],
                "repro_views": [{"view_id": "v1", "label": "Repro", "path": str(repro), "caption": "Repro"}],
                "sections": {
                    "deconstruction": "<p>Deconstruction details verified.</p>",
                    "quantitative_table": "<div class='table-wrap'><table><thead><tr><th>Metric</th></tr></thead><tbody><tr><td>1.0</td></tr></tbody></table></div>",
                    "trend_verdict": "<p>Trend matches physics.</p>",
                    "gap_root_cause": "<p>Root cause isolated.</p>",
                    "mcp_boundary": "<p>MCP boundary explicit.</p>",
                },
                "falsification": ["Falsifier 1", "Failure condition 2", "Unknown 3"],
            }
        ],
    }


def test_v35_vitepress_shell_and_gates_present(tmp_path: Path) -> None:
    out_html = tmp_path / "outputs" / "audit_gallery.html"
    manifest_p = tmp_path / "outputs" / "audit_gallery_manifest.json"
    res = build_audit_gallery_html(_sample_spec(tmp_path), output_html=out_html, emit_manifest=manifest_p)
    html_text = res["html"]

    # v3.5 root + 3 themes + persistence + font-size + favicon + dual <style> blocks
    assert 'class="v35-root"' in html_text
    assert 'data-v35-theme="mist"' in html_text
    assert 'data-v35-fs="md"' in html_text
    assert '<link rel="icon" href="data:," />' in html_text
    assert '<style data-v35-shell>' in html_text
    assert '<style data-gallery-extra>' in html_text
    assert html_text.count("<style") >= 3  # 2 shell blocks + gallery-extra
    assert "【替换标题】" not in html_text
    assert "localStorage.getItem('v35_theme')" in html_text
    assert "localStorage.setItem('v35_theme'" in html_text

    # VitePress interactive shell anchors: left nav, Cmd+K search, Aa prefs, right TOC, #v35Lb zoom lightbox
    for tok in ("v35Nav", "v35SearchInput", "v35PrefsBtn", "v35PrefsPop", "v35Toc", "v35Lb", "v35LbStage", 'data-v35-t="mist"', 'data-v35-t="paper"', 'data-v35-t="dark"', 'data-v35-f="sm"', 'data-v35-f="lg"'):
        assert tok in html_text, f"Missing v3.5 shell feature token: {tok}"

    # 9 hard gates: no bare dark media query, no transition: all, reduced motion, focus-visible
    assert not re.search(r"transition\s*:\s*all", AUDIT_GALLERY_CSS, re.I)
    assert ":focus-visible" in AUDIT_GALLERY_CSS
    assert "prefers-reduced-motion: reduce" in AUDIT_GALLERY_CSS
    assert "animation:none !important" in AUDIT_GALLERY_CSS.replace(": ", ":")
    assert "transition:none !important" in AUDIT_GALLERY_CSS.replace(": ", ":")
    assert ':not([data-v35-theme="mist"]):not([data-v35-theme="paper"])' in AUDIT_GALLERY_CSS
    assert "min-height: 44px" in AUDIT_GALLERY_EXTRA_CSS

    # Scientific figure & lightbox white-canvas iron exception
    assert re.search(r"\.img-stage\s*\{[^}]*background:\s*#FFFFFF\s*!important", AUDIT_GALLERY_EXTRA_CSS, re.I)
    assert re.search(r"\.v35-lb-stage\s*\{[^}]*background:\s*#FFFFFF\s*!important", AUDIT_GALLERY_CSS, re.I)

    # Zero inline event handlers (on*)
    assert not re.search(r"\son[a-z]+\s*=", html_text, re.I)
    assert "__v35ActivatePanel" in AUDIT_GALLERY_JS

    # Gate recognizes v3.5 shell & #v35LbImg cleanly
    gate = evaluate_audit_gallery_closeout(manifest_p, require_present=True, verify_screenshot_files=False)
    assert not [v for v in gate["violations"] if "invalid_or_non_base64" in v or "v35_shell" in v or "unreplaced" in v]
