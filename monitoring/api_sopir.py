import re
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from io import BytesIO

from time import time

from django.conf import settings
from django.contrib.auth.hashers import is_password_usable, make_password
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Q
from django.db.models.functions import Greatest
from django.http import HttpResponse, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers, patch_vary_headers
from django.utils.crypto import constant_time_compare
from rest_framework import serializers
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed, ParseError
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from .akses_web_darurat import (
    adalah_request_konteks_browser,
    request_punya_akses_web_darurat,
)
from .akun_sopir import (
    MASA_LOGIN_SOPIR,
    VERSI_PERSETUJUAN_SOPIR,
    buat_sesi_login_sopir,
    hash_token,
    login_sopir,
    nomor_hp_login,
    truk_untuk_sopir,
    verifikasi_pin_sopir,
)
from .cuaca import ambil_cuaca_koridor_tonasa
from .foto_profil import BATAS_FOTO_PROFIL, PESAN_FOTO_PROFIL, normalisasi_foto_profil
from .google_auth import GoogleTidakTersedia, IdentitasGoogleTidakValid, verifikasi_identitas_google
from .models import AkunSopir, KejadianPerangkat, Pengemudi, SesiLoginSopir, SesiShift
from .views_google import KUNCI_TIKET_SOPIR_PWA, info_apk_sopir
from .telemetri import (
    konfigurasi_telemetri,
    mulai_shift_sopir,
    selesai_shift_sopir,
    simpan_paket_telemetri,
    tutup_sesi_kedaluwarsa,
)

