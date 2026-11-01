"""الوحدة 1.1: أساس المشروع."""

import importlib.util
import tomllib
from pathlib import Path

from django.conf import settings
from django.db.utils import ConnectionHandler

from backend.config import settings as raw_settings
from backend.core.branding import PRODUCT_NAME, SIGNATURE_AR, SIGNATURE_EN

ROOT = Path(__file__).resolve().parent.parent


def test_production_safety_settings():
    assert settings.DEBUG is False
    assert "django.contrib.admin" not in settings.INSTALLED_APPS
    assert settings.TIME_ZONE == "Africa/Khartoum"
    assert "127.0.0.1" in settings.ALLOWED_HOSTS


def test_product_name_constant():
    assert PRODUCT_NAME == "رفّ لإدارة المتاجر"
    assert SIGNATURE_AR == "مدعوم من ستينج سيستم"
    assert SIGNATURE_EN == "Powered by Sting Systems"


def test_sqlite_connection_pragmas(tmp_path, django_db_blocker):
    """الاتصال بالإعدادات الفعلية على ملف حقيقي: WAL و synchronous=FULL (2)."""
    conf = dict(_fresh_settings().DATABASES["default"])
    conf["OPTIONS"] = dict(conf["OPTIONS"])
    conf["NAME"] = tmp_path / "pragma.db"
    wrapper = ConnectionHandler({"default": conf})["default"]
    with django_db_blocker.unblock():
        _check_pragmas(wrapper)


def _check_pragmas(wrapper):
    try:
        with wrapper.cursor() as cur:
            cur.execute("PRAGMA journal_mode")
            assert cur.fetchone()[0] == "wal"
            cur.execute("PRAGMA synchronous")
            assert cur.fetchone()[0] == 2
            cur.execute("PRAGMA busy_timeout")
            assert cur.fetchone()[0] == 10_000
    finally:
        wrapper.close()


def _fresh_settings():
    """نسخة جديدة من وحدة الإعدادات (pytest-django يستبدل NAME بقاعدة في الذاكرة)."""
    spec = importlib.util.spec_from_file_location("_raf_settings_copy", raw_settings.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_database_lives_in_data_dir():
    from backend.platform import paths

    fresh = _fresh_settings()
    assert Path(fresh.DATABASES["default"]["NAME"]) == paths.data_dir() / "store.db"


def test_version_single_source():
    from backend.core.version import app_version

    version_file = (ROOT / "VERSION").read_text().strip()
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert app_version() == version_file
    assert pyproject["project"]["version"] == version_file
