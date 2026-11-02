"""الأصوات: افتراضي مضمّن لكل درجة، واستيراد ملف بفحص نوعه الفعلي إلى media/sounds/."""

from __future__ import annotations

import uuid
from pathlib import Path

from backend.platform import paths

from .models import CRITICAL_LEVELS, Level, SoundAsset, SoundSetting

BUILTIN_DIR = Path(__file__).resolve().parent / "sounds"
MAX_BYTES = 1024 * 1024
BUILTIN_NAMES = {
    Level.BLOCKING: "مانع (افتراضي)",
    Level.APPROVAL: "يحتاج موافقة (افتراضي)",
    Level.FOLLOW_UP: "متابعة (افتراضي)",
    Level.INFO: "معلوماتي (افتراضي)",
}


class SoundError(ValueError):
    pass


def sniff(data: bytes) -> tuple[str, str]:
    """يعيد (الامتداد، النوع) من محتوى الملف لا من اسمه."""
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav", "audio/wav"
    if data[:4] == b"OggS":
        return "ogg", "audio/ogg"
    raise SoundError("الملف ليس صوتاً مدعوماً (WAV أو OGG)")


def sounds_dir() -> Path:
    d = paths.media_dir() / "sounds"
    d.mkdir(parents=True, exist_ok=True)
    return d


def import_sound(name: str, data: bytes, actor=None) -> SoundAsset:
    if not data:
        raise SoundError("الملف فارغ")
    if len(data) > MAX_BYTES:
        raise SoundError("حجم الصوت يتجاوز 1 ميجابايت")
    ext, ctype = sniff(data)
    rel = f"sounds/{uuid.uuid4().hex}.{ext}"
    target = paths.media_dir() / rel
    sounds_dir()
    tmp = target.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(target)
    return SoundAsset.objects.create(
        name=(name or "صوت")[:120],
        file=rel,
        builtin=False,
        content_type=ctype,
        size_bytes=len(data),
        created_by=actor,
    )


def builtin_path(level: str) -> Path:
    return BUILTIN_DIR / f"{level}.wav"


def asset_path(asset: SoundAsset) -> Path | None:
    if asset.builtin:
        p = BUILTIN_DIR / Path(asset.file).name
    else:
        p = (paths.media_dir() / asset.file).resolve()
        if paths.media_dir().resolve() not in p.parents:
            return None
    return p if p.is_file() else None


def setting_for(level: str) -> SoundSetting:
    s, _ = SoundSetting.objects.get_or_create(level=level)
    return s


def effective(level: str) -> dict:
    """الصوت الفعلي لدرجة: المخصص إن كان ملفه موجوداً، وإلا الافتراضي."""
    s = SoundSetting.objects.filter(level=level).select_related("sound").first()
    custom = s.sound if s else None
    fallback = False
    if custom is not None and asset_path(custom) is None:
        custom, fallback = None, True
    return {
        "level": level,
        "sound_id": str(custom.id) if custom else None,
        "name": custom.name if custom else BUILTIN_NAMES[level],
        "url": f"/api/sounds/{custom.id}/file/" if custom else f"/api/sounds/builtin/{level}/",
        "volume": s.volume if s else 80,
        "muted": bool(s and s.muted and level not in CRITICAL_LEVELS),
        "can_mute": level not in CRITICAL_LEVELS,
        "fell_back": fallback,
    }
