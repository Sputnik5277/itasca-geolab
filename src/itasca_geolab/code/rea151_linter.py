"""Deterministic static linter for REA 151 cross-product hardware/API invariants."""
from __future__ import annotations

import os
import re
from typing import Any


def _strip_comments(raw_text: str, ext: str) -> list[tuple[int, str]]:
    """Strip Python/Itasca comments safely without corrupting multiline itasca.command strings."""
    from .rea151_rsi_rules import strip_comments_safe
    return strip_comments_safe(raw_text, ext)


def _find_pfc_p0_violations(
    code_lines: list[tuple[int, str]],
    full_lower: str,
    *,
    raw_text: str = "",
    ext: str = "",
) -> list[dict[str, Any]]:
    """Detect Batch 4B P0 & closeout hazards (servo vmax, dkt-cst+auto, solve...and, plot active, heavy 2t, call py, dup wall, tab<2, sav loop, inline no-sav)."""
    out: list[dict[str, Any]] = []
    has_shell_dkt = bool(
        re.search(r"\bdkt-cst\b|\bstructure\s+shell\s+(?:import|create)\b", full_lower)
    )
    subprop_active_prefix = {
        "title", "legend", "labels", "marks", "grid", "box", "step",
        "time-real", "time-model", "title-customer", "view-info", "activate",
    }
    cycles_vals = [int(m.group(1)) for m in re.finditer(r"\b(?:cycles|step)\s+(\d+)", full_lower)]
    max_cycles = max(cycles_vals, default=0)
    has_inline_gen = bool(re.search(r"\b(?:ball|rblock|clump)\s+(?:distribute|generate)\b", full_lower))
    is_heavy_script = bool(
        max_cycles >= 50000
        or (has_inline_gen and max_cycles >= 20000)
        or (has_shell_dkt and max_cycles >= 30000)
    )
    active_wall_ids: dict[str, int] = {}
    saw_call_py_line: int | None = None
    in_loop_depth = 0
    loop_restore_flagged = False
    restore_count = 0
    saved_before_heavy_solve = False

    for idx, line in code_lines:
        clean = line.strip()
        if not clean:
            continue
        low_clean = clean.lower()

        if saw_call_py_line is not None and ext in {".dat", ".p3dat", ".f3dat", ".p2dat"}:
            out.append({
                "rule": "PFC9_PROGRAM_CALL_PY_FOLLOWED_BY_CMD",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": f"pfc console swallows first 7 chars of line following program call '*.py' (L{saw_call_py_line}), corrupting '{clean[:40]}'.",
                "fix_action": "Keep program call '*.py' as the terminal command or split post-steps into a separate script / pure FISH.",
            })
            saw_call_py_line = None

        if ext in {".dat", ".p3dat", ".f3dat", ".p2dat"} and re.search(
            r"\bprogram\s+call\s+['\"][^'\"]+\.py['\"]", clean, re.IGNORECASE
        ):
            saw_call_py_line = idx

        # #32: heavy low-threads lock (program threads 1|2 on heavy runs)
        m_th = re.search(r"\bprogram\s+threads\s+(\d+)\b", clean, re.IGNORECASE)
        if m_th and is_heavy_script and int(m_th.group(1)) <= 2:
            out.append({
                "rule": "PFC9_HEAVY_LOW_THREADS",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": f"Heavy simulation (cycles={max_cycles}) locked to program threads {m_th.group(1)} risks 1800s+ timeouts.",
                "fix_action": "Use program threads 8..16 or Tier-1 LPT Wave-1 dynamic allocation threads=max(2, 16//wave_active).",
            })

        # Wall duplicate ID tracking in .dat/.p3dat/.p2dat
        if re.search(r"\bmodel\s+(?:new|restore)\b", clean, re.IGNORECASE):
            active_wall_ids.clear()
        if re.search(r"\bwall\s+delete\s+walls\b", clean, re.IGNORECASE):
            active_wall_ids.clear()
        elif re.search(r"\bwall\s+delete\b", clean, re.IGNORECASE):
            m_del = re.search(r"\brange\b[^\n]*\bid\s+(\d+)\b", clean, re.IGNORECASE)
            if m_del:
                active_wall_ids.pop(m_del.group(1), None)
        m_wg = re.search(r"\bwall\s+generate\b[^\n]*\bid\s+(\d+)\b", clean, re.IGNORECASE)
        if m_wg:
            wid = m_wg.group(1)
            if wid in active_wall_ids:
                out.append({
                    "rule": "PFC9_DUPLICATE_WALL_ID",
                    "severity": "CRITICAL",
                    "line": idx,
                    "content": clean[:120],
                    "msg": f"Duplicate wall generate id {wid} (already created at L{active_wall_ids[wid]}) raises engine wall ID conflict.",
                    "fix_action": f"Use 'wall addfacet id {wid} vertex ...' to append facets to the existing wall.",
                })
            else:
                active_wall_ids[wid] = idx

        # Inline generation without clean base SAV before heavy loading solve
        if re.search(r"\bmodel\s+save\b", clean, re.IGNORECASE):
            saved_before_heavy_solve = True
        m_cyc = re.search(r"\bmodel\s+solve\b[^\n]*\b(?:cycles|step)\s+(\d+)", clean, re.IGNORECASE)
        if m_cyc and int(m_cyc.group(1)) >= 20000 and has_inline_gen and not saved_before_heavy_solve:
            if not re.search(r"\bmodel\s+restore\b", full_lower):
                out.append({
                    "rule": "PFC9_INLINE_GEN_NO_BASE_SAV",
                    "severity": "CRITICAL",
                    "line": idx,
                    "content": clean[:120],
                    "msg": "Direct-generated model runs heavy loading solve (>=20k cycles) without first saving a clean pre-load base .sav.",
                    "fix_action": "Save a clean compacted/bonded base .sav before loading so branches & post-restore probes work reliably.",
                })

        # Multi-SAV loop restore guard (GUI/single Python script)
        if re.match(r"^(?:for|while)\s+.*:$", clean) or re.match(r"^loop\b", low_clean):
            in_loop_depth += 1
        elif re.match(r"^end_?loop\b", low_clean):
            in_loop_depth = max(0, in_loop_depth - 1)
        if re.search(r"\bmodel\s+restore\b", clean, re.IGNORECASE):
            restore_count += 1
            if (in_loop_depth > 0 or restore_count >= 3) and not loop_restore_flagged:
                loop_restore_flagged = True
                out.append({
                    "rule": "PFC9_MULTI_SAV_RESTORE_LOOP",
                    "severity": "CRITICAL",
                    "line": idx,
                    "content": clean[:120],
                    "msg": "Multi-.sav extraction must not loop 'model restore' inside GUI or single session (Qt crash / stall hazard).",
                    "fix_action": "Dispatch one independent headless console worker per .sav (or pure FISH per-SAV script).",
                })

        # Rule #9 fixed: flag plot item create ... active true ONLY when not preceded by sub-property keyword
        if re.search(r"\bplot\b[^\n]*\bitem\s+create\b", clean, re.IGNORECASE):
            for m in re.finditer(r"\bactive\s+true\b", clean, re.IGNORECASE):
                prefix_tokens = re.findall(r"[A-Za-z0-9_-]+", clean[: m.start()])
                prev_tok = prefix_tokens[-1].lower() if prefix_tokens else ""
                if prev_tok not in subprop_active_prefix:
                    out.append({
                        "rule": "PFC9_PLOT_ACTIVE_TRUE",
                        "severity": "CRITICAL",
                        "line": idx,
                        "content": clean[:120],
                        "msg": "plot item create used 'active true' instead of 'active on' (PFC 9.0 rejects item-level active true).",
                        "fix_action": "Use 'active on' after item create <kind> (keep 'active true' only for title/legend/labels/marks).",
                    })
                    break

        # #33 Ball group color "Default" without "None" hint
        if re.search(r"\bplot\b[^\n]*\bitem\s+create\s+ball\b", clean, re.IGNORECASE) and re.search(
            r"text-attribute\s+['\"]group['\"]", clean, re.IGNORECASE
        ):
            if re.search(r"\blabel\s+['\"]Default['\"]", clean) and not re.search(r"\blabel\s+['\"]None['\"]", clean):
                out.append({
                    "rule": "PFC9_BALL_NONE_GROUP_COLOR_HINT",
                    "severity": "WARNING",
                    "line": idx,
                    "content": clean[:120],
                    "msg": "Ball group legend uses 'Default' without 'None'; ungrouped PFC3D balls report group key 'None'.",
                    "fix_action": "Include label 'None' (e.g. group_colors={'None': 'wheat'}) so ungrouped balls receive the target color.",
                })

        # .tab < 2 points guard on inline write_itasca_tab calls
        m_tab = re.search(r"write_itasca_tab\s*\([^,]+,\s*\[([^\]]*)\]", clean)
        if m_tab:
            inner = m_tab.group(1).strip()
            tuple_cnt = len(re.findall(r"\([^)]*,[^)]*\)", inner))
            if tuple_cnt < 2:
                out.append({
                    "rule": "PLOT_TAB_TOO_FEW_POINTS",
                    "severity": "CRITICAL",
                    "line": idx,
                    "content": clean[:120],
                    "msg": f"write_itasca_tab called with < 2 data points ({tuple_cnt}), causing 10^301 empty-chart drift.",
                    "fix_action": "Ensure >= 2 valid (x, y) data points before writing/plotting .tab.",
                })

        from .rea151_rsi_rules import strip_non_command_quotes as _snq
        if re.search(r"\bwall\s+servo\b", _snq(clean, ext), re.IGNORECASE):
            if (
                re.search(r"\b(?:force|activate\s+(?:true|on))\b", clean, re.IGNORECASE)
                and not re.search(r"\bactivate\s+(?:false|off)\b", clean, re.IGNORECASE)
                and not re.search(r"\b(?:velocity-max|vmax)\b", clean, re.IGNORECASE)
            ):
                out.append({
                    "rule": "PFC9_WALL_SERVO_NO_VMAX",
                    "severity": "CRITICAL",
                    "line": idx,
                    "content": clean[:120],
                    "msg": "wall servo force/activate without velocity-max causes platen overshoot/Null-Wall crash under scaled timestep.",
                    "fix_action": "Add velocity-max <val> (e.g. velocity-max 1e-5 gain-factor 0.2..0.5).",
                })
        if has_shell_dkt and re.search(r"\bmodel\s+mechanical\s+timestep\s+automatic\b", clean, re.IGNORECASE):
            out.append({
                "rule": "PFC9_SHELL_TIMESTEP_AUTO",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": "dkt-cst shell paired with 'model mechanical timestep automatic' collapses dt to ~1e-17 s and spikes memory.",
                "fix_action": "Use 'model mechanical timestep scale' with coordinated shell E/t and velocity-max servo.",
            })
        _m_sol_cyc = re.search(r"\b(?:cycles|step)\s+(\d+)\b", clean, re.IGNORECASE)
        if (
            re.search(r"\bmodel\s+solve\b", clean, re.IGNORECASE)
            and re.search(r"\b(?:ratio(?:-average|-local|-max)?|fish-halt)\b", clean, re.IGNORECASE)
            and re.search(r"\b(?:cycles|step)\b", clean, re.IGNORECASE)
            and re.search(r"\band\b", clean, re.IGNORECASE)
            and (_m_sol_cyc is not None and int(_m_sol_cyc.group(1)) >= 100)
        ):
            out.append({
                "rule": "PFC9_SOLVE_AND_FORCE_FULL_CYCLES",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": "'model solve ratio-average/fish-halt ... cycles ... and' forces running all cycles even after convergence/halt.",
                "fix_action": "Remove trailing 'and' so OR semantics halt immediately upon equilibrium or fish-halt.",
            })
        if re.search(r"\bplot\b[^\n]*\bitem\s+create\s+chart-history\b", clean, re.IGNORECASE):
            if not re.search(r"\btitle\b[^\n]*\bactive\s+true\b", clean, re.IGNORECASE):
                out.append({
                    "rule": "PFC9_CHART_HISTORY_MISSING_TITLE",
                    "severity": "CRITICAL",
                    "line": idx,
                    "content": clean[:120],
                    "msg": "chart-history item missing 'title active true' suppresses curve panel title rendering.",
                    "fix_action": "Add \"title active true text '<title>'\" before chart layout options.",
                })
    return out