BATAS_FOTO_BASE64 = 4 * ((BATAS_FOTO_PROFIL + 2) // 3)
POLA_PIN = r"\A[0-9]{6}\Z"


def sesi_aktif():
    return SesiLoginSopir.objects.filter(
        kedaluwarsa__gt=timezone.now(),
        akun__pengemudi__aktif=True,
        akun__pengemudi__ekspeditur__aktif=True,
    )


def data_truk(truk):
    return {
        "id": truk.pk,
        "nomor_lambung": truk.nomor,
        "kapasitas_ton": str(truk.kapasitas) if truk.kapasitas is not None else None,
    }


def profil_sopir(akun):
    pengemudi = akun.pengemudi
    ekspeditur = pengemudi.ekspeditur
    truk = [data_truk(unit) for unit in truk_untuk_sopir(pengemudi)]
    versi = VERSI_PERSETUJUAN_SOPIR
    return {
        "pengemudi": {
            "id": pengemudi.pk,
            "nama": pengemudi.nama,
            "nomor_hp": akun.nomor_hp or pengemudi.nomor_hp or "",
            "email": pengemudi.email,
            "google_terhubung": bool(akun.sub_google),
            "foto_profil": b64encode(pengemudi.foto_profil).decode("ascii") if pengemudi.foto_profil else None,
        },
        "ekspeditur": {"id": ekspeditur.pk, "nama": ekspeditur.nama, "nama_singkat": ekspeditur.nama_singkat},
        "truk": truk,
        "truk_terpilih_id": next((unit["id"] for unit in truk if unit["id"] == akun.truk_terpilih_id), None),
        "versi_persetujuan": versi,
        "sudah_setuju": akun.persetujuan.filter(versi=versi).exists(),
        "google_client_id": settings.GOOGLE_CLIENT_ID or None,
    }


class TokenSopir(BaseAuthentication):
    def authenticate_header(self, request):
        return "Bearer"

    def authenticate(self, request):
        header = get_authorization_header(request)
        if not header:
            return None
        cocok = re.fullmatch(rb"Bearer ([A-Za-z0-9_-]{43})", header, flags=re.IGNORECASE)
        if cocok:
            sesi = (
                sesi_aktif()
                .select_related("akun__pengemudi__ekspeditur")
                .defer("akun__pengemudi__foto_profil")
                .filter(token_hash=hash_token(cocok[1].decode()))
                .first()
            )
            if sesi:
                return sesi.akun, sesi
        raise AuthenticationFailed("Sesi login sudah habis. Masuk kembali.")


class BatasLoginSopir(SimpleRateThrottle):
    rate = "30/min"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": "login_sopir", "ident": self.get_ident(request)}


class BatasTelemetriSopir(SimpleRateThrottle):
    rate = "240/min"

    def get_cache_key(self, request, view):
        ident = getattr(request.user, "pk", None) or self.get_ident(request)
        return self.cache_format % {"scope": "telemetri_sopir", "ident": ident}


class NomorHpSopir(serializers.CharField):
    def to_internal_value(self, data):
        nilai = super().to_internal_value(data)
        if len(nilai) > self.max_length:
            self.fail("max_length", max_length=self.max_length)
        try:
            return nomor_hp_login(nilai)
        except ValueError as error:
            raise serializers.ValidationError(str(error)) from error


class DataLoginSopir(serializers.Serializer):
    nomor_hp = NomorHpSopir(max_length=32)
    pin = serializers.RegexField(POLA_PIN, trim_whitespace=False, write_only=True)
    instalasi = serializers.UUIDField()


class DataGoogleSopir(serializers.Serializer):
    id_token = serializers.CharField(max_length=8192, write_only=True)


class DataMasukGoogleSopir(DataGoogleSopir):
    instalasi = serializers.UUIDField()


class DataTukarTiketGooglePwa(serializers.Serializer):
    tiket = serializers.CharField(max_length=256, write_only=True)
    instalasi = serializers.UUIDField()


class DataHubungkanGoogleSopir(DataGoogleSopir):
    pin_lama = serializers.RegexField(POLA_PIN, trim_whitespace=False, write_only=True)


class DataProfilSopir(serializers.Serializer):
    nama = serializers.CharField(max_length=120)
    email = serializers.EmailField(max_length=254, allow_blank=True)
    nomor_hp = NomorHpSopir(max_length=32)
    pin_lama = serializers.RegexField(POLA_PIN, required=False, write_only=True)
    foto_profil = serializers.CharField(max_length=BATAS_FOTO_BASE64, required=False)

    def validate_foto_profil(self, nilai):
        try:
            mentah = b64decode(nilai, validate=True)
        except (Base64Error, ValueError) as error:
            raise serializers.ValidationError(PESAN_FOTO_PROFIL) from error
        try:
            return normalisasi_foto_profil(mentah)
        except ValueError as error:
            raise serializers.ValidationError(str(error)) from error


class DataUbahPinSopir(serializers.Serializer):
    pin_lama = serializers.RegexField(POLA_PIN, trim_whitespace=False, write_only=True)
    pin_baru = serializers.RegexField(POLA_PIN, trim_whitespace=False, write_only=True)


class ParserProfilSopir(JSONParser):
    def parse(self, stream, media_type=None, parser_context=None):
        batas = BATAS_FOTO_BASE64 + 8192
        data = stream.read(batas + 1)
        if len(data) > batas:
            raise ParseError("Ukuran permintaan terlalu besar. Gunakan foto maksimal 1 MB.")
        return super().parse(BytesIO(data), media_type, parser_context)


class DataPersetujuanSopir(serializers.Serializer):
    versi = serializers.IntegerField(min_value=1, max_value=32767)


class DataPilihanTruk(serializers.Serializer):
    truk_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)


class DataMulaiShift(serializers.Serializer):
    truk_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    mulai = serializers.DateTimeField(required=False)
    simulasi = serializers.BooleanField(required=False, default=False)


class DataSelesaiShift(serializers.Serializer):
    session_id = serializers.CharField(max_length=40)
    selesai = serializers.DateTimeField(required=False)
    otomatis = serializers.BooleanField(required=False, default=False)


class DataTitikGps(serializers.Serializer):
    seq = serializers.IntegerField(min_value=0, max_value=2**31 - 1)
    t = serializers.DateTimeField()
    lat = serializers.FloatField(min_value=-90, max_value=90)
    lon = serializers.FloatField(min_value=-180, max_value=180)
    acc = serializers.FloatField(min_value=0, max_value=100_000)
    spd = serializers.FloatField(required=False, default=0.0, min_value=0, max_value=200)
    brg = serializers.FloatField(required=False, default=0.0, min_value=0, max_value=360)
    bat = serializers.IntegerField(required=False, allow_null=True, min_value=0, max_value=100)
    chg = serializers.BooleanField(required=False, allow_null=True, default=None)


class DataKejadianPerangkat(serializers.Serializer):
    t = serializers.DateTimeField()
    type = serializers.ChoiceField(choices=KejadianPerangkat.Jenis.choices)


