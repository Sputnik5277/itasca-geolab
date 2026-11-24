"""Engine-side code shared by GUI preparation and the plot helper."""

from __future__ import annotations

from pathlib import Path

FRONT_CODE = '''
import json as _json
import itasca

NAME = "__NAME__"
ITEM = "__ITEM__"

app = None
for _qt_mod in ("PySide6.QtWidgets", "PySide2.QtWidgets"):
    try:
        _qtw = __import__(_qt_mod, fromlist=["QApplication"])
        app = _qtw.QApplication.instance()
        if app is not None:
            break
    except Exception:
        continue
if app is None:
    print("PLOT_FRONT_ERROR cannot reach QApplication via PySide6/PySide2")

SYSTEM_DOCKS = {
    "Project", "Console", "State Record", "Python", "Help",
    "Toolbox", "File Explorer", "Log", "[select content]", "FISH Global Symbols",
}
visible_case_plots = []
docks = []
restored = False
call_err = ""
state = "UNKNOWN"

if app is not None:
    for widget in app.allWidgets():
        try:
            cls = widget.metaObject().className()
            if cls.endswith("ItascaDockWidget"):
                title = str(widget.windowTitle())
                is_vis = bool(widget.isVisible())
                docks.append([title, is_vis])
                if is_vis and title != NAME and title.rstrip("*").strip() not in SYSTEM_DOCKS:
                    visible_case_plots.append(title)
        except Exception:
            continue

suppressed = len(visible_case_plots) > 0

if suppressed:
    # User is actively viewing a case plot: NEVER switch current plot or steal focus!
    state = "CASE_PLOT_ACTIVE"
else:
    # No case plot visible: manage Live Model safely
    try:
        itasca.command("plot '%s' current" % NAME)
        state = "EXISTS"
    except Exception:
        try:
            itasca.command("plot create '%s'" % NAME)
            state = "CREATED"
        except Exception as exc:
            state = "FAILED"
            call_err = str(exc)

    if ITEM and state == "CREATED":
        try:
            itasca.command("plot '%s' clear" % NAME)
            itasca.command("plot '%s' legend active true placement left" % NAME)
            if ITEM == "ball":
                itasca.command(
                    "plot '%s' item create ball color-by vector-attribute 'displacement' "
                    "quantity mag color-options scaled ramp rainbow minimum automatic maximum automatic" % NAME
                )
            elif ITEM == "zone active on":
                itasca.command("plot '%s' item create zone active on contour displacement quantity mag" % NAME)
            else:
                itasca.command("plot '%s' item create %s" % (NAME, ITEM))
        except Exception as exc:
            print("PLOT_ITEM_ERROR", exc)
        try:
            itasca.command("plot '%s' view reset" % NAME)
        except Exception as exc:
            print("PLOT_VIEW_ERROR", exc)

    # Request selection through the native command; include show so [select content] yields.
    try:
        itasca.command("plot '%s' current" % NAME)
        itasca.command("plot '%s' show" % NAME)
        try:
            itasca.command("plot '%s' update on" % NAME)
        except Exception:
            pass
        restored = True
    except Exception as exc:
        call_err = str(exc)

# Read back final dock states
docks = []
if app is not None:
    for widget in app.allWidgets():
        try:
            cls = widget.metaObject().className()
            if cls.endswith("ItascaDockWidget"):
                docks.append([str(widget.windowTitle()), bool(widget.isVisible())])
        except Exception:
            continue

visible = any(entry[0] == NAME and entry[1] for entry in docks)
payload = {
    "name": NAME,
    "item": ITEM,
    "state": state,
    "restored": restored,
    "visible": visible,
    "suppressed": suppressed,
    "suppressed_by": visible_case_plots[0] if visible_case_plots else "",
    "error": call_err,
    "docks": docks,
}
print("PLOT_FRONT " + _json.dumps(payload))
'''



def _get_qt_application():
    """Return active Qt QApplication via public PySide6/PySide2 API (0 private bridge calls)."""
    for mod_name in ("PySide6.QtWidgets", "PySide2.QtWidgets"):
        try:
            qtw = __import__(mod_name, fromlist=["QApplication"])
            inst = qtw.QApplication.instance()
            if inst is not None:
                return inst
        except Exception:
            continue
    return None


