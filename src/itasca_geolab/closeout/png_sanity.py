"""Zero-dependency PNG unfilter & non-finite float guards for closeout assertions."""
from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path
from typing import Any


def assert_no_nonfinite(obj: Any, prefix: str = "root") -> None:
    if isinstance(obj, float) and not math.isfinite(obj):
        raise ValueError(f"Non-finite float (NaN/Inf) blocked at {prefix}")
    if isinstance(obj, dict):
        for k, v in obj.items():
            assert_no_nonfinite(v, f"{prefix}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            assert_no_nonfinite(v, f"{prefix}[{i}]")


def validate_png_visual_sanity(
    png_path: Path,
    *,
    min_width: int = 800,
    min_height: int = 600,
    min_contrast_range: float = 12.0,
    max_dominant_ratio: float = 0.995,
) -> None:
    """PNG header + real decoded pixel-diversity sanity gate (blocks 1x1, tiny, or monochrome blanks across all filters)."""
    raw = png_path.read_bytes()
    if len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"Visual sanity gate blocked closeout: {png_path.name} is not a valid PNG file")
    ihdr_len = struct.unpack(">I", raw[8:12])[0]
    if raw[12:16] != b"IHDR" or ihdr_len < 13:
        raise ValueError(f"Visual sanity gate blocked closeout: {png_path.name} missing valid IHDR chunk")
    width, height, bit_depth, color_type = struct.unpack(">IIBB", raw[16:26])
    from ..plot.plot_quality_gates import verify_plot_quality_receipt
    verify_plot_quality_receipt(png_path)
    if width < min_width or height < min_height:
        raise ValueError(
            f"Visual sanity gate blocked closeout: {png_path.name} resolution {width}x{height} below minimum {min_width}x{min_height}"
        )
    pos, idat_parts, idat_total = 8, [], 0
    while pos + 12 <= len(raw):
        clen = struct.unpack(">I", raw[pos : pos + 4])[0]
        ctype = raw[pos + 4 : pos + 8]
        cdata = raw[pos + 8 : pos + 8 + clen]
        pos += 12 + clen
        if ctype == b"IDAT":
            idat_parts.append(cdata)
            idat_total += len(cdata)
            if idat_total > 4_000_000:
                break
        elif ctype == b"IEND":
            break
    if not idat_parts:
        raise ValueError(f"Visual sanity gate blocked closeout: {png_path.name} has empty IDAT payload")
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type, 3) * max(1, bit_depth // 8)
    stride = width * bpp + 1
    try:
        decomp = zlib.decompressobj().decompress(b"".join(idat_parts), min(stride * height, 4_000_000))
    except Exception as exc:
        raise ValueError(f"Visual sanity gate blocked closeout: {png_path.name} corrupt IDAT ({exc})") from exc
    n_rows = min(height, len(decomp) // stride)
    if n_rows <= 0:
        raise ValueError(f"Visual sanity gate blocked closeout: {png_path.name} has 0 decoded scanlines")

    from collections import Counter

    samples: set[bytes] = set()
    sampled_pixels: list[bytes] = []
    lumas: list[float] = []
    used_pil = False
    try:
        from PIL import Image as _PILImage
        with _PILImage.open(png_path) as _im:
            _rgb = _im.convert("RGB")
            _pw, _ph = _rgb.size
            for _ry in range(0, _ph, max(1, _ph // 24)):
                for _cx in range(0, _pw, max(1, _pw // 24)):
                    _px = _rgb.getpixel((_cx, _ry))
                    _b = bytes(_px)
                    samples.add(_b)
                    sampled_pixels.append(_b)
                    lumas.append(0.299 * _px[0] + 0.587 * _px[1] + 0.114 * _px[2])
        used_pil = True
    except Exception:
        used_pil = False
    if not used_pil:
        row_len = width * bpp
        prev_row = bytearray(row_len)
        row_step, col_step = max(1, n_rows // 24), max(1, width // 24)
        for r in range(n_rows):
            off = r * stride
            ftype, src_row = decomp[off], decomp[off + 1 : off + stride]
            cur_row = bytearray(row_len)
            if ftype == 0:
                cur_row[:] = src_row
            elif ftype == 1:
                for i in range(row_len):
                    cur_row[i] = (src_row[i] + (cur_row[i - bpp] if i >= bpp else 0)) & 0xFF
            elif ftype == 2:
                for i in range(row_len):
                    cur_row[i] = (src_row[i] + prev_row[i]) & 0xFF
            elif ftype == 3:
                for i in range(row_len):
                    cur_row[i] = (src_row[i] + (((cur_row[i - bpp] if i >= bpp else 0) + prev_row[i]) >> 1)) & 0xFF
            elif ftype == 4:
                for i in range(row_len):
                    a = cur_row[i - bpp] if i >= bpp else 0
                    b = prev_row[i]
                    c = prev_row[i - bpp] if i >= bpp else 0
                    p_val = a + b - c
                    pa, pb, pc = abs(p_val - a), abs(p_val - b), abs(p_val - c)
                    cur_row[i] = (src_row[i] + (a if (pa <= pb and pa <= pc) else (b if pb <= pc else c))) & 0xFF
            else:
                cur_row[:] = src_row
            if r % row_step == 0:
                for cx in range(0, width, col_step):
                    _pxb = bytes(cur_row[cx * bpp : (cx + 1) * bpp])
                    samples.add(_pxb)
                    sampled_pixels.append(_pxb)
                    if len(_pxb) >= 3:
                        lumas.append(0.299 * _pxb[0] + 0.587 * _pxb[1] + 0.114 * _pxb[2])
                    elif len(_pxb) >= 1:
                        lumas.append(float(_pxb[0]))
            prev_row = cur_row
    if len(samples) <= 1:
        raise ValueError(f"Visual sanity gate blocked closeout: {png_path.name} ({width}x{height}) appears monochrome/blank")
    if lumas:
        luma_range = max(lumas) - min(lumas)
        if luma_range < min_contrast_range:
            raise ValueError(
                f"Visual sanity gate blocked closeout: {png_path.name} ({width}x{height}) appears low-contrast/monochrome "
                f"(luminance range {luma_range:.1f} < {min_contrast_range:.1f})"
            )
    if sampled_pixels:
        top_cnt = Counter(sampled_pixels).most_common(1)[0][1]
        dom_ratio = top_cnt / len(sampled_pixels)
        if dom_ratio > max_dominant_ratio:
            raise ValueError(
                f"Visual sanity gate blocked closeout: {png_path.name} ({width}x{height}) appears monochrome/blank "
                f"(dominant pixel ratio {dom_ratio:.4f} > {max_dominant_ratio:.4f})"
            )


def assert_plot_plan_fulfilled(case_dir: Path, *, strict: bool = False) -> dict[str, Any]:
    """Read-only verification that outputs/plot_plan.json L1 figures exist and match receipt SHA-256."""
    from ..plot.receipt_guard import verify_plot_plan_receipt_readonly

    res = verify_plot_plan_receipt_readonly(case_dir)
    if not res.get("has_plan"):
        return {"has_plan": False, "planned": 0, "delivered": 0, "missing_l1": [], "sha_mismatches": []}
    missing_l1 = list(res.get("l1_missing_paper_figs") or [])
    sha_mismatches = list(res.get("sha_mismatches") or [])
    if strict and sha_mismatches:
        raise ValueError(
            f"Plot receipt integrity gate blocked closeout: {', '.join(sha_mismatches)}"
        )
    if strict and missing_l1:
        raise ValueError(
            f"Plot plan fulfillment gate blocked closeout: missing L1 figures {', '.join(missing_l1)}"
        )
    return {
        "has_plan": True,
        "planned": int(res.get("planned", 0)),
        "delivered": int(res.get("matched", 0)),
        "missing_l1": missing_l1,
        "sha_mismatches": sha_mismatches,
    }
