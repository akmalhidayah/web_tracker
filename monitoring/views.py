import json
from secrets import token_hex
import time

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import PasswordChangeView
from django.contrib.messages.views import SuccessMessageMixin
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Prefetch, Q
from django.http import Http404, HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .akun import ekspeditur_akun
from .akun_sopir import simpan_akun_dan_penugasan_sopir
from .akses_web_darurat import atur_status_web_darurat, url_akses_web_darurat
from .cuaca import ambil_cuaca_koridor_tonasa
from .dashboard_operasional import STATUS_AKTIVITAS, STATUS_UNIT, data_dashboard_operasional
from .google_auth import google_web_tersedia

from .forms import BuatLaporanForm, IntegrasiGpsForm, PengemudiVendorForm, ProfilForm, TrukVendorForm
from .integrasi_gps import (
    KesalahanIntegrasiGps,
    proses_bacaan_gps_eksternal,
    sinkronkan_gps_ekspeditur,
    tes_koneksi_gps_eksternal,
    urai_daftar_posisi_gps,
)
from .ekspor_excel import (
    JENIS_KENDALA_LAPANGAN,
    analitik_cycle_time,
    bangun_berkas_xlsx,
    respons_unduh_excel,
)
from .grafik_laporan import grafik_armada, grafik_tren_7_hari
from .models import Ekspeditur, LaporanHarianEkspeditur, PenugasanTruk, Pengemudi, SesiShift, Truk
from .pemberitahuan import ambil_pemberitahuan
from .riwayat_laporan import (
    rekap_sistem_harian,
    ringkasan_grafik_laporan,
    riwayat_armada,
    tanggal_laporan,
    tren_produksi_7_hari,
)
from .telemetri import (
    ambil_versi_stream_armada,
    data_monitoring_armada,
    jejak_gps_sesi,
    jejak_singkat_truk_aktif,
    kalender_sesi_bulanan,
    kartu_sesi_armada_harian,
    ringkasan_sesi_shift,
    sesi_shift_harian,
    sidik_jari_monitoring_armada,
    tunggu_perubahan_armada,
)


def _cakupan_dashboard(pengguna):
    ekspeditur = ekspeditur_akun(pengguna)
    if ekspeditur is None and not pengguna.is_superuser:
        raise PermissionDenied("Akun ini memerlukan Ekspeditur aktif.")
    return ekspeditur