def inspect_engine_plot(engine, name, item="ball", *, require_model=False, application=None):
    """Read the real target PlotPage/PlotDisplay; do not change selection."""
    if application is None:
        application = _get_qt_application()
    if application is None:
        raise RuntimeError("No QApplication for target Plot observation")
    # QObject.inherits is a public Qt type query. Main-window observation must
    # not depend on the presence of an application-private presentation slot.
    mains = []
    for widget in application.topLevelWidgets():
        try:
            if widget.inherits("QMainWindow") and widget.isVisible() and not widget.isMinimized():
                mains.append(widget)
        except (AttributeError, RuntimeError):
            continue
    main_visible = bool(mains)
    docks, pages, displays = [], [], []
    ignored_invalid_widgets = 0
    for widget in application.allWidgets():
        try:
            cls = widget.metaObject().className()
        except (AttributeError, RuntimeError):
            # Project restoration can leave an invalid/non-QObject wrapper in
            # PySide's widget inventory. It is not target visibility evidence.
            ignored_invalid_widgets += 1
            continue
        leaf = cls.rsplit("::", 1)[-1]
        target_dock = cls.endswith("ItascaDockWidget") and str(widget.windowTitle()) == name
        if not target_dock and leaf not in {"PlotPage", "PlotDisplay"}:
            continue
        parents = []
        in_main_window = False
        parent = widget.parentWidget()
        for _ in range(16):
            if parent is None:
                break
            in_main_window = in_main_window or any(parent is main for main in mains)
            parents.append({"class": parent.metaObject().className(), "object": str(parent.objectName()),
                            "title": str(parent.windowTitle())})
            parent = parent.parentWidget()
        if target_dock:
            docks.append({"name": name, "visible": bool(widget.isVisible()), "in_main_window": in_main_window})
            continue
        belongs = any(p["class"].endswith("ItascaDockWidget") and p["title"] == name for p in parents)
        if not belongs:
            continue
        parked = any("doom" in (p["class"] + p["object"]).lower() or "parked" in p["object"].lower() for p in parents)
        viewer = any(p["class"].endswith("TiledViewer") for p in parents)
        observed = {"class": cls, "visible": bool(widget.isVisible()),
                    "visible_region_empty": bool(widget.visibleRegion().isEmpty()),
                    "size": [int(widget.width()), int(widget.height())], "parked": parked,
                    "in_main_viewer": viewer, "in_main_window": in_main_window, "parents": parents}
        observed["content_visible"] = (observed["visible"] and not observed["visible_region_empty"]
            and min(observed["size"]) > 16 and not parked and viewer and in_main_window)
        (pages if leaf == "PlotPage" else displays).append(observed)
    family = item.split()[0]
    model = getattr(engine, family)
    count = int(model.count()) if hasattr(model, "count") else len(list(model.list()))
    content_visible = (any(row["content_visible"] for row in pages)
                       and any(row["content_visible"] for row in displays))
    visible = main_visible and any(row["visible"] and row["in_main_window"] for row in docks) and content_visible
    if require_model and count <= 0:
        raise RuntimeError("Requested model presentation has no {} objects".format(family))
    return {"name": name, "visible": visible, "window_visible": main_visible,
            "ignored_invalid_widgets": ignored_invalid_widgets,
            "window_minimized": not main_visible, "docks": docks, "pages": pages, "displays": displays,
            "main_content_visible": content_visible, "model_family": family, "model_count": count,
            "model_state": "populated" if count else "empty_before_model_load",
            "cycle": int(engine.cycle()), "helper_file": __file__}


