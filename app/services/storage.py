"""Content-addressed file store on local disk.

Three rules, all of them load-bearing:

1. **Stream, never ``read()``.** A 2 GB upload must not become 2 GB of RSS.
2. **Hash while writing.** One pass over the bytes, not two.
3. **Atomic placement.** Write to ``tmp/`` on the *same filesystem*, then
   ``os.replace()`` into place. A half-written file must never be reachable by
   its digest, or a later dedupe hit would link to corruption.

The client's filename is never used as a path — only the digest is.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Iterator

from app.config import Config

CHUNK = 1024 * 1024  # 1 MB


@dataclass(slots=True)
class StoredBlob:
    digest: str
    path: Path
    bytes: int
    deduped: bool  # True when the content already existed


def _fan(root: Path, digest: str, suffix: str = "") -> Path:
    """ab/cd/<digest> — two levels of fan-out keeps directories small enough
    that filesystem listing stays fast at a few hundred thousand files."""
    return root / digest[:2] / digest[2:4] / f"{digest}{suffix}"


def media_path(digest: str) -> Path:
    return _fan(Config.MEDIA_DIR, digest)


def audio_path(digest: str) -> Path:
    return _fan(Config.AUDIO_DIR, digest, ".opus")


def path_for(digest: str, kind: str) -> Path:
    return audio_path(digest) if kind == "audio" else media_path(digest)


def new_tmp(suffix: str = "") -> Path:
    """A temp path on the same filesystem as the store, so replace() is atomic."""
    Config.TMP_DIR.mkdir(parents=True, exist_ok=True)
    return Config.TMP_DIR / f"{uuid.uuid4().hex}{suffix}"


def store_stream(stream: BinaryIO, kind: str = "media", suffix: str = "") -> StoredBlob:
    """Consume a file-like object into the store. Returns its digest and path."""
    tmp = new_tmp(suffix)
    h = hashlib.sha256()
    total = 0
    try:
        with open(tmp, "wb") as out:
            while True:
                chunk = stream.read(CHUNK)
                if not chunk:
                    break
                h.update(chunk)
                out.write(chunk)
                total += len(chunk)
            out.flush()
            os.fsync(out.fileno())
        return _place(tmp, h.hexdigest(), total, kind, suffix)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def store_file(src: Path, kind: str = "media", suffix: str = "", move: bool = True) -> StoredBlob:
    """Store a file already on disk, such as an ffmpeg output."""
    src = Path(src)
    h = hashlib.sha256()
    total = 0
    with open(src, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
            total += len(chunk)
    digest = h.hexdigest()
    dest = path_for(digest, kind)
    if dest.exists():
        if move:
            src.unlink(missing_ok=True)
        return StoredBlob(digest, dest, dest.stat().st_size, deduped=True)

    dest.parent.mkdir(parents=True, exist_ok=True)
    if move and src.parent.resolve() == Config.TMP_DIR.resolve():
        os.replace(src, dest)          # atomic, same filesystem
    else:
        tmp = new_tmp(suffix)
        shutil.copy2(src, tmp)
        os.replace(tmp, dest)
        if move:
            src.unlink(missing_ok=True)
    return StoredBlob(digest, dest, total, deduped=False)


def _place(tmp: Path, digest: str, total: int, kind: str, suffix: str) -> StoredBlob:
    dest = path_for(digest, kind)
    if dest.exists():
        tmp.unlink(missing_ok=True)
        return StoredBlob(digest, dest, dest.stat().st_size, deduped=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(tmp, dest)
    return StoredBlob(digest, dest, total, deduped=False)


def read_range(path: Path, start: int, length: int) -> Iterator[bytes]:
    """Yield a byte range. Used to satisfy HTTP Range without nginx in dev."""
    with open(path, "rb") as f:
        f.seek(start)
        remaining = length
        while remaining > 0:
            chunk = f.read(min(CHUNK, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


# --- disk guards -------------------------------------------------------------

def disk_usage_pct() -> float:
    usage = shutil.disk_usage(Config.DATA_DIR)
    return usage.used / usage.total * 100.0


def bytes_used() -> int:
    total = 0
    for root in (Config.MEDIA_DIR, Config.AUDIO_DIR):
        for p in root.rglob("*"):
            if p.is_file():
                total += p.stat().st_size
    return total


# --- refcounting -------------------------------------------------------------
# Files are shared by dedupe, so a delete decrements and only unlinks at zero.

def acquire(digest: str, kind: str, size: int = 0) -> None:
    from app.extensions import db
    from app.models import BlobRef

    ref = db.session.query(BlobRef).filter_by(digest=digest, kind=kind).one_or_none()
    if ref is None:
        ref = BlobRef(digest=digest, kind=kind, bytes=size, refcount=0)
        db.session.add(ref)
    ref.refcount += 1


def release(digest: str | None, kind: str) -> bool:
    """Decrement. Unlinks the file only when the count reaches zero.
    Returns True if the file was actually removed."""
    if not digest:
        return False
    from app.extensions import db
    from app.models import BlobRef

    ref = db.session.query(BlobRef).filter_by(digest=digest, kind=kind).one_or_none()
    if ref is None:
        return False
    ref.refcount -= 1
    if ref.refcount > 0:
        return False
    path = path_for(digest, kind)
    path.unlink(missing_ok=True)
    db.session.delete(ref)
    return True


def sweep_tmp(older_than_s: int = 3600) -> int:
    """Remove aborted uploads. Runs hourly."""
    import time

    now = time.time()
    removed = 0
    for p in Config.TMP_DIR.glob("*"):
        try:
            if now - p.stat().st_mtime > older_than_s:
                if p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    p.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed
