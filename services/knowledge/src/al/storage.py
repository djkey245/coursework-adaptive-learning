"""Сховище завантажених книг: `AL_STORAGE_DIR/books/<sha256>.<ext>`."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import BinaryIO

_CHUNK = 1024 * 1024


def books_dir() -> Path:
    """Каталог книг; береться з `AL_STORAGE_DIR` (типово `storage` у поточному каталозі)."""
    return Path(os.environ.get("AL_STORAGE_DIR") or "storage") / "books"


def store_upload(data: bytes | BinaryIO, suffix: str) -> Path:
    """Атомарно зберігає файл за sha256 вмісту: тимчасовий файл, потім `rename`.

    Повторне збереження того самого вмісту повертає наявний шлях.
    """
    ext = suffix.lower().lstrip(".")
    target_dir = books_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    fd, tmp_name = tempfile.mkstemp(dir=target_dir, prefix=".upload-")
    try:
        with os.fdopen(fd, "wb") as out:
            if isinstance(data, bytes | bytearray):
                chunks = [bytes(data)]
            else:
                chunks = iter(lambda: data.read(_CHUNK), b"")
            for chunk in chunks:
                digest.update(chunk)
                out.write(chunk)
        target = target_dir / f"{digest.hexdigest()}.{ext}"
        os.replace(tmp_name, target)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return target
