"""Block 2 C++ plugin isolation, V9 ABI audit, toolchain & <=0.1% V&V brick (Ch2 §2.4)."""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_VCVARS64 = Path(
    r"C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
)
DEFAULT_PLUGINFILES_ROOT = Path(r"D:\Program Files\Itasca\ItascaSoftware900\PluginFiles")
FORBIDDEN_WRITE_SUBSTRINGS = ("pluginfiles", "own-library")

_HARDCODED_700_RE = re.compile(r"(?:PFC700|FLAC3D700|3DEC700|[A-Za-z]:[/\\]+Program Files[/\\]+Itasca)", re.IGNORECASE)
_LEGACY_UINT_RE = re.compile(r"\b(?:uint|UInt)\b")
_GETFORCE_LEGACY_RE = re.compile(r"\bgetForce\s*\(\s*(?:const\s+)?IContactMechanical\b")
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)


@dataclass(frozen=True)
class AbiFinding:
    rule: str
    severity: str
    file: str
    line: int
    msg: str
    fix_action: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PluginAbiReport:
    ok: bool
    plugin_kind: str
    source_dir: str
    findings: list[AbiFinding] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "plugin_kind": self.plugin_kind,
            "source_dir": self.source_dir,
            "findings": [f.to_dict() for f in self.findings],
        }


@dataclass(frozen=True)
class ToolchainStatus:
    ready: bool
    plugin_kind: str
    vcvars64: str | None
    pluginfiles_root: str | None
    qt5_root: str | None
    missing: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AnalyticalGateResult:
    ok: bool
    measured: float
    analytical: float
    rel_error_pct: float
    max_rel_error_pct: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _strip_cpp_comments(text: str) -> list[tuple[int, str]]:
    """Strip /* */ and // comments while preserving 1-based line numbers."""
    def _blank_lines(m: re.Match[str]) -> str:
        return "\n" * m.group(0).count("\n")

    cleaned = _BLOCK_COMMENT_RE.sub(_blank_lines, text)
    out: list[tuple[int, str]] = []
    for idx, line in enumerate(cleaned.splitlines(), 1):
        code = re.sub(r"//.*$", "", line)
        out.append((idx, code))
    return out


def stage_isolated_source(src_dir: str | Path, work_dir: str | Path, *, overwrite: bool = False) -> Path:
    """Copy C++ plugin sources into an isolated work directory; refuse SDK or own-library targets."""
    src = Path(src_dir)
    dst = Path(work_dir)
    if not src.is_dir():
        raise FileNotFoundError(f"Source directory does not exist: {src}")
    dst_low = str(dst).replace("\\", "/").lower()
    for bad in FORBIDDEN_WRITE_SUBSTRINGS:
        if bad in dst_low:
            raise ValueError(f"Target directory must be isolated outside {bad!r}: {dst}")
    if dst.exists() and not overwrite and any(dst.iterdir()):
        # Copy individual files only if directory exists? Enforce explicit overwrite or clean dir.
        pass
    dst.mkdir(parents=True, exist_ok=True)
    for item in sorted(src.iterdir()):
        if item.is_file():
            shutil.copy2(item, dst / item.name)
    return dst


