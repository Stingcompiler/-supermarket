"""مخزن الأسرار: Credential Manager على Windows وKeychain على macOS عبر keyring.

بديل في الذاكرة للاختبارات: use_memory_backend() أو RAF_SECRETS_BACKEND=memory.
"""

import os
import threading

SERVICE_NAME = "RafStore"


class _MemoryBackend:
    def __init__(self):
        self._data: dict[str, str] = {}
        self._lock = threading.Lock()

    def set(self, key, value):
        with self._lock:
            self._data[key] = value

    def get(self, key):
        return self._data.get(key)

    def delete(self, key):
        with self._lock:
            return self._data.pop(key, None) is not None


_MISSING = object()


class _KeyringBackend:
    """مخزن النظام مع ذاكرة داخل العملية.

    على macOS قد تطلب كل قراءة إذن المستخدم (تطبيق غير موقّع)، وعدة طلبات متزامنة تكدّس
    نوافذ الإذن. لذا تُقرأ القيمة من النظام مرة واحدة لكل تشغيل، بقراءة واحدة في كل مرة،
    وتُحفظ في الذاكرة (لا تُكتب في أي ملف). الرفض أو العطل يُعامل كغياب لهذا التشغيل
    فلا تتكرر النوافذ؛ الحفظ والحذف يحدّثان الذاكرة.
    """

    def __init__(self, api=None):
        self._api = api
        self._cache: dict[str, object] = {}
        self._lock = threading.Lock()

    def _keyring(self):
        if self._api is None:
            import keyring

            self._api = keyring
        return self._api

    def set(self, key, value):
        with self._lock:
            self._keyring().set_password(SERVICE_NAME, key, value)
            self._cache[key] = value

    def get(self, key):
        with self._lock:
            cached = self._cache.get(key, _MISSING)
            if cached is not _MISSING:
                return cached
            try:
                value = self._keyring().get_password(SERVICE_NAME, key)
            except Exception:  # noqa: BLE001 — رفض المستخدم أو عطل المخزن = غائب لهذا التشغيل
                value = None
            self._cache[key] = value
            return value

    def delete(self, key):
        with self._lock:
            api = self._keyring()
            try:
                from keyring.errors import PasswordDeleteError
            except ImportError:  # pragma: no cover
                PasswordDeleteError = Exception  # noqa: N806
            self._cache[key] = None
            try:
                api.delete_password(SERVICE_NAME, key)
                return True
            except PasswordDeleteError:
                return False


_backend = None


def _current():
    global _backend
    if _backend is None:
        if os.environ.get("RAF_SECRETS_BACKEND") == "memory":
            _backend = _MemoryBackend()
        else:
            _backend = _KeyringBackend()
    return _backend


def use_memory_backend() -> None:
    global _backend
    _backend = _MemoryBackend()


def use_system_backend() -> None:
    global _backend
    _backend = _KeyringBackend()


def _check_key(key: str) -> None:
    if not key or not isinstance(key, str):
        raise ValueError("مفتاح السر يجب أن يكون نصاً غير فارغ")


def set(key: str, value: str) -> None:  # noqa: A001 - واجهة الوحدة كما في الخطة
    _check_key(key)
    if not isinstance(value, str):
        raise TypeError("قيمة السر يجب أن تكون نصاً")
    _current().set(key, value)


def get(key: str) -> str | None:
    _check_key(key)
    return _current().get(key)


def delete(key: str) -> bool:
    _check_key(key)
    return _current().delete(key)
