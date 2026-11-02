"""صور هوية المتجر (الشعار وخلفية مساحة الهوية): فحص النوع الفعلي والحجم والحفظ في media/."""

from __future__ import annotations

import uuid
from pathlib import Path

from backend.platform import paths

MAX_BYTES = 2 * 1024 * 1024
KINDS = ("logo", "image")


class IdentityError(ValueError):
    pass


def sniff_image(data: bytes) -> tuple[str, str]:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg", "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    raise IdentityError("الصورة يجب أن تكون PNG أو JPEG أو WebP")


def save_image(kind: str, data: bytes) -> str:
    if kind not in KINDS:
        raise IdentityError("نوع صورة غير معروف")
    if not data:
        raise IdentityError("الملف فارغ")
    if len(data) > MAX_BYTES:
        raise IdentityError("حجم الصورة يتجاوز 2 ميجابايت")
    ext, _ctype = sniff_image(data)
    rel = f"identity/{kind}-{uuid.uuid4().hex}.{ext}"
    target = paths.media_dir() / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(target)
    return rel


def resolve(rel: str) -> Path | None:
    if not rel:
        return None
    media = paths.media_dir().resolve()
    p = (media / rel).resolve()
    if media not in p.parents or not p.is_file():
        return None
    return p


def remove(rel: str) -> None:
    p = resolve(rel)
    if p is not None:
        p.unlink(missing_ok=True)
