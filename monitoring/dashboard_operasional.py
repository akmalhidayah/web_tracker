from collections import Counter
from datetime import datetime, time, timedelta
from decimal import Decimal
from itertools import groupby

from django.conf import settings
from django.db.models import OuterRef, Q, Subquery
from django.urls import reverse
from django.utils import timezone

from .ekspor_excel import JENIS_KENDALA_LAPANGAN
from .models import KejadianPerangkat, RitasePerjalanan, SesiShift, TitikGps


BATAS_GPS_TERLAMBAT = timedelta(minutes=10)
AMBANG_JALAN_MPS = 0.8
STATUS_AKTIVITAS = {
    "jalan": "Jalan",
    "idle": "Idle",
    "parkir": "Parkir",
    "diam": "Diam · kontak tidak diketahui",
    "terlambat": "Data terlambat",
    "tanpa_posisi": "Belum ada posisi",
    "gps_meragukan": "Data GPS meragukan",
}
STATUS_UNIT = {**STATUS_AKTIVITAS, "selesai": "Sesi selesai"}
PRIORITAS_STATUS = {
    kode: urutan for urutan, kode in enumerate(
        ("terlambat", "gps_meragukan", "tanpa_posisi", "idle", "diam", "parkir", "jalan", "selesai")
    )
}


def format_durasi(detik):
    if detik is None:
        return "—"
    detik = max(0, int(detik))
    hari, sisa = divmod(detik, 86400)
    jam, sisa = divmod(sisa, 3600)
    menit, sisa = divmod(sisa, 60)
    if hari:
        return f"{hari} hri {jam} j {menit} mnt"
    if jam:
        return f"{jam} j {menit} mnt"
    if menit:
        return f"{menit} mnt"
    return f"{sisa} dtk"


def _status_titik(titik):
    _, kecepatan, kontak, kualitas_buruk = titik
    if kualitas_buruk:
        return "gps_meragukan"
    if kecepatan >= AMBANG_JALAN_MPS:
        return "jalan"
    if kontak is True:
        return "idle"
    if kontak is False:
        return "parkir"
    return "diam"


def _rekap_sesi(sesi, dari, sampai, titik_sebelum, titik_harian):
    """Alokasikan waktu antarfix sampai batas kesegaran GPS pada sesi ini."""
    durasi = Counter()
    kursor = dari
    terakhir = titik_sebelum

    def catat_interval(akhir):
        acuan_gps = terakhir[0] if terakhir else sesi.mulai
        segar_sampai = min(akhir, max(kursor, acuan_gps + BATAS_GPS_TERLAMBAT))
        if segar_sampai > kursor:
            status = _status_titik(terakhir) if terakhir else "tanpa_posisi"
            durasi[status] += (segar_sampai - kursor).total_seconds()
        if akhir > segar_sampai:
            durasi["terlambat"] += (akhir - segar_sampai).total_seconds()

    for _, *titik in titik_harian:
        waktu = titik[0]
        if waktu < dari:
            continue
        if waktu >= sampai:
            break
        catat_interval(waktu)
        terakhir = titik
        kursor = waktu
    catat_interval(sampai)

    acuan_gps = terakhir[0] if terakhir else sesi.mulai
    if sampai - acuan_gps > BATAS_GPS_TERLAMBAT:
        status = "terlambat"
    else:
        status = _status_titik(terakhir) if terakhir else "tanpa_posisi"
    return durasi, status, terakhir[0] if terakhir else None


