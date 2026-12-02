import json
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
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .akun import ekspeditur_akun
from .akun_sopir import simpan_akun_dan_penugasan_sopir
from .google_auth import google_web_tersedia

from .forms import BuatLaporanForm, PengemudiVendorForm, ProfilForm, TrukVendorForm
from .grafik_laporan import grafik_armada
from .models import Ekspeditur, LaporanHarianEkspeditur, PenugasanTruk, Pengemudi, SesiShift, Truk
from .pemberitahuan import ambil_pemberitahuan
from .riwayat_laporan import (
    rekap_sistem_harian,
    ringkasan_grafik_laporan,
    riwayat_armada,
    tanggal_laporan,
)
from .telemetri import (
    ambil_versi_stream_armada,
    data_monitoring_armada,
    jejak_gps_sesi,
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
        data = Pengemudi.objects.filter(
            Q(nama__icontains=cari) | Q(nomor_hp__icontains=cari) | Q(email__icontains=cari),
            ekspeditur=ekspeditur,
        ).order_by("nama", "pk").prefetch_related(
            Prefetch("penugasan_truk", queryset=penugasan, to_attr="penugasan_aktif")
        )
    else:
        data = Truk.objects.filter(
            Q(nomor__icontains=cari) | Q(plat__icontains=cari), ekspeditur=ekspeditur,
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


def _payload_monitoring(ekspeditur):
    peta = data_monitoring_armada(ekspeditur)
    peta["urlArmada"] = reverse("monitoring:monitoring_armada")
    peta["urlStreamArmada"] = reverse("monitoring:monitoring_armada_stream")
    peta["intervalPollingDetik"] = 15
    return peta


@never_cache
@login_required
def monitoring(request):
    ekspeditur = _cakupan_dashboard(request.user)
    peta = _payload_monitoring(ekspeditur)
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
        },
    )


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
    return render(
        request,
        "monitoring/partials/detail_sesi_armada.html",
        {
            "sesi": sesi,
            "ringkasan": ringkasan_sesi_shift(sesi),
            "jejak": jejak,
            "ritase": sesi.daftar_ritase.all(),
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
