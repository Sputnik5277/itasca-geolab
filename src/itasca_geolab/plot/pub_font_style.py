"""Unified publication typography helper: Times New Roman numeric ticks + STIX math + clean CJK text.

Avoids Matplotlib CJK missing-glyph boxes by keeping a CJK-capable sans-serif stack as primary
text family, using STIX (Times New Roman twin) for mathtext formulas, and explicitly applying
Times New Roman to non-CJK numeric tick labels.
"""
from __future__ import annotations

from typing import Any, Iterable

CJK_FONT_STACK: list[str] = [
    "Microsoft YaHei",
    "Hiragino Sans GB",
    "PingFang SC",
    "SimHei",
    "Arial Unicode MS",
    "DejaVu Sans",
]


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def configure_pub_tnr_cjk_fonts() -> None:
    """Configure Matplotlib rcParams for publication-grade CJK + STIX math typography."""
    import matplotlib.pyplot as plt

    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = list(CJK_FONT_STACK)
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["mathtext.fontset"] = "stix"


def apply_tnr_ticks(target: Any, *, fontname: str = "Times New Roman") -> None:
    """Apply Times New Roman to non-CJK tick labels on a Matplotlib Figure or Axes (2D/3D)."""
    axes: Iterable[Any]
    if hasattr(target, "get_axes"):
        axes = target.get_axes()
    else:
        axes = (target,)
    for ax in axes:
        getters = [ax.get_xticklabels, ax.get_yticklabels]
        if hasattr(ax, "get_zticklabels"):
            getters.append(ax.get_zticklabels)
        for getter in getters:
            try:
                for lbl in getter():
                    txt = lbl.get_text()
                    if txt and not _has_cjk(txt):
                        lbl.set_fontname(fontname)
            except Exception:
                continue
