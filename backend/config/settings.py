"""إعدادات Django لرفّ. نفس الإعدادات للتطوير والتوزيع؛ لا DEBUG ولا admin."""

import os
import secrets as _secrets

from backend.platform import paths

RESOURCE_DIR = paths.resource_dir()
FRONTEND_DIST = RESOURCE_DIR / "frontend" / "dist"

# مفتاح لكل تشغيل: كوكي الجلسة لا يصلح لتشغيل آخر، ولا سر ثابت مشترك بين النسخ.
SECRET_KEY = _secrets.token_urlsafe(50)
DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1"]

# للتطوير فقط (خادم Vite + runserver): يسمح بالطلبات بلا سر إقلاع.
RAF_DEV_ALLOW_NO_BOOT = os.environ.get("RAF_DEV_ALLOW_NO_BOOT") == "1"

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "rest_framework",
    "backend.core",
    "backend.accounts",
    "backend.catalog",
    "backend.inventory",
    "backend.parties",
    "backend.sales",
    "backend.purchases",
    "backend.cash",
    "backend.ledger",
    "backend.backup",
    "backend.printing",
    "backend.alerts",
    "backend.api",
]
AUTH_USER_MODEL = "accounts.User"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "backend.core.middleware.BootSecretMiddleware",
    "backend.core.middleware.ReaderModeMiddleware",
    "backend.core.middleware.WriteGateMiddleware",
    "backend.core.middleware.JsonObjectBodyMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "backend.core.middleware.ApiCsrfMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "backend.config.urls"
WSGI_APPLICATION = "backend.config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": False,
        "OPTIONS": {"context_processors": []},
    }
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": paths.db_path(),
        "OPTIONS": {
            "timeout": 10,
            "transaction_mode": "IMMEDIATE",
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;",
        },
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"
SESSION_COOKIE_NAME = "raf_session"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
CSRF_COOKIE_SAMESITE = "Strict"
# الأصل http://127.0.0.1:<port> يطابق Host فلا حاجة لـCSRF_TRUSTED_ORIGINS.

LANGUAGE_CODE = "ar"
TIME_ZONE = "Africa/Khartoum"
USE_I18N = True
USE_TZ = True

STATIC_URL = "assets/"

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["backend.api.renderers.LocalizedJSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_AUTHENTICATION_CLASSES": ["backend.api.auth.StaffSessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "EXCEPTION_HANDLER": "backend.api.errors.handler",
    "UNAUTHENTICATED_USER": None,
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {
        "file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": str(paths.logs_dir() / "raf.log"),
            "maxBytes": 2_000_000,
            "backupCount": 5,
            "encoding": "utf-8",
            "formatter": "plain",
        },
    },
    "root": {"handlers": ["file"], "level": "INFO"},
}