def _data_aktivitas(sesi_qs, awal, acuan, sekarang):
    titik_awal = (
        TitikGps.objects.filter(sesi_id=OuterRef("pk"), waktu_gps__lt=awal)
        .order_by("-waktu_gps", "-seq")
        .values("pk")[:1]
    )
    sesi_harian = list(
        sesi_qs.filter(mulai__lt=acuan)
        .filter(Q(selesai__gt=awal) | Q(selesai__isnull=True))
        .select_related("truk", "pengemudi", "ekspeditur")
        .annotate(titik_awal=Subquery(titik_awal))
        .order_by("pk")
    )
    kolom_titik = ("waktu_gps", "kecepatan", "kontak_mesin", "kualitas_buruk")
    jangkar = {
        pk: data
        for pk, *data in TitikGps.objects.filter(
            pk__in=[sesi.titik_awal for sesi in sesi_harian if sesi.titik_awal is not None]
        ).values_list("pk", *kolom_titik)
    }
    titik_harian = (
        TitikGps.objects.filter(
            sesi_id__in=[sesi.pk for sesi in sesi_harian],
            waktu_gps__gte=awal,
            waktu_gps__lt=acuan,
        )
        .order_by("sesi_id", "waktu_gps", "seq")
        .values_list("sesi_id", *kolom_titik)
        .iterator(chunk_size=4096)
    )
    kelompok = groupby(titik_harian, key=lambda titik: titik[0])
    id_kelompok, titik_sesi = next(kelompok, (None, ()))
    unit = {}

    for sesi in sesi_harian:
        eksternal = sesi.kode.startswith("gps_")
        akhir_sesi = sesi.selesai
        if akhir_sesi is None and not eksternal:
            akhir_sesi = sesi.mulai + timedelta(hours=settings.BATAS_SESI_JAM)
        dari = max(awal, sesi.mulai)
        sampai = min(acuan, akhir_sesi) if akhir_sesi is not None else acuan
        if dari < sampai:
            durasi, status, terakhir = _rekap_sesi(
                sesi, dari, sampai, jangkar.get(sesi.titik_awal),
                titik_sesi if sesi.pk == id_kelompok else (),
            )
            aktif = akhir_sesi is None or akhir_sesi >= acuan
            masih_aktif = akhir_sesi is None or akhir_sesi > sekarang
            url = (
                reverse("monitoring:monitoring", query={"unit": sesi.truk.nomor})
                if masih_aktif
                else reverse("monitoring:laporan_armada", query={
                    "tanggal": timezone.localdate(sesi.mulai).isoformat(),
                    "ekspeditur": sesi.ekspeditur.kode, "q": sesi.truk.nomor,
                })
            )
            kunci = (sesi.ekspeditur_id, sesi.truk_id)
            baris = unit.setdefault(kunci, {"durasi": Counter()})
            baris["durasi"].update(durasi)
            if "mulai" not in baris or sesi.mulai >= baris["mulai"]:
                baris.update(
                    sesi_id=sesi.pk, mulai=sesi.mulai, nomor=sesi.truk.nomor, aktif=aktif,
                    pengemudi=sesi.pengemudi.nama, ekspeditur=sesi.ekspeditur.nama_singkat,
                    vendor_id=sesi.ekspeditur_id, truk_id=sesi.truk_id, vendor=sesi.ekspeditur, url=url,
                    status=status if aktif else "selesai", waktu_gps=terakhir,
                    usia_gps=format_durasi((acuan - terakhir).total_seconds()) if terakhir else None,
                    sumber="GPS eksternal" if eksternal else "Aplikasi sopir",
                )
        if sesi.pk == id_kelompok:
            id_kelompok, titik_sesi = next(kelompok, (None, ()))

    baris_unit = sorted(unit.values(), key=lambda baris: (PRIORITAS_STATUS[baris["status"]], baris["nomor"]))
    for baris in baris_unit:
        baris["status_label"] = STATUS_UNIT[baris["status"]]
        baris["durasi_tampil"] = [format_durasi(baris["durasi"][kode]) for kode in STATUS_AKTIVITAS]
    return baris_unit


def _perhatian(unit, acuan):
    sesi_aktif = {baris["sesi_id"]: baris for baris in unit if baris["aktif"]}
    terbaru = {}
    for kejadian in KejadianPerangkat.objects.filter(
        sesi_id__in=sesi_aktif, waktu__lt=acuan, jenis__in=JENIS_KENDALA_LAPANGAN,
    ).order_by("sesi_id", "-waktu", "-pk"):
        terbaru.setdefault(kejadian.sesi_id, kejadian)
    daftar = []
    for baris in sesi_aktif.values():
        kejadian = terbaru.get(baris["sesi_id"])
        ada_kendala = kejadian is not None and kejadian.jenis != KejadianPerangkat.Jenis.KENDALA_SELESAI
        if baris["status"] in {"terlambat", "gps_meragukan"} or ada_kendala:
            daftar.append({
                **baris,
                "kendala": kejadian.get_jenis_display() if ada_kendala else "",
                "waktu_kendala": kejadian.waktu if ada_kendala else None,
            })
    return daftar