class DataPaketTelemetri(serializers.Serializer):
    session_id = serializers.CharField(max_length=40)
    truck_id = serializers.IntegerField(required=False, min_value=1, max_value=2**63 - 1)
    app_version = serializers.CharField(required=False, allow_blank=True, max_length=32)
    simulasi = serializers.BooleanField(required=False, default=False)
    points = DataTitikGps(many=True, required=False, default=list, max_length=500)
    events = DataKejadianPerangkat(many=True, required=False, default=list, max_length=100)


class ApiSopir(APIView):
    authentication_classes = (TokenSopir,)
    permission_classes = (IsAuthenticated,)
    parser_classes = (JSONParser,)
    renderer_classes = (JSONRenderer,)

    def dispatch(self, request, *args, **kwargs):
        asal = request.headers.get("Origin")
        dev_browser = asal in settings.SOPIR_DEV_ORIGINS
        if dev_browser and request.method == "OPTIONS":
            respons = HttpResponse(status=204)
            respons["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            respons["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
        elif adalah_request_konteks_browser(request) and not request_punya_akses_web_darurat(request):
            respons = JsonResponse(
                {"detail": "Akses web darurat (/go/) tidak aktif atau sesi akses tidak valid."},
                status=403,
            )
        else:
            respons = super().dispatch(request, *args, **kwargs)
        add_never_cache_headers(respons)
        patch_vary_headers(respons, ("Origin", "Cookie"))
        if dev_browser:
            respons["Access-Control-Allow-Origin"] = asal
        return respons


class MasukSopir(ApiSopir):
    authentication_classes = ()
    permission_classes = ()
    throttle_classes = (BatasLoginSopir,)

    def post(self, request):
        form = DataLoginSopir(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        akun, token, status = login_sopir(data["nomor_hp"], data["pin"], data["instalasi"])
        if status == 429:
            return Response({"detail": "Terlalu banyak percobaan. Coba lagi dalam 15 menit."}, status=429)
        if akun is None:
            return Response({"detail": "Periksa kembali nomor HP dan PIN Anda."}, status=401)
        return Response({"token": token, **profil_sopir(akun)})


class PulihkanSesiSopir(ApiSopir):
    def post(self, request):
        diperpanjang = sesi_aktif().filter(
            pk=request.auth.pk,
            token_hash=request.auth.token_hash,
        ).update(kedaluwarsa=Greatest("kedaluwarsa", timezone.now() + MASA_LOGIN_SOPIR))
        if not diperpanjang:
            raise AuthenticationFailed("Sesi login sudah habis. Masuk kembali.")
        return Response(profil_sopir(request.user))


def kunci_akun_profil(request):
    pengemudi = Pengemudi.objects.select_for_update().filter(pk=request.user.pengemudi_id).first()
    if pengemudi is not None:
        akun = AkunSopir.objects.select_for_update().filter(pk=request.user.pk, pengemudi=pengemudi).first()
        if akun and sesi_aktif().filter(pk=request.auth.pk, token_hash=request.auth.token_hash).exists():
            akun.pengemudi = pengemudi
            return akun
    raise AuthenticationFailed("Sesi login sudah habis. Masuk kembali.")


def periksa_pin_profil(akun, pin):
    if pin is None:
        return Response({"detail": "Masukkan PIN saat ini untuk mengganti nomor HP."}, status=400)
    status = verifikasi_pin_sopir(akun, pin, timezone.now())
    if status == 429:
        return Response({"detail": "Terlalu banyak percobaan. Coba lagi dalam 15 menit."}, status=429)
    if status != 200:
        return Response({"detail": "PIN saat ini salah."}, status=400)
    return None


class ApiPerubahanAkunSopir(ApiSopir):
    def handle_exception(self, exc):
        if isinstance(exc, OperationalError) and "database is locked" in str(exc):
            return Response({"detail": "Data sedang disimpan oleh pengguna lain. Coba lagi."}, status=409)
        return super().handle_exception(exc)


class ApiGoogleSopir(ApiPerubahanAkunSopir):
    throttle_classes = (BatasLoginSopir,)

    def handle_exception(self, exc):
        if isinstance(exc, GoogleTidakTersedia):
            return Response({"detail": "Login Google belum tersedia. Coba lagi nanti."}, status=503)
        if isinstance(exc, IdentitasGoogleTidakValid):
            return Response({"detail": "Identitas Google tidak dapat diverifikasi. Coba lagi."}, status=400)
        return super().handle_exception(exc)


class KonfigurasiGoogleSopir(ApiSopir):
    authentication_classes = ()
    permission_classes = ()
    throttle_classes = (BatasLoginSopir,)

    def get(self, request):
        return Response({"client_id": settings.GOOGLE_CLIENT_ID or None})


_HOST_LOKAL_APK = {"localhost", "127.0.0.1", "::1", "10.0.2.2", "testserver"}


def _url_unduh_apk_publik(request):
    url = request.build_absolute_uri(reverse("monitoring:unduh_apk"))
    if not url.startswith("http://"):
        return url
    host_penuh = request.get_host()
    host_tanpa_port = host_penuh.split(":", 1)[0].strip("[]").lower()
    proto_forwarded = (request.META.get("HTTP_X_FORWARDED_PROTO") or "").split(",", 1)[0].strip().lower()
    cf_visitor = (request.META.get("HTTP_CF_VISITOR") or "").lower()
    origin_https_terpercaya = f"https://{host_penuh}" in getattr(settings, "CSRF_TRUSTED_ORIGINS", ())
    lewat_https = proto_forwarded == "https" or '"https"' in cf_visitor or origin_https_terpercaya
    domain_publik_produksi = not settings.DEBUG and host_tanpa_port not in _HOST_LOKAL_APK
    if lewat_https or domain_publik_produksi:
        return "https://" + url[len("http://") :]
    return url


class InfoVersiAplikasiSopir(ApiSopir):
    authentication_classes = ()
    permission_classes = ()
    throttle_classes = (BatasLoginSopir,)

    def get(self, request):
        info = info_apk_sopir()
        url_unduh = _url_unduh_apk_publik(request) if info["apk_tersedia"] else None
        return Response(
            {
                "tersedia": info["apk_tersedia"],
                "versi": info["apk_versi"],
                "build": info["apk_build"],
                "ukuran": info["apk_ukuran"],
                "url_unduh": url_unduh,
            }
        )


class CuacaRuteSopir(ApiSopir):
    throttle_classes = (BatasTelemetriSopir,)

    def get(self, request):
        return Response(
            ambil_cuaca_koridor_tonasa(
                lat_sopir=request.query_params.get("lat"),
                lon_sopir=request.query_params.get("lon"),
            )
        )


def _masuk_atau_autolink_google_sopir(sub: str, email_google: str, instalasi):
    with transaction.atomic():
        akun = (
            AkunSopir.objects.select_for_update(of=("self",))
            .select_related("pengemudi__ekspeditur")
            .filter(sub_google=sub, pengemudi__aktif=True, pengemudi__ekspeditur__aktif=True)
            .first()
        )
        if akun is None and email_google:
            kandidat = list(
                Pengemudi.objects.select_for_update(of=("self",))
                .select_related("ekspeditur", "akun_sopir")
                .filter(
                    aktif=True,
                    ekspeditur__aktif=True,
                    email__iexact=email_google,
                )
                .filter(Q(akun_sopir__isnull=True) | Q(akun_sopir__sub_google__isnull=True))[:2]
            )
            if len(kandidat) > 1:
                return Response({
                    "detail": "Email Google ini terdaftar pada lebih dari satu data pengemudi. Hubungi admin untuk merapikan email pengemudi.",
                }, status=409)
            if len(kandidat) == 1:
                sopir = kandidat[0]
                akun_ada = getattr(sopir, "akun_sopir", None)
                if akun_ada is None:
                    nomor_awal = None
                    if sopir.nomor_hp:
                        try:
                            kandidat_hp = nomor_hp_login(sopir.nomor_hp)
                        except ValueError:
                            kandidat_hp = None
                        if kandidat_hp and not AkunSopir.objects.filter(nomor_hp=kandidat_hp).exists():
                            nomor_awal = kandidat_hp
                    akun = AkunSopir.objects.create(
                        pengemudi=sopir,
                        nomor_hp=nomor_awal,
                        pin_hash=make_password(None),
                        sub_google=sub,
                    )
                    akun.pengemudi = sopir
                else:
                    akun = (
                        AkunSopir.objects.select_for_update(of=("self",))
                        .select_related("pengemudi__ekspeditur")
                        .get(pk=akun_ada.pk)
                    )
                    akun.sub_google = sub
                    akun.save(update_fields=["sub_google"])
        if akun is None:
            return Response({
                "detail": "Email Google belum terdaftar pada data pengemudi aktif. Minta admin mengisi email di Data Pengemudi, atau masuk dengan nomor HP dan PIN lalu hubungkan di Profil.",
            }, status=401)
        token = buat_sesi_login_sopir(akun, instalasi, timezone.now())
    return Response({"token": token, **profil_sopir(akun)})


class MasukGoogleSopir(ApiGoogleSopir):
    authentication_classes = ()
    permission_classes = ()

    def post(self, request):
        form = DataMasukGoogleSopir(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        klaim = verifikasi_identitas_google(data["id_token"])
        return _masuk_atau_autolink_google_sopir(
            klaim["sub"],
            (klaim.get("email") or "").strip(),
            data["instalasi"],
        )


class TukarTiketGoogleSopirPwa(ApiGoogleSopir):
    authentication_classes = ()
    permission_classes = ()

    def post(self, request):
        form = DataTukarTiketGooglePwa(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        simpanan = request.session.get(KUNCI_TIKET_SOPIR_PWA)
        if not isinstance(simpanan, dict):
            return Response({"detail": "Sesi login Google sudah berakhir. Silakan ulangi."}, status=401)
        del request.session[KUNCI_TIKET_SOPIR_PWA]
        tiket_sesi = simpanan.get("tiket")
        kedaluwarsa = simpanan.get("kedaluwarsa") or 0
        if (
            not isinstance(tiket_sesi, str)
            or time() >= kedaluwarsa
            or not constant_time_compare(data["tiket"], tiket_sesi)
        ):
            return Response({"detail": "Tiket login Google sudah kedaluwarsa. Silakan ulangi."}, status=401)
        return _masuk_atau_autolink_google_sopir(
            simpanan.get("sub") or "",
            (simpanan.get("email") or "").strip(),
            data["instalasi"],
        )


class HubungkanGoogleSopir(ApiGoogleSopir):
    def post(self, request):
        form = DataHubungkanGoogleSopir(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        sub = verifikasi_identitas_google(data["id_token"])["sub"]
        try:
            with transaction.atomic():
                akun = kunci_akun_profil(request)
                kesalahan = periksa_pin_profil(akun, data["pin_lama"])
                if kesalahan is not None:
                    return kesalahan
                if akun.sub_google and akun.sub_google != sub:
                    return Response({"detail": "Profil ini sudah terhubung ke akun Google lain."}, status=409)
                akun.sub_google = sub
                akun.save(update_fields=["sub_google"])
        except IntegrityError:
            return Response({"detail": "Akun Google ini sudah terhubung ke sopir lain."}, status=409)
        return Response(profil_sopir(akun))


class ProfilAkunSopir(ApiPerubahanAkunSopir):
    parser_classes = (ParserProfilSopir,)

    def get(self, request):
        return Response(profil_sopir(request.user))

    def post(self, request):
        form = DataProfilSopir(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        nomor = data["nomor_hp"]
        try:
            with transaction.atomic():
                akun = kunci_akun_profil(request)
                if akun.nomor_hp != nomor:
                    if is_password_usable(akun.pin_hash):
                        kesalahan = periksa_pin_profil(akun, data.get("pin_lama"))
                        if kesalahan is not None:
                            return kesalahan
                    akun.nomor_hp = nomor
                    akun.save(update_fields=["nomor_hp"])
                pengemudi = akun.pengemudi
                pengemudi.nama = data["nama"]
                pengemudi.email = data["email"]
                pengemudi.nomor_hp = nomor
                kolom = ["nama", "email", "nomor_hp"]
                if "foto_profil" in data:
                    pengemudi.foto_profil = data["foto_profil"]
                    kolom.append("foto_profil")
                pengemudi.save(update_fields=kolom)
        except IntegrityError:
            return Response({"detail": "Nomor HP sudah digunakan oleh akun lain."}, status=409)
        return Response(profil_sopir(akun))


class UbahPinSopir(ApiPerubahanAkunSopir):
    @transaction.atomic
    def post(self, request):
        form = DataUbahPinSopir(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        akun = kunci_akun_profil(request)
        kesalahan = periksa_pin_profil(akun, data["pin_lama"])
        if kesalahan is not None:
            return kesalahan
        if data["pin_lama"] == data["pin_baru"]:
            return Response({"detail": "Gunakan PIN baru yang berbeda."}, status=400)
        akun.pin_hash = make_password(data["pin_baru"])
        akun.save(update_fields=["pin_hash"])
        return Response(status=204)


class SetujuSopir(ApiSopir):
    def post(self, request):
        form = DataPersetujuanSopir(data=request.data)
        form.is_valid(raise_exception=True)
        versi = form.validated_data["versi"]
        if versi != VERSI_PERSETUJUAN_SOPIR:
            return Response({"detail": "Versi persetujuan berubah."}, status=409)
        request.user.persetujuan.get_or_create(versi=versi)
        return Response(status=204)


class PilihTrukSopir(ApiSopir):
    def post(self, request):
        form = DataPilihanTruk(data=request.data)
        form.is_valid(raise_exception=True)
        truk_id = form.validated_data["truk_id"]
        if not truk_untuk_sopir(request.user.pengemudi).filter(pk=truk_id).exists():
            return Response({"detail": "Truk ini tidak lagi ditugaskan kepada Anda."}, status=409)
        request.user.truk_terpilih_id = truk_id
        request.user.save(update_fields=["truk_terpilih"])
        return Response(status=204)


class KeluarSopir(ApiSopir):
    def post(self, request):
        tutup_sesi_kedaluwarsa()
        if SesiShift.objects.filter(
            pengemudi_id=request.user.pengemudi_id, selesai__isnull=True
        ).exists():
            return Response(
                {"detail": "Selesaikan sesi shift aktif sebelum keluar."}, status=409
            )
        SesiLoginSopir.objects.filter(pk=request.auth.pk, token_hash=request.auth.token_hash).delete()
        return Response(status=204)


class TrukSopir(ApiSopir):
    def get(self, request):
        return Response({"truk": [data_truk(truk) for truk in truk_untuk_sopir(request.user.pengemudi)]})


class MulaiShiftSopir(ApiSopir):
    def post(self, request):
        form = DataMulaiShift(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        sesi, galat, kode_status = mulai_shift_sopir(
            request.user,
            truk_id=data["truk_id"],
            instalasi=request.auth.instalasi,
            waktu_mulai=data.get("mulai"),
            simulasi=data.get("simulasi", False),
        )
        if sesi is None:
            return Response({"detail": galat}, status=kode_status)
        return Response(
            {
                "session_id": sesi.kode,
                "truck_id": sesi.truk_id,
                "nomor_lambung": sesi.truk.nomor,
                "mulai": sesi.mulai.isoformat(),
                "status": sesi.tahap,
                "ritase": sesi.ritase,
                **konfigurasi_telemetri(),
            },
            status=kode_status,
        )


class SelesaiShiftSopir(ApiSopir):
    def post(self, request):
        form = DataSelesaiShift(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        sesi, galat, kode_status = selesai_shift_sopir(
            request.user,
            kode_sesi=data["session_id"],
            waktu_selesai=data.get("selesai"),
            otomatis=data["otomatis"],
        )
        if sesi is None:
            return Response({"detail": galat}, status=kode_status)
        return Response(
            {
                "session_id": sesi.kode,
                "mulai": sesi.mulai.isoformat(),
                "selesai": sesi.selesai.isoformat(),
                "cara_selesai": sesi.cara_selesai,
                "ritase": sesi.ritase,
                "perlu_dicek": sesi.perlu_dicek,
            },
            status=kode_status,
        )


class TerimaTitikGps(ApiSopir):
    throttle_classes = (BatasTelemetriSopir,)

    def post(self, request):
        form = DataPaketTelemetri(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        balasan, galat, kode_status = simpan_paket_telemetri(
            request.user,
            kode_sesi=data["session_id"],
            truk_id=data.get("truck_id"),
            titik=data["points"],
            kejadian=data["events"],
            simulasi=data.get("simulasi", False),
        )
        if balasan is None:
            return Response({"detail": galat}, status=kode_status)
        return Response(balasan, status=kode_status)
