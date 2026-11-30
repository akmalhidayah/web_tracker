import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured


DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY wajib diisi saat debug mati.")
    SECRET_KEY = "django-insecure-tracker-tonasa-local-development-only"

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get(
        "DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]"
    ).split(",")
    if host.strip()
]
if DEBUG:
    ALLOWED_HOSTS.append("10.0.2.2")

SOPIR_DEV_ORIGINS = (
    {"http://127.0.0.1:8732", "http://localhost:8732"} if DEBUG else set()
)
SOPIR_REKAM_BERGERAK_DETIK = int(os.environ.get("TRACKER_RECORD_MOVING_SECONDS", "5"))
SOPIR_REKAM_DIAM_DETIK = int(os.environ.get("TRACKER_RECORD_IDLE_SECONDS", "120"))
SOPIR_UPLOAD_DETIK = int(os.environ.get("TRACKER_UPLOAD_SECONDS", "5"))
SOPIR_IZINKAN_SIMULASI = os.environ.get("TRACKER_ALLOW_SIMULATION", "0") == "1"
BATAS_SESI_JAM = 16

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "monitoring",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = (
    "config.urls_sopir" if DEBUG and os.environ.get("DJANGO_SOPIR_DEV_ONLY") == "1" else "config.urls"
)
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]
WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get("DJANGO_DB_PATH", BASE_DIR / "db.sqlite3"),
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{validator}"}
    for validator in (
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
]
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
GOOGLE_REDIRECT_URI = os.environ.get(
    "GOOGLE_REDIRECT_URI",
    "http://127.0.0.1:8000/auth/google/callback/" if DEBUG else "",
).strip()

LOGIN_URL = "monitoring:masuk"
LOGIN_REDIRECT_URL = "monitoring:monitoring"
LOGOUT_REDIRECT_URL = "monitoring:masuk"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG

LANGUAGE_CODE = "id"
TIME_ZONE = "Asia/Makassar"
USE_I18N = True
USE_TZ = True
USE_THOUSAND_SEPARATOR = True

STATIC_URL = "/static/"
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
