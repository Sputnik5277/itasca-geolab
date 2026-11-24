"""Shared declarative style contract; no engine or compiler dependencies."""

MULTI_HISTORY_COLORS = ("blue", "red", "green", "magenta")


def default_display_sign(quantity, binding):
    """Display policy only; the binding remains the engine's raw convention."""
    source = binding["sign"]
    keys = (quantity, binding.get("quantity", ""))
    normal = any("axial_stress" in key or "axial_strain" in key or key.startswith(("softbonded.stress.", "softbonded.strain.")) for key in keys)
    if normal and source in {"tension_positive", "compression_positive"}:
        return "compression_positive"
    return source


def display_sign_label(label, sign):
    return label.replace("拉正压负", "压正拉负") if sign == "compression_positive" else label


def default_display_unit(quantity, binding):
    keys = (quantity, binding.get("quantity", ""))
    stress = any("axial_stress" in key or key.startswith("softbonded.stress.") for key in keys)
    return "MPa" if stress and binding["unit"] == "Pa" else binding["unit"]


def display_quantity_label(quantity, binding, unit):
    key = binding.get("quantity", quantity)
    if key == "step":
        return "计算步"
    if key.startswith("pb_bond_break_"):
        from .pb_event_provider import LABELS
        if key in LABELS:
            return LABELS[key]
    if "axial_stress" in key:
        return "轴向应力（" + unit + "）"
    if "axial_strain" in key:
        return "轴向应变"
    if key.startswith("softbonded.stress."):
        return key.rsplit(".", 1)[-1][0].upper() + "向正应力（" + unit + "）"
    if key.startswith("softbonded.strain."):
        return key.rsplit(".", 1)[-1][0].upper() + "向应变"
    if key == "bond_break_count":
        return "累计断键次数"
    return key if unit in {"1", "count"} else key + "（" + unit + "）"