def audit_v9_cpp_abi(source_dir: str | Path, *, plugin_kind: str = "pfc_contactmodel") -> PluginAbiReport:
    """Static 9.0 ABI checker covering 03-vol3 §4.1/§4.2 breaking diffs."""
    sdir = Path(source_dir)
    findings: list[AbiFinding] = []
    cpp_files = sorted([*sdir.glob("*.h"), *sdir.glob("*.hpp"), *sdir.glob("*.cpp")])
    if not cpp_files:
        findings.append(AbiFinding(
            rule="V9_CPP_NO_SOURCE_FILES",
            severity="CRITICAL",
            file=str(sdir),
            line=0,
            msg="No .h/.hpp/.cpp files found in source_dir.",
            fix_action="Stage C++ plugin source files into isolated directory first.",
        ))
        return PluginAbiReport(ok=False, plugin_kind=plugin_kind, source_dir=str(sdir), findings=findings)

    all_code_joined: list[str] = []
    for fp in cpp_files:
        raw = fp.read_text(encoding="utf-8", errors="replace")
        code_lines = _strip_cpp_comments(raw)
        all_code_joined.extend(ln for _, ln in code_lines)
        for lno, line in code_lines:
            s = line.strip()
            if not s:
                continue
            if s.startswith("#include") and _HARDCODED_700_RE.search(s):
                findings.append(AbiFinding(
                    rule="V9_CPP_HARDCODED_700_PATH",
                    severity="CRITICAL",
                    file=fp.name,
                    line=lno,
                    msg=f"Hardcoded 7.0/absolute SDK include path: {s[:100]}",
                    fix_action='Replace with relative SDK include or #include "version.txt".',
                ))
            if not s.startswith("#") and _LEGACY_UINT_RE.search(s):
                findings.append(AbiFinding(
                    rule="V9_CPP_LEGACY_UINT_TYPE",
                    severity="CRITICAL",
                    file=fp.name,
                    line=lno,
                    msg=f"Legacy 7.0 uint/UInt type used: {s[:100]}",
                    fix_action="Replace uint/UInt with Itasca 9.0 uint32.",
                ))
            if _GETFORCE_LEGACY_RE.search(s):
                findings.append(AbiFinding(
                    rule="V9_CPP_GETFORCE_LEGACY_SIGNATURE",
                    severity="CRITICAL",
                    file=fp.name,
                    line=lno,
                    msg="7.0 getForce(const IContactMechanical *) signature breaks 9.0 ContactModelMechanical::getForce().",
                    fix_action="Change to parameterless DVect getForce() const (override in header).",
                ))

    joined = "\n".join(all_code_joined)
    if plugin_kind == "pfc_contactmodel":
        if not re.search(r"\baddToStorage\s*\(", joined):
            findings.append(AbiFinding(
                rule="V9_CPP_MISSING_ADD_TO_STORAGE",
                severity="CRITICAL",
                file="*.h/*.cpp",
                line=0,
                msg="PFC 9.0 ContactModelMechanical requires addToStorage(poly::vector<ContactModelMechanical>*, int = -1).",
                fix_action="Declare and implement addToStorage(...) override matching contactmodelexample.",
            ))
        if not re.search(r"\bgetModelMomentOn1\s*\(", joined) or not re.search(r"\bgetModelMomentOn2\s*\(", joined):
            findings.append(AbiFinding(
                rule="V9_CPP_MISSING_MODEL_MOMENT",
                severity="CRITICAL",
                file="*.h/*.cpp",
                line=0,
                msg="PFC 9.0 ContactModelMechanical requires getModelMomentOn1() const and getModelMomentOn2() const.",
                fix_action="Implement getModelMomentOn1/2() const override returning internal bond moment or DAVect(0.0).",
            ))

    ver_txt = sdir / "version.txt"
    ver_ok = False
    if ver_txt.is_file():
        vcontent = ver_txt.read_text(encoding="utf-8", errors="replace")
        if re.search(r"#define\s+MAJOR_VERSION\s+9\b", vcontent):
            ver_ok = True
    if not ver_ok:
        findings.append(AbiFinding(
            rule="V9_CPP_VERSION_TXT_MISSING_OR_OLD",
            severity="CRITICAL",
            file="version.txt",
            line=0,
            msg="version.txt missing or does not define MAJOR_VERSION 9.",
            fix_action="Add version.txt with MAJOR_VERSION 9, MINOR_VERSION 1, and *009.dll target metadata.",
        ))

    return PluginAbiReport(ok=(len(findings) == 0), plugin_kind=plugin_kind, source_dir=str(sdir), findings=findings)


def detect_toolchain(
    plugin_kind: str = "flac3d_cmodel",
    *,
    vcvars_path: Path | None = None,
    pluginfiles_root: Path | None = None,
    qt5_root: Path | None = None,
) -> ToolchainStatus:
    """Detect MSVC 2022 BuildTools, Itasca 9.0 PluginFiles libs, and Qt5 SDK (for PFC contactmodels)."""
    vc = Path(vcvars_path) if vcvars_path else DEFAULT_VCVARS64
    pf = Path(pluginfiles_root) if pluginfiles_root else DEFAULT_PLUGINFILES_ROOT
    missing: list[str] = []

    if not vc.is_file():
        missing.append("MISSING_MSVC_VCVARS64")
    lib_dir = pf / "lib" / "exe64"
    if not (lib_dir / "base009.lib").is_file():
        missing.append("MISSING_BASE009_LIB")
    if plugin_kind == "flac3d_cmodel" and not (lib_dir / "conmodel009.lib").is_file():
        missing.append("MISSING_CONMODEL009_LIB")
    if plugin_kind == "pfc_contactmodel" and not (lib_dir / "contactmodel3d009.lib").is_file():
        missing.append("MISSING_CONTACTMODEL3D009_LIB")

    resolved_qt: str | None = None
    if plugin_kind == "pfc_contactmodel":
        cand_roots = [qt5_root] if qt5_root is not None else [
            Path(p) for p in (
                os.environ.get("QTDIR515", ""),
                os.environ.get("QTDIR", ""),
                r"D:\Qt\5.15.2\msvc2019_64",
                r"C:\Qt\5.15.2\msvc2019_64",
            ) if p
        ]
        found_qt = None
        for r in cand_roots:
            if (r / "lib" / "Qt5Core.lib").is_file() and (r / "include" / "QtCore" / "qstring.h").is_file():
                found_qt = str(r)
                break
        if found_qt:
            resolved_qt = found_qt
        else:
            missing.append("MISSING_QT5_SDK")

    return ToolchainStatus(
        ready=(len(missing) == 0),
        plugin_kind=plugin_kind,
        vcvars64=str(vc) if vc.is_file() else None,
        pluginfiles_root=str(pf) if pf.is_dir() else None,
        qt5_root=resolved_qt,
        missing=missing,
    )