def _check_fish_perf_and_batch4b_rules(
    code_lines: list[tuple[int, str]],
    full_lower: str,
    *,
    raw_text: str = "",
    ext: str = "",
) -> list[dict[str, Any]]:
    """Parity rules synced from Mac inspect_simulation_script (#1-#34) + Batch 4B Pitfall 8."""
    out: list[dict[str, Any]] = []

    # 1-4: PFC9 FISH / bond / callback syntax rules
    syntax_rules = (
        (
            "PFC9_FISH_MATH_MOD",
            r"\bmath\.mod\s*\(",
            "PFC 9.0 FISH has no math.mod(...); engine raises ValueError.",
            "Replace with a - int(a / b) * b or math.fmod.",
        ),
        (
            "PFC9_FISH_CONTACTMAP_LIST_SIZE",
            r"\blist\.size\s*\([^)]*contactmap",
            "list.size(ball.contactmap(...)) fails with Map to List type mismatch.",
            "Use map.size(ball.contactmap(bp)).",
        ),
        (
            "PFC9_PB_BOND_SYNTAX",
            r"\bcontact\s+method\s+pb_bond\b",
            "Invalid PFC 9.0 syntax 'contact method pb_bond'.",
            "Use 'contact method bond gap <val> range ...'.",
        ),
        (
            "PFC9_CALLBACK_NEG1",
            r"\bfish\s+callback\s+add\b[^\n]*\s-1(?:\.0)?(?:\s|$)",
            "fish callback add ... -1.0 does not fire during PFC 9.0 mechanical cycling.",
            "Move in-step monitoring into model solve fish-halt @fn or event bond_break.",
        ),
    )
    from .rea151_rsi_rules import strip_non_command_quotes as _snq_syn
    for idx, line in code_lines:
        clean = (_snq_syn(line, ".py") if line.strip().startswith(("'", '"')) else line).strip()
        if not clean:
            continue
        for rule_id, pat, msg, fix_act in syntax_rules:
            if re.search(pat, clean, re.IGNORECASE):
                out.append({
                    "rule": rule_id,
                    "severity": "CRITICAL",
                    "line": idx,
                    "content": clean[:120],
                    "msg": msg,
                    "fix_action": fix_act,
                })

    # 5: C34_CALLBACK_MISUSE (allow flatjoint 3-entry context)
    for pos, (idx, line) in enumerate(code_lines):
        clean = line.strip()
        if not clean:
            continue
        if re.search(r"\bentries\s*\(\s*3\s*\)", clean, re.IGNORECASE):
            win_lo = max(0, pos - 8)
            win_hi = min(len(code_lines), pos + 4)
            ctx = "\n".join(t for _, t in code_lines[win_lo:win_hi])
            if re.search(r"\bflatjoint\b", ctx, re.IGNORECASE):
                continue
            out.append({
                "rule": "C34_CALLBACK_MISUSE",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": "entries(3) used outside flatjoint context (C34 callback slot mismatch).",
                "fix_action": "Use entries(2) for linearpbond/smoothjoint/softbond; reserve entries(3) for flatjoint.",
            })

    # 6-7: PERF_HALT_BALL_LOOP_EXTRA & PERF_INNER_LOOP_MODEL_CLEAN
    funcs: dict[str, tuple[int, list[tuple[int, str]]]] = {}
    cur_name: str | None = None
    cur_start = 0
    cur_body: list[tuple[int, str]] = []
    halt_targets: set[str] = set()
    for idx, line in code_lines:
        s = line.strip()
        if not s:
            continue
        for m in re.finditer(r"\bfish-halt\s+@([A-Za-z0-9_]+)", s, re.IGNORECASE):
            halt_targets.add(m.group(1).lower())
        m_def = re.match(r"^fish\s+define\s+([A-Za-z0-9_]+)", s, re.IGNORECASE)
        if m_def:
            cur_name = m_def.group(1).lower()
            cur_start = idx
            cur_body = []
            continue
        if cur_name is not None:
            if re.match(r"^end\b", s, re.IGNORECASE):
                funcs[cur_name] = (cur_start, cur_body)
                cur_name = None
                cur_body = []
            else:
                cur_body.append((idx, line))

    ball_extra_loop_funcs: set[str] = set()
    for fname, (_st, body) in funcs.items():
        btxt = "\n".join(l for _, l in body)
        if re.search(r"\bloop\s+foreach\b[^\n]*\bball\.list\b", btxt, re.IGNORECASE) and re.search(
            r"\bball\.extra\s*\(", btxt, re.IGNORECASE
        ):
            ball_extra_loop_funcs.add(fname)

    for fname, (st_line, body) in funcs.items():
        if "halt" in fname or fname in halt_targets:
            if fname in ball_extra_loop_funcs:
                out.append({
                    "rule": "PERF_HALT_BALL_LOOP_EXTRA",
                    "severity": "CRITICAL",
                    "line": st_line,
                    "content": f"fish define {fname} (in-step loop ball.list + ball.extra)",
                    "msg": "Halt/in-step FISH function loops ball.list writing ball.extra (~3.2x slowdown).",
                    "fix_action": "Move ball.extra refresh outside fish-halt and run once after solve halts.",
                })
            else:
                for b_idx, b_line in body:
                    bs = b_line.strip()
                    hit_fn = next(
                        (fn for fn in ball_extra_loop_funcs if re.search(rf"\b{re.escape(fn)}\b", bs, re.IGNORECASE)),
                        None,
                    )
                    if hit_fn:
                        out.append({
                            "rule": "PERF_HALT_BALL_LOOP_EXTRA",
                            "severity": "CRITICAL",
                            "line": b_idx,
                            "content": bs[:120],
                            "msg": f"Halt function {fname} invokes ball.extra loop helper {hit_fn} inside mechanical cycling.",
                            "fix_action": f"Call {hit_fn} after model solve completes, not inside fish-halt.",
                        })
                        break

        # 10: Batch 4B Pitfall 8 - loadhalt single threshold without displacement/strain/cycle guard
        if ("loadhalt" in fname or ("halt" in fname and fname in halt_targets)) and body:
            btxt = "\n".join(l.lower() for _, l in body)
            has_peak_drop = bool(re.search(r"peak|sig_max|f_peak|stress_max", btxt)) and bool(
                re.search(r"0\.[5-9]|post|drop|ratio", btxt)
            )
            has_dual_guard = bool(
                re.search(r"disp|strain|cycle|step|eps_|dz_|dy_|u_top|seat|min_peak", btxt)
            )
            if has_peak_drop and not has_dual_guard:
                out.append({
                    "rule": "PFC9_LOADHALT_SINGLE_THRESHOLD",
                    "severity": "WARNING",
                    "line": st_line,
                    "content": f"fish define {fname} (peak-drop halt without disp/strain/cycle guard)",
                    "msg": "Load-halt checks peak drop without displacement/strain/cycle minimum guard (prone to early platen contact glitch halt).",
                    "fix_action": "Add displacement/strain/cycle minimum gate alongside peak stress drop threshold.",
                })

    loop_stack: list[str] = []
    for idx, line in code_lines:
        s = line.strip()
        if not s:
            continue
        if re.match(r"^(?:fish\s+define|end)\b", s, re.IGNORECASE):
            loop_stack.clear()
            continue
        if re.match(r"^loop\b", s, re.IGNORECASE):
            loop_stack.append(s.lower())
            continue
        if re.match(r"^end_?loop\b", s, re.IGNORECASE):
            if loop_stack:
                loop_stack.pop()
            continue
        if re.search(r"\bmodel\s+clean\b", s, re.IGNORECASE):
            in_nested = len(loop_stack) >= 2
            in_substep = any(re.search(r"\b(?:jj|substep|sub_step)\b", hdr) for hdr in loop_stack)
            if in_nested or in_substep:
                out.append({
                    "rule": "PERF_INNER_LOOP_MODEL_CLEAN",
                    "severity": "CRITICAL",
                    "line": idx,
                    "content": s[:120],
                    "msg": "model clean called inside nested/substep loop forces repeated full contact rebuilds.",
                    "fix_action": "Move model clean to outer cycle boundary; keep only model cycle in inner substeps.",
                })

    # 8: SIGN_CONVENTION_OMISSION (WARNING when plotting/exporting stress without ISRM sign convention)
    has_plot_or_export = bool(
        re.search(r"\bplot\s+create\b", full_lower)
        or re.search(r"\bitem\s+create\s+chart-(?:table|history)\b", full_lower)
        or re.search(r"\btable\b[^\n]*\bexport\b", full_lower)
        or re.search(r"\bplot\b[^\n]*\bexport\b", full_lower)
    )
    has_stress_subject = bool(
        re.search(r"\b(?:axial_stress|sig_ax|ucs_stress)\b|压应力|轴向应力", full_lower)
    )
    if has_plot_or_export and has_stress_subject:
        has_scale_y = bool(re.search(r"scale-y\s*-\s*1", full_lower))
        raw_lower = raw_text.lower() if raw_text else full_lower
        has_positive_comp = any(
            k in raw_lower for k in ("压正", "压为正", "压应力", "compression (+)", "compression is positive")
        ) or bool(re.search(r"-\s*ball\.stress|math\.abs\s*\(\s*wall\.force", full_lower))
        if not (has_scale_y or has_positive_comp):
            out.append({
                "rule": "SIGN_CONVENTION_OMISSION",
                "severity": "WARNING",
                "line": 1,
                "content": "stress plot/export without ISRM compression-positive convention",
                "msg": "Stress plot/export lacks ISRM compression-positive sign flip (scale-y -1.0 or explicit label).",
                "fix_action": "Add scale-y -1.0e-6 or flip compressive stress sign and annotate '(MPa, compression +)'.",
            })

    # 9: Batch 4B Pitfall 8 - PFC9_MISSING_ENERGY_MECHANICAL_ON
    reads_mech_energy = (ext != ".f3dat") and bool(
        re.search(r"\bmech\.energy\s*\(|\bhistory\s+mechanical\s+energy\b|\benergy\.value\s*\(", full_lower)
    )
    enables_mech_energy = bool(
        re.search(r"\bmodel\s+energy\s+mechanical\s+on\b|\bzone\s+mechanical\s+energy\s+active\s+(?:true|on)\b", full_lower)
    )
    restores_sav = bool(re.search(r"\bmodel\s+restore\b", full_lower))
    if reads_mech_energy and not enables_mech_energy and not restores_sav:
        e_line = next(
            (i for i, ln in code_lines if re.search(r"mech\.energy|history\s+mechanical\s+energy|energy\.value", ln, re.IGNORECASE)),
            1,
        )
        out.append({
            "rule": "PFC9_MISSING_ENERGY_MECHANICAL_ON",
            "severity": "CRITICAL",
            "line": e_line,
            "content": "mech.energy query without 'model energy mechanical on'",
            "msg": "Script queries mechanical energy without enabling 'model energy mechanical on' (all energy channels stay 0).",
            "fix_action": "Add 'model energy mechanical on' before cycling/solving.",
        })

    # 11-14: Final 4 Mac parity rules (bringing Mac<->Sim alignment to 34/34 = 100%)
    for pos, (idx, line) in enumerate(code_lines):
        clean = line.strip()
        if not clean:
            continue
        # 11. PYSIDE_GUI_CRASH (block onShowPlot/processEvents and unsafe UI-mutating ItascaDockWidget calls; allow read-only className checks)
        _unsafe_dock = bool(
            re.search(r"\bItascaDockWidget\b", clean)
            and re.search(r"\.(?:show|raise_|activateWindow|close|setVisible)\s*\(", raw_text)
        )
        if (
            re.search(r"\bonShowPlot\b", clean, re.IGNORECASE)
            or re.search(r"\bprocessEvents\b", clean)
            or _unsafe_dock
        ):
            out.append({
                "rule": "PYSIDE_GUI_CRASH",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": "PySide/Qt cross-thread reflection (onShowPlot/processEvents/ItascaDockWidget) crashes PFC C++ event loop.",
                "fix_action": "Remove PySide reflection and use native CLI commands: itasca.command(\"plot '<name>' current\").",
            })
        # 12. V9_PIP_INSTALL_ITASCA
        if re.search(r"\bpip(?:3)?\s+install\b[^\n;|&]*\bitasca(?=\s|[\"' ;&|]|$)", clean, re.IGNORECASE):
            out.append({
                "rule": "V9_PIP_INSTALL_ITASCA",
                "severity": "WARNING",
                "line": idx,
                "content": clean[:120],
                "msg": "PyPI 'itasca' lacks FLAC3D/PFC 9.0 built-in array APIs (zonearray/ballarray).",
                "fix_action": "Invoke Itasca 9.0 embedded exe64\\python310 directly instead of pip install itasca.",
            })
        # 13. SOLVE_WITHOUT_HALT (bare model solve without any convergence/cycle/halt bound)
        if ext != ".f3dat" and re.match(r"^(?:model\s+solve|solve)(?:\s|$)", clean, re.IGNORECASE):
            if not re.search(r"\b(?:ratio(?:-average|-local|-max)?|cycles|time|age|fish-halt|halt)\b", clean, re.IGNORECASE):
                out.append({
                    "rule": "SOLVE_WITHOUT_HALT",
                    "severity": "WARNING",
                    "line": idx,
                    "content": clean[:120],
                    "msg": "Bare 'model solve' lacks explicit ratio/cycles/fish-halt termination bound.",
                    "fix_action": "Add explicit bound such as 'ratio-average 1e-5 or cycles 30000' or 'fish-halt @fn'.",
                })
        # 14. TABLE_CHUNKING_PERF (PFC 9.0 legal fix: native history + chart-history; NEVER invalid 'table copy history')
        if re.search(r"\b(?:for\s+.*in.*:|while\s+.*:|loop\s+(?:foreach|while|for|local))\b", clean, re.IGNORECASE):
            block = "\n".join(t for _, t in code_lines[pos + 1 : pos + 11])
            if re.search(r"\btable\s*\.\s*add\b|\btable\s+(?:['\"][^'\"]+['\"]\s+)?add\b", block, re.IGNORECASE):
                out.append({
                    "rule": "TABLE_CHUNKING_PERF",
                    "severity": "WARNING",
                    "line": idx,
                    "content": clean[:120],
                    "msg": "Per-iteration 'table add' inside loop causes severe IPC/overhead slowdown.",
                    "fix_action": "Use native FISH 'history' + 'chart-history' or post-solve batch export (do NOT use invalid PFC9 'table copy history').",
                })

    # 15 (#42). AE_FAKE_RANDOM_DATA (deterministic AE / moment-tensor guard matching Mac #42)
    is_ae_ctx = bool(re.search(r"(?:moment_tensor|ra_af|ae_events?|b_value|seismic)", full_lower))
    allow_synth = "--allow-synthetic" in raw_text or "ALLOW_SYNTHETIC_TEST" in raw_text
    if ext == ".py" and is_ae_ctx and not allow_synth:
        for idx, line in code_lines:
            if re.search(r"\b(?:np|numpy)\.random\.|\brandom\.(?:gauss|lognormvariate|betavariate|uniform|normalvariate)\s*\(", line):
                out.append({
                    "rule": "AE_FAKE_RANDOM_DATA",
                    "severity": "CRITICAL",
                    "line": idx,
                    "content": line.strip()[:120],
                    "msg": "AE/moment-tensor/RA-AF script fabricates events via np.random/random instead of reading real .sav/.csv data.",
                    "fix_action": "Consume genuine PFC bond-break/moment-tensor .sav/.csv outputs (or pass --allow-synthetic only in isolated unit fixtures).",
                })

    return out


