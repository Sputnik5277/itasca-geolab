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


def configure_pub_tnr_cjk_fonts(*, prefer_serif: bool = False) -> None:
    """Configure Matplotlib rcParams for publication-grade TNR/CJK + STIX math typography."""
    import matplotlib.pyplot as plt

    if prefer_serif:
        plt.rcParams["font.family"] = "serif"
        plt.rcParams["font.serif"] = ["Times New Roman", "SimSun", "Songti SC", *CJK_FONT_STACK, "DejaVu Serif"]
    else:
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


def apply_pub_tnr_text(fig: Any, *, fontname: str = "Times New Roman") -> None:
    """Apply Times New Roman to all non-CJK titles, axis labels, legends, and ticks (zero CJK glyph warnings)."""
    apply_tnr_ticks(fig, fontname=fontname)
    for t in getattr(fig, "texts", ()):
        if t.get_text() and not _has_cjk(t.get_text()):
            t.set_fontfamily(fontname)
    for ax in getattr(fig, "get_axes", lambda: ())():
        for t in (ax.title, ax.xaxis.label, ax.yaxis.label, *getattr(ax, "texts", ())):
            if t is not None and t.get_text() and not _has_cjk(t.get_text()):
                t.set_fontfamily(fontname)
        leg = ax.get_legend()
        if leg is not None:
            for t in leg.get_texts():
                if t.get_text() and not _has_cjk(t.get_text()):
                    t.set_fontfamily(fontname)
