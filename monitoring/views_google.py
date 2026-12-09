import mimetypes
from base64 import urlsafe_b64encode
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from time import time
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import HASH_SESSION_KEY, get_user_model, login
from django.contrib.auth.views import LoginView
from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import redirect, resolve_url
from django.urls import reverse
from django.utils.crypto import constant_time_compare
from django.utils.formats import number_format
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .forms import MasukForm
from .google_auth import (
    GoogleTidakTersedia,
    IdentitasGoogleTidakValid,
    KredensialGoogleDitolak,
    google_web_tersedia,
    tukar_kode_google,
    verifikasi_identitas_google,
)
from .models import AkunGoogleWeb
from .templatetags.aset import aset_versi


KUNCI_ALUR_GOOGLE = "alur_google"
KUNCI_TIKET_SOPIR_PWA = "tiket_google_sopir_pwa"
MASA_ALUR_GOOGLE = 600
MASA_TIKET_SOPIR_PWA = 90
NAMA_BERKAS_APK_SOPIR = "Tracker-Clinker-Tonasa.apk"
DIREKTORI_PWA_SOPIR = "monitoring/go"
VERSI_APK_TERBARU = "1.0.14"
BUILD_APK_TERBARU = 16
BATAS_UNDUH_APK_PER_JAM = 60
BATAS_GAGAL_LOGIN_WEB = 5
DURASI_TAHAN_LOGIN_WEB_DETIK = 60
_AKHIRAN_PWA_TERLARANG = (".map", ".symbols")


def _jalur_apk_privat() -> Path | None:
    calon = (Path(settings.BASE_DIR) / "berkas_aplikasi" / NAMA_BERKAS_APK_SOPIR).resolve()
    return calon if calon.is_file() else None


def info_apk_sopir():
    jalur = _jalur_apk_privat()
    if jalur is None:
        return {
            "apk_tersedia": False,
            "apk_ukuran": "",
            "apk_versi": VERSI_APK_TERBARU,
            "apk_build": BUILD_APK_TERBARU,
        }
    ukuran_mb = jalur.stat().st_size / (1024 * 1024)
    return {
        "apk_tersedia": True,
        "apk_ukuran": f"{number_format(ukuran_mb, decimal_pos=1)} MB",
        "apk_versi": VERSI_APK_TERBARU,
        "apk_build": BUILD_APK_TERBARU,
    }


def _identitas_ip_unduhan(request) -> str:
    if getattr(settings, "NUM_PROXIES", 0) > 0:
        xff = (request.META.get("HTTP_X_FORWARDED_FOR") or "").strip()
        if xff:
            daftar_ip = [bag.strip() for bag in xff.split(",") if bag.strip()]
            if daftar_ip:
                indeks = max(0, len(daftar_ip) - int(settings.NUM_PROXIES))
                return daftar_ip[indeks][:64]
    return (request.META.get("REMOTE_ADDR") or "unknown").strip()[:64]


