"""manifest.json غير المشفر داخل `.rafbackup`."""

import json
import uuid
from dataclasses import asdict, dataclass, field

from .errors import CorruptArchiveError

FORMAT = "rafbackup/1"
CIPHER = "aes-256-gcm"
COMPRESSION = "zstd"


@dataclass
class Manifest:
    store_id: str
    store_name: str
    backup_id: str
    created_at: str
    app_version: str
    schema_version: int
    last_sequence: int
    run_id: str
    kdf: dict  # name, time_cost, memory_kib, parallelism, salt (hex)
    cipher: str
    nonce: str  # hex
    payload_sha256: str
    payload_size: int
    compression: str
    files: list[dict] = field(default_factory=list)  # {path, size, sha256}
    format: str = FORMAT

    def to_json(self) -> bytes:
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True, indent=1).encode(
            "utf-8"
        )

    def aad(self) -> bytes:
        """ما يربط الحمولة بهذا الـmanifest تحديداً (يدخل في وسم GCM)."""
        return f"{self.format}|{self.store_id}|{self.backup_id}|{self.created_at}".encode()

    @classmethod
    def from_json(cls, raw: bytes) -> "Manifest":
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CorruptArchiveError("manifest غير قابل للقراءة") from exc
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            raise CorruptArchiveError("صيغة النسخة غير معروفة")
        required = {f for f in cls.__dataclass_fields__ if f not in ("files", "format")}
        missing = required - set(data)
        if missing:
            raise CorruptArchiveError(f"manifest ناقص: {sorted(missing)}")
        try:
            uuid.UUID(data["backup_id"])
            uuid.UUID(data["store_id"])
            bytes.fromhex(data["nonce"])
            bytes.fromhex(data["kdf"]["salt"])
        except (ValueError, KeyError, TypeError) as exc:
            raise CorruptArchiveError("manifest بقيم غير صالحة") from exc
        if data["cipher"] != CIPHER or data["compression"] != COMPRESSION:
            raise CorruptArchiveError("خوارزمية غير مدعومة")
        return cls(**{k: data[k] for k in cls.__dataclass_fields__ if k in data})
