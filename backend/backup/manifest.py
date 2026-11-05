"""manifest.json غير المشفر داخل `.rafbackup`."""

import json
import uuid
from dataclasses import asdict, dataclass, field

from .errors import CorruptArchiveError

FORMAT = "rafbackup/1"
CIPHER = "aes-256-gcm"
COMPRESSION = "zstd"
# حدود معاملات Argon2id المقبولة من manifest (غير مصادَق عليه قبل فك الحمولة): تمنع ملفاً
# خبيثاً من تعليق الجهاز أو استنزاف ذاكرته عند الاستعادة. معاملاتنا 3 / 64 م.ب / 1.
KDF_LIMITS = {"time_cost": (1, 10), "memory_kib": (8 * 1024, 512 * 1024), "parallelism": (1, 8)}
NONCE_BYTES = 12  # AES-GCM كما يكتبه crypto.encrypt
SALT_RANGE = (8, 64)  # ملح Argon2id بالبايت؛ نكتب 16
TEXT_FIELDS = (
    "backup_id",
    "store_id",
    "store_name",
    "created_at",
    "app_version",
    "run_id",
    "nonce",
    "payload_sha256",
    "cipher",
    "compression",
)


def _int(value, low: int | None = None, high: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("int expected")
    if (low is not None and value < low) or (high is not None and value > high):
        raise ValueError("out of range")
    return value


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
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            # ValueError يشمل JSONDecodeError وأرقاماً بآلاف الخانات؛ RecursionError للتداخل المفرط
            raise CorruptArchiveError("manifest غير قابل للقراءة") from exc
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            raise CorruptArchiveError("صيغة النسخة غير معروفة")
        required = {f for f in cls.__dataclass_fields__ if f not in ("files", "format")}
        missing = required - set(data)
        if missing:
            raise CorruptArchiveError(f"manifest ناقص: {sorted(missing)}")
        try:
            for name in TEXT_FIELDS:
                if not isinstance(data[name], str):
                    raise ValueError(name)
                data[name].encode("utf-8")  # حرف بديل منفرد (\\ud800) يفشل هنا لا عند العرض
            uuid.UUID(data["backup_id"])
            uuid.UUID(data["store_id"])
            if len(bytes.fromhex(data["nonce"])) != NONCE_BYTES:
                raise ValueError("nonce")
            kdf = data["kdf"]
            if not isinstance(kdf, dict) or kdf.get("name") != "argon2id":
                raise ValueError("kdf")
            if not isinstance(kdf.get("salt"), str) or not (
                SALT_RANGE[0] <= len(bytes.fromhex(kdf["salt"])) <= SALT_RANGE[1]
            ):
                raise ValueError("salt")
            for name, (low, high) in KDF_LIMITS.items():
                _int(kdf.get(name), low, high)
            for name in ("schema_version", "last_sequence", "payload_size"):
                _int(data[name], 0)
            files = data.get("files", [])
            if not isinstance(files, list):
                raise ValueError("files")
            for f in files:
                if not (isinstance(f, dict) and isinstance(f.get("path"), str)):
                    raise ValueError("file entry")
                if not isinstance(f.get("sha256"), str):
                    raise ValueError("file sha256")
                _int(f.get("size"), 0)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise CorruptArchiveError("manifest بقيم غير صالحة") from exc
        if data["cipher"] != CIPHER or data["compression"] != COMPRESSION:
            raise CorruptArchiveError("خوارزمية غير مدعومة")
        return cls(**{k: data[k] for k in cls.__dataclass_fields__ if k in data})
