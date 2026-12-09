from __future__ import annotations

import hmac
import secrets
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.db import OperationalError, ProgrammingError, transaction

from .models import KonfigurasiAksesWebDarurat

ID_KONFIGURASI_TUNGGAL = 1
NAMA_COOKIE_WEB_DARURAT = "tracker_go_akses"
UMUR_COOKIE_WEB_DARURAT_DETIK = 365 * 24 * 3600
_HOST_HTTP_LOKAL = {"localhost", "127.0.0.1", "::1", "10.0.2.2"}


def ambil_konfigurasi_web_darurat() -> KonfigurasiAksesWebDarurat:
    try:
        konf = KonfigurasiAksesWebDarurat.objects.filter(pk=ID_KONFIGURASI_TUNGGAL).first()
    except (OperationalError, ProgrammingError):
        konf = None
    if konf is not None:
        return konf
    return KonfigurasiAksesWebDarurat(
        pk=ID_KONFIGURASI_TUNGGAL,
        aktif=False,
        token_akses="",
    )


def atur_status_web_darurat(*, aktif: bool, pengguna=None) -> KonfigurasiAksesWebDarurat:
    with transaction.atomic():
        konf, _ = KonfigurasiAksesWebDarurat.objects.select_for_update().get_or_create(
            pk=ID_KONFIGURASI_TUNGGAL,
            defaults={"aktif": False, "token_akses": ""},
        )
        if aktif:
            if not konf.aktif or not konf.token_akses:
                konf.token_akses = secrets.token_urlsafe(24)
            konf.aktif = True
        else:
            konf.aktif = False
            konf.token_akses = ""
        if pengguna is not None and getattr(pengguna, "is_authenticated", False):
            konf.diperbarui_oleh = pengguna
        konf.save()
    return konf


def validasi_token_web_darurat(calon_token: str | None) -> bool:
    calon = (calon_token or "").strip()
    if not calon:
        return False
    konf = ambil_konfigurasi_web_darurat()
    if not konf.aktif or not konf.token_akses:
        return False
    return hmac.compare_digest(
        calon.encode("utf-8"),
        konf.token_akses.encode("utf-8"),
    )


def request_punya_akses_web_darurat(request) -> bool:
    token_cookie = (request.COOKIES.get(NAMA_COOKIE_WEB_DARURAT) or "").strip()
    if token_cookie and validasi_token_web_darurat(token_cookie):
        return True
    return False


def adalah_request_konteks_browser(request) -> bool:
    if (request.headers.get("Origin") or "").strip():
        return True
    for nama_header in ("Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest"):
        if (request.headers.get(nama_header) or "").strip():
            return True
    referer = (request.headers.get("Referer") or "").strip()
    if referer:
        jalur_ref = urlsplit(referer).path or ""
        if jalur_ref == "/go" or jalur_ref.startswith("/go/"):
            return True
    return False


def url_akses_web_darurat(request, token: str) -> str:
    bersih = (token or "").strip()
    if not bersih:
        return ""
    host_penuh = request.get_host()
    host_tanpa_port = host_penuh.split(":", 1)[0].strip("[]").lower()
    proto_forwarded = (
        (request.META.get("HTTP_X_FORWARDED_PROTO") or "").split(",", 1)[0].strip().lower()
    )
    cf_visitor = (request.META.get("HTTP_CF_VISITOR") or "").lower()
    lewat_https = (
        request.is_secure()
        or getattr(settings, "GUNAKAN_HTTPS", False)
        or proto_forwarded == "https"
        or '"https"' in cf_visitor
        or host_tanpa_port not in _HOST_HTTP_LOKAL
    )
    skema = "https" if lewat_https else "http"
    kueri = urlencode({"akses": bersih})
    return f"{skema}://{host_penuh}/go/?{kueri}"