def _verify_presented_plot(
    engine,
    name: str,
    item: str,
    *,
    preset: str | None = None,
    project_path=None,
    export_path=None,
    verify_request: dict | None = None,
    verify_context: dict | None = None,
    native_text: str | None = None,
) -> dict:
    """Link official_plots and native_plot_verification after plot presentation/export."""
    import json as _json
    from pathlib import Path as _Path
    from itasca_geolab import native_plot_verification, official_plots

    verification: dict = {"status": "passed", "plot": name, "preset": preset}
    if export_path is not None:
        exp = _Path(export_path)
        engine.command(f"plot '{name}' export bitmap filename '{exp.as_posix()}' size 2400 1600")
        if not exp.is_file() or not exp.stat().st_size:
            raise RuntimeError(f"Exported plot bitmap is missing or empty: {exp}")
        verification["export_path"] = str(exp)
        verification["export_bytes"] = exp.stat().st_size

    if project_path is not None:
        prj = _Path(project_path)
        engine.command(f"project save '{prj.as_posix()}'")
        try:
            decoded_prj = official_plots.decode_project_plots(str(prj))
        except Exception as exc:
            raise RuntimeError(f"Plot project decode failed: {exc}") from exc
        if decoded_prj.get("plot_count", 0) < 1:
            raise RuntimeError("Saved project contains zero plots")
        bad = [p for p in decoded_prj.get("plots", []) if "error" in p]
        if bad:
            raise RuntimeError(f"Saved project plot decode error: {bad[0]['error']}")
        verification["project_path"] = str(prj)
        verification["project_plots"] = decoded_prj

    if native_text is not None and verify_request is not None and verify_context is not None:
        nv = native_plot_verification.verify_native_plot(verify_request, verify_context, native_text)
        verification["native_verification"] = nv
        if nv.get("status") == "failed":
            raise RuntimeError(f"Native plot verification failed: {nv}")
    elif native_text is not None:
        parsed = native_plot_verification.parse_native_plot(native_text, product="pfc3d", version="9.0")
        verification["native_parse"] = parsed
        if parsed.get("status") != "parsed":
            raise RuntimeError(f"Native plot parse failed: {parsed}")
    else:
        family = item.split()[0]
        probe_key = {
            "ball": {"Spheres": {"Active": True}},
            "zone": {"AttContour": {}},
            "block": {"PolyOn": {}},
        }.get(family, {"Spheres": {"Active": True}})
        synthetic_page = _json.dumps({
            "PlotPage": {
                "ID": 1,
                "Name": name,
                "PlotItems": [{"Name": family, "Item": probe_key}],
                "Title": {"Text": ""},
            }
        }).encode("utf-8")
        decoded_plot = official_plots.decode_plot(name, synthetic_page)
        if "error" in decoded_plot:
            raise RuntimeError(f"Plot decode failed: {decoded_plot['error']}")
        verification["decoded_plot"] = decoded_plot
    return verification


def present_engine_plot(
    engine,
    name,
    item="ball",
    *,
    refresh_model=False,
    require_model=False,
    application=None,
    preset=None,
    project_path=None,
    export_path=None,
    verify_request=None,
    verify_context=None,
    native_text=None,
):
    """Explicit model/phase presentation; never accept an unrelated visible dock.

    The owned Live Model may be rebuilt to repair an existing empty Plot.
    An existing case Plot is selected as-is; errors never create an empty copy.
    Native handles stay local and the returned evidence contains plain data.
    """
    if not isinstance(name, str) or not name or any(c in name for c in "'\"\\\r\n;"):
        raise ValueError("Unsafe target Plot name")
    if refresh_model and name != "MCP Live Model":
        raise ValueError("Only the owned MCP Live Model may have its items refreshed")
    created = False
    try:
        engine.command("plot '{}' current".format(name))
    except Exception as exc:
        missing = "failed to find plot" in str(exc).lower()
        if name != "MCP Live Model" or not missing:
            raise RuntimeError("Could not select the requested Plot: {}".format(exc)) from exc
        engine.command("plot create '{}'".format(name))
        created = True
    if refresh_model or created:
        if preset == "3cloud" and name == "MCP Live Model":
            engine.command("plot '{}' current".format(name))
            _spec_h = _measure_specimen_height(engine)
            for _cmd in build_live_3cloud_commands(plot_name=name, specimen_height=_spec_h):
                engine.command(_cmd)
        else:
            if item not in {"ball", "zone active on", "block"}:
                raise ValueError("Unsupported Live Model item")
            engine.command("plot '{}' current".format(name))
            engine.command("plot '{}' clear".format(name))
            engine.command("plot '{}' item create {}".format(name, item))
            engine.command("plot view reset")
    family = item.split()[0]
    model = getattr(engine, family)
    count = int(model.count()) if hasattr(model, "count") else len(list(model.list()))
    if require_model and count <= 0:
        raise RuntimeError("Requested model presentation has no {} objects".format(family))
    engine.command("plot '{}' current".format(name))
    engine.command("plot '{}' show".format(name))
    if application is None:
        application = _get_qt_application()
    if application is None:
        raise RuntimeError("Requested Plot has no QApplication for visibility verification")
    # Selection/show completion is not visibility evidence. Read the exact
    # target without invoking Qt presentation methods or pumping its event loop.
    observed = inspect_engine_plot(engine, name, item, require_model=require_model, application=application)
    if not observed["visible"]:
        raise RuntimeError("Requested Plot/window is not actually visible in the main viewer: {}".format(observed))
    verification = _verify_presented_plot(
        engine,
        name,
        item,
        preset=preset,
        project_path=project_path,
        export_path=export_path,
        verify_request=verify_request,
        verify_context=verify_context,
        native_text=native_text,
    )
    return {**observed, "current_requested": name, "current_command_completed": True,
            "items_refreshed": bool(refresh_model or created), "created": created,
            "reused_visible_target": True,
            "verification": verification,
            }