def _baris_vendor(ekspeditur):
    return {
        "nama": ekspeditur.nama_singkat, "kode": ekspeditur.kode, "warna": ekspeditur.warna,
        "unit": 0, "aktif": 0, "ritase": 0, "tonase": None, "siklus": 0,
        "detik_siklus": 0, "durasi": Counter(),
    }


def data_dashboard_operasional(tanggal, sekarang, ekspeditur=None):
    awal = timezone.make_aware(datetime.combine(tanggal, time.min))
    acuan = min(sekarang, awal + timedelta(days=1))
    hari_ini = timezone.localdate(sekarang)
    sesi_qs = SesiShift.objects.filter(simulasi=False)
    if ekspeditur is not None:
        sesi_qs = sesi_qs.filter(ekspeditur=ekspeditur)

    unit = _data_aktivitas(sesi_qs, awal, acuan, sekarang)
    status = Counter(baris["status"] for baris in unit)
    durasi = Counter()
    vendor = {}
    for baris in unit:
        rincian = vendor.setdefault(baris["vendor_id"], _baris_vendor(baris["vendor"]))
        rincian["unit"] += 1
        rincian["aktif"] += int(baris["aktif"])
        rincian["durasi"].update(baris["durasi"])
        durasi.update(baris["durasi"])

    per_jam = [0] * 24
    jumlah_ritase = 0
    ritase_per_unit = Counter()
    tonase = None
    ritase_tanpa_ton = 0
    ritase = (
        RitasePerjalanan.objects.filter(
            sesi__in=sesi_qs, keluar_bongkar__gte=awal, keluar_bongkar__lt=acuan,
        )
        .select_related("sesi__ekspeditur")
        .order_by()
        .iterator(chunk_size=1000)
    )
    for item in ritase:
        jumlah_ritase += 1
        ritase_per_unit[item.sesi.ekspeditur_id, item.truk_id] += 1
        per_jam[timezone.localtime(item.keluar_bongkar).hour] += 1
        rincian = vendor.setdefault(item.sesi.ekspeditur_id, _baris_vendor(item.sesi.ekspeditur))
        rincian["ritase"] += 1
        if item.ton_estimasi is None:
            ritase_tanpa_ton += 1
        else:
            tonase = (tonase or Decimal("0")) + item.ton_estimasi
            rincian["tonase"] = (rincian["tonase"] or Decimal("0")) + item.ton_estimasi
        siklus = (item.keluar_bongkar - item.masuk_muat).total_seconds()
        if not item.data_tidak_lengkap and siklus > 0:
            rincian["siklus"] += 1
            rincian["detik_siklus"] += siklus

    for baris in unit:
        baris["ritase"] = ritase_per_unit[baris["vendor_id"], baris["truk_id"]]

    daftar_vendor = sorted(vendor.values(), key=lambda baris: (-baris["ritase"], baris["nama"].casefold()))
    for baris in daftar_vendor:
        baris["rata_siklus"] = format_durasi(
            baris["detik_siklus"] / baris["siklus"] if baris["siklus"] else None
        )

    total_durasi = sum(durasi.values())
    aktivitas = [
        {
            "kode": kode, "label": label, "jumlah": status[kode],
            "durasi": format_durasi(durasi[kode]), "detik": durasi[kode],
            "persen": durasi[kode] * 100 / total_durasi if total_durasi else 0,
        }
        for kode, label in STATUS_AKTIVITAS.items()
    ]
    puncak = max(per_jam)
    perhatian = _perhatian(unit, acuan)
    return {
        "acuan": acuan,
        "hari_ini": hari_ini,
        "historis": tanggal != hari_ini,
        "jumlah_unit": len(unit),
        "aktif": sum(baris["aktif"] for baris in unit),
        "ritase": jumlah_ritase,
        "ritase_tanpa_ton": ritase_tanpa_ton,
        "tonase": tonase,
        "terlambat": status["terlambat"],
        "selesai": status["selesai"],
        "puncak": puncak,
        "per_jam": [
            {"jam": f"{jam:02d}", "nilai": nilai, "persen": nilai * 100 / puncak if puncak else 0}
            for jam, nilai in enumerate(per_jam)
        ],
        "aktivitas": aktivitas,
        "durasi": format_durasi(total_durasi),
        "detik_durasi": total_durasi,
        "vendor": daftar_vendor,
        "unit": unit,
        "perhatian": perhatian[:6],
        "jumlah_perhatian": len(perhatian),
    }
