"""Engine-side script body for itasca_user_figure. It is READ AS TEXT by user_figure.py and sent to the engine
after a header that defines SRC, SAV, BAK, PLOT, FAMILIES, CMDS and PRODUCT (absent = "pfc3d"). It is never imported in the server process.
Tests execute it against a fake ``itasca`` module.

Order for a .sav source: fingerprint (pre) -> backup (abort if it fails) -> restore .sav -> fingerprint (loaded)
-> draw -> fingerprint (after). Any rollback restores the backup and is only reported as verified when the model
read back equals the fingerprint taken BEFORE the restore.
"""
import hashlib
import json
import os
import time

import itasca

PRODUCT = globals().get("PRODUCT", "pfc3d")
DELETE_PLOT = globals().get("DELETE_PLOT", True)
COLOR_MAX_PERCENTILE = globals().get("COLOR_MAX_PERCENTILE", None)


def _ball_disp_percentile(pct):
    if pct is None or PRODUCT != "pfc3d":
        return None
    try:
        vals = []
        for b in itasca.ball.list():
            disp_fn = getattr(b, "disp", None)
            if disp_fn is None:
                return None
            d = disp_fn()
            mag = (float(d[0]) ** 2 + float(d[1]) ** 2 + float(d[2]) ** 2) ** 0.5
            vals.append(mag)
        if not vals:
            return None
        vals.sort()
        idx = min(len(vals) - 1, max(0, int((len(vals) - 1) * float(pct) / 100.0)))
        vmax = vals[idx]
        return vmax if vmax > 0.0 else None
    except Exception:
        return None


def _row(vals):
    return ",".join("%.17g" % float(v) for v in vals)


def _fp_flac3d():
    tens = ("xx", "yy", "zz", "xy", "xz", "yz")
    zrows = ["%d;%s;%s" % (z.id(), _row(z.pos()), _row([getattr(z.stress(), t)() for t in tens]))
             for z in itasca.zone.list()]
    grows = ["%d;%s;%s;%s" % (g.id(), _row(g.pos()), _row(g.vel()), _row(g.disp()))
             for g in itasca.gridpoint.list()]
    return {"zones": itasca.zone.count(), "gridpoints": itasca.gridpoint.count(),
            "structures": itasca.structure.count(), "cycle": int(itasca.cycle()),
            "zone_sha256": hashlib.sha256("|".join(zrows).encode()).hexdigest(),
            "gp_sha256": hashlib.sha256("|".join(grows).encode()).hexdigest()}


def _fp():
    if PRODUCT == "flac3d":
        return _fp_flac3d()
    brows = ["%d;%s;%.17g;%s;%s" % (b.id(), _row(b.pos()), b.radius(), _row(b.vel()), _row(b.force_contact()))
             for b in itasca.ball.list()]
    wrows = ["%d;%s;%s;%s" % (w.id(), _row(w.pos()), _row(w.vel()), _row(w.force_contact()))
             for w in itasca.wall.list()]
    return {"balls": itasca.ball.count(), "walls": itasca.wall.count(),
            "clumps": itasca.clump.count(), "contacts": itasca.contact.count(),
            "cycle": int(itasca.cycle()),
            "ball_sha256": hashlib.sha256("|".join(brows).encode()).hexdigest(),
            "wall_sha256": hashlib.sha256("|".join(wrows).encode()).hexdigest()}


out = {"ok": False, "stage": "start",
       "restore_ms": 0.0, "draw_ms": 0.0,
       "backup": {"path": BAK, "made": False, "size": 0, "removed": False},  # noqa: F821
       "replace": {"attempted": False, "replaced": False},
       "restore": {"attempted": False, "restored": False, "verified": False, "error": None}}


def _cleanup_residual_user_plots():
    try:
        import itasca_mcp_bridge.console.project_files as pf

        reg = pf._get_registrar()
        app = reg._widgets.QApplication.instance()
        if app is None:
            return
        for w in app.allWidgets():
            try:
                cls = w.metaObject().className()
                if cls.endswith("ItascaDockWidget"):
                    title = str(w.windowTitle()).rstrip("*").strip()
                    if title.startswith("mcp_user_figure_"):
                        itasca.command("plot '%s' delete" % title)
            except Exception:
                continue
    except Exception:
        pass


def _restore_live_plot_front():
    _cleanup_residual_user_plots()
    try:
        itasca.command("plot 'MCP Live Model' current")
        itasca.command("plot 'MCP Live Model' show")
        itasca.command("plot 'MCP Live Model' view reset")
    except Exception:
        try:
            itasca.command("plot create 'MCP Live Model'")
            itasca.command("plot 'MCP Live Model' current")
            itasca.command("plot 'MCP Live Model' show")
            itasca.command("plot 'MCP Live Model' view reset")
        except Exception:
            pass


