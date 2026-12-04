from __future__ import annotations

import secrets
from pathlib import Path
from typing import Iterable, List

from fastapi import UploadFile

from app.core.config import settings
from app.core.exceptions import AppError, validation_error

# Extension is decided by the file's actual bytes, never by the client's
# Content-Type or filename, so nothing but a real image is ever stored.
_SIGNATURES = (
    (b"\xff\xd8\xff", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", ".png"),
)
_READ_CHUNK = 64 * 1024


def ensure_upload_dir() -> Path:
    p = Path(settings.UPLOAD_DIR)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _sniff_image(head: bytes) -> str | None:
    for magic, ext in _SIGNATURES:
        if head.startswith(magic):
            return ext
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    return None


async def _read_capped(f: UploadFile, limit: int) -> bytes:
    """Read an upload in chunks, refusing it as soon as it passes `limit` bytes."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await f.read(_READ_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise AppError(
                413, "FILE_TOO_LARGE", f"Each photo must be {limit // (1024 * 1024)} MB or smaller."
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def save_images(files: Iterable[UploadFile], max_count: int, subdir: str = "") -> List[str]:
    """Validate every file first (size cap, real JPEG/PNG/WebP bytes), then write them all.

    Nothing is written unless all files pass, so a rejected request leaves no
    stray files behind.
    """
    files_list = [f for f in files if f is not None and f.filename]
    if not files_list:
        return []
    if len(files_list) > max_count:
        raise validation_error(f"Too many photos (max {max_count}).")

    validated: list[tuple[bytes, str]] = []
    for f in files_list:
        data = await _read_capped(f, settings.MAX_UPLOAD_BYTES)
        ext = _sniff_image(data[:16])
        if not ext:
            raise validation_error("Only JPEG, PNG or WebP images are allowed.")
        validated.append((data, ext))

    base = ensure_upload_dir()
    target_dir = base / subdir if subdir else base
    target_dir.mkdir(parents=True, exist_ok=True)
    urls: List[str] = []
    for data, ext in validated:
        name = f"{secrets.token_urlsafe(12)}{ext}"
        (target_dir / name).write_bytes(data)
        rel = (subdir + "/" if subdir else "") + name
        urls.append(f"{settings.PUBLIC_MEDIA_BASE_URL.rstrip('/')}/{rel}")
    return urls


def delete_uploaded(urls: Iterable[str]) -> None:
    """Remove files saved by save_images (used when the request fails afterwards)."""
    prefix = settings.PUBLIC_MEDIA_BASE_URL.rstrip("/") + "/"
    base = Path(settings.UPLOAD_DIR).resolve()
    for url in urls:
        if not url.startswith(prefix):
            continue
        path = (base / url[len(prefix):]).resolve()
        if base in path.parents:
            path.unlink(missing_ok=True)
