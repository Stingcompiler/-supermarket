"""اشتقاق المفتاح (Argon2id) والتشفير (AES-256-GCM) وحفظ المفتاح المشتق في مخزن أسرار النظام."""

import os

from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend.platform import secrets as secret_store

from .errors import WrongKeyError
from .phrase import normalize

KEY_BYTES = 32
NONCE_BYTES = 12
SALT_BYTES = 16
# معاملات Argon2id المعلنة في manifest كل نسخة (تُقرأ منها عند الاستعادة لا من هنا).
KDF_PARAMS = {"name": "argon2id", "time_cost": 3, "memory_kib": 65536, "parallelism": 1}


def new_salt() -> bytes:
    return os.urandom(SALT_BYTES)


def derive_key(phrase: str, salt: bytes, params: dict | None = None) -> bytes:
    p = params or KDF_PARAMS
    if p.get("name") != "argon2id":
        raise WrongKeyError("دالة اشتقاق غير مدعومة")
    return hash_secret_raw(
        secret=normalize(phrase).encode("utf-8"),
        salt=salt,
        time_cost=int(p["time_cost"]),
        memory_cost=int(p["memory_kib"]),
        parallelism=int(p["parallelism"]),
        hash_len=KEY_BYTES,
        type=Type.ID,
    )


def encrypt(key: bytes, plaintext: bytes, aad: bytes) -> tuple[bytes, bytes]:
    nonce = os.urandom(NONCE_BYTES)
    return nonce, AESGCM(key).encrypt(nonce, plaintext, aad)


def decrypt(key: bytes, nonce: bytes, ciphertext: bytes, aad: bytes) -> bytes:
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise WrongKeyError("عبارة الاسترداد خاطئة أو الملف تالف") from exc


# ---------- المفتاح المشتق على جهاز المتجر (لنسخ الكاشير المفوَّض) ----------


def _secret_name(store_id) -> str:
    return f"backup-key:{store_id}"


def store_device_key(store_id, key: bytes) -> None:
    secret_store.set(_secret_name(store_id), key.hex())


def load_device_key(store_id) -> bytes | None:
    value = secret_store.get(_secret_name(store_id))
    return bytes.fromhex(value) if value else None


def forget_device_key(store_id) -> None:
    secret_store.delete(_secret_name(store_id))