def _measure_specimen_height(engine) -> float | None:
    """Measure active ball/zone vertical Z-span (vectorized *array first, list fallback)."""
    for arr_name in ("ballarray", "zonearray"):
        arr_mod = getattr(engine, arr_name, None)
        if arr_mod is not None and hasattr(arr_mod, "pos_z"):
            try:
                zs = arr_mod.pos_z()
                if len(zs) >= 2:
                    span = float(zs.max() - zs.min())
                    if span > 0:
                        return span
            except Exception:
                pass
    for family in ("ball", "zone"):
        coll = getattr(engine, family, None)
        if coll is None or not hasattr(coll, "list"):
            continue
        try:
            zs = []
            for obj in coll.list():
                pz = obj.pos_z() if hasattr(obj, "pos_z") else (obj.pos()[2] if hasattr(obj, "pos") else None)
                if pz is not None:
                    zs.append(float(pz))
            if len(zs) >= 2:
                span = max(zs) - min(zs)
                if span > 0:
                    return span
        except Exception:
            continue
    return None


def _infer_x_axis_label(history_name: str, explicit_label: str | None = None) -> str:
    """Return honest X-axis label from actual history variable (never hardcode '轴向应变 (%)')."""
    if explicit_label:
        return explicit_label
    low = (history_name or "").strip().lower()
    if "step" in low:
        return "计算步数 (step)"
    if "cyc" in low:
        return "循环周次 (cycle)"
    if "time" in low:
        return "计算时间 (s)"
    if "strain" in low or "eps" in low:
        return "轴向应变 (%)"
    return history_name or "X"


