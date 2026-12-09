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

CSRF_TRUSTED_ORIGINS = [
    asal.strip()
    for asal in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if asal.strip()
]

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

if os.environ.get("POSTGRES_DB"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ["POSTGRES_DB"],
            "USER": os.environ.get("POSTGRES_USER", "tracker"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
            "HOST": os.environ.get("POSTGRES_HOST", "db"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
            "CONN_MAX_AGE": int(os.environ.get("CONN_MAX_AGE", "60")),
            "CONN_HEALTH_CHECKS": True,
        }
    }
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.db.DatabaseCache",
            "LOCATION": "monitoring_cache",
            "TIMEOUT": 900,
            "OPTIONS": {"MAX_ENTRIES": 10000},
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.environ.get("DJANGO_DB_PATH", BASE_DIR / "db.sqlite3"),
        }
    }
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

NUM_PROXIES = int(os.environ.get("DJANGO_NUM_PROXIES", "0"))
REST_FRAMEWORK = {
    "NUM_PROXIES": NUM_PROXIES if NUM_PROXIES > 0 else None,
}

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

GUNAKAN_HTTPS = os.environ.get("DJANGO_HTTPS", "0" if DEBUG else "1") == "1"
SESSION_COOKIE_SECURE = GUNAKAN_HTTPS
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = int(os.environ.get("DJANGO_SESSION_AGE_SECONDS", "43200"))
CSRF_COOKIE_SECURE = GUNAKAN_HTTPS
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_SSL_REDIRECT = GUNAKAN_HTTPS and os.environ.get("DJANGO_SSL_REDIRECT", "0") == "1"
SECURE_REDIRECT_EXEMPT = [r"^healthz/$"]
if GUNAKAN_HTTPS:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_HSTS_SECONDS", "31536000"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

LANGUAGE_CODE = "id"
TIME_ZONE = "Asia/Makassar"
USE_I18N = True
USE_TZ = True
USE_THOUSAND_SEPARATOR = True

STATIC_URL = "/static/"
STATIC_ROOT = Path(os.environ.get("DJANGO_STATIC_ROOT", BASE_DIR / "staticfiles"))
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
