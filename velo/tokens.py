"""Portable, format-agnostic Garmin token transport.

garmy persists OAuth tokens as files inside a token directory (default
``~/.garmy``). We pack that whole directory into a single base64 tar.gz blob so
it can live in one secret (``GARMY_TOKENS``) and be restored on a headless
runner regardless of garmy's internal file layout.
"""

from __future__ import annotations

import base64
import io
import os
import tarfile
from pathlib import Path

from .config import settings


def default_token_dir() -> Path:
    if settings.garmin_token_dir:
        return Path(settings.garmin_token_dir).expanduser()
    return Path.home() / ".garmy"


def pack_token_dir(token_dir: "str | os.PathLike[str]") -> str:
    """Pack a token directory's contents into a base64 tar.gz string."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.add(str(token_dir), arcname=".")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def unpack_to_dir(blob: str, token_dir: "str | os.PathLike[str]") -> None:
    """Restore a base64 tar.gz blob into ``token_dir`` (created if needed)."""
    dest = Path(token_dir)
    dest.mkdir(parents=True, exist_ok=True)
    raw = base64.b64decode(blob)
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        try:
            tar.extractall(str(dest), filter="data")  # py>=3.12
        except TypeError:
            tar.extractall(str(dest))


def ensure_tokens_present() -> Path:
    """If ``GARMY_TOKENS`` is in the environment, restore it into the token dir.

    Returns the token directory path (whether or not a blob was present).
    """
    token_dir = default_token_dir()
    blob = os.environ.get("GARMY_TOKENS", "").strip()
    if blob:
        unpack_to_dir(blob, token_dir)
    return token_dir
