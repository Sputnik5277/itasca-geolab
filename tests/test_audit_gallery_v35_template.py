"""Red->Green verification for v3.5 Display Shell in Audit Gallery Builder & Template."""
from __future__ import annotations

import base64
import re
from pathlib import Path

from itasca_geolab.closeout.audit_gallery_builder import build_audit_gallery_html
from itasca_geolab.closeout.audit_gallery_template import AUDIT_GALLERY_CSS, AUDIT_GALLERY_JS

# Minimal valid 1x1 PNG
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


def test_v35_tokens_and_gates_present(tmp_path: Path) -> None:
    res = build_audit_gallery_html(_sample_spec(tmp_path), output_html=tmp_path / "out.html")
    html_text = res["html"]

    # v3.5 root + 3 themes + persistence + font-size + favicon
    assert 'class="v35-root"' in html_text
    assert 'data-v35-theme="mist"' in html_text
    assert 'data-v35-fs="md"' in html_text
    assert '<link rel="icon" href="data:,">' in html_text
    assert '<style data-v35-shell>' in html_text
    assert "localStorage.getItem('v35_theme')" in html_text
    assert "localStorage.setItem('v35_theme'" in html_text
    assert 'data-set-theme="mist"' in html_text
    assert 'data-set-theme="paper"' in html_text
    assert 'data-set-theme="dark"' in html_text
    assert 'data-set-fs="sm"' in html_text
    assert 'data-set-fs="lg"' in html_text

    # 9 hard gates: no bare dark media query, no transition: all, reduced motion, focus-visible
    assert not re.search(r"transition\s*:\s*all\b", AUDIT_GALLERY_CSS, re.I)
    assert ":focus-visible" in AUDIT_GALLERY_CSS
    assert "prefers-reduced-motion: reduce" in AUDIT_GALLERY_CSS
    assert "animation: none !important" in AUDIT_GALLERY_CSS
    assert "transition: none !important" in AUDIT_GALLERY_CSS
    assert ':not([data-v35-theme="mist"]):not([data-v35-theme="paper"])' in AUDIT_GALLERY_CSS
    assert "min-height: 44px" in AUDIT_GALLERY_CSS

    # Scientific figure white-canvas iron exception
    assert re.search(r"\.img-stage\s*\{[^}]*background:\s*#FFFFFF\s*!important", AUDIT_GALLERY_CSS, re.I)

    # Zero inline event handlers (on*)
    assert not re.search(r"\son[a-z]+\s*=", html_text, re.I)
    assert "data-set-theme" in AUDIT_GALLERY_JS
