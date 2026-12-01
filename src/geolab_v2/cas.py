from __future__ import annotations
import hashlib
import os
import shutil
import stat
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path


def _force_remove_readonly(func, path, exc_info):
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        raise


def safe_rmtree(path: Path | str) -> None:
    """Windows-safe rmtree that clears FILE_ATTRIBUTE_READONLY (S_IREAD) before unlink (0 WinError 5)."""
    p = Path(path)
    if not p.exists():
        return
    try:
        shutil.rmtree(p, onexc=_force_remove_readonly)
    except TypeError:
        shutil.rmtree(p, onerror=_force_remove_readonly)


@dataclass(frozen=True)
class CasBlob:
    sha256: str
    kind: str
    ext: str
    size_bytes: int
    path: Path


class ContentAddressableStore:
    """Immutable SHA-256 Content-Addressable Store for .sav / .png handoff."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _blob_path(self, sha256: str, ext: str) -> Path:
        norm_ext = ext if ext.startswith(".") or ext == "" else f".{ext}"
        return self.root / sha256[:2] / sha256[2:4] / f"{sha256}{norm_ext.lower()}"

    @staticmethod
    def sha256_file(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()

    def put_file(self, src: Path | str, *, kind: str) -> CasBlob:
        src_p = Path(src)
        if not src_p.is_file():
            raise FileNotFoundError(f"CAS source missing: {src_p}")
        digest = self.sha256_file(src_p)
        ext = src_p.suffix.lower()
        dst = self._blob_path(digest, ext)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists():
            tmp = dst.with_suffix(dst.suffix + f".tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}")
            try:
                shutil.copy2(src_p, tmp)
                try:
                    os.replace(tmp, dst)
                except PermissionError:
                    # Another thread/process already committed & chmod(read-only) the identical immutable blob
                    if not dst.is_file():
                        raise
            finally:
                tmp.unlink(missing_ok=True)
            try:
                os.chmod(dst, stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)
            except OSError:
                pass
        return CasBlob(sha256=digest, kind=kind, ext=ext, size_bytes=dst.stat().st_size, path=dst)

    _SAV_FALLBACK_EXTS: tuple[str, ...] = (".sav", ".p3sav", ".p2sav", ".f3sav", ".f2sav", ".3dsav", ".udecsav")

    def get_path(self, sha256: str, ext: str) -> Path:
        p = self._blob_path(sha256, ext)
        if p.is_file():
            return p
        if ext.lower() in (".sav", "sav"):
            for cand_ext in self._SAV_FALLBACK_EXTS:
                cp = self._blob_path(sha256, cand_ext)
                if cp.is_file():
                    return cp
        raise FileNotFoundError(f"CAS blob not found: {sha256}{ext}")

    def verify(self, sha256: str, ext: str) -> bool:
        p = self.get_path(sha256, ext)
        return self.sha256_file(p) == sha256

    def stage_readonly_copy(self, sha256: str, ext: str, dst_dir: Path, filename: str | None = None) -> Path:
        src = self.get_path(sha256, ext)
        dst_dir.mkdir(parents=True, exist_ok=True)
        eff_name = filename or f"{sha256[:12]}{src.suffix}"
        if filename and Path(filename).suffix.lower() == ".sav" and src.suffix.lower() in self._SAV_FALLBACK_EXTS:
            eff_name = Path(filename).with_suffix(src.suffix).name
        out = dst_dir / eff_name
        shutil.copyfile(src, out)
        return out

    def gc_unreferenced(self, keep_shas: set[str]) -> int:
        """Delete unreferenced read-only blobs cleanly without WinError 5."""
        removed = 0
        for p in list(self.root.rglob("*")):
            if p.is_file() and p.stem not in keep_shas:
                os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
                p.unlink()
                removed += 1
        return removed
