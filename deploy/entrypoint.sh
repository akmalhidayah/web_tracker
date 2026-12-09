#!/bin/sh
set -eu

if [ -n "${POSTGRES_DB:-}" ]; then
  python - <<'PY'
import os, socket, time

host = os.environ.get("POSTGRES_HOST", "db")
port = int(os.environ.get("POSTGRES_PORT", "5432"))
batas = time.monotonic() + 45
while True:
    try:
        with socket.create_connection((host, port), timeout=2):
            break
    except OSError:
        if time.monotonic() >= batas:
            raise SystemExit(f"PostgreSQL di {host}:{port} belum siap.")
        time.sleep(1)
PY
fi

python manage.py migrate --noinput
if [ -n "${POSTGRES_DB:-}" ]; then
  python manage.py createcachetable
fi
python manage.py collectstatic --noinput --clear
if [ "${TRACKER_SEED_CONTOH:-false}" = "true" ]; then
  python manage.py isi_master_contoh
else
  python manage.py isi_master_contoh --hanya-bila-kosong
fi

python - <<'PY'
import os
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.contrib.auth import get_user_model
from monitoring.models import AreaOperasi

durasi = os.environ.get("TRACKER_INIT_AREA_MIN_SECONDS", "").strip()
if durasi.isdigit() and int(durasi) > 0:
    AreaOperasi.objects.filter(durasi_minimum_detik=4).update(
        durasi_minimum_detik=int(durasi)
    )

username = os.environ.get("DJANGO_ADMIN_USERNAME", "").strip()
password = os.environ.get("DJANGO_ADMIN_PASSWORD", "")
email = os.environ.get("DJANGO_ADMIN_EMAIL", "").strip()
if username and password:
    User = get_user_model()
    if not User.objects.filter(username=username).exists():
        User.objects.create_superuser(username=username, email=email, password=password)
        print(f"Superuser awal '{username}' berhasil dibuat.")
PY

if [ "${ENABLE_EMBEDDED_GPS_WORKER:-0}" = "1" ]; then
  python manage.py sinkron_gps_eksternal --loop --interval "${GPS_SYNC_INTERVAL_SECONDS:-25}" &
fi

exec gunicorn config.wsgi:application \
  --bind 0.0.0.0:8000 \
  --worker-class gthread \
  --workers "${GUNICORN_WORKERS:-1}" \
  --threads "${GUNICORN_THREADS:-16}" \
  --timeout 65 \
  --access-logfile -