def verify_single_element_analytical(
    measured: float,
    analytical: float,
    *,
    max_rel_error_pct: float = 0.1,
) -> AnalyticalGateResult:
    """Enforce <= 0.1% single-element analytical verification gate (03-vol3 §5.1)."""
    denom = abs(float(analytical))
    if denom == 0.0:
        raise ValueError("analytical reference value must be non-zero")
    rel_pct = abs(float(measured) - float(analytical)) / denom * 100.0
    return AnalyticalGateResult(
        ok=(rel_pct <= float(max_rel_error_pct)),
        measured=float(measured),
        analytical=float(analytical),
        rel_error_pct=round(rel_pct, 6),
        max_rel_error_pct=float(max_rel_error_pct),
    )


def generate_msvc_build_bat(
    work_dir: str | Path,
    *,
    plugin_kind: str,
    cpp_files: list[str],
    output_dll: str,
    extra_defines: list[str] | None = None,
    vcvars_path: Path | None = None,
    pluginfiles_root: Path | None = None,
    qt5_dir_var: str = "%QTDIR515%",
) -> Path:
    """Generate deterministic MSVC Release build_release.bat with PluginFiles root /I."""
    wdir = Path(work_dir)
    wdir.mkdir(parents=True, exist_ok=True)
    vc = str(vcvars_path or DEFAULT_VCVARS64)
    pf = str(pluginfiles_root or DEFAULT_PLUGINFILES_ROOT)

    defines = ["NDEBUG", "UNICODE", "_UNICODE", "NO_MODEL_IMPORT", *(extra_defines or [])]
    if plugin_kind == "pfc_contactmodel":
        defines.extend(["QT_NO_DEBUG"])
        inc_flags = (
            f'/I "{pf}" /I "{pf}\\interface" /I "{pf}\\contactmodel\\src" '
            f'/I "{qt5_dir_var}\\include" /I "{qt5_dir_var}\\include\\QtCore"'
        )
        rc_inc = f'/I "{pf}" /I "{pf}\\interface" /I "{pf}\\contactmodel\\src"'
        libs = "base009.lib shared009.lib utility009.lib fish009.lib module3d009.lib contactmodel3d009.lib Qt5Core.lib"
        libpaths = f'/LIBPATH:"{pf}\\lib\\exe64" /LIBPATH:"{qt5_dir_var}\\lib"'
    else:
        inc_flags = f'/I "{pf}" /I "{pf}\\models\\src" /I "{pf}\\interface"'
        rc_inc = inc_flags
        libs = "base009.lib conmodel009.lib"
        libpaths = f'/LIBPATH:"{pf}\\lib\\exe64"'

    def_flags = " ".join(f"/D{d}" for d in dict.fromkeys(defines))
    srcs = " ".join(cpp_files)
    lines = [
        "@echo off",
        f'call "{vc}"',
        "if errorlevel 1 exit /b 1",
        f'cd /d "{wdir}"',
    ]
    if plugin_kind == "pfc_contactmodel":
        lines.extend([
            f'if not exist "{qt5_dir_var}\\lib\\Qt5Core.lib" (',
            f"  echo [ERROR] MISSING_QT5_SDK: set QTDIR515 to Qt 5.15.2 msvc2019_64",
            "  exit /b 4",
            ")",
        ])
    rc_file = wdir / "version.rc"
    res_arg = "version.res" if rc_file.is_file() else ""
    if rc_file.is_file():
        lines.extend([
            f"rc.exe /nologo {rc_inc} /fo version.res version.rc",
            "if errorlevel 1 exit /b 2",
        ])
    lines.extend([
        f"cl.exe /nologo /std:c++17 /W4 /permissive- /O2 /MD /EHsc /LD {def_flags} {inc_flags} {srcs} {res_arg} /link {libpaths} {libs} /OUT:{output_dll}",
        "if errorlevel 1 exit /b 3",
    ])
    bat_p = wdir / "build_release.bat"
    bat_p.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return bat_p