@never_cache
@login_required
@require_http_methods(["POST"])
def atur_akses_web_darurat(request):
    if not request.user.is_superuser:
        raise PermissionDenied("Hanya Super Admin yang dapat mengatur Akses Web Darurat.")

    nilai_mentah = None
    if "application/json" in (request.content_type or "").lower():
        try:
            muatan = json.loads((request.body or b"{}").decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JsonResponse({"ok": False, "detail": "Format permintaan tidak valid."}, status=400)
        if isinstance(muatan, dict) and "aktif" in muatan:
            nilai_mentah = muatan["aktif"]
    elif "aktif" in request.POST:
        nilai_mentah = request.POST.get("aktif")

    if isinstance(nilai_mentah, bool):
        aktif_baru = nilai_mentah
    elif isinstance(nilai_mentah, int) and nilai_mentah in (0, 1):
        aktif_baru = bool(nilai_mentah)
    elif isinstance(nilai_mentah, str) and nilai_mentah.strip().lower() in {"1", "true", "on", "ya"}:
        aktif_baru = True
    elif isinstance(nilai_mentah, str) and nilai_mentah.strip().lower() in {"0", "false", "off", "tidak"}:
        aktif_baru = False
    else:
        return JsonResponse({"ok": False, "detail": "Status saklar wajib diisi (ON atau OFF)."}, status=400)

    konf = atur_status_web_darurat(aktif=aktif_baru, pengguna=request.user)
    url_token = url_akses_web_darurat(request, konf.token_akses) if konf.aktif else ""
    return JsonResponse(
        {
            "ok": True,
            "aktif": konf.aktif,
            "url_token": url_token,
        }
    )


@login_required
@require_http_methods(["GET", "HEAD"])
def foto_pengemudi(request, pk):
    ekspeditur = _cakupan_dashboard(request.user)
    daftar = Pengemudi.objects.only("pk", "ekspeditur_id", "foto_profil")
    if ekspeditur is not None:
        daftar = daftar.filter(ekspeditur=ekspeditur)
    sopir = get_object_or_404(daftar, pk=pk)
    if not sopir.foto_profil:
        raise Http404("Pengemudi belum memiliki foto profil.")
    respons = HttpResponse(bytes(sopir.foto_profil), content_type="image/jpeg")
    respons["Cache-Control"] = "private, max-age=86400" if request.GET.get("v") else "no-cache"
    return respons


@never_cache
@login_required
@require_http_methods(["GET", "HEAD"])
def master_vendor(request, jenis):
    ekspeditur = _cakupan_dashboard(request.user)
    daftar_pengemudi = jenis == "pengemudi"
    if ekspeditur is None:
        model = "pengemudi" if daftar_pengemudi else "truk"
        return redirect(f"admin:monitoring_{model}_changelist")

    cari = request.GET.get("q", "").strip()[:120]
    if daftar_pengemudi:
        penugasan = PenugasanTruk.objects.filter(
            berakhir__isnull=True, truk__ekspeditur=ekspeditur, truk__aktif=True,
        ).select_related("truk").order_by("truk__nomor")
        data = (
            Pengemudi.objects.filter(
                Q(nama__icontains=cari) | Q(nomor_hp__icontains=cari) | Q(email__icontains=cari),
                ekspeditur=ekspeditur,
            )
            .order_by("nama", "pk")
            .prefetch_related(
                Prefetch("penugasan_truk", queryset=penugasan, to_attr="penugasan_aktif"),
            )
        )
    else:
        data = (
            Truk.objects.filter(
                Q(nomor__icontains=cari) | Q(plat__icontains=cari),
                ekspeditur=ekspeditur,
            )
            .order_by("nomor")
        )

    return render(request, "monitoring/master_vendor.html", {
        "ekspeditur": ekspeditur,
        "judul": "Pengemudi" if daftar_pengemudi else "Nomor Lambung",
        "ikon": "orang" if daftar_pengemudi else "truk",
        "daftar_pengemudi": daftar_pengemudi,
        "alamat_tambah": reverse(f"monitoring:master_{jenis}_tambah"),
        "nama_url_ubah": f"monitoring:master_{jenis}_ubah",
        "cari": cari,
        "halaman": Paginator(data, 25).get_page(request.GET.get("page")),
    })


@never_cache
@sensitive_post_parameters("pin_baru")
@login_required
@require_http_methods(["GET", "HEAD", "POST"])
def form_master_vendor(request, jenis, pk=None):
    nama_url_daftar = f"monitoring:master_{jenis}"
    daftar_pengemudi = jenis == "pengemudi"
    model, kelas_form, label, ikon = (
        (Pengemudi, PengemudiVendorForm, "Pengemudi", "orang")
        if daftar_pengemudi else (Truk, TrukVendorForm, "Nomor Lambung", "truk")
    )
    kirim = request.method == "POST"
    form = None
    try:
        with transaction.atomic():
            ekspeditur = _cakupan_dashboard(request.user)
            if ekspeditur is None:
                return redirect(nama_url_daftar)
            daftar = model.objects.filter(ekspeditur=ekspeditur)
            if kirim:
                daftar = daftar.select_for_update()
            objek = get_object_or_404(daftar, pk=pk) if pk is not None else model(ekspeditur=ekspeditur)
            email_lama = objek.email if (daftar_pengemudi and pk is not None) else None
            form = kelas_form(
                request.POST if kirim else None,
                request.FILES if kirim else None,
                instance=objek,
            )
            if kirim and form.is_valid():
                objek = form.save()
                if daftar_pengemudi:
                    simpan_akun_dan_penugasan_sopir(
                        objek,
                        pin_baru=form.cleaned_data["pin_baru"],
                        truk_ids={truk.pk for truk in form.cleaned_data["truk_ditugaskan"]},
                        ekspeditur_sebelumnya=ekspeditur.pk,
                        email_sebelumnya=email_lama,
                    )
    except IntegrityError:
        if form is None:
            raise
        form.add_error(None, "Data bentrok dengan perubahan lain. Periksa isian dan coba lagi.")
    except OperationalError as error:
        if form is None or not kirim or "database is locked" not in str(error):
            raise
        form.add_error(None, "Data sedang disimpan oleh pengguna lain. Coba lagi.")

    if kirim and not form.errors:
        messages.success(request, f"{label} berhasil disimpan.")
        return redirect(nama_url_daftar)

    aksi = "Ubah" if pk is not None else "Tambah"
    return render(request, "monitoring/form_master_vendor.html", {
        "ekspeditur": ekspeditur,
        "judul": f"{aksi} {label}",
        "ikon": ikon,
        "form": form,
        "alamat_daftar": reverse(nama_url_daftar),
    })


def _ekspeditur_integrasi_gps(request):
    if not request.user.is_superuser:
        raise PermissionDenied("Menu Integrasi GPS hanya tersedia untuk Administrator.")
    daftar_ekspeditur = list(Ekspeditur.objects.filter(aktif=True).order_by("nama_singkat"))
    if not daftar_ekspeditur:
        daftar_ekspeditur = list(Ekspeditur.objects.order_by("nama_singkat"))
    if not daftar_ekspeditur:
        return None, []
    kode_diminta = (request.GET.get("ekspeditur") or "").strip()
    terpilih = next((e for e in daftar_ekspeditur if e.kode == kode_diminta), None)
    if terpilih is None:
        terpilih = next(
            (
                e
                for e in daftar_ekspeditur
                if e.sumber_gps == Ekspeditur.ModeGps.PERANGKAT or e.gps_api_aktif
            ),
            daftar_ekspeditur[0],
        )
    return terpilih, daftar_ekspeditur


@never_cache
@sensitive_post_parameters("token_api_baru", "password_api_baru", "token_webhook_baru")
@login_required
@require_http_methods(["GET", "HEAD", "POST"])
def integrasi_gps_master(request):
    ekspeditur, daftar_ekspeditur = _ekspeditur_integrasi_gps(request)
    if ekspeditur is None:
        messages.info(request, "Tambahkan data Ekspeditur terlebih dahulu sebelum mengatur Integrasi GPS.")
        return redirect("admin:monitoring_ekspeditur_changelist")

    url_halaman = f"{reverse('monitoring:master_integrasi_gps')}?ekspeditur={ekspeditur.kode}"

    aksi = (request.POST.get("aksi") or "simpan").strip() if request.method == "POST" else ""
    form = IntegrasiGpsForm(
        request.POST if (request.method == "POST" and aksi == "simpan") else None,
        instance=ekspeditur,
    )

    if request.method == "POST":
        if aksi == "simpan":
            if form.is_valid():
                with transaction.atomic():
                    form.save()
                messages.success(
                    request,
                    f"Pengaturan Integrasi GPS untuk {ekspeditur.nama_singkat} berhasil disimpan.",
                )
                return redirect(url_halaman)
        elif aksi == "buat_webhook":
            token_baru = f"whk_{token_hex(20)}"
            Ekspeditur.objects.filter(pk=ekspeditur.pk).update(gps_webhook_secret=token_baru)
            messages.success(
                request,
                f"Token Webhook Push baru dibuat: {token_baru} — salin sekarang ke pengaturan push penyedia GPS.",
            )
            return redirect(url_halaman)
        elif aksi == "tes":
            try:
                hasil = tes_koneksi_gps_eksternal(ekspeditur)
                contoh = ", ".join(hasil["contoh_unit"][:5])
                info_contoh = f" Contoh unit: {contoh}." if contoh else ""
                messages.success(request, f"{hasil['pesan']}{info_contoh}")
            except KesalahanIntegrasiGps as err:
                messages.error(request, f"Tes koneksi API GPS belum berhasil: {err}")
            return redirect(url_halaman)
        elif aksi == "sinkron":
            try:
                hasil = sinkronkan_gps_ekspeditur(ekspeditur)
                messages.success(request, str(hasil["pesan"]))
            except KesalahanIntegrasiGps as err:
                messages.error(request, f"Sinkronisasi GPS gagal: {err}")
            return redirect(url_halaman)

    penugasan_aktif = (
        PenugasanTruk.objects.filter(
            berakhir__isnull=True,
            pengemudi__aktif=True,
            pengemudi__ekspeditur=ekspeditur,
        )
        .select_related("pengemudi")
        .order_by("mulai")
    )
    daftar_truk = list(
        Truk.objects.filter(ekspeditur=ekspeditur)
        .select_related("ekspeditur", "pengemudi_tetap", "status_terakhir")
        .prefetch_related(Prefetch("penugasan", queryset=penugasan_aktif, to_attr="penugasan_aktif"))
        .order_by("-aktif", "nomor")
    )
    baris_truk = []
    for truk in daftar_truk:
        sopir_utama = None
        sumber_sopir = ""
        if truk.pengemudi_tetap_id and truk.pengemudi_tetap and truk.pengemudi_tetap.aktif:
            sopir_utama = truk.pengemudi_tetap.nama
            sumber_sopir = "Pengemudi tetap"
        elif truk.penugasan_aktif:
            sopir_utama = truk.penugasan_aktif[0].pengemudi.nama
            sumber_sopir = "Penugasan pengemudi"

        id_pencocokan = truk.id_gps_eksternal.strip() or truk.plat.strip() or truk.nomor
        asal_id = (
            "ID Alat khusus"
            if truk.id_gps_eksternal.strip()
            else ("Nomor Polisi" if truk.plat.strip() else "Nomor Lambung")
        )
        url_ubah_truk = reverse("admin:monitoring_truk_change", args=[truk.pk])
        st = getattr(truk, "status_terakhir", None)
        baris_truk.append(
            {
                "truk": truk,
                "pakai_perangkat": truk.pakai_gps_perangkat,
                "id_pencocokan": id_pencocokan,
                "asal_id": asal_id,
                "sopir_utama": sopir_utama,
                "sumber_sopir": sumber_sopir,
                "waktu_gps": st.waktu_gps if st is not None else None,
                "url_ubah": url_ubah_truk,
            }
        )

    url_webhook = request.build_absolute_uri(
        reverse("api_webhook_gps_eksternal", kwargs={"kode_ekspeditur": ekspeditur.kode})
    )
    url_kelola_pengemudi = (
        f"{reverse('admin:monitoring_pengemudi_changelist')}?ekspeditur__id__exact={ekspeditur.pk}"
    )
    url_kelola_truk = (
        f"{reverse('admin:monitoring_truk_changelist')}?ekspeditur__id__exact={ekspeditur.pk}"
    )

    return render(
        request,
        "monitoring/integrasi_gps.html",
        {
            "ekspeditur": None,
            "ekspeditur_target": ekspeditur,
            "daftar_ekspeditur": daftar_ekspeditur,
            "url_halaman": url_halaman,
            "form": form,
            "baris_truk": baris_truk,
            "jumlah_unit_gps": sum(1 for b in baris_truk if b["truk"].aktif and b["pakai_perangkat"]),
            "jumlah_unit_aplikasi": sum(1 for b in baris_truk if b["truk"].aktif and not b["pakai_perangkat"]),
            "url_webhook": url_webhook,
            "url_kelola_pengemudi": url_kelola_pengemudi,
            "url_kelola_truk": url_kelola_truk,
        },
    )


def _ambil_token_webhook_request(request) -> str:
    for header in ("HTTP_X_GPS_TOKEN", "HTTP_TOKEN"):
        nilai = (request.META.get(header) or "").strip()
        if nilai:
            return nilai
    auth = (request.META.get("HTTP_AUTHORIZATION") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    token_kueri = (request.GET.get("token") or request.POST.get("token") or "").strip()
    if token_kueri:
        return token_kueri
    return ""


def _urai_muatan_webhook_gps(request):
    isi_mentah = (request.body or b"").strip()
    tipe_konten = (request.content_type or "").lower()
    if isi_mentah and ("json" in tipe_konten or isi_mentah.startswith((b"{", b"["))):
        return json.loads(isi_mentah.decode("utf-8"))

    # Dukungan format OsmAnd / Traccar Client query-string atau form-urlencoded (?id=90570501&lat=...&lon=...)
    sumber = {}
    for k, v in request.GET.items():
        sumber[k] = v
    for k, v in request.POST.items():
        sumber[k] = v
    if any(k in sumber for k in ("lat", "latitude")) and any(k in sumber for k in ("lon", "lng", "longitude")):
        spd_mentah = sumber.get("speed")
        # OsmAnd protocol mengirim speed dalam knots atau m/s; konversi ke km/jam bila bertipe angka
        item_osmand = {
            "device_id": sumber.get("id") or sumber.get("deviceid") or sumber.get("device_id") or sumber.get("uniqueId"),
            "lat": sumber.get("lat") or sumber.get("latitude"),
            "lon": sumber.get("lon") or sumber.get("lng") or sumber.get("longitude"),
            "speed": sumber.get("speed", 0),
            "heading": sumber.get("bearing") or sumber.get("heading") or sumber.get("course") or 0,
            "accuracy": sumber.get("accuracy") or sumber.get("hdop"),
            "timestamp": sumber.get("timestamp") or sumber.get("time"),
            "ignition": sumber.get("ignition") or ("1" if spd_mentah not in (None, "", "0", "0.0") else None),
        }
        return [item_osmand]

    if isi_mentah:
        return json.loads(isi_mentah.decode("utf-8"))
    raise ValueError("Payload kosong")


@csrf_exempt
@never_cache
@require_http_methods(["GET", "POST"])
def terima_webhook_gps_eksternal(request, kode_ekspeditur):
    if len(request.body) > 1_048_576:
        return JsonResponse({"ok": False, "detail": "Ukuran payload melebihi batas 1 MB."}, status=413)

    ekspeditur = Ekspeditur.objects.filter(kode=kode_ekspeditur, aktif=True).first()
    if ekspeditur is None:
        return JsonResponse({"ok": False, "detail": "Ekspeditur tidak ditemukan."}, status=404)

    rahasia = (ekspeditur.gps_webhook_secret or "").strip()
    if not rahasia:
        return JsonResponse(
            {"ok": False, "detail": "Webhook push belum diaktifkan untuk ekspeditur ini."},
            status=403,
        )

    token_masuk = _ambil_token_webhook_request(request)
    if not token_masuk or not constant_time_compare(token_masuk, rahasia):
        return JsonResponse({"ok": False, "detail": "Token autentikasi webhook tidak valid."}, status=401)

    try:
        payload = _urai_muatan_webhook_gps(request)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return JsonResponse({"ok": False, "detail": "Payload wajib berupa JSON atau parameter koordinat GPS yang valid."}, status=400)

    sekarang = timezone.now()
    daftar_bacaan = urai_daftar_posisi_gps(payload, sekarang=sekarang)
    ringkasan = proses_bacaan_gps_eksternal(ekspeditur, daftar_bacaan, sekarang=sekarang)
    status_teks = (
        f"Webhook · {ringkasan['terbaca_api']} unit diterima, "
        f"{ringkasan['unit_cocok']} cocok, {ringkasan['titik_disimpan']} titik disimpan."
    )
    Ekspeditur.objects.filter(pk=ekspeditur.pk).update(
        gps_sinkron_terakhir=sekarang,
        gps_status_terakhir=status_teks[:255],
    )
    return JsonResponse({"ok": True, **ringkasan})


@never_cache
@login_required
@require_http_methods(["GET", "HEAD", "POST"])
def profil(request):
    data = request.POST if request.method == "POST" else None
    form = ProfilForm(data, instance=request.user)
    if request.method == "POST" and form.is_valid():
        if form.has_changed():
            akun = form.save(commit=False)
            akun.save(update_fields=form.changed_data)
        messages.success(request, "Profil berhasil disimpan.")
        return redirect("monitoring:profil")
    return render(request, "monitoring/profil.html", {
        "form": form, "google_tersedia": google_web_tersedia(),
    })


class GantiSandi(SuccessMessageMixin, PasswordChangeView):
    template_name = "monitoring/sandi.html"
    success_url = reverse_lazy("monitoring:profil")
    success_message = "Kata sandi berhasil diperbarui."


def _konteks_dashboard_operasional(request):
    cakupan = _cakupan_dashboard(request.user)
    sekarang = timezone.now()
    hari_ini = timezone.localdate(sekarang)
    tanggal = tanggal_laporan(request.GET.get("tanggal", ""), hari_ini)
    if tanggal.year < 1970:
        tanggal = hari_ini

    opsi = []
    if cakupan is None:
        opsi = list(Ekspeditur.objects.order_by("nama_singkat", "pk").only("kode", "nama_singkat"))
        kode = request.GET.get("ekspeditur")
        pilihan = next((item for item in opsi if item.kode == kode), None)
    else:
        pilihan = cakupan

    status = request.GET.get("status", "")
    if status not in STATUS_UNIT:
        status = ""
    data = data_dashboard_operasional(tanggal, sekarang, pilihan)
    parameter = {"tanggal": tanggal.isoformat()}
    if cakupan is None and pilihan is not None:
        parameter["ekspeditur"] = pilihan.kode

    untuk_unit = [baris for baris in data["unit"] if not status or baris["status"] == status]
    return {
        "menu": "dashboard", "ekspeditur": cakupan, "pilihan": pilihan,
        "opsi": opsi, "tanggal": tanggal, "data": data, "status": status,
        "parameter": parameter, "untuk_unit": untuk_unit,
    }


@never_cache
@login_required
@require_http_methods(["GET", "HEAD"])
def dashboard_operasional(request):
    konteks = _konteks_dashboard_operasional(request)
    data = konteks["data"]
    parameter = konteks["parameter"]
    for baris in data["aktivitas"]:
        baris["url"] = reverse("monitoring:dashboard", query={**parameter, "status": baris["kode"]})
    for baris in data["vendor"]:
        baris["url"] = reverse("monitoring:laporan_armada", query={
            "tanggal": parameter["tanggal"], "ekspeditur": baris["kode"],
        })

    status = konteks["status"]
    kueri_tabel = {**parameter, "status": status} if status else parameter
    halaman = Paginator(konteks["untuk_unit"], 20).get_page(request.GET.get("halaman"))
    for arah, ada, nomor in (
        ("url_sebelum", halaman.has_previous(), halaman.previous_page_number),
        ("url_berikut", halaman.has_next(), halaman.next_page_number),
    ):
        konteks[arah] = reverse("monitoring:dashboard", query={
            **kueri_tabel, "halaman": nomor(),
        }) if ada else ""
    konteks.update(
        halaman=halaman, label_status=STATUS_UNIT.get(status, ""),
        url_semua=reverse("monitoring:dashboard", query=parameter),
        url_ekspor=reverse("monitoring:ekspor_dashboard", query=kueri_tabel),
        url_laporan=reverse("monitoring:laporan_armada", query=parameter),
        url_selesai=reverse("monitoring:dashboard", query={**parameter, "status": "selesai"}),
    )
    return render(request, "monitoring/dashboard_operasional.html", konteks)


@never_cache
@login_required
@require_http_methods(["GET", "HEAD"])
def ekspor_dashboard_operasional(request):
    konteks = _konteks_dashboard_operasional(request)
    data = konteks["data"]
    tanggal = konteks["tanggal"]
    status = konteks["status"]
    acuan = "24.00" if data["historis"] else timezone.localtime(data["acuan"]).strftime("%H.%M")
    lingkup = konteks["pilihan"].nama_singkat if konteks["pilihan"] else "Semua ekspeditur"
    subjudul = f"{tanggal.isoformat()} · {lingkup} · Acuan {acuan} WITA"
    isi = bangun_berkas_xlsx([
        {
            "nama": "Status Armada", "judul": "Status dan Durasi Armada", "subjudul": subjudul,
            "header": ["Status", "Jumlah unit pada acuan", "Durasi (menit)"],
            "baris": [
                [item["label"], item["jumlah"], round(item["detik"] / 60, 2)]
                for item in data["aktivitas"]
            ] + [["Sesi selesai", data["selesai"], None]],
        },
        {
            "nama": "Aktivitas Unit", "judul": "Aktivitas per Nomor Lambung",
            "subjudul": f"{subjudul} · {STATUS_UNIT[status]}" if status else subjudul,
            "header": ["Nomor lambung", "Ekspeditur", "Pengemudi", "Sumber GPS", "Status pada acuan",
                       "GPS terakhir (WITA)", "Ritase", *[f"{label} (menit)" for label in STATUS_AKTIVITAS.values()]],
            "baris": [
                [item["nomor"], item["ekspeditur"], item["pengemudi"], item["sumber"],
                 item["status_label"],
                 timezone.localtime(item["waktu_gps"]).strftime("%d/%m/%Y %H:%M:%S") if item["waktu_gps"] else None,
                 item["ritase"], *[round(item["durasi"][kode] / 60, 2) for kode in STATUS_AKTIVITAS]]
                for item in konteks["untuk_unit"]
            ],
        },
        {
            "nama": "Ritase", "judul": "Ritase dan Tonase", "subjudul": subjudul,
            "header": ["Ekspeditur", "Unit", "Sesi aktif", "Ritase tercatat", "Estimasi tonase (ton)",
                       "Rata-rata siklus lengkap (menit)"],
            "baris": [
                [item["nama"], item["unit"], item["aktif"], item["ritase"],
                 float(item["tonase"]) if item["tonase"] is not None else None,
                 round(item["detik_siklus"] / item["siklus"] / 60, 2) if item["siklus"] else None]
                for item in data["vendor"]
            ],
        },
    ])
    return respons_unduh_excel(isi, f"Dashboard-Operasional-Tonasa-{tanggal.isoformat()}.xlsx")


def _payload_monitoring(ekspeditur):
    peta = data_monitoring_armada(ekspeditur)
    peta["urlArmada"] = reverse("monitoring:monitoring_armada")
    peta["urlStreamArmada"] = reverse("monitoring:monitoring_armada_stream")
    peta["urlJejakDasar"] = reverse("monitoring:monitoring_armada") + "jejak/"
    peta["urlCuaca"] = reverse("monitoring:cuaca_operasional")
    peta["intervalPollingDetik"] = 15
    return peta


@never_cache
@login_required
def monitoring(request):
    ekspeditur = _cakupan_dashboard(request.user)
    peta = _payload_monitoring(ekspeditur)
    nomor = request.GET.get("unit", "")
    peta["nomorDipilih"] = next((unit["nomor"] for unit in peta["truk"] if unit["nomor"] == nomor), None)
    return render(
        request,
        "monitoring/monitoring.html",
        {"menu": "monitoring", "ekspeditur": ekspeditur, "peta": peta},
    )


@never_cache
@login_required
@require_http_methods(["GET", "HEAD"])
def monitoring_armada(request):
    ekspeditur = _cakupan_dashboard(request.user)
    return JsonResponse(_payload_monitoring(ekspeditur))


@never_cache
@login_required
@require_http_methods(["GET", "HEAD"])
def jejak_truk_aktif(request, nomor):
    ekspeditur = _cakupan_dashboard(request.user)
    nomor_bersih = nomor.strip()[:40]
    return JsonResponse(
        {"nomor": nomor_bersih, "titik": jejak_singkat_truk_aktif(nomor_bersih, ekspeditur)}
    )


@never_cache
@login_required
@require_http_methods(["GET"])
def monitoring_armada_stream(request):
    ekspeditur = _cakupan_dashboard(request.user)
    sekali = request.GET.get("sekali") == "1"

    def aliran():
        yield "retry: 1000\n\n"
        muatan_awal = json.dumps(data_monitoring_armada(ekspeditur, sertakan_geometri=False))
        yield f"event: armada\ndata: {muatan_awal}\n\n"
        if sekali:
            return

        sidik_terakhir = sidik_jari_monitoring_armada(ekspeditur)
        versi_terakhir = ambil_versi_stream_armada()
        batas_waktu = time.monotonic() + 25.0
        detak_terakhir = time.monotonic()

        while True:
            sisa = batas_waktu - time.monotonic()
            if sisa <= 0:
                break
            versi_terakhir = tunggu_perubahan_armada(
                versi_terakhir, timeout_detik=min(2.0, sisa)
            )
            sidik_kini = sidik_jari_monitoring_armada(ekspeditur)
            if sidik_kini != sidik_terakhir:
                sidik_terakhir = sidik_kini
                muatan = json.dumps(
                    data_monitoring_armada(ekspeditur, sertakan_geometri=False)
                )
                yield f"event: armada\ndata: {muatan}\n\n"
                detak_terakhir = time.monotonic()
            elif time.monotonic() - detak_terakhir >= 12.0:
                yield ": keepalive\n\n"
                detak_terakhir = time.monotonic()

    respons = StreamingHttpResponse(
        aliran(), content_type="text/event-stream; charset=utf-8"
    )
    respons["Cache-Control"] = "no-cache, no-store, must-revalidate"
    respons["X-Accel-Buffering"] = "no"
    return respons


@never_cache
@login_required
@require_http_methods(["GET", "HEAD"])
def cuaca_operasional(request):
    _cakupan_dashboard(request.user)
    return JsonResponse(ambil_cuaca_koridor_tonasa())


@never_cache
@login_required
@require_http_methods(["GET", "HEAD"])
def pemberitahuan(request):
    _cakupan_dashboard(request.user)
    return JsonResponse({"item": ambil_pemberitahuan(request.user)})


def _persentase(nilai, dasar):
    return round(nilai * 100 / dasar) if dasar else 0


@never_cache
@login_required
def laporan(request):
    ekspeditur = _cakupan_dashboard(request.user)
    riwayat = riwayat_armada(request.GET.get("tanggal", ""), ekspeditur)
    baris = ringkasan_grafik_laporan(riwayat, ekspeditur)
    ada_ritase_sistem = any(item["ritase_sistem"] is not None for item in baris)

    total = {
        kolom: sum(item[kolom] for item in baris)
        for kolom in ("ready", "operasi", "ritase", "volume")
    }
    total["ritase_sistem"] = (
        sum(item["ritase_sistem"] or 0 for item in baris) if ada_ritase_sistem else None
    )
    total["utilisasi"] = _persentase(total["operasi"], total["ready"])
    total["rata_ritase"] = total["ritase"] / total["operasi"] if total["operasi"] else None
    tren_raw = tren_produksi_7_hari(riwayat["dipilih"], ekspeditur)
    tren_mingguan = grafik_tren_7_hari(tren_raw) if tren_raw["ada_data"] else None
    return render(
        request,
        "monitoring/laporan.html",
        {
            "menu": "laporan",
            "ekspeditur": ekspeditur,
            "ada_ritase_sistem": ada_ritase_sistem,
            "baris": baris,
            "total": total,
            "grafik": grafik_armada(baris, total),
            "tren_mingguan": tren_mingguan,
            "riwayat": riwayat,
        },
    )


@never_cache
@login_required
@require_http_methods(["GET", "HEAD"])
def laporan_armada(request):
    ekspeditur = _cakupan_dashboard(request.user)
    hari_ini = timezone.localdate()
    tanggal = tanggal_laporan(request.GET.get("tanggal", ""), hari_ini)
    cari = request.GET.get("q", "").strip()[:120]
    tab_ekspeditur = []
    filter_ekspeditur = ""
    nama_ekspeditur = {}
    if ekspeditur is None:
        nama_ekspeditur = dict(
            Ekspeditur.objects.filter(aktif=True).values_list("kode", "nama_singkat")
        )
        kode_diminta = request.GET.get("ekspeditur", "")
        if kode_diminta in nama_ekspeditur:
            filter_ekspeditur = kode_diminta

        query = {"tanggal": tanggal.isoformat()}
        if cari:
            query["q"] = cari
        opsi = [("", "Semua"), *sorted(nama_ekspeditur.items(), key=lambda item: item[1].casefold())]
        tab_ekspeditur = [
            {
                "label": label,
                "aktif": kode == filter_ekspeditur,
                "url": reverse(
                    "monitoring:laporan_armada", query={**query, "ekspeditur": kode} if kode else query
                ),
            }
            for kode, label in opsi
        ]

    kode_ekspeditur = ekspeditur.kode if ekspeditur is not None else filter_ekspeditur or None
    sesi_nyata = sesi_shift_harian(tanggal, kode_ekspeditur, cari, nama_ekspeditur)
    kartu_armada = kartu_sesi_armada_harian(
        tanggal,
        hari_ini,
        kode_ekspeditur,
        cari,
        nama_ekspeditur,
        sesi_selesai=sesi_nyata,
    )
    url_monitoring = reverse("monitoring:monitoring")
    for item in kartu_armada:
        if item["aktif"]:
            item["detail_aktif_json"] = json.dumps(
                {
                    "nomor": item["nomor"],
                    "pengemudi": item["pengemudi"],
                    "ekspeditur": item.get("ekspeditur_lengkap") or item["ekspeditur"],
                    "mulai": item["mulai"].strftime("%d %b %Y, %H:%M WITA"),
                    "durasi": item["durasi"],
                    "ritase": item["ritase"],
                    "muatan": item["estimasi_muatan"],
                    "p2h": bool(item.get("p2h_layak")),
                    "urlMonitoring": url_monitoring,
                },
                ensure_ascii=False,
            )

    kalender = kalender_sesi_bulanan(tanggal, hari_ini, kode_ekspeditur)

    def _url_tanggal_laporan(tgl_target):
        q_tgl = {"tanggal": tgl_target.isoformat()}
        if ekspeditur is None and filter_ekspeditur:
            q_tgl["ekspeditur"] = filter_ekspeditur
        if cari:
            q_tgl["q"] = cari
        return reverse("monitoring:laporan_armada", query=q_tgl)

    for baris_minggu in kalender["minggu"]:
        for sel in baris_minggu:
            if sel.get("dalam_bulan") and sel.get("bisa_diklik"):
                sel["url"] = _url_tanggal_laporan(sel["tanggal"])

    kalender["url_sebelum"] = _url_tanggal_laporan(kalender["tanggal_sebelum"])
    kalender["url_berikut"] = (
        _url_tanggal_laporan(kalender["tanggal_berikut"])
        if kalender["tanggal_berikut"] is not None
        else ""
    )
    kalender["url_hari_ini"] = _url_tanggal_laporan(hari_ini)

    jumlah_aktif = sum(1 for item in kartu_armada if item["aktif"])
    jumlah_selesai = len(sesi_nyata)

    analitik = analitik_cycle_time(tanggal, kode_ekspeditur, cari)
    query_ekspor = {"tanggal": tanggal.isoformat()}
    if ekspeditur is None and filter_ekspeditur:
        query_ekspor["ekspeditur"] = filter_ekspeditur
    if cari:
        query_ekspor["q"] = cari
    return render(
        request,
        "monitoring/laporan_armada.html",
        {
            "menu": "laporan_armada",
            "ekspeditur": ekspeditur,
            "hari_ini": hari_ini,
            "tanggal": tanggal,
            "cari": cari,
            "tab_ekspeditur": tab_ekspeditur,
            "filter_ekspeditur": filter_ekspeditur,
            "sesi": sesi_nyata,
            "kartu_armada": kartu_armada,
            "jumlah_aktif": jumlah_aktif,
            "jumlah_selesai": jumlah_selesai,
            "kalender": kalender,
            "analitik": analitik,
            "url_ekspor": reverse("monitoring:ekspor_laporan_armada", query=query_ekspor),
        },
    )


@never_cache
@login_required
@require_http_methods(["GET", "HEAD"])
def ekspor_laporan(request):
    ekspeditur = _cakupan_dashboard(request.user)
    riwayat = riwayat_armada(request.GET.get("tanggal", ""), ekspeditur)
    dipilih = riwayat["dipilih"]
    baris = ringkasan_grafik_laporan(riwayat, ekspeditur)
    kode_ekspeditur = ekspeditur.kode if ekspeditur is not None else None
    analitik = analitik_cycle_time(dipilih, kode_ekspeditur)

    cakupan_label = ekspeditur.nama if ekspeditur is not None else "Seluruh Ekspeditur"
    subjudul = f"Tanggal {dipilih.strftime('%d/%m/%Y')} WITA · {cakupan_label}"

    baris_sheet1 = []
    tersimpan_per_kode = riwayat["tersimpan_per_kode"]
    rekap_per_kode = riwayat["rekap_sistem"]["per_kode"]
    katalog = (
        [(ekspeditur.kode, ekspeditur.nama)]
        if ekspeditur is not None
        else [(v.kode, v.nama) for v in Ekspeditur.objects.filter(aktif=True).order_by("nama")]
    )
    for kode, nama in katalog:
        lap = tersimpan_per_kode.get(kode)
        sis = rekap_per_kode.get(kode, {})
        rit_gps = sis.get("ritase", 0)
        if lap is not None:
            ready = lap.ready
            operasi = lap.operasi
            target_op = lap.target_operasi
            util = round(operasi * 100 / ready, 1) if ready else 0.0
            rit_man = lap.ritase
            target_rit = lap.target_ritase
            selisih = rit_man - rit_gps
            vol = lap.volume
            target_vol = lap.target_volume
            rata = round(rit_man / operasi, 1) if operasi else 0.0
            status_lap = "Sudah lapor"
        else:
            ready = sis.get("armada_aktif", 0)
            operasi = target_op = rit_man = target_rit = vol = target_vol = 0
            util = rata = 0.0
            selisih = -rit_gps
            status_lap = "Belum lapor"
        baris_sheet1.append(
            [
                nama,
                status_lap,
                ready,
                operasi,
                target_op,
                util,
                rit_man,
                target_rit,
                rit_gps,
                selisih,
                vol,
                target_vol,
                rata,
            ]
        )

    tot_ready = sum(r[2] for r in baris_sheet1)
    tot_op = sum(r[3] for r in baris_sheet1)
    tot_top = sum(r[4] for r in baris_sheet1)
    tot_util = round(tot_op * 100 / tot_ready, 1) if tot_ready else 0.0
    tot_rman = sum(r[6] for r in baris_sheet1)
    tot_trit = sum(r[7] for r in baris_sheet1)
    tot_rgps = sum(r[8] for r in baris_sheet1)
    tot_sel = tot_rman - tot_rgps
    tot_vol = sum(r[10] for r in baris_sheet1)
    tot_tvol = sum(r[11] for r in baris_sheet1)
    tot_rata = round(tot_rman / tot_op, 1) if tot_op else 0.0
    total_sheet1 = (
        ["Total Keseluruhan", "", tot_ready, tot_op, tot_top, tot_util, tot_rman, tot_trit, tot_rgps, tot_sel, tot_vol, tot_tvol, tot_rata]
        if len(baris_sheet1) > 1
        else None
    )

    baris_cycle = [
        [
            g["nama"],
            g["jumlah"],
            g["rata_muat"],
            g["rata_jalan"],
            g["rata_bongkar"],
            g["rata_siklus"],
        ]
        for g in analitik["rekap_vendor"]
    ]
    total_cycle = (
        [
            "Rata-Rata Armada",
            analitik["jumlah_ritase"],
            analitik["rata_muat_mnt"] or 0.0,
            analitik["rata_jalan_mnt"] or 0.0,
            analitik["rata_bongkar_mnt"] or 0.0,
            analitik["rata_siklus_mnt"] or 0.0,
        ]
        if analitik["jumlah_ritase"] > 0
        else None
    )

    isi = bangun_berkas_xlsx(
        [
            {
                "nama": "Rekap Harian",
                "judul": "Laporan Produksi & Realisasi Harian Armada Clinker — PT Semen Tonasa",
                "subjudul": subjudul,
                "header": [
                    "Ekspeditur",
                    "Status Laporan",
                    "Ready (unit)",
                    "Operasi (unit)",
                    "Target Operasi",
                    "Utilisasi (%)",
                    "Ritase Vendor (ret)",
                    "Target Ritase",
                    "Ritase GPS Sistem",
                    "Selisih Ritase",
                    "Volume (ton)",
                    "Target Volume (ton)",
                    "Rata-rata (ret/unit)",
                ],
                "baris": baris_sheet1,
                "total": total_sheet1,
            },
            {
                "nama": "Cycle Time",
                "judul": "Analitik Durasi Siklus Angkut (Cycle Time) — PT Semen Tonasa",
                "subjudul": subjudul,
                "header": [
                    "Ekspeditur",
                    "Ritase Sah (ret)",
                    "Rata-rata Muat (mnt)",
                    "Rata-rata Hauling (mnt)",
                    "Rata-rata Bongkar (mnt)",
                    "Total Siklus (mnt)",
                ],
                "baris": baris_cycle,
                "total": total_cycle,
            },
        ]
    )
    slug_vendor = ekspeditur.kode if ekspeditur is not None else "semua"
    return respons_unduh_excel(isi, f"Laporan-Harian-Tonasa-{slug_vendor}-{dipilih.isoformat()}.xlsx")


@never_cache
@login_required
@require_http_methods(["GET", "HEAD"])
def ekspor_laporan_armada(request):
    ekspeditur = _cakupan_dashboard(request.user)
    hari_ini = timezone.localdate()
    tanggal = tanggal_laporan(request.GET.get("tanggal", ""), hari_ini)
    cari = request.GET.get("q", "").strip()[:120]

    nama_ekspeditur = {}
    filter_ekspeditur = ""
    if ekspeditur is None:
        nama_ekspeditur = dict(
            Ekspeditur.objects.filter(aktif=True).values_list("kode", "nama_singkat")
        )
        kode_diminta = request.GET.get("ekspeditur", "")
        if kode_diminta in nama_ekspeditur:
            filter_ekspeditur = kode_diminta

    kode_ekspeditur = ekspeditur.kode if ekspeditur is not None else filter_ekspeditur or None
    daftar_sesi = sesi_shift_harian(tanggal, kode_ekspeditur, cari, nama_ekspeditur)
    analitik = analitik_cycle_time(tanggal, kode_ekspeditur, cari)

    cakupan_label = (
        ekspeditur.nama
        if ekspeditur is not None
        else (nama_ekspeditur.get(filter_ekspeditur) or "Seluruh Ekspeditur")
    )
    subjudul = f"Tanggal Mulai {tanggal.strftime('%d/%m/%Y')} WITA · {cakupan_label}"
    if cari:
        subjudul += f" · Pencarian: {cari}"

    baris_sesi = [
        [
            s["kode"],
            s["nomor"],
            s["pengemudi"],
            ekspeditur.nama_singkat if ekspeditur is not None else s.get("ekspeditur", ""),
            s["mulai"].strftime("%d/%m/%Y %H:%M"),
            s["selesai"].strftime("%d/%m/%Y %H:%M"),
            s["durasi"],
            s["ritase"],
            s["estimasi_muatan"],
            "Terverifikasi" if s.get("p2h_layak") else "Belum tercatat",
            "Perlu dicek" if s.get("perlu_dicek") else "Normal",
        ]
        for s in daftar_sesi
    ]
    total_sesi = (
        [
            "Total",
            f"{len(baris_sesi)} sesi",
            "",
            "",
            "",
            "",
            "",
            sum(s["ritase"] for s in daftar_sesi),
            sum(s["estimasi_muatan"] for s in daftar_sesi),
            "",
            "",
        ]
        if baris_sesi
        else None
    )

    baris_ritase = [
        [
            r["nomor"],
            r["pengemudi"],
            r["ekspeditur"],
            r["urutan"],
            r["masuk_muat"].strftime("%H:%M:%S"),
            r["keluar_muat"].strftime("%H:%M:%S"),
            r["muat_mnt"],
            r["masuk_bongkar"].strftime("%H:%M:%S"),
            r["keluar_bongkar"].strftime("%H:%M:%S"),
            r["jalan_mnt"],
            r["bongkar_mnt"],
            r["siklus_mnt"],
            r["ton"],
            "Perlu dicek" if r["perlu_dicek"] else "Lengkap",
        ]
        for r in analitik["rincian"]
    ]
    total_ritase = (
        [
            "Rata-Rata / Total",
            "",
            "",
            analitik["jumlah_ritase"],
            "",
            "",
            analitik["rata_muat_mnt"] or 0.0,
            "",
            "",
            analitik["rata_jalan_mnt"] or 0.0,
            analitik["rata_bongkar_mnt"] or 0.0,
            analitik["rata_siklus_mnt"] or 0.0,
            round(sum(r["ton"] for r in analitik["rincian"]), 1),
            "",
        ]
        if baris_ritase
        else None
    )

    isi = bangun_berkas_xlsx(
        [
            {
                "nama": "Sesi Armada",
                "judul": "Laporan Sesi Shift Armada Clinker — PT Semen Tonasa",
                "subjudul": subjudul,
                "header": [
                    "Kode Sesi",
                    "Nomor Lambung",
                    "Pengemudi",
                    "Ekspeditur",
                    "Mulai (WITA)",
                    "Selesai (WITA)",
                    "Durasi",
                    "Ritase (ret)",
                    "Estimasi Muatan (ton)",
                    "Pemeriksaan K3 (P2H)",
                    "Status Audit",
                ],
                "baris": baris_sesi,
                "total": total_sesi,
            },
            {
                "nama": "Rincian Ritase & Cycle Time",
                "judul": "Rincian Ritase & Durasi Cycle Time Armada — PT Semen Tonasa",
                "subjudul": subjudul,
                "header": [
                    "Nomor Lambung",
                    "Pengemudi",
                    "Ekspeditur",
                    "Ritase Ke-",
                    "Masuk Muat (WITA)",
                    "Keluar Muat (WITA)",
                    "Durasi Muat (mnt)",
                    "Masuk Bongkar (WITA)",
                    "Keluar Bongkar (WITA)",
                    "Waktu Hauling (mnt)",
                    "Durasi Bongkar (mnt)",
                    "Total Siklus (mnt)",
                    "Muatan (ton)",
                    "Kualitas Data",
                ],
                "baris": baris_ritase,
                "total": total_ritase,
            },
        ]
    )
    slug = ekspeditur.kode if ekspeditur is not None else (filter_ekspeditur or "semua")
    return respons_unduh_excel(isi, f"Laporan-Armada-Tonasa-{slug}-{tanggal.isoformat()}.xlsx")


@never_cache
@login_required
@require_http_methods(["GET", "HEAD"])
def detail_sesi_armada(request, kode):
    ekspeditur = _cakupan_dashboard(request.user)
    sesi_query = SesiShift.objects.filter(
        simulasi=False, selesai__isnull=False
    ).select_related("pengemudi", "ekspeditur", "truk")
    if ekspeditur is not None:
        sesi_query = sesi_query.filter(ekspeditur=ekspeditur)
    sesi = get_object_or_404(sesi_query, kode=kode)
    jejak = jejak_gps_sesi(sesi)
    jenis_kejadian = set(sesi.kejadian.values_list("jenis", flat=True))
    catatan_kendala = list(
        sesi.kejadian.filter(jenis__in=JENIS_KENDALA_LAPANGAN).order_by("waktu", "pk")
    )
    return render(
        request,
        "monitoring/partials/detail_sesi_armada.html",
        {
            "sesi": sesi,
            "ringkasan": ringkasan_sesi_shift(sesi),
            "jejak": jejak,
            "ritase": sesi.daftar_ritase.all(),
            "catatan_kendala": catatan_kendala,
            "p2h_layak": "pre_trip_ok" in jenis_kejadian,
            "ada_lokasi_palsu": "mock_location" in jenis_kejadian,
            "ada_opsi_pengembang": "dev_options_on" in jenis_kejadian,
        },
    )


@never_cache
@login_required
@require_http_methods(["GET", "HEAD", "POST"])
def buat_laporan(request):
    ekspeditur = _cakupan_dashboard(request.user)
    if ekspeditur is None:
        raise PermissionDenied("Pembuatan laporan tersedia untuk akun Vendor.")

    hari_ini = timezone.localdate()
    dipilih = tanggal_laporan(request.GET.get("tanggal", ""), hari_ini)
    tersimpan = LaporanHarianEkspeditur.objects.filter(
        ekspeditur=ekspeditur, tanggal=dipilih
    ).first()

    awal = {"tanggal": dipilih}
    if tersimpan is not None:
        for kolom in (
            "ready",
            "volume",
            "operasi",
            "ritase",
            "target_volume",
            "target_operasi",
            "target_ritase",
        ):
            awal[kolom] = getattr(tersimpan, kolom)

    data = request.POST if request.method == "POST" else None
    form = BuatLaporanForm(data, initial=awal)
    if request.method == "POST" and form.is_valid():
        isian = form.cleaned_data
        tanggal_simpan = isian["tanggal"]
        nilai = {kolom: isian[kolom] for kolom in isian if kolom != "tanggal"}
        nilai["diinput_oleh"] = request.user
        with transaction.atomic():
            LaporanHarianEkspeditur.objects.update_or_create(
                ekspeditur=ekspeditur,
                tanggal=tanggal_simpan,
                defaults=nilai,
            )
        messages.success(
            request,
            f"Laporan harian {tanggal_simpan.strftime('%d/%m/%Y')} berhasil disimpan.",
        )
        return redirect(
            reverse("monitoring:laporan", query={"tanggal": tanggal_simpan.isoformat()})
        )

    tanggal_acuan = (
        form.cleaned_data["tanggal"]
        if request.method == "POST" and "tanggal" in getattr(form, "cleaned_data", {})
        else dipilih
    )
    sistem = rekap_sistem_harian(tanggal_acuan, ekspeditur)["per_kode"].get(
        ekspeditur.kode,
        {"armada_aktif": 0, "operasi": 0, "sesi": 0, "ritase": 0, "volume_estimasi": 0},
    )
    return render(
        request,
        "monitoring/buat_laporan.html",
        {
            "menu": "buat_laporan",
            "ekspeditur": ekspeditur,
            "dipilih": tanggal_acuan,
            "hari_ini": hari_ini,
            "tersimpan": tersimpan,
            "sistem": sistem,
            "form": form,
            "metrik": (
                ("Volume pengiriman", "ton", form["volume"], form["target_volume"]),
                ("Armada operasi", "unit", form["operasi"], form["target_operasi"]),
                ("Jumlah ritase", "ret", form["ritase"], form["target_ritase"]),
            ),
        },
    )
