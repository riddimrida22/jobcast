"""Resolve the directory for durable data (analytics, watches, subscriber records).

Priority:
  1. JOBCAST_DATA_DIR, if set explicitly.
  2. /var/data, when it exists - i.e. a Render persistent disk mounted there. This
     lets a mounted disk "just work" with no extra env var.
  3. The repo's data/ folder (local dev; resets on redeploy in production).
"""

import os
import secrets
import time
from pathlib import Path

_REPO_DATA = Path(__file__).resolve().parents[1] / "data"
_MOUNTED_DISK = Path("/var/data")


def data_dir() -> Path:
    base = os.environ.get("JOBCAST_DATA_DIR")
    if base:
        d = Path(base)
    elif _MOUNTED_DISK.is_dir():
        d = _MOUNTED_DISK
    else:
        d = _REPO_DATA
    d.mkdir(parents=True, exist_ok=True)
    return d


def stored_secret() -> str:
    """The site's own signing key, made once and kept on the server's disk, or '' where there is no lasting disk.

    Used when JOBCAST_SECRET is not set (31 Dec 2026): the fallback in create_app is readable in this public repository, so
    it must never sign anything on the live site. Several workers start together; the first to create the file wins."""
    if not (os.environ.get("JOBCAST_DATA_DIR") or _MOUNTED_DISK.is_dir()):
        return ""
    path = data_dir() / "site-secret"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    for _ in range(50):
        key = path.read_text().strip()
        if len(key) == 64:
            return key
        time.sleep(0.05)                # another worker is still writing it
    raise RuntimeError("the site secret on disk is not usable")
