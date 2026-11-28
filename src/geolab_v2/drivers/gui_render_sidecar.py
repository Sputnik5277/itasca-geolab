from __future__ import annotations
import json
import socket
import struct
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

from ..capabilities import CapabilityRegistry
from ..errors import CanonicalErrorCode
from ..win32_job import (
    ManagedProcess,
    Win32JobObject,
    get_main_window_handle,
    is_pid_alive,
    write_crash_evidence,
)
from . import DriverJobSpec, DriverOutcome

PURE_UPSTREAM_BRIDGE_SRC = (
    Path(__file__).resolve().parents[3] / "vendor" / "bridge-upstream-v0.6.16" / "src"
)

_PRODUCT_TITLE_TOKENS: dict[str, tuple[str, ...]] = {
    "pfc3d": ("pfc3d", "pfc"),
    "pfc2d": ("pfc2d", "pfc"),
    "flac3d": ("flac3d", "flac"),
    "flac2d": ("flac2d", "flac"),
    "3dec": ("3dec",),
}


def allocate_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def read_png_dimensions(png_path: Path) -> tuple[int, int] | None:
    if not png_path.is_file():
        return None
    data = png_path.read_bytes()
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    w, h = struct.unpack(">II", data[16:24])
    return int(w), int(h)


class _ThinUpstreamBridgeACL:
    """Thin ACL over PURE unpatched upstream itasca-mcp-bridge v0.6.16 (0 DEP-3 patches, 0 setattr)."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self._mailbox_lock = threading.Lock()

    def health(self, timeout: float = 2.0) -> dict[str, Any] | None:
        try:
            req = urllib.request.Request(f"{self.base_url}/health", method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None
        return None

    def execute_code(self, code: str, timeout: float = 45.0) -> dict[str, Any]:
        req_id = uuid.uuid4().hex
        body = json.dumps({"code": code, "timeout_ms": int(timeout * 1000), "request_id": req_id}).encode("utf-8")
        with self._mailbox_lock:
            req = urllib.request.Request(
                f"{self.base_url}/execute_code",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout + 15.0) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as he:
                raw_txt = he.read().decode("utf-8", "replace")
                return {"ok": False, "request_id": req_id, "status": "failed", "error": f"HTTP {he.code}: {raw_txt[:400]}", "output": ""}
            except Exception as exc:
                return {"ok": False, "request_id": req_id, "status": "transport_error", "error": f"{type(exc).__name__}: {exc}", "output": ""}
        data = raw.get("data") if isinstance(raw.get("data"), dict) else {}
        status = str(raw.get("status") or data.get("status") or "unknown").lower()
        ok = status in ("success", "ok", "completed")
        err = raw.get("error") or data.get("error") or ("" if ok else raw.get("message") or "Bridge execution failed")
        out = raw.get("output") or data.get("output") or ""
        return {"ok": ok, "request_id": req_id, "status": status, "error": str(err) if err else None, "output": str(out), "raw_version": raw.get("version")}


class GuiRenderSidecarDriver:
    """GUI Render Sidecar (Decision 2A: ephemeral by default, optional idle_ttl_s=300s warm reuse).

    Hardened invariants (B6):
    - Dynamic free port allocation when port=0 (zero TIME_WAIT / multi-render collision)
    - CREATE_SUSPENDED atomic Win32JobObject spawn + terminate_and_drain (0 zombies / 0 WinError 32)
    - Strict window-class Readiness Probe (filters out #32770 / QSplashScreen / QMessageBox)
    - Optional Decision 2A idle_ttl_s auto-reap timer
    """

    driver_name = "GuiRenderSidecarDriver"
    supported_products = ("pfc3d", "pfc2d", "flac3d", "flac2d", "3dec")

    def __init__(
        self,
        registry: CapabilityRegistry,
        *,
        port: int = 0,
        keep_warm: bool = False,
        idle_ttl_s: float = 0.0,
        readiness_timeout_s: float = 45.0,
    ) -> None:
        self.registry = registry
        self.fixed_port = int(port)
        self.keep_warm = bool(keep_warm)
        self.idle_ttl_s = float(idle_ttl_s)
        self.readiness_timeout_s = float(readiness_timeout_s)
        self._lifecycle_lock = threading.Lock()
        self._warm_job: Win32JobObject | None = None
        self._warm_proc: ManagedProcess | None = None
        self._warm_product: str | None = None
        self._warm_acl: _ThinUpstreamBridgeACL | None = None
        self._warm_epoch: str | None = None
        self._warm_port: int | None = None
        self._idle_timer: threading.Timer | None = None

    def _cancel_idle_timer(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _arm_idle_timer(self, ttl_s: float) -> None:
        self._cancel_idle_timer()
        if ttl_s > 0:
            t = threading.Timer(ttl_s, self.shutdown_warm)
            t.daemon = True
            t.start()
            self._idle_timer = t

    def _spawn_sidecar(
        self, product: str, work_dir: Path, on_event: Callable[[str, dict[str, Any]], None]
    ) -> tuple[Win32JobObject, ManagedProcess, _ThinUpstreamBridgeACL, str, int, int]:
        cap = self.registry.get_product(product)
        gui_exe = Path(cap.gui_exe)
        if not gui_exe.is_file():
            raise FileNotFoundError(f"GUI executable missing: {gui_exe}")

        port = self.fixed_port if self.fixed_port > 0 else allocate_free_port()
        boot_py = work_dir / f"v2_sidecar_boot_{port}.py"
        boot_dat = work_dir / f"v2_sidecar_boot_{port}.dat"
        boot_py.write_text(
            "import os, sys\n"
            "os.environ['ITASCA_MCP_BRIDGE_AUTO_UPGRADE'] = '0'\n"
            f"sys.path.insert(0, r'{PURE_UPSTREAM_BRIDGE_SRC}')\n"
            "import itasca_mcp_bridge\n"
            f"itasca_mcp_bridge.start(host='127.0.0.1', port={port}, mode='gui', auto_upgrade=False, view_tracking=False)\n",
            encoding="utf-8",
        )
        boot_dat.write_text(f'python exec(open(r"{boot_py}", encoding="utf-8").read())\n', encoding="utf-8")

        epoch = uuid.uuid4().hex[:12]
        job_obj = Win32JobObject()
        boot_log = work_dir / f"v2_sidecar_boot_{port}.log"
        mproc = job_obj.spawn_in_job([str(gui_exe), "call", str(boot_dat)], cwd=work_dir, log_path=boot_log, no_window=False)
        acl = _ThinUpstreamBridgeACL(f"http://127.0.0.1:{port}")
        on_event("SIDECAR_SPAWNED", {"pid": mproc.pid, "port": port, "epoch": epoch, "bridge": "upstream-v0.6.16-pure"})

        title_tokens = _PRODUCT_TITLE_TOKENS.get(cap.product, (cap.product,))
        deadline = time.perf_counter() + self.readiness_timeout_s
        health_ok = False
        hwnd = 0
        while time.perf_counter() < deadline:
            if mproc.poll() is not None:
                job_obj.terminate_and_drain(1)
                mproc.close_handles()
                job_obj.close()
                raise RuntimeError(f"GUI Sidecar exited prematurely rc={mproc.returncode}")
            h = acl.health(timeout=1.5)
            if h and h.get("status") == "success":
                health_ok = True
            hwnd = get_main_window_handle(mproc.pid, expected_title_tokens=title_tokens)
            if health_ok and hwnd != 0:
                on_event("SIDECAR_READY", {
                    "pid": mproc.pid, "port": port, "hwnd": hwnd, "epoch": epoch,
                    "bridge_version": h.get("version") if h else None,
                    "runtime_mode": h.get("runtime_mode") if h else None,
                })
                return job_obj, mproc, acl, epoch, hwnd, port
            time.sleep(0.35)

        job_obj.terminate_and_drain(1)
        mproc.close_handles()
        job_obj.close()
        raise TimeoutError(f"GUI_WINDOW_NOT_READY: health_ok={health_ok}, MainWindowHandle={hwnd} after {self.readiness_timeout_s}s")

    def shutdown_warm(self) -> None:
        with self._lifecycle_lock:
            self._cancel_idle_timer()
            if self._warm_job is not None:
                self._warm_job.terminate_and_drain(0)
                self._warm_job.close()
            if self._warm_proc is not None:
                self._warm_proc.close_handles()
            self._warm_job = None
            self._warm_proc = None
            self._warm_product = None
            self._warm_acl = None
            self._warm_epoch = None
            self._warm_port = None

    def run(
        self,
        spec: DriverJobSpec,
        work_dir: Path,
        dump_dir: Path,
        on_event: Callable[[str, dict[str, Any]], None],
        on_pid: Callable[[int, Any], None],
    ) -> DriverOutcome:
        work_dir.mkdir(parents=True, exist_ok=True)
        log_path = work_dir / f"{spec.job_id}.sidecar.log"
        t0 = time.perf_counter()
        eff_idle_ttl = float(spec.extra.get("idle_ttl_s", self.idle_ttl_s))
        keep_after = self.keep_warm or eff_idle_ttl > 0.0

        ephemeral_job: Win32JobObject | None = None
        mproc: ManagedProcess | None = None
        acl: _ThinUpstreamBridgeACL | None = None
        hwnd = 0
        epoch = ""
        used_port = 0
        peak_mem = 0

        with self._lifecycle_lock:
            self._cancel_idle_timer()
            try:
                title_tokens = _PRODUCT_TITLE_TOKENS.get(spec.product, (spec.product,))
                reused_warm = False
                if (
                    self._warm_proc is not None
                    and self._warm_product == spec.product
                    and is_pid_alive(self._warm_proc.pid)
                    and get_main_window_handle(self._warm_proc.pid, expected_title_tokens=title_tokens) != 0
                    and self._warm_acl is not None
                    and self._warm_acl.health(timeout=1.5) is not None
                ):
                    mproc = self._warm_proc
                    acl = self._warm_acl
                    ephemeral_job = self._warm_job
                    epoch = self._warm_epoch or "warm"
                    used_port = self._warm_port or 0
                    hwnd = get_main_window_handle(mproc.pid, expected_title_tokens=title_tokens)
                    reused_warm = True
                    on_event("SIDECAR_REUSED_WARM", {"pid": mproc.pid, "port": used_port, "hwnd": hwnd, "epoch": epoch})
                    try:
                        _clean_resp = acl.execute_code(
                            self._build_warm_cleanup_code(),
                            timeout=min(15.0, float(spec.timeout_seconds)),
                        )
                        on_event(
                            "SIDECAR_WARM_CLEANED",
                            {"ok": bool(_clean_resp.get("ok")), "pid": mproc.pid, "port": used_port},
                        )
                    except Exception as _clean_exc:
                        on_event(
                            "SIDECAR_WARM_CLEANED",
                            {"ok": False, "pid": mproc.pid, "port": used_port, "error": str(_clean_exc)},
                        )
                else:
                    if self._warm_job is not None:
                        self._warm_job.terminate_and_drain(0)
                        self._warm_job.close()
                    if self._warm_proc is not None:
                        self._warm_proc.close_handles()
                    self._warm_job = self._warm_proc = self._warm_acl = None
                    ephemeral_job, mproc, acl, epoch, hwnd, used_port = self._spawn_sidecar(spec.product, work_dir, on_event)
                    if keep_after:
                        self._warm_job = ephemeral_job
                        self._warm_proc = mproc
                        self._warm_product = spec.product
                        self._warm_acl = acl
                        self._warm_epoch = epoch
                        self._warm_port = used_port

                on_pid(mproc.pid, ephemeral_job)
                t_ready = time.perf_counter() - t0

                out_png = work_dir / spec.output_png_name
                prj_ext = {"pfc3d": ".p3prj", "pfc2d": ".p2prj", "flac3d": ".f3prj", "flac2d": ".f2prj", "3dec": ".3dprj"}.get(spec.product, ".prj")
                out_prj = (work_dir / (Path(spec.output_png_name).stem + prj_ext)) if spec.extra.get("save_project", True) else None
                prj_str = str(out_prj).replace("\\", "/") if out_prj is not None else None
                if spec.extra.get("custom_python_code"):
                    sav_str = str(spec.input_sav_path).replace("\\", "/") if spec.input_sav_path else ""
                    png_str = str(out_png).replace("\\", "/")
                    render_py = (
                        str(spec.extra["custom_python_code"])
                        .replace("{sav_str}", sav_str)
                        .replace("{png_str}", png_str)
                        .replace("{prj_str}", prj_str or "")
                    )
                    import re as _re_prj
                    render_py = _re_prj.sub(
                        r"(?im)^([ \t]*)((?:itasca|it)\.commands?\(\s*[\"\']plot\s+\'v2_pub\'\s+delete[\"\']\s*\))[ \t]*$",
                        lambda m: m.group(0) if m.group(1) else f"try:\n    {m.group(2)}\nexcept Exception:\n    pass",
                        render_py,
                    )
                    if not prj_str:
                        render_py = _re_prj.sub(
                            r"(?im)^[ \t]*(?:itasca|it)\.commands?\(\s*[\"\']project\s+save\s+[\"\']{2}\s*[\"\']\s*\)[ \t]*\n?",
                            "",
                            render_py,
                        )
                else:
                    if not spec.input_sav_path or not spec.input_sav_path.is_file():
                        raise FileNotFoundError(f"Missing input CAS .sav: {spec.input_sav_path}")
                    sav_str = str(spec.input_sav_path).replace("\\", "/")
                    png_str = str(out_png).replace("\\", "/")
                    preset_name = spec.extra.get("preset")
                    if preset_name:
                        from ..case_bridge import build_v2_preset_render_code
                        render_py = build_v2_preset_render_code(
                            spec.product, str(preset_name), sav_str, png_str, spec.plot_title, prj_str=prj_str
                        )
                    else:
                        render_py = self._build_default_render_code(spec.product, sav_str, png_str, spec.plot_title, prj_str=prj_str)

                from ..code_archive import write_render_script
                render_script_p, render_script_sha = write_render_script(work_dir, spec.job_id, render_py)
                resp = acl.execute_code(render_py, timeout=spec.timeout_seconds)
                log_path.write_text(json.dumps(resp, indent=2, ensure_ascii=False), encoding="utf-8")
                peak_mem = ephemeral_job.peak_memory_bytes() if ephemeral_job else 0

                if not resp["ok"]:
                    crash_diag = self._classify_sidecar_crash(out_png, str(resp.get("error") or resp.get("status") or ""))
                    dump = write_crash_evidence(
                        dump_dir, job_id=spec.job_id, pid=mproc.pid, exit_code=-1,
                        product=spec.product, driver=self.driver_name, log_path=log_path,
                        peak_mem_bytes=peak_mem, extra={"bridge_response": resp, "epoch": epoch, "crash_diag": crash_diag},
                    )
                    return DriverOutcome(
                        status="FAILED", worker_pid=mproc.pid, exit_code=-1,
                        peak_memory_bytes=peak_mem, elapsed_seconds=time.perf_counter() - t0,
                        log_path=log_path, crash_dump_path=dump,
                        result={"script_path": str(render_script_p), "script_sha256": render_script_sha},
                        error={
                            "code": CanonicalErrorCode.SIDECAR_RENDER_FAILED,
                            "message": resp.get("error"),
                            **crash_diag,
                        },
                    )

                dims = read_png_dimensions(out_png)
                if not dims:
                    return DriverOutcome(
                        status="FAILED", worker_pid=mproc.pid, exit_code=0,
                        peak_memory_bytes=peak_mem, elapsed_seconds=time.perf_counter() - t0,
                        log_path=log_path,
                        result={"script_path": str(render_script_p), "script_sha256": render_script_sha},
                        error={"code": CanonicalErrorCode.ARTIFACT_INTEGRITY_ERROR, "message": f"Expected PNG at {out_png}"},
                    )

                elapsed = time.perf_counter() - t0
                if keep_after and eff_idle_ttl > 0:
                    self._arm_idle_timer(eff_idle_ttl)
                produced: dict[str, Path] = {"png": out_png}
                prj_saved = out_prj if (out_prj is not None and out_prj.is_file() and out_prj.stat().st_size > 0) else None
                if prj_saved is not None:
                    produced["prj"] = prj_saved
                return DriverOutcome(
                    status="SUCCEEDED",
                    worker_pid=mproc.pid,
                    exit_code=0,
                    peak_memory_bytes=peak_mem,
                    elapsed_seconds=elapsed,
                    log_path=log_path,
                    produced_files=produced,
                    result={
                        "png_path": str(out_png), "png_width": dims[0], "png_height": dims[1],
                        "png_bytes": out_png.stat().st_size,
                        "prj_path": str(prj_saved) if prj_saved else None,
                        "sidecar_epoch": epoch,
                        "sidecar_port": used_port, "main_window_handle": hwnd,
                        "reused_warm": reused_warm, "idle_ttl_s": eff_idle_ttl,
                        "readiness_seconds": round(t_ready, 3), "elapsed_seconds": round(elapsed, 3),
                        "peak_memory_mb": round(peak_mem / (1024 * 1024), 2),
                        "script_path": str(render_script_p), "script_sha256": render_script_sha,
                    },
                )
            except Exception as exc:
                peak_mem = ephemeral_job.peak_memory_bytes() if ephemeral_job else 0
                pid_val = mproc.pid if mproc else 0
                crash_diag = self._classify_sidecar_crash(out_png, f"{type(exc).__name__}: {exc}")
                dump = write_crash_evidence(
                    dump_dir, job_id=spec.job_id, pid=pid_val, exit_code=-1,
                    product=spec.product, driver=self.driver_name, log_path=log_path,
                    peak_mem_bytes=peak_mem, extra={"exception": f"{type(exc).__name__}: {exc}", "crash_diag": crash_diag},
                )
                err_code = CanonicalErrorCode.GUI_WINDOW_NOT_READY if "GUI_WINDOW_NOT_READY" in str(exc) else CanonicalErrorCode.SIDECAR_RENDER_FAILED
                return DriverOutcome(
                    status="FAILED", worker_pid=pid_val or None, exit_code=-1,
                    peak_memory_bytes=peak_mem, elapsed_seconds=time.perf_counter() - t0,
                    log_path=log_path, crash_dump_path=dump,
                    error={"code": err_code, "message": str(exc), **crash_diag},
                )
            finally:
                if not keep_after and ephemeral_job is not None:
                    ephemeral_job.terminate_and_drain(0)
                    ephemeral_job.close()
                    if mproc is not None:
                        mproc.close_handles()
                elif keep_after and eff_idle_ttl > 0 and self._warm_proc is not None:
                    self._arm_idle_timer(eff_idle_ttl)

    @staticmethod
    def _classify_sidecar_crash(out_png: Path, error_text: str) -> dict[str, Any]:
        """Distinguish post-export Qt/OpenGL exit crash (WinError 10054 after PNG written) from pre-export failure."""
        dims = read_png_dimensions(out_png)
        is_conn_reset = any(tok in (error_text or "") for tok in ("10054", "ConnectionResetError", "transport_error"))
        if dims and out_png.is_file() and out_png.stat().st_size > 0:
            return {
                "crash_stage": "POST_EXPORT_GUI_CRASH" if is_conn_reset else "POST_EXPORT_ERROR",
                "png_valid_on_disk": True,
                "png_path": str(out_png),
                "png_width": dims[0],
                "png_height": dims[1],
                "png_bytes": out_png.stat().st_size,
            }
        return {
            "crash_stage": "PRE_EXPORT_CRASH",
            "png_valid_on_disk": False,
        }

    @staticmethod
    def _build_warm_cleanup_code() -> str:
        """Reset stale model/FISH state, plots, and residual globals before reusing a warm GUI sidecar process."""
        return (
            "import itasca\n"
            "try:\n    itasca.command(\"python-reset-state false\")\nexcept Exception:\n    pass\n"
            "try:\n    itasca.command(\"model new\")\nexcept Exception:\n    pass\n"
            "try:\n    itasca.command(\"plot 'v2_pub' delete\")\nexcept Exception:\n    pass\n"
            "_keep = {'itasca', 'it', 'itasca_mcp_bridge', 'os', 'sys', 'In', 'Out', 'get_ipython', 'exit', 'quit'}\n"
            "for _k in list(globals().keys()):\n"
            "    if not (_k.startswith('__') and _k.endswith('__')) and _k not in _keep:\n"
            "        globals().pop(_k, None)\n"
            "globals().pop('_keep', None)\n"
        )

    @staticmethod
    def _build_default_render_code(
        product: str, sav_str: str, png_str: str, title: str, *, prj_str: str | None = None
    ) -> str:
        safe_title = title.replace("'", "")
        font = "Times New Roman"
        proj_cmd = "itasca.command(\"plot 'v2_pub' view projection parallel\")\n" if product in ("pfc3d", "flac3d", "3dec") else ""
        if product in ("pfc3d", "pfc2d"):
            item_cmd = (
                "itasca.command(\"plot 'v2_pub' item create ball active on color-by vector-attribute 'displacement' "
                f"legend active on title active true text 'Displacement |u| (m) [ISRM +Comp]' size 22 family '{font}' style bold color 'black' "
                f"scaled labels active true size 16 family '{font}' style normal color 'black' format 0 precision 4\")\n"
            )
        elif product == "3dec":
            item_cmd = (
                "try:\n    itasca.command(\"plot 'v2_pub' item create block active on contour displacement quantity mag\")\n"
                "except Exception:\n    itasca.command(\"plot 'v2_pub' item create zone active on contour displacement quantity mag\")\n"
            )
        else:
            item_cmd = "itasca.command(\"plot 'v2_pub' item create zone active on contour displacement quantity mag\")\n"
        prj_cmd = (
            f"try:\n    itasca.command(\"project save '{prj_str}'\")\nexcept Exception:\n    pass\n"
            if prj_str else ""
        )
        return (
            "import itasca\n"
            "itasca.command(\"python-reset-state false\")\n"
            f"itasca.command(\"model restore '{sav_str}'\")\n"
            "try:\n    itasca.command(\"plot 'v2_pub' delete\")\nexcept Exception:\n    pass\n"
            "try:\n    itasca.command(\"plot create 'v2_pub'\")\nexcept Exception:\n    itasca.command(\"plot 'v2_pub' clear\")\n"
            "itasca.command(\"plot 'v2_pub' clear\")\n"
            "itasca.command(\"plot 'v2_pub' background 'white'\")\n"
            "itasca.command(\"plot 'v2_pub' outline active on width 2 color 'black'\")\n"
            f"itasca.command(\"plot 'v2_pub' title active true text '{safe_title}' size 22 family '{font}' style bold color 'black'\")\n"
            "itasca.command(\"plot 'v2_pub' legend active true placement left size 26,55\")\n"
            + item_cmd
            + "itasca.command(\"plot 'v2_pub' item create axes active on\")\n"
            + proj_cmd
            + "itasca.command(\"plot 'v2_pub' view reset\")\n"
            + "itasca.command(\"plot 'v2_pub' current\")\n"
            + "itasca.command(\"plot 'v2_pub' show\")\n"
            + "itasca.command(\"plot 'v2_pub' update on\")\n"
            + prj_cmd
            + f"itasca.command(\"plot 'v2_pub' export bitmap filename '{png_str}' size 2400 1600\")\n"
        )
