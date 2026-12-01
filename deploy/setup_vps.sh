#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

echo "==> [1/4] Memeriksa Docker, Docker Compose, dan UFW..."
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y docker.io docker-compose-v2 ufw curl openssl
fi
sudo systemctl enable --now docker

echo "==> [2/4] Mengamankan firewall UFW (port 22, 2222, 80, 443)..."
if command -v ufw >/dev/null 2>&1; then
  sudo ufw allow 22/tcp >/dev/null
  sudo ufw allow 2222/tcp >/dev/null
  sudo ufw allow 80/tcp >/dev/null
  sudo ufw allow 443/tcp >/dev/null
  sudo ufw --force enable >/dev/null
fi

SERVER_HOST="${SERVER_HOST:-103.186.0.138}"
MODE_HTTPS="${DJANGO_HTTPS:-0}"
if [ "$MODE_HTTPS" = "1" ]; then
  SKEMA="https"
  CADDY_TARGET="$SERVER_HOST"
else
  SKEMA="http"
  CADDY_TARGET=":80"
fi

echo "==> [3/4] Menyiapkan file konfigurasi .env..."
BARU_DIBUAT=0
if [ ! -f .env ]; then
  SECRET_KEY="$(openssl rand -hex 32)"
  DB_PASS="$(openssl rand -hex 20)"
  ADMIN_PASS="${DJANGO_ADMIN_PASSWORD:-$(openssl rand -base64 15 | tr -dc 'A-Za-z0-9' | head -c 16)}"
  ADMIN_USER="${DJANGO_ADMIN_USERNAME:-admin}"

  cat > .env <<EOF
DJANGO_DEBUG=0
DJANGO_HTTPS=${MODE_HTTPS}
DJANGO_SECRET_KEY=${SECRET_KEY}
DJANGO_ALLOWED_HOSTS=${SERVER_HOST},localhost,127.0.0.1
DJANGO_CSRF_TRUSTED_ORIGINS=${SKEMA}://${SERVER_HOST}
CADDY_SITE=${CADDY_TARGET}

POSTGRES_DB=tracker_tonasa
POSTGRES_USER=tracker
POSTGRES_PASSWORD=${DB_PASS}

TRACKER_RECORD_MOVING_SECONDS=15
TRACKER_RECORD_IDLE_SECONDS=120
TRACKER_UPLOAD_SECONDS=30
TRACKER_INIT_AREA_MIN_SECONDS=15

DJANGO_ADMIN_USERNAME=${ADMIN_USER}
DJANGO_ADMIN_PASSWORD=${ADMIN_PASS}
DJANGO_ADMIN_EMAIL=${DJANGO_ADMIN_EMAIL:-}

GOOGLE_CLIENT_ID=${GOOGLE_CLIENT_ID:-}
GOOGLE_CLIENT_SECRET=${GOOGLE_CLIENT_SECRET:-}
GOOGLE_REDIRECT_URI=${GOOGLE_REDIRECT_URI:-}
EOF
  chmod 600 .env
  BARU_DIBUAT=1
fi

echo "==> [4/4] Membangun dan menyalakan container Tracker Clinker Tonasa..."
sudo docker compose up -d --build

echo "==> Menunggu layanan web siap..."
for _ in $(seq 1 30); do
  if curl -fsS -H "Host: ${SERVER_HOST}" http://127.0.0.1/healthz/ >/dev/null 2>&1; then
    break
  fi
  sleep 2
done

echo ""
echo "=========================================================="
echo " Tracker Clinker Tonasa berhasil dijalankan!"
echo " URL Dashboard : ${SKEMA}://${SERVER_HOST}/masuk/"
if [ "$BARU_DIBUAT" = "1" ]; then
  echo " Username Admin: $(grep '^DJANGO_ADMIN_USERNAME=' .env | cut -d= -f2)"
  echo " Password Admin: $(grep '^DJANGO_ADMIN_PASSWORD=' .env | cut -d= -f2)"
  echo " (Tersimpan aman di $(pwd)/.env — segera ganti sandi di Profil Saya)"
else
  echo " Konfigurasi .env lama dipertahankan."
fi
echo "=========================================================="
