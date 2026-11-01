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


class _KeyringBackend:
    def set(self, key, value):
        import keyring

        keyring.set_password(SERVICE_NAME, key, value)

    def get(self, key):
        import keyring

        return keyring.get_password(SERVICE_NAME, key)

    def delete(self, key):
        import keyring
        from keyring.errors import PasswordDeleteError

        try:
            keyring.delete_password(SERVICE_NAME, key)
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