@never_cache
@require_http_methods(["GET", "HEAD"])
def unduh_apk(request):
    jalur = _jalur_apk_privat()
    if jalur is None:
        raise Http404("File APK belum tersedia.")

    if request.method == "GET" and not getattr(request.user, "is_authenticated", False):
        ip = _identitas_ip_unduhan(request)
        kunci_rate = f"batas_unduh_apk_v1:{ip}"
        hitungan = cache.get(kunci_rate, 0)
        if hitungan >= BATAS_UNDUH_APK_PER_JAM:
            respons_batas = HttpResponse(
                "Terlalu banyak permintaan unduhan dari jaringan ini. Silakan coba lagi nanti.",
                status=429,
                content_type="text/plain; charset=utf-8",
            )
            respons_batas["Retry-After"] = "3600"
            respons_batas["X-Robots-Tag"] = "noindex, nofollow, noarchive"
            return respons_batas
        if hitungan == 0:
            cache.set(kunci_rate, 1, timeout=3600)
        else:
            try:
                cache.incr(kunci_rate)
            except ValueError:
                cache.set(kunci_rate, hitungan + 1, timeout=3600)

    respons = FileResponse(
        jalur.open("rb"),
        as_attachment=True,
        filename=NAMA_BERKAS_APK_SOPIR,
        content_type="application/vnd.android.package-archive",
    )
    respons["Cache-Control"] = "private, no-store"
    respons["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return respons


def _cari_berkas_pwa(relatif: str) -> Path | None:
    bersih = relatif.strip("/")
    rendah = bersih.lower()
    if any(rendah.endswith(akh) for akh in _AKHIRAN_PWA_TERLARANG):
        return None
    target = f"{DIREKTORI_PWA_SOPIR}/{bersih}" if bersih else f"{DIREKTORI_PWA_SOPIR}/index.html"
    ditemukan = finders.find(target)
    if ditemukan:
        jalur = Path(ditemukan).resolve()
        akar = Path(finders.find(f"{DIREKTORI_PWA_SOPIR}/index.html") or "").resolve().parent
        if akar.is_dir() and jalur.is_file() and jalur.is_relative_to(akar):
            return jalur
    if getattr(settings, "STATIC_ROOT", None):
        akar_statis = (Path(settings.STATIC_ROOT) / DIREKTORI_PWA_SOPIR).resolve()
        calon = (akar_statis / (bersih or "index.html")).resolve()
        if akar_statis.is_dir() and calon.is_file() and calon.is_relative_to(akar_statis):
            return calon
    return None


@require_http_methods(["GET", "HEAD"])
def aplikasi_sopir_pwa(_request, berkas=""):
    potongan = (berkas or "").strip("/")
    jalur = _cari_berkas_pwa(potongan)
    if jalur is None and "." not in Path(potongan).name:
        jalur = _cari_berkas_pwa("index.html")
    if jalur is None:
        raise Http404("Aplikasi Web Tracker Go belum tersedia.")
    tipe, _ = mimetypes.guess_type(jalur.name)
    if jalur.suffix == ".wasm":
        tipe = "application/wasm"
    elif jalur.suffix == ".js":
        tipe = "application/javascript"
    elif jalur.name == "manifest.json":
        tipe = "application/manifest+json"
    respons = FileResponse(jalur.open("rb"), content_type=tipe or "application/octet-stream")
    if jalur.name in {
        "index.html",
        "splash.js",
        "flutter_bootstrap.js",
        "flutter_service_worker.js",
        "main.dart.js",
        "manifest.json",
        "version.json",
    }:
        respons["Cache-Control"] = "no-cache"
    return respons


def _redirect_galat_pwa(kembali: str, pesan: str):
    tujuan = kembali if kembali.startswith("/go/") else "/go/"
    frag = urlencode({"google_galat": pesan})
    return redirect(f"{tujuan}#{frag}")


@never_cache
@require_GET
def mulai_google_sopir(request):
    kembali = (request.GET.get("kembali") or "/go/").strip()
    if not kembali.startswith("/go/"):
        kembali = "/go/"
    if not google_web_tersedia():
        return _redirect_galat_pwa(kembali, "Login Google belum aktif di server. Masuk memakai Nomor HP & PIN.")
    alur = {
        "mode": "sopir_pwa",
        "state": token_urlsafe(32),
        "nonce": token_urlsafe(32),
        "verifier": token_urlsafe(48),
        "kedaluwarsa": time() + MASA_ALUR_GOOGLE,
        "pengguna": None,
        "hash_sesi": None,
        "lanjut": kembali,
    }
    request.session[KUNCI_ALUR_GOOGLE] = alur
    digest = sha256(alur["verifier"].encode("ascii")).digest()
    challenge = urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    parameter = urlencode({
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": "openid email",
        "prompt": "select_account",
        "state": alur["state"],
        "nonce": alur["nonce"],
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    return redirect(f"https://accounts.google.com/o/oauth2/v2/auth?{parameter}")


def _kunci_batas_login_web(request) -> str:
    return f"batas_gagal_login_web_v1:{_identitas_ip_unduhan(request)}"


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def alihkan_login_admin(request):
    lanjut = (request.GET.get("next") or request.POST.get("next") or "").strip()
    aman = url_has_allowed_host_and_scheme(
        lanjut,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    )
    if request.user.is_authenticated:
        if request.user.is_superuser:
            return redirect(lanjut if aman and lanjut else "admin:index")
        return redirect("monitoring:monitoring")
    url_masuk = reverse("monitoring:masuk")
    if aman and lanjut:
        return redirect(f"{url_masuk}?{urlencode({'next': lanjut})}")
    return redirect(url_masuk)


class MasukTracker(LoginView):
    template_name = "monitoring/masuk.html"
    authentication_form = MasukForm
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        kunci = _kunci_batas_login_web(request)
        status_batas = cache.get(kunci)
        sekarang_ts = time()
        if isinstance(status_batas, dict) and status_batas.get("tahan_sampai", 0) > sekarang_ts:
            sisa = max(1, int(round(status_batas["tahan_sampai"] - sekarang_ts)))
            messages.error(
                request,
                f"Terlalu banyak percobaan gagal dari alamat IP ini. Tunggu {sisa} detik lalu coba lagi.",
            )
            form_kosong = self.get_form_class()(request)
            respons = self.render_to_response(self.get_context_data(form=form_kosong), status=429)
            respons["Retry-After"] = str(sisa)
            return respons
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        cache.delete(_kunci_batas_login_web(self.request))
        return super().form_valid(form)

    def form_invalid(self, form):
        kunci = _kunci_batas_login_web(self.request)
        sekarang_ts = time()
        lama = cache.get(kunci)
        if not isinstance(lama, dict) or lama.get("jendela_sampai", 0) <= sekarang_ts:
            jumlah = 1
        else:
            jumlah = int(lama.get("jumlah", 0)) + 1

        if jumlah >= BATAS_GAGAL_LOGIN_WEB:
            sampai = sekarang_ts + DURASI_TAHAN_LOGIN_WEB_DETIK
            cache.set(
                kunci,
                {"jumlah": jumlah, "tahan_sampai": sampai, "jendela_sampai": sampai},
                timeout=DURASI_TAHAN_LOGIN_WEB_DETIK,
            )
            messages.error(
                self.request,
                "Batas 5 kali percobaan gagal tercapai. Login dari alamat IP ini ditahan selama 1 menit.",
            )
            respons = self.render_to_response(self.get_context_data(form=form), status=429)
            respons["Retry-After"] = str(DURASI_TAHAN_LOGIN_WEB_DETIK)
            return respons

        cache.set(
            kunci,
            {
                "jumlah": jumlah,
                "tahan_sampai": 0.0,
                "jendela_sampai": sekarang_ts + DURASI_TAHAN_LOGIN_WEB_DETIK,
            },
            timeout=DURASI_TAHAN_LOGIN_WEB_DETIK,
        )
        return super().form_invalid(form)

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            google_tersedia=google_web_tersedia(),
            **info_apk_sopir(),
            **kwargs,
        )


def _boleh_masuk(request, pengguna):
    try:
        MasukForm(request).confirm_login_allowed(pengguna)
    except ValidationError:
        return False
    return True


@never_cache
@require_POST
@sensitive_post_parameters("password")
def mulai_google(request, hubungkan=False):
    if hubungkan and not request.user.is_authenticated:
        return redirect("monitoring:masuk")
    if not hubungkan and request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)
    tujuan = "monitoring:profil" if hubungkan else "monitoring:masuk"
    if not google_web_tersedia():
        messages.error(request, "Login Google belum tersedia. Coba lagi nanti.")
        return redirect(tujuan)

    if hubungkan:
        pengguna = request.user
        if not (
            _boleh_masuk(request, pengguna)
            and pengguna.has_usable_password()
            and pengguna.check_password(request.POST.get("password", ""))
        ):
            messages.error(request, "Kata sandi salah atau akun tidak aktif.")
            return redirect(tujuan)

    lanjut = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(
        lanjut, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        lanjut = ""
    alur = {
        "state": token_urlsafe(32),
        "nonce": token_urlsafe(32),
        "verifier": token_urlsafe(48),
        "kedaluwarsa": time() + MASA_ALUR_GOOGLE,
        "pengguna": str(request.user.pk) if hubungkan else None,
        "hash_sesi": request.session.get(HASH_SESSION_KEY) if hubungkan else None,
        "lanjut": lanjut,
    }
    request.session[KUNCI_ALUR_GOOGLE] = alur
    digest = sha256(alur["verifier"].encode("ascii")).digest()
    challenge = urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    parameter = urlencode({
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": "openid email",
        "prompt": "select_account",
        "state": alur["state"],
        "nonce": alur["nonce"],
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    return redirect(f"https://accounts.google.com/o/oauth2/v2/auth?{parameter}")


@never_cache
@require_GET
def callback_google(request):
    alur = request.session.get(KUNCI_ALUR_GOOGLE)
    mode_sopir_pwa = isinstance(alur, dict) and alur.get("mode") == "sopir_pwa"
    kembali_pwa = (alur.get("lanjut") or "/go/") if isinstance(alur, dict) else "/go/"
    tujuan = "monitoring:profil" if request.user.is_authenticated else "monitoring:masuk"
    if not alur or not constant_time_compare(request.GET.get("state", ""), alur["state"]):
        if mode_sopir_pwa:
            return _redirect_galat_pwa(kembali_pwa, "Sesi Google tidak valid. Silakan coba lagi.")
        messages.error(request, "Permintaan Google tidak valid. Silakan mulai lagi.")
        return redirect(tujuan)
    del request.session[KUNCI_ALUR_GOOGLE]

    if mode_sopir_pwa:
        if time() >= alur["kedaluwarsa"]:
            return _redirect_galat_pwa(kembali_pwa, "Permintaan Google kedaluwarsa. Silakan coba lagi.")
        if request.GET.get("error") or not (kode_pwa := request.GET.get("code")):
            return _redirect_galat_pwa(kembali_pwa, "Proses masuk dengan Google dibatalkan.")
        if not google_web_tersedia():
            return _redirect_galat_pwa(kembali_pwa, "Login Google belum tersedia di server.")
        try:
            klaim_pwa = verifikasi_identitas_google(tukar_kode_google(kode_pwa, alur["verifier"]))
            nonce_pwa = klaim_pwa.get("nonce")
            if not isinstance(nonce_pwa, str) or not constant_time_compare(nonce_pwa, alur["nonce"]):
                raise IdentitasGoogleTidakValid
        except (KredensialGoogleDitolak, GoogleTidakTersedia, IdentitasGoogleTidakValid):
            return _redirect_galat_pwa(kembali_pwa, "Identitas Google belum dapat diverifikasi. Silakan coba lagi.")
        tiket = token_urlsafe(32)
        request.session[KUNCI_TIKET_SOPIR_PWA] = {
            "tiket": tiket,
            "sub": klaim_pwa["sub"],
            "email": (klaim_pwa.get("email") or "").strip(),
            "kedaluwarsa": time() + MASA_TIKET_SOPIR_PWA,
        }
        tujuan_pwa = kembali_pwa if kembali_pwa.startswith("/go/") else "/go/"
        return redirect(f"{tujuan_pwa}#{urlencode({'google_tiket': tiket})}")

    pengguna = request.user
    hubungkan = alur["pengguna"] is not None
    pemilik_sama = (
        pengguna.is_authenticated
        and str(pengguna.pk) == alur["pengguna"]
        and request.session.get(HASH_SESSION_KEY) == alur["hash_sesi"]
        and _boleh_masuk(request, pengguna)
    ) if hubungkan else not pengguna.is_authenticated

    if time() >= alur["kedaluwarsa"] or not pemilik_sama:
        messages.error(request, "Permintaan Google sudah berakhir. Silakan mulai lagi.")
        return redirect(tujuan)
    if request.GET.get("error") or not (kode := request.GET.get("code")):
        messages.error(request, "Proses masuk dengan Google dibatalkan.")
        return redirect(tujuan)
    if not google_web_tersedia():
        messages.error(request, "Login Google belum tersedia. Coba lagi nanti.")
        return redirect(tujuan)

    try:
        klaim = verifikasi_identitas_google(tukar_kode_google(kode, alur["verifier"]))
        nonce = klaim.get("nonce")
        if not isinstance(nonce, str) or not constant_time_compare(nonce, alur["nonce"]):
            raise IdentitasGoogleTidakValid
    except KredensialGoogleDitolak:
        messages.error(
            request,
            "Google menolak konfigurasi login. Admin perlu memeriksa Client ID dan Client secret.",
        )
        return redirect(tujuan)
    except GoogleTidakTersedia:
        messages.error(request, "Google belum dapat dihubungi. Coba lagi nanti.")
        return redirect(tujuan)
    except IdentitasGoogleTidakValid:
        messages.error(request, "Identitas Google tidak dapat diverifikasi. Silakan coba lagi.")
        return redirect(tujuan)

    if hubungkan:
        try:
            akun, _ = AkunGoogleWeb.objects.get_or_create(pengguna=pengguna, defaults={"sub": klaim["sub"]})
        except IntegrityError:
            messages.error(request, "Akun Google ini sudah terhubung ke akun dashboard lain.")
        else:
            if akun.sub == klaim["sub"]:
                messages.success(request, "Akun Google berhasil dihubungkan.")
            else:
                messages.error(request, "Profil ini sudah terhubung ke akun Google lain.")
        return redirect(tujuan)

    ModelPengguna = get_user_model()
    pengguna = ModelPengguna.objects.filter(akun_google__sub=klaim["sub"]).first()
    if pengguna is None:
        email_google = (klaim.get("email") or "").strip()
        if email_google:
            with transaction.atomic():
                kandidat = list(
                    ModelPengguna.objects.select_for_update()
                    .filter(is_active=True, email__iexact=email_google, akun_google__isnull=True)[:2]
                )
                if len(kandidat) > 1:
                    messages.error(
                        request,
                        "Email Google ini terdaftar pada lebih dari satu akun dashboard. Rapikan email di User Panel atau hubungkan lewat Profil Saya.",
                    )
                    return redirect(tujuan)
                if len(kandidat) == 1 and _boleh_masuk(request, kandidat[0]):
                    try:
                        AkunGoogleWeb.objects.get_or_create(
                            pengguna=kandidat[0], defaults={"sub": klaim["sub"]}
                        )
                    except IntegrityError:
                        pengguna = ModelPengguna.objects.filter(akun_google__sub=klaim["sub"]).first()
                    else:
                        pengguna = kandidat[0]

    if pengguna is None or not _boleh_masuk(request, pengguna):
        messages.error(
            request,
            "Email Google belum terdaftar pada akun dashboard aktif. Isi email di User Panel atau hubungkan melalui Profil Saya.",
        )
        return redirect(tujuan)
    login(request, pengguna, backend="django.contrib.auth.backends.ModelBackend")
    return redirect(alur["lanjut"] or resolve_url(settings.LOGIN_REDIRECT_URL))