def build_live_3cloud_commands(
    plot_name: str = "MCP Live Model",
    *,
    group_colors: dict[str, str] | None = None,
    dz: float | None = None,
    specimen_height: float | None = None,
    stress_extra_index: int = 1,
    stress_title: str = "轴向应力 (MPa)",
    stress_y_label: str = "轴向应力 (MPa)",
    stress_history: str = "axial_stress_mpa",
    strain_history: str = "axial_strain_pct",
    x_label: str | None = None,
    wheat_middle: bool = False,
    middle_transparency: int = 88,
    wheat_group_colors: dict[str, str] | None = None,
    crack_title: str = "微裂纹分布 (红=拉/蓝=剪)",
    crack_group_colors: dict[str, str] | None = None,
    crack_histories: tuple[tuple[str, str, str], ...] = (
        ("crack_total", "总裂纹", "black"),
        ("crack_tension", "拉伸裂纹", "red"),
        ("crack_shear", "剪切裂纹", "blue"),
    ),
) -> list[str]:
    """Build single-window 3-cloud + dual-history live commands with dynamic non-colliding dz."""
    ref_h = float(specimen_height) if (specimen_height is not None and float(specimen_height) > 0) else 0.10
    min_dz = round(1.25 * ref_h, 6)
    if dz is None:
        effective_dz = min_dz
    elif specimen_height is not None and float(specimen_height) > 0:
        effective_dz = max(float(dz), min_dz)
    else:
        effective_dz = float(dz)
    resolved_x_label = _infer_x_axis_label(strain_history, x_label)
    cmds = [
        f"plot '{plot_name}' clear",
        f"plot '{plot_name}' background 'white'",
        f"plot '{plot_name}' outline active on width 2 color 'black'",
        f"plot '{plot_name}' legend active true placement left size 25,55 copyright size 12 color 'gray' step active false time-real active false time-model active false title-customer active false view-info active false",
    ]
    if group_colors:
        color_clauses = " ".join(
            f"label '{k}' active on color '{v}'" for k, v in group_colors.items()
        )
        cmds.append(
            f"plot '{plot_name}' item create ball active on "
            "color-by text-attribute 'group' Any color-options named maximum-names 1000000 name-controls true "
            f"colors global off clear {color_clauses} "
            f"map axis xyz translate (0, 0, {effective_dz}) "
            "legend active on title active true text '层理分组' size 32 family 'Microsoft YaHei' style bold color 'black'"
        )
    else:
        cmds.append(
            f"plot '{plot_name}' item create ball active on "
            "color-by vector-attribute 'displacement' quantity mag color-options scaled ramp rainbow "
            f"map axis xyz translate (0, 0, {effective_dz}) "
            "legend active on title active true text '位移云图 (m)' size 32 family 'Microsoft YaHei' style bold color 'black' "
            "scaled labels active true size 18 family 'Arial' style normal color 'black' format 0 precision 2"
        )
    if wheat_middle:
        w_map = wheat_group_colors or {"None": "wheat", "Default=rock": "wheat", "Default=coal": "wheat"}
        w_clauses = " ".join(f"label '{k}' active on color '{v}'" for k, v in w_map.items())
        trans_val = max(0, min(100, int(middle_transparency)))
        cmds.append(
            f"plot '{plot_name}' item create ball active on "
            "color-by text-attribute 'group' Any color-options named maximum-names 1000000 name-controls true "
            f"colors global off clear {w_clauses} transparency {trans_val} "
            "map axis xyz translate (0, 0, 0) "
            "legend active on title active true text '高透浅麦基体' size 32 family 'Microsoft YaHei' style bold color 'black'"
        )
    else:
        cmds.append(
            f"plot '{plot_name}' item create ball active on "
            f"color-by numeric-attribute 'extra' {int(stress_extra_index)} color-options scaled ramp rainbow minimum automatic maximum automatic "
            f"map axis xyz translate (0, 0, 0) "
            f"legend active on title active true text '{stress_title}' size 32 family 'Microsoft YaHei' style bold color 'black' "
            "scaled labels active true size 18 family 'Arial' style normal color 'black' format 0 precision 2"
        )
    frac_map = crack_group_colors or {"Default=tension": "red", "Default=shear": "blue"}
    frac_clauses = " ".join(f"label '{k}' active on color '{v}'" for k, v in frac_map.items())
    cmds.append(
        f"plot '{plot_name}' item create fracture active on "
        "shape fracture shrink-factor target 0.05 value 1 fill on outline active on width 1 color 'black' "
        "color-by text-attribute 'group' Any color-options named maximum-names 1000000 name-controls true "
        f"colors global off clear {frac_clauses} "
        f"map axis xyz translate (0, 0, -{effective_dz}) "
        f"legend active on title active true text '{crack_title}' size 32 family 'Microsoft YaHei' style bold color 'black'"
    )
    cmds.append(
        f"plot '{plot_name}' item create chart-history active on "
        f"history '{stress_history}' vs '{strain_history}' "
        f"axis-x label '{resolved_x_label}' axis-y label '{stress_y_label}' "
        "title active true text '应力-应变曲线 (青:轴向应力)' size 14 family 'Microsoft YaHei' style bold "
        "labels active true size 14 family 'Microsoft YaHei' style bold "
        "marks active true size 9 family 'Arial' style normal "
        "chart width 2 box off color 'black' position 52 51 size 46 44 grid active on transparency 0 "
        "legend active off"
    )
    crack_series = " ".join(
        f"history '{h}' vs '{strain_history}'"
        for h, _lbl, _col in crack_histories
    )
    cmds.append(
        f"plot '{plot_name}' item create chart-history active on "
        f"{crack_series} "
        f"axis-x label '{resolved_x_label}' axis-y label '裂纹数量' "
        "title active true text '微裂纹演化 (青:总 绿:拉 红:剪)' size 14 family 'Microsoft YaHei' style bold "
        "labels active true size 14 family 'Microsoft YaHei' style bold "
        "marks active true size 9 family 'Arial' style normal "
        "chart width 2 box off color 'black' position 52 4 size 46 44 grid active on transparency 0 "
        "legend active off"
    )
    cmds.extend([
        f"plot '{plot_name}' view projection perspective magnification 1.08 center (0.075,0.0,0.0) eye (0.075,-0.44,0.04)",
        f"plot '{plot_name}' current",
        f"plot '{plot_name}' show",
        f"plot '{plot_name}' update on",
    ])
    return cmds


