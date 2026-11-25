#!/usr/bin/env python3
"""Bearer Token initializer & zero-downtime 24h dual-key rotator for Itasca-GeoLab v2 Supervisor.

Token file layout (runtime/v2-auth-tokens.json, NTFS ACL locked to current user + SYSTEM):
{
  "schema_version": 1,
  "active": "<64-hex>",
  "active_kid": "v2-20261125-...",
  "active_created_at": 1795572000.0,
  "previous": "<64-hex or null>",
  "previous_kid": "<kid or null>",
  "previous_expires_at": 1795658400.0
}
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TOKEN_PATH = REPO_ROOT / "runtime" / "v2-auth-tokens.json"


def harden_file_acl(path: Path) -> bool:
    """Restrict NTFS ACL on token file to current user + SYSTEM (returns True on success)."""
    if sys.platform != "win32":
        try:
            os.chmod(path, 0o600)
            return True
        except OSError:
            return False
    user = getpass.getuser()
    cmd = [
        "icacls",
        str(path),
        "/inheritance:r",
        "/grant:r",
        f"{user}:(R,W)",
        "SYSTEM:(F)",
    ]
    r = subprocess.run(cmd, capture_output=True)
    return r.returncode == 0


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    harden_file_acl(path)


def init_or_rotate_token(
    token_path: Path = DEFAULT_TOKEN_PATH,
    *,
    rotate: bool = False,
    grace_seconds: float = 86400.0,
) -> dict[str, Any]:
    """Initialize token file (if missing) or rotate active -> previous with zero-downtime grace window."""
    now = time.time()
    existing: dict[str, Any] | None = None
    if token_path.is_file():
        existing = json.loads(token_path.read_text(encoding="utf-8"))
        if not rotate and existing.get("active"):
            harden_file_acl(token_path)
            return existing

    new_token = secrets.token_hex(32)
    new_kid = f"v2-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    if existing and existing.get("active"):
        data = {
            "schema_version": 1,
            "active": new_token,
            "active_kid": new_kid,
            "active_created_at": now,
            "previous": str(existing["active"]),
            "previous_kid": existing.get("active_kid"),
            "previous_expires_at": now + float(grace_seconds),
        }
    else:
        data = {
            "schema_version": 1,
            "active": new_token,
            "active_kid": new_kid,
            "active_created_at": now,
            "previous": None,
            "previous_kid": None,
            "previous_expires_at": 0.0,
        }
    _atomic_write_json(token_path, data)
    return data


def main() -> None:
    ap = argparse.ArgumentParser(description="Initialize or rotate Itasca-GeoLab v2 Bearer token.")
    ap.add_argument("--token-file", type=Path, default=DEFAULT_TOKEN_PATH)
    ap.add_argument("--rotate", action="store_true", help="Rotate active token and keep previous valid for grace window")
    ap.add_argument("--grace-seconds", type=float, default=86400.0, help="Grace window for previous token (default 24h)")
    ap.add_argument("--print-mac-snippet", action="store_true", help="Print Mac mcp_config.json snippet (contains secret)")
    a = ap.parse_args()

    data = init_or_rotate_token(a.token_file, rotate=a.rotate, grace_seconds=a.grace_seconds)
    summary = {
        "token_file": str(a.token_file),
        "active_kid": data["active_kid"],
        "rotated": bool(a.rotate),
        "has_previous_grace": bool(data.get("previous")),
        "previous_expires_at": data.get("previous_expires_at"),
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if a.print_mac_snippet:
        snippet = {
            "itasca-geolab-v2": {
                "url": "http://100.68.108.108:19080/mcp",
                "headers": {"Authorization": f"Bearer {data['active']}"},
            }
        }
        print("\n=== Mac ~/.gemini/config/mcp_config.json entry ===")
        print(json.dumps(snippet, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
