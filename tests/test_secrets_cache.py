"""مخزن أسرار النظام يُقرأ مرة لكل تشغيل: نافذة إذن واحدة على الأكثر في macOS غير الموقّع."""

import threading

from backend.platform.secrets import SERVICE_NAME, _KeyringBackend


class FakeKeyring:
    def __init__(self, value="v", fail=False):
        self.value = value
        self.fail = fail
        self.reads = 0
        self.lock = threading.Lock()

    def get_password(self, service, key):
        assert service == SERVICE_NAME
        with self.lock:
            self.reads += 1
        if self.fail:
            raise RuntimeError("user denied")
        return self.value

    def set_password(self, service, key, value):
        self.value = value

    def delete_password(self, service, key):
        self.value = None


def test_reads_system_store_once_even_with_concurrent_callers():
    api = FakeKeyring("secret")
    store = _KeyringBackend(api)
    results = []
    threads = [threading.Thread(target=lambda: results.append(store.get("k"))) for _ in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert results == ["secret"] * 8
    assert api.reads == 1


def test_denied_access_is_absent_for_this_run_without_reprompting():
    api = FakeKeyring(fail=True)
    store = _KeyringBackend(api)
    assert store.get("k") is None
    assert store.get("k") is None
    assert api.reads == 1


def test_set_and_delete_update_the_cache():
    api = FakeKeyring(None)
    store = _KeyringBackend(api)
    assert store.get("k") is None
    store.set("k", "new")
    assert store.get("k") == "new" and api.reads == 1
    store.delete("k")
    assert store.get("k") is None and api.reads == 1
