"""ملف الترخيص الموقّع (أمر العمل 0: Ed25519؛ البيع لا يتوقف أبداً بسبب الترخيص).

الصيغة (`.raflicense`، JSON):
    {"format": "raf-license/1", "payload": {...}, "signature": "<base64 Ed25519>"}
التوقيع على `payload` بترميز JSON قانوني (مفاتيح مرتبة، بلا مسافات، UTF-8).

الحقول: license_id, customer, store_name, edition, issued_at (YYYY-MM-DD),
support_until (YYYY-MM-DD أو null)، installation_id (اختياري: يربط الترخيص بتثبيت).

الحالة لا تفعل شيئاً غير العرض: لا شيء في التطبيق يتوقف أو يُقفل بسببها.
المفتاح العام في `public_key.txt` (base64 لـ32 بايت). المفتاح الخاص لا يدخل المستودع أبداً.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from backend.platform import paths

FORMAT = "raf-license/1"
KEY_FILE = Path(__file__).resolve().parent / "public_key.txt"
MAX_BYTES = 16 * 1024

MISSING = "missing"
VALID = "valid"
SUPPORT_EXPIRED = "support_expired"
OTHER_INSTALLATION = "other_installation"
INVALID = "invalid"
NOT_CONFIGURED = "not_configured"


class LicenseError(ValueError):
    pass


@dataclass
class Status:
    state: str
    detail: str = ""
    payload: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        p = self.payload
        return {
            "state": self.state,
            "detail": self.detail,
            "licensed": self.state in (VALID, SUPPORT_EXPIRED),
            "sales_blocked": False,  # ثابت بالتصميم
            "license_id": p.get("license_id"),
            "customer": p.get("customer"),
            "store_name": p.get("store_name"),
            "edition": p.get("edition"),
            "issued_at": p.get("issued_at"),
            "support_until": p.get("support_until"),
            "installation_id": installation_id(),
        }


def canonical(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def public_key_b64() -> str:
    try:
        return KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _public_key() -> Ed25519PublicKey | None:
    raw = public_key_b64()
    if not raw or raw == "UNSET":
        return None
    try:
        return Ed25519PublicKey.from_public_bytes(base64.b64decode(raw, validate=True))
    except (ValueError, TypeError):
        return None


def license_path() -> Path:
    return paths.data_dir() / "license.raflicense"


def installation_id() -> str:
    """معرّف هذا التثبيت (عشوائي، يُنشأ مرة). لا بصمة عتاد ولا استدعاءات نظام."""
    p = paths.data_dir() / "installation.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))["installation_id"]
    except (OSError, ValueError, KeyError):
        iid = uuid.uuid4().hex
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"installation_id": iid}), encoding="utf-8")
        os.replace(tmp, p)
        return iid


def parse(raw: bytes) -> tuple[dict, bytes]:
    if len(raw) > MAX_BYTES:
        raise LicenseError("ملف الترخيص أكبر من المتوقع")
    try:
        doc = json.loads(raw.decode("utf-8"))
        if doc.get("format") != FORMAT:
            raise LicenseError("صيغة ملف الترخيص غير معروفة")
        payload = doc["payload"]
        sig = base64.b64decode(doc["signature"], validate=True)
    except LicenseError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise LicenseError("ملف الترخيص تالف") from exc
    if not isinstance(payload, dict):
        raise LicenseError("ملف الترخيص تالف")
    return payload, sig


def evaluate(raw: bytes | None, today: dt.date | None = None) -> Status:
    """يقيّم ترخيصاً دون أي أثر جانبي. أي خطأ يعيد حالة، لا استثناء."""
    if raw is None:
        return Status(MISSING, "لا يوجد ترخيص على هذا الجهاز")
    key = _public_key()
    if key is None:
        return Status(NOT_CONFIGURED, "مفتاح التحقق من التراخيص لم يُضبط في هذا الإصدار")
    try:
        payload, sig = parse(raw)
        key.verify(sig, canonical(payload))
    except LicenseError as exc:
        return Status(INVALID, str(exc))
    except InvalidSignature:
        return Status(INVALID, "توقيع الترخيص غير صالح")
    bound = payload.get("installation_id")
    if bound and bound != installation_id():
        return Status(OTHER_INSTALLATION, "الترخيص صادر لتثبيت آخر", payload)
    until = payload.get("support_until")
    today = today or dt.date.today()
    if until:
        try:
            if dt.date.fromisoformat(until) < today:
                return Status(
                    SUPPORT_EXPIRED, "انتهت فترة الدعم والتحديثات؛ التطبيق يعمل كما هو", payload
                )
        except ValueError:
            return Status(INVALID, "تاريخ الدعم في الترخيص غير صالح")
    return Status(VALID, "", payload)


def current(today: dt.date | None = None) -> Status:
    try:
        raw = license_path().read_bytes()
    except OSError:
        raw = None
    return evaluate(raw, today)


def install(raw: bytes) -> Status:
    """يحفظ الترخيص فقط إن كان صالح التوقيع (صالح أو منتهي الدعم أو لتثبيت آخر)."""
    status = evaluate(raw)
    if status.state in (INVALID, NOT_CONFIGURED, MISSING):
        raise LicenseError(status.detail)
    target = license_path()
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, target)
    return status