def _restore_backup(reason):
    r = out["restore"]
    r["attempted"] = True
    r["reason"] = reason
    try:
        itasca.command("model restore '%s'" % BAK)  # noqa: F821
        r["restored"] = True
        r["after"] = _fp()
        r["verified"] = r["after"] == out["pre"]
        if not r["verified"]:
            r["error"] = "readback fingerprint differs from the pre-restore fingerprint"
    except Exception as exc:
        r["error"] = "%s: %s" % (type(exc).__name__, exc)
    out["replace"]["replaced"] = not r["verified"]
    _restore_live_plot_front()


try:
    out["stage"] = "pre_fingerprint"
    out["pre"] = _fp()
    if SRC == "sav":  # noqa: F821
        out["stage"] = "backup"
        try:
            itasca.command("model save '%s'" % BAK)  # noqa: F821
            out["backup"]["size"] = os.path.getsize(BAK) if os.path.isfile(BAK) else 0  # noqa: F821
            out["backup"]["made"] = out["backup"]["size"] > 0
        except Exception as exc:
            out["backup"]["error"] = "%s: %s" % (type(exc).__name__, exc)
        if not out["backup"]["made"]:
            out["abort"] = "backup_failed"  # nothing has been replaced; do NOT restore
        else:
            out["stage"] = "restore_sav"
            out["replace"]["attempted"] = True
            _t_res_start = time.perf_counter()
            itasca.command("model restore '%s'" % SAV)  # noqa: F821
            out["restore_ms"] = round((time.perf_counter() - _t_res_start) * 1000.0, 2)
            out["replace"]["replaced"] = True
    if not out.get("abort"):
        out["stage"] = "loaded_fingerprint"
        loaded = _fp()
        out["loaded"] = loaded
        if PRODUCT == "flac3d":
            counts = {"zone": loaded["zones"], "gridpoint": loaded["gridpoints"], "structure": loaded["structures"]}
        else:
            counts = {"ball": loaded["balls"], "wall": loaded["walls"], "clump": loaded["clumps"],
                      "contact": loaded["contacts"]}
        out["counts"] = counts
        missing = [f for f in FAMILIES if counts.get(f, 1) == 0]  # noqa: F821
        if missing:
            out["missing"] = missing
            if SRC == "sav":  # noqa: F821
                out["stage"] = "rollback"
                _restore_backup("missing_plot_object")
        else:
            out["stage"] = "draw"
            _cleanup_residual_user_plots()
            try:
                try:
                    itasca.command("plot '%s' delete" % PLOT)  # noqa: F821
                except Exception:
                    pass
                _t_draw_start = time.perf_counter()
                _p_max = _ball_disp_percentile(COLOR_MAX_PERCENTILE)
                for c in CMDS:  # noqa: F821
                    if (_p_max is not None
                            and "item create ball " in c
                            and 'vector-attribute "displacement"' in c
                            and "maximum automatic" in c):
                        c = c.replace("maximum automatic", "maximum %.6g" % _p_max)
                    itasca.command(c)
                    if c.startswith("plot create "):
                        itasca.command("plot '%s' current" % PLOT)  # noqa: F821
                        itasca.command("plot '%s' show" % PLOT)  # noqa: F821
                out["draw_ms"] = round((time.perf_counter() - _t_draw_start) * 1000.0, 2)
            finally:
                if DELETE_PLOT:
                    try:
                        itasca.command("plot '%s' delete" % PLOT)  # noqa: F821
                    except Exception:
                        pass
                _restore_live_plot_front()
            out["after"] = _fp()
            out["ok"] = True
except Exception as exc:
    out["error"] = "%s: %s" % (type(exc).__name__, exc)
    if SRC == "sav" and out["backup"]["made"] and out["replace"]["attempted"]:  # noqa: F821
        out["stage"] = out["stage"] + "+rollback"
        _restore_backup("exception")

# Keep the backup whenever the live model may differ from what it was before the call.
_r = out["restore"]
_safe = (not out["replace"]["attempted"]) or out["ok"] or _r["verified"]
if out["backup"]["made"] and _safe:
    try:
        os.remove(BAK)  # noqa: F821
        out["backup"]["removed"] = True
    except Exception as exc:
        out["backup"]["remove_error"] = str(exc)
print("UFIG_RESULT " + json.dumps(out))