def build_mode_b_commands(
    plot_name: str = "MCP Live Model",
    *,
    stress_tab: str = "",
    crack_total_tab: str = "",
    crack_tension_tab: str = "",
    crack_shear_tab: str = "",
    upper_curves: tuple[tuple[str, str, str, int, str], ...] | None = None,
    lower_curves: tuple[tuple[str, str, str, int, str], ...] | None = None,
    fracture_color_mode: str = "group",
    disp_title: str = "颗粒位移 |u| (m)",
    frac_title: str = "微裂纹分布 (红=张拉 / 蓝=剪切)",
    stress_title: str = "单轴压缩应力-应变曲线",
    crack_title: str = "裂纹演化 (黑虚=总 / 红=张拉 / 蓝=剪切)",
    x_label: str = "轴向压缩应变 (%)",
    y_upper_label: str = "轴向压应力 (MPa)",
    y_lower_label: str = "累积微裂纹数 (条)",
    x_offset: float = 0.032,
    y_offset: float = 0.0,
    disp_min: float | None = None,
    disp_max: float | None = None,
    center: tuple[float, float, float] = (0.068, 0.0, 0.0),
    eye: tuple[float, float, float] = (0.068, -0.28, 0.0),
) -> list[str]:
    """Build S-09 standard Mode B dual-cloud + dual chart-table commands (2400x1600 paper standard).

    Supports S-09/S-08 (group tension/shear), S-13 (fracture_color_mode='age'),
    S-15 (vertical y_offset + bounded disp_min/disp_max), and S-10/S-11 multi-curve overlays.
    """
    cx, cy, cz = center
    ex, ey, ez = eye
    u_curves = upper_curves or (("s_stress", stress_tab, "blue", 3, "solid"),)
    l_curves = lower_curves or (
        ("c_total", crack_total_tab, "black", 2, "dash"),
        ("c_tension", crack_tension_tab, "red", 3, "solid"),
        ("c_shear", crack_shear_tab, "blue", 3, "solid"),
    )
    cmds: list[str] = []
    for tbl, tab_path, _col, _w, _st in (*u_curves, *l_curves):
        cmds.extend([f"table '{tbl}' delete", f"table '{tbl}' import '{tab_path}'"])
    disp_range = (
        f"minimum {disp_min} maximum {disp_max}"
        if disp_min is not None and disp_max is not None
        else "minimum automatic maximum automatic"
    )
    frac_color_clause = (
        "color-by numeric-attribute 'age' color-options scaled ramp rainbow minimum automatic maximum automatic"
        if fracture_color_mode == "age"
        else "color-by text-attribute 'group' Any color-options named maximum-names 1000000 name-controls true "
        "colors global off clear label 'Default=tension' active on color 'red' label 'Default=shear' active on color 'blue'"
    )
    upper_series = " ".join(
        f"table '{tbl}' style line style-line width {int(w)} style {st} color '{col}'"
        for tbl, _tp, col, w, st in u_curves
    )
    lower_series = " ".join(
        f"table '{tbl}' style line style-line width {int(w)} style {st} color '{col}'"
        for tbl, _tp, col, w, st in l_curves
    )
    cmds.extend([
        f"plot '{plot_name}' clear",
        f"plot '{plot_name}' background 'white'",
        f"plot '{plot_name}' outline active on width 2 color 'black'",
        f"plot '{plot_name}' legend active true placement left size 25,55 copyright size 12 color 'gray' step active false time-real active false time-model active false title-customer active false view-info active false",
        (
            f"plot '{plot_name}' item create ball active on "
            f"color-by vector-attribute 'displacement' quantity mag color-options scaled ramp rainbow {disp_range} transparency 0 "
            f"map axis xyz rotate (0,0,0) translate ({-x_offset},{y_offset},0) scale (1,1,1) "
            f"legend active on title active true text '{disp_title}' size 40 family 'Microsoft YaHei' style bold color 'black' "
            "scaled labels active true size 18 family 'Arial' style normal color 'black' format 0 precision 2"
        ),
        (
            f"plot '{plot_name}' item create fracture active on "
            "shape fracture shrink-factor target 0.05 value 1 fill on outline active on width 1 color 'black' "
            f"{frac_color_clause} "
            f"map axis xyz rotate (0,0,0) translate ({x_offset},{-y_offset},0) scale (1,1,1) "
            f"legend active on title active true text '{frac_title}' size 40 family 'Microsoft YaHei' style bold color 'black'"
        ),
        (
            f"plot '{plot_name}' item create chart-table active on "
            f"{upper_series} "
            f"axis-x label '{x_label}' axis-y label '{y_upper_label}' "
            f"title active true text '{stress_title}' size 14 family 'Microsoft YaHei' style bold "
            "labels active true size 14 family 'Microsoft YaHei' style bold "
            "marks active true size 9 family 'Arial' style normal "
            "chart width 2 box off color 'black' position 52 51 size 46 44 grid active on transparency 0 legend active off"
        ),
        (
            f"plot '{plot_name}' item create chart-table active on "
            f"{lower_series} "
            f"axis-x label '{x_label}' axis-y label '{y_lower_label}' "
            f"title active true text '{crack_title}' size 14 family 'Microsoft YaHei' style bold "
            "labels active true size 14 family 'Microsoft YaHei' style bold "
            "marks active true size 9 family 'Arial' style normal "
            "chart width 2 box off color 'black' position 52 4 size 46 44 grid active on transparency 0 legend active off"
        ),
        f"plot '{plot_name}' view projection perspective magnification 1.0 roll 0 clip-front -1e10 clip-back 1e10 center ({cx},{cy},{cz}) eye ({ex},{ey},{ez})",
        f"plot '{plot_name}' current",
        f"plot '{plot_name}' show",
    ])
    return cmds


def ensure_paired_p3prj(png_path: str | Path) -> Path:
    """Verify formal PNG has a non-empty paired .p3prj project file."""
    from pathlib import Path
    p = Path(png_path)
    p3 = p.with_suffix(".p3prj")
    if not p3.is_file() or p3.stat().st_size == 0:
        raise ValueError(f"Missing or empty paired .p3prj for {p.name}: {p3}")
    return p3


def compute_y_axis_headroom(values: list[float], pct: float = 0.05) -> tuple[float, float]:
    """Return (y_min, y_max) with ~5% top headroom to prevent peak curve clipping."""
    if not values:
        return (0.0, 1.0)
    lo, hi = min(values), max(values)
    span = max(abs(hi - lo), abs(hi) * 0.1, 1e-6)
    y_min = 0.0 if 0.0 <= lo <= span * 0.05 else round(lo - span * 0.02, 4)
    y_max = round(hi + span * pct, 4)
    return (y_min, y_max)