def find_rea151_violations(script_text: str, *, filename: str = "") -> list[dict[str, Any]]:
    """Return structured REA 151 violations for Python/FISH/DAT/UDAT scripts."""
    if not script_text:
        return []
    ext = os.path.splitext(filename)[1].lower() if filename else ""
    code_lines = _strip_comments(script_text, ext)
    _py_cmd_lines: list[tuple[int, str]] = []
    if ext == ".py" or (ext == "" and re.search(r"\b(?:itasca|it)\s*\.\s*commands?\s*\(", script_text)):
        from .rea151_rsi_rules import _PY_CMD_RE, extract_python_command_calls
        _py_cmd_lines = extract_python_command_calls(script_text)
        _py_cmd_line_nos = {ln for ln, _ in _py_cmd_lines}
        if _py_cmd_lines:
            code_lines = [(ln, re.sub(r"'[^']*'|\"[^\"]*\"", "''", t) if (ln in _py_cmd_line_nos and _PY_CMD_RE.search(t)) else t) for ln, t in code_lines] + _py_cmd_lines
    else:
        _py_cmd_line_nos = set()
    full_code = "\n".join(text for _, text in code_lines)
    full_lower = full_code.lower()

    is_explicit_2d = ext in {".p2dat", ".p2fis"} or bool(
        re.search(r"\bpfc2d\b|\bdim\s*(?:=|==)\s*2\b", script_text + "\n" + os.path.basename(filename), re.IGNORECASE)
    )
    has_bond_break = bool(re.search(r"\bevent\s+bond_break\b|\bbond_break\b", full_lower))
    has_linearcbond = bool(re.search(r"\blinearcbond\b", full_lower))
    has_4slot_model = bool(re.search(r"\b(?:linearpbond|softbond)\b", full_lower))
    has_array_size = bool(re.search(r"\barray\.size\s*\([^)]*,\s*1\s*\)", full_lower))
    is_udec_context = ext == ".udat" or bool(
        re.search(r"\budec700\b|\bitasca_udec_conpty\b|;\s*udec\b", script_text, re.IGNORECASE)
    )

    violations: list[dict[str, Any]] = []
    for idx, line in code_lines:
        clean = line.strip()
        if not clean:
            continue
        if re.search(r"\bzonearray\s*\.\s*work_elastic_shear\s*\(", clean, re.IGNORECASE):
            violations.append({
                "rule": "REA_FLAC_ZONEARRAY_WORK_ELASTIC_SHEAR",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": "FLAC3D/FLAC2D 9.00.184 zonearray.work_elastic_shear() is cross-wired to work_plastic_total.",
                "fix_action": "Use per-zone z.work_elastic_total() or z.work_elastic_shear().",
            })
        if re.search(r"\bzonearray\s*\.\s*work_plastic_shear\s*\(", clean, re.IGNORECASE):
            violations.append({
                "rule": "REA_FLAC_ZONEARRAY_WORK_PLASTIC_SHEAR",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": "FLAC3D/FLAC2D 9.00.184 zonearray.work_plastic_shear() is cross-wired to work_elastic_total.",
                "fix_action": "Use per-zone z.work_plastic_total() or z.work_plastic_shear().",
            })
        if not is_explicit_2d and re.search(
            r"\b(?:ballarray|clumparray|wallarray|rblockarray)\s*\.\s*(?:set_)?rotation(?:_vel)?\s*\(",
            clean,
            re.IGNORECASE,
        ):
            violations.append({
                "rule": "REA_PFC3D_ARRAY_ROTATION_GHOST",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": "PFC3D 9.0 arrays do not implement *rotation* ghost methods.",
                "fix_action": "Use *euler*() or *spin*() in 3D PFC.",
            })
        if re.search(r"\bcfdarray\s*\.\s*(?:in_group|set_group)\s*\(", clean, re.IGNORECASE):
            violations.append({
                "rule": "REA_PFC3D_CFDARRAY_GROUP_GHOST",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": "PFC3D 9.0 cfdarray lacks in_group()/set_group() methods.",
                "fix_action": "Iterate individual CFD elements or use native group query commands.",
            })
        if has_bond_break and re.search(r"\b(?:entries|arr)\s*\(\s*4\s*\)", clean, re.IGNORECASE):
            if has_linearcbond:
                violations.append({
                    "rule": "REA_PFC_BONDBREAK_SLOT_UNSAFE",
                    "severity": "CRITICAL",
                    "line": idx,
                    "content": clean[:120],
                    "msg": "linearcbond bond_break callback only passes 3 slots; reading slot 4 crashes.",
                    "fix_action": "Check array.size(arr, 1) before reading slot 4, or restrict to linearpbond/softbond.",
                })
            elif not has_array_size and not has_4slot_model:
                violations.append({
                    "rule": "REA_PFC_BONDBREAK_SLOT_UNSAFE",
                    "severity": "WARNING",
                    "line": idx,
                    "content": clean[:120],
                    "msg": "Generic bond_break callback reads slot 4 without checking array.size(arr, 1).",
                    "fix_action": "Guard slot 4 access with array.size(arr, 1) >= 4.",
                })
        if re.search(
            r"\b(?:subcontactarray|contactarray|vertexarray|facearray|edgearray|flowzonearray|flowknotarray)\s*\.\s*state\s*\(",
            clean,
            re.IGNORECASE,
        ):
            violations.append({
                "rule": "REA_3DEC_SUBCONTACTARRAY_STATE_GHOST",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": "3DEC 9.0 subcontactarray/contactarray family only exposes 5 base methods and has no .state().",
                "fix_action": "Iterate elements directly instead of calling array.state().",
            })
        if re.search(r"\bprogram\s+load\s+module\s+['\"]?python['\"]?\b", clean, re.IGNORECASE):
            violations.append({
                "rule": "REA_UDEC_PYTHON_MODULE_CRASH",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": "UDEC 7.0 ships no embedded Python host; program load module 'python' crashes (0xC0000409).",
                "fix_action": "Remove Python module load and drive via itasca_udec_conpty.",
            })
        if is_udec_context and re.search(
            r"\bplot\s+(?:create|export|item|bitmap|current|show)\b",
            clean,
            re.IGNORECASE,
        ):
            violations.append({
                "rule": "REA_UDEC_HEADLESS_PLOT",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": "UDEC 7.0 headless console disallows PLOT commands.",
                "fix_action": "Remove PLOT commands and save checkpoints with model save / program log-file.",
            })
        if re.search(r"\b(?:zone\s+)?(?:gridpoint|gp)\s+initialize\s+biot-modulus\b", clean, re.IGNORECASE):
            violations.append({
                "rule": "V9_BIOT_MODULUS_DEPRECATED",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": "7.0 manual typo biot-modulus is invalid in FLAC3D 9.0.",
                "fix_action": "Use zone gridpoint initialize biot instead.",
            })
        if re.search(r"\bmodel\s+(?:mechanical|fluid)\s+slave\b", clean, re.IGNORECASE):
            violations.append({
                "rule": "V9_SLAVE_DEPRECATED",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": "7.0 slave keyword was renamed in FLAC3D 9.0.",
                "fix_action": "Use model mechanical follower or model fluid follower.",
            })
        if ext in {".py", ""} and re.search(r"\btime\.clock\s*\(", clean):
            violations.append({
                "rule": "V9_PYTHON_TIME_CLOCK",
                "severity": "CRITICAL",
                "line": idx,
                "content": clean[:120],
                "msg": "time.clock() was removed in Python 3.8+ / Itasca 9.0 (Python 3.10).",
                "fix_action": "Use time.perf_counter() or time.process_time().",
            })
        if re.search(r"\bhistory\s+interval\s+1(?:\s|$)", clean, re.IGNORECASE) and not re.search(
            r"\bmodel\s+(?:configure\s+dynamic|dynamic\s+active\s+on)\b", full_lower
        ):
            violations.append({
                "rule": "PERF_HISTORY_INTERVAL_ONE",
                "severity": "WARNING",
                "line": idx,
                "content": clean[:120],
                "msg": "Quasi-static run with history interval 1 writes every step and drags I/O.",
                "fix_action": "Use history interval 10~100 for quasi-static runs (dynamic wave exempt).",
            })
        if ext == ".py":
            m_obj = re.match(
                r"^\s*for\s+.+?\s+in\s+.*?\b(?:itasca|it)\s*\.\s*(zone|gridpoint|ball)\s*\.\s*list\s*\(\s*\)",
                clean,
            )
            if m_obj:
                kind = m_obj.group(1)
                violations.append({
                    "rule": "PERF_PYTHON_LOOP_OBJECT_LIST",
                    "severity": "WARNING",
                    "line": idx,
                    "content": clean[:120],
                    "msg": f"Python for-loop over it.{kind}.list() is 3~4.7x slower than vectorized it.{kind}array.",
                    "fix_action": f"Replace post-solve bulk extraction with it.{kind}array vectorized getters.",
                })

    if ext in {".dat", ".p3dat", ".f3dat", ".p2dat"} and (
        re.search(r"\bmodel\s+solve\b", full_lower) or re.search(r"\bmodel\s+cycle\s+\d{3,}\b", full_lower)
    ) and not re.search(r"\bprogram\s+threads\b", full_lower):
        solve_line = next(
            (ln for ln, c in code_lines if re.search(r"\bmodel\s+(?:solve|cycle\s+\d{3,})\b", c, re.IGNORECASE)),
            1,
        )
        violations.append({
            "rule": "PERF_MISSING_PROGRAM_THREADS",
            "severity": "WARNING",
            "line": solve_line,
            "content": "model solve/cycle (missing program threads)",
            "msg": "Solve script omits 'program threads'; if Registry is locked to 1, runs slow down ~9x.",
            "fix_action": "Add 'program threads 16' (solo inflection) or 'program threads 8' (multi-process batch).",
        })
    if ext == ".f3dat" and re.search(r"\bmodel\s+solve\b", full_lower) and not re.search(r"\bmodel\s+large-strain\b", full_lower):
        solve_line = next((i for i, ln in code_lines if re.search(r"\bmodel\s+solve\b", ln, re.IGNORECASE)), 1)
        solve_text = next((ln.strip()[:120] for i, ln in code_lines if i == solve_line), "model solve")
        violations.append({
            "rule": "V9_FLAC3D_MISSING_LARGE_STRAIN",
            "severity": "CRITICAL",
            "line": solve_line,
            "content": solve_text,
            "msg": "FLAC3D 9.0 .f3dat executes 'model solve' without explicitly declaring 'model large-strain on|off'.",
            "fix_action": "Add 'model large-strain on' or 'model large-strain off' before 'model solve'.",
        })
    violations.extend(_find_pfc_p0_violations(code_lines, full_lower, raw_text=script_text, ext=ext))
    violations.extend(_check_fish_perf_and_batch4b_rules(code_lines, full_lower, raw_text=script_text, ext=ext))
    # P0-1 (#43-#45): PFC9 embedded Python model reset & invalid CLI/plot keywords (red->green 2026-11-23)
    if (ext == ".py" or _py_cmd_lines) and re.search(r"\bimport\s+itasca\b", script_text):
        for ln, c in code_lines:
            if re.search(r"(?:itasca|it)\.commands?\(\s*[rf]?[\"'].*?\bmodel\s+(?:new|restore)\b", c, re.IGNORECASE) or (
                ln in _py_cmd_line_nos and re.search(r"^\s*model\s+(?:new|restore)\b", c, re.IGNORECASE)
            ):
                violations.append({
                    "rule": "PFC9_EMBEDDED_PY_MODEL_RESET",
                    "severity": "CRITICAL",
                    "line": ln,
                    "content": c.strip()[:120],
                    "msg": "Calling it.command('model new|restore') inside embedded PFC9 Python resets the running Python thread and hangs.",
                    "fix_action": "Execute 'model new' or 'model restore' in the top-level .p3dat BEFORE 'program call <script.py>'.",
                })
    for ln, c in code_lines:
        from .rea151_rsi_rules import strip_non_command_quotes
        _c_unq = strip_non_command_quotes(c, ext)
        if re.search(r"\bprojection\s+orthographic\b|\bcopyright\s+active\s+false\b", _c_unq, re.IGNORECASE):
            violations.append({
                "rule": "PFC9_INVALID_PLOT_KEYWORD",
                "severity": "CRITICAL",
                "line": ln,
                "content": c.strip()[:120],
                "msg": "Invalid PFC 9.0 plot keyword ('projection orthographic' or 'copyright active false') aborts bitmap export.",
                "fix_action": "Use 'projection perspective|parallel' and 'legend active false' or 'copyright size 8 color white'.",
            })
        if re.search(r"\bplot\s+['\"][^'\"]+['\"]\s+(?!item\b)", c, re.IGNORECASE) and len(re.findall(r"(?<![A-Za-z0-9_-])(outline|title-job|title|legend)\s+(?:active\b|size\b|color\b|font\b|text\b|position\b|['\"])", c, re.IGNORECASE)) >= 2:
            violations.append({
                "rule": "PFC9_PLOT_CHAINED_SUBCOMMANDS", "severity": "CRITICAL", "line": ln, "content": c.strip()[:120],
                "msg": "PFC 9.0 disallows chaining multiple top-level plot subcommands (outline/title/title-job/legend) on one command line.",
                "fix_action": "Split into separate it.command('plot <name> <subcmd> ...') calls, one top-level plot modifier per line.",
            })
        _lm = re.search(r"\bplot\b[^\n]*\blegend\b[^\n]*\bsize\s+(\d+)\s*[, ]\s*(\d+)", c, re.IGNORECASE)
        if _lm and not re.search(r"\bitem\s+create\b", c, re.IGNORECASE) and not (25 <= int(_lm.group(1)) <= 50):
            violations.append({
                "rule": "PFC9_PLOT_LEGEND_SIZE_RANGE", "severity": "CRITICAL", "line": ln, "content": c.strip()[:120],
                "msg": f"PFC 9.0 plot legend width ({_lm.group(1)}) is outside allowed integer range [25, 50].",
                "fix_action": "Set plot legend size width to an integer in [25, 50], e.g. 'size 25,40'.",
            })
    # #46: FLAC3D zone reflect without zone gridpoint merge (V02 center-axis seam bug 2026-11-23)
    if ext in {".f3dat", ".dat"} and re.search(r"\bzone\s+reflect\b", full_lower):
        if not re.search(r"\bzone\s+(?:gridpoint\s+merge|attach)\b", full_lower):
            ref_line = next((i for i, ln in code_lines if re.search(r"\bzone\s+reflect\b", ln, re.IGNORECASE)), 1)
            ref_text = next((ln.strip()[:120] for i, ln in code_lines if i == ref_line), "zone reflect")
            violations.append({
                "rule": "FLAC3D_REFLECT_WITHOUT_MERGE",
                "severity": "CRITICAL",
                "line": ref_line,
                "content": ref_text,
                "msg": "FLAC3D 'zone reflect' mirrors mesh without welding duplicate gridpoints along reflection planes, causing center-axis stress drop.",
                "fix_action": "Add 'zone gridpoint merge' immediately after the last 'zone reflect' command.",
            })
    # #47: FLAC3D compound `range position-x ... position-y ... not` only negates last clause (cuts 1/4 instead of 3/4)
    if ext in {".f3dat", ".dat", ".py"}:
        for ln, c in code_lines:
            if re.search(r"\brange\b[^\n]*\bposition-x\b[^\n]*\bposition-y\b[^\n]*\bnot\b", c, re.IGNORECASE):
                violations.append({
                    "rule": "FLAC3D_RANGE_COMPOUND_NOT",
                    "severity": "WARNING",
                    "line": ln,
                    "content": c.strip()[:120],
                    "msg": "Compound 'range position-x ... position-y ... not' only negates the second clause in FLAC3D 9.0, leaving a 1/4 sliver instead of a 3/4 cylinder.",
                    "fix_action": "Assign a FISH zone group (e.g. if (zx>0 & zy<0) -> cut_1q else keep_3q) and plot with `method average ... range group 'keep_3q'`.",
                })
    # #48: PFC3D 9.0 LF-only or mixed CRLF/LF .p3dat swallows first 6 bytes right after `program call`
    if ext == ".p3dat":
        raw_all = script_text.splitlines(keepends=True)
        for idx, raw_line in enumerate(raw_all):
            if re.match(r"^\s*program\s+call\b", raw_line, re.IGNORECASE) and not raw_line.endswith("\r\n"):
                nxt = raw_all[idx + 1].strip() if idx + 1 < len(raw_all) else ""
                if nxt and not nxt.startswith(";"):
                    violations.append({
                        "rule": "PFC9_PROGRAM_CALL_LF_SWALLOW",
                        "severity": "WARNING",
                        "line": idx + 1,
                        "content": raw_line.strip()[:120],
                        "msg": "PFC3D 9.0 headless console can swallow leading bytes after `program call` in Unix LF-only or mixed-LF .p3dat files.",
                        "fix_action": "Write .p3dat via `write_p3dat_crlf()` (CRLF line endings + 2 comment padding lines after `program call`).",
                    })
                    break
    # #49: PFC9 preprocessing ball-generation script missing orphan-ball cleanup check
    if ext in {".p3dat", ".py"} and re.search(r"\bball\s+(?:distribute|generate)\b", full_lower) and re.search(r"\bmodel\s+solve\b", full_lower):
        if not re.search(r"contact_count|orphan|ball\.delete", full_lower):
            violations.append({
                "rule": "PFC9_PREPROCESS_MISSING_ORPHAN_CLEAN",
                "severity": "WARNING",
                "line": 1,
                "content": "ball distribute/generate without orphan-ball cleanup",
                "msg": "Specimen build+solve script has no orphan-ball (contact_count==0) check; floating balls spike kinetic energy Ek.",
                "fix_action": "Remove zero-contact balls after bonding before loading.",
            })
    # #50: PFC9 ball-generation script missing `model deterministic on`
    if ext == ".p3dat" and re.search(r"\bball\s+(?:distribute|generate)\b", full_lower):
        if "model deterministic on" not in full_lower:
            violations.append({
                "rule": "PFC9_MISSING_DETERMINISTIC_ON",
                "severity": "WARNING",
                "line": 1,
                "content": "ball distribute/generate without model deterministic on",
                "msg": "Ball packing script omits 'model deterministic on'; reruns may produce different ball counts.",
                "fix_action": "Add 'model deterministic on' immediately after 'model new'.",
            })
    # #54: PFC9 particle/DFN generation script missing explicit `model random <seed>`
    if ext == ".p3dat" and re.search(r"\b(?:ball\s+(?:distribute|generate)|fracture\s+generate)\b", full_lower):
        if not re.search(r"\bmodel\s+random\s+\d+", full_lower):
            violations.append({
                "rule": "PFC9_MISSING_MODEL_RANDOM",
                "severity": "WARNING",
                "line": 1,
                "content": "ball/fracture generation without explicit model random <seed>",
                "msg": "Particle/DFN generation script omits explicit 'model random <int>'; packing seed is not pinned for provenance.",
                "fix_action": "Add 'model random 10001' (or explicit integer seed) immediately after 'model deterministic on'.",
            })
    # #51: Hand-rolled 0.05*pk near-zero-denominator Ek/Eeb ratio trap (V03b 12-round spin lesson)
    if ext == ".py" and re.search(r"0\.05\s*\*\s*(?:pk|peak)", full_lower) and re.search(r"ek_eeb|ek_v\s*\[.*\]\s*/\s*eb_v", full_lower):
        violations.append({
            "rule": "PERF_EK_EEB_NEAR_ZERO_DENOM",
            "severity": "WARNING",
            "line": 1,
            "content": "hand-rolled 0.05*peak Ek/Eeb ratio",
            "msg": "Computing Ek/Eeb from 5% peak after zeroing eb0 triggers 0/0 false spikes in low-strength tests (e.g. Brazilian coal).",
            "fix_action": "Use `itasca_geolab.monitor.energy_budget.compute_quasistatic_ek_eeb()` (>=20% peak & >=5% eb_peak).",
        })
    # #52: PFC 9.0 `wall delete` without `walls` keyword deletes facets only
    # #53: PFC 9.0 `range x/y/z <num>` bare axis syntax (must use `position-x`/`position-y`/`position-z`)
    if ext in {".p3dat", ".p3fis", ".dat", ".fis", ".py", ""}:
        from .rea151_rsi_rules import strip_non_command_quotes
        for ln, c in code_lines:
            _c_wd = strip_non_command_quotes(c, ext)
            if re.search(r"\bwall\s+delete\s+(?!(?:walls|facets)\b)[a-zA-Z0-9_-]", _c_wd, re.IGNORECASE):
                    violations.append({
                        "rule": "PFC9_WALL_DELETE_NO_WALLS",
                        "severity": "CRITICAL",
                        "line": ln,
                        "content": c.strip()[:120],
                        "msg": "Invalid 'wall delete' without 'walls' keyword (deletes facets or fails in PFC 9.0).",
                        "fix_action": "Replace with 'wall delete walls range ...'.",
                    })
            if re.search(r"\brange\b[^;]*\b(?<!position-)(?<!component-)(?<!velocity-)(?<!axis-)([xyz])\s+[-+]?\d", _c_wd, re.IGNORECASE):
                if not re.search(r"\brange\b[^;]*\b(?:cylinder|plane|sphere|box|ellipse|cone|orientation)\b", c, re.IGNORECASE):
                    violations.append({
                        "rule": "PFC9_RANGE_BARE_AXIS",
                        "severity": "CRITICAL",
                        "line": ln,
                        "content": c.strip()[:120],
                        "msg": "Bare 'range x/y/z <num>' is invalid in PFC 9.0; coordinate ranges require 'position-x/y/z'.",
                        "fix_action": "Replace bare 'range z ...' with 'range position-z ...' (or position-x / position-y).",
                    })
    from .rea151_flac3d_rules import find_flac3d_and_cli_violations
    violations.extend(find_flac3d_and_cli_violations(full_lower, code_lines, ext=ext))
    from .rea151_rsi_rules import find_rsi_promoted_violations
    violations.extend(find_rsi_promoted_violations(full_lower, code_lines, ext=ext, raw_text=script_text))
    from geolab_v2.preflight_contract_rules import find_contract_preflight_violations
    violations.extend(find_contract_preflight_violations(script_text, filename=filename))
    deduped: list[dict[str, Any]] = []
    seen_rl: set[tuple[str, int]] = set()
    for v in violations:
        k = (str(v.get("rule") or ""), int(v.get("line") or 0))
        if k not in seen_rl:
            seen_rl.add(k)
            deduped.append(v)
    return deduped


def check_rea151_gate(
    script_text: str,
    *,
    filename: str = "",
    error_cls: type[Exception] = ValueError,
) -> None:
    """Raise error_cls on the first CRITICAL REA 151 violation."""
    violations = find_rea151_violations(script_text, filename=filename)
    critical = [v for v in violations if v["severity"] == "CRITICAL"]
    if not critical:
        return
    first = critical[0]
    raise error_cls(
        f"REA-151 static gate [{first['rule']}] at line {first['line']}: {first['msg']} Fix: {first['fix_action']}"
    )
