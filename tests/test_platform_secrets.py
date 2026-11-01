"""الوحدة 1.5: platform/secrets على البديل في الذاكرة. اليدوي على النظامين موثّق في README."""

import pytest

from backend.platform import secrets as store


@pytest.fixture(autouse=True)
def memory_backend():
    store.use_memory_backend()
    yield


def test_set_get_delete_roundtrip():
    assert store.get("license") is None
    store.set("license", "abc")
    assert store.get("license") == "abc"
    store.set("license", "xyz")
    assert store.get("license") == "xyz"
    assert store.delete("license") is True
    assert store.get("license") is None
    assert store.delete("license") is False


def test_arabic_values_preserved():
    store.set("phrase", "عبارة الاسترداد ١٢")
    assert store.get("phrase") == "عبارة الاسترداد ١٢"


@pytest.mark.parametrize("bad", ["", None, 5])
def test_invalid_keys_rejected(bad):
    with pytest.raises(ValueError):
        store.set(bad, "v")


def test_non_string_value_rejected():
    with pytest.raises(TypeError):
        store.set("k", b"bytes")
