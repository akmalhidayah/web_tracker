from datetime import date, datetime, time, timedelta

from django.db.models import Count
from django.utils import timezone

from .models import Ekspeditur, LaporanHarianEkspeditur, SesiShift, Truk
from .telemetri import tutup_sesi_kedaluwarsa


def _rasio(nilai, pembagi):
    return nilai / pembagi if pembagi else None


def _baris(nama, realisasi, target, *, ritase_sistem=None):
    volume, operasi, ritase = realisasi
    selisih_ritase = (ritase - ritase_sistem) if ritase_sistem is not None else None
    return {
        "nama": nama,
        "metrik": [
            {
                "nilai": nilai,
                "target": batas,
                "capaian": round(nilai * 100 / batas) if batas else None,
            }
            for nilai, batas in zip(realisasi, target)
        ],
        "ritase_sistem": ritase_sistem,
        "selisih_ritase": selisih_ritase,
        "rata_ritase": _rasio(ritase, operasi),
        "muatan": _rasio(volume, ritase),
    }


def tanggal_laporan(nilai, hari_ini):
    try:
        return min(date.fromisoformat(nilai), hari_ini)
    except ValueError:
        return hari_ini


def rekap_sistem_harian(tanggal, ekspeditur=None):
    tutup_sesi_kedaluwarsa()
    zona = timezone.get_current_timezone()
    awal = datetime.combine(tanggal, time.min, tzinfo=zona)
    akhir = awal + timedelta(days=1)

    truk_qs = Truk.objects.filter(aktif=True, ekspeditur__aktif=True)
    sesi_qs = SesiShift.objects.filter(
        simulasi=False, mulai__gte=awal, mulai__lt=akhir
    ).select_related("truk", "ekspeditur")
    if ekspeditur is not None:
        truk_qs = truk_qs.filter(ekspeditur=ekspeditur)
        sesi_qs = sesi_qs.filter(ekspeditur=ekspeditur)

    armada_per_kode = {
        baris["ekspeditur__kode"]: baris["jumlah"]
        for baris in truk_qs.values("ekspeditur__kode").annotate(jumlah=Count("id"))
    }

    per_kode = {}
    for kode, jumlah in armada_per_kode.items():
        per_kode[kode] = {
            "armada_aktif": jumlah,
            "operasi": 0,
            "sesi": 0,
            "ritase": 0,
            "volume_estimasi": 0,
            "_truk_unik": set(),
        }

    for sesi in sesi_qs:
        kode = sesi.ekspeditur.kode
        entri = per_kode.setdefault(
            kode,
            {
                "armada_aktif": armada_per_kode.get(kode, 0),
                "operasi": 0,
                "sesi": 0,
                "ritase": 0,
                "volume_estimasi": 0,
                "_truk_unik": set(),
            },
        )
        entri["sesi"] += 1
        entri["ritase"] += sesi.ritase
        kapasitas = float(sesi.truk.kapasitas) if sesi.truk.kapasitas is not None else 30.0
        entri["volume_estimasi"] += round(sesi.ritase * kapasitas)
        entri["_truk_unik"].add(sesi.truk_id)

    for entri in per_kode.values():
        entri["operasi"] = len(entri.pop("_truk_unik"))

    total = {
        "armada_aktif": sum(item["armada_aktif"] for item in per_kode.values()),
        "operasi": sum(item["operasi"] for item in per_kode.values()),
        "sesi": sum(item["sesi"] for item in per_kode.values()),
        "ritase": sum(item["ritase"] for item in per_kode.values()),
        "volume_estimasi": sum(item["volume_estimasi"] for item in per_kode.values()),
    }
    return {"per_kode": per_kode, "total": total}


def _katalog_ekspeditur(ekspeditur, tersimpan_per_kode):
    if ekspeditur is not None:
        return [(ekspeditur.kode, ekspeditur.nama, ekspeditur.nama_singkat)]

    peta = {}
    for vendor in Ekspeditur.objects.filter(aktif=True).order_by("nama"):
        peta[vendor.kode] = (vendor.nama, vendor.nama_singkat)
    for kode, lap in tersimpan_per_kode.items():
        peta.setdefault(kode, (lap.ekspeditur.nama, lap.ekspeditur.nama_singkat))
    return [(kode, nama, singkat) for kode, (nama, singkat) in peta.items()]


def riwayat_armada(nilai_tanggal, ekspeditur=None):
    hari_ini = timezone.localdate()
    dipilih = tanggal_laporan(nilai_tanggal, hari_ini)

    laporan_qs = LaporanHarianEkspeditur.objects.filter(tanggal=dipilih).select_related(
        "ekspeditur", "diinput_oleh"
    )
    semua_laporan_qs = LaporanHarianEkspeditur.objects.filter(tanggal__lte=hari_ini)
    if ekspeditur is not None:
        laporan_qs = laporan_qs.filter(ekspeditur=ekspeditur)
        semua_laporan_qs = semua_laporan_qs.filter(ekspeditur=ekspeditur)

    tersimpan_per_kode = {lap.ekspeditur.kode: lap for lap in laporan_qs}
    terakhir_tersimpan = (
        semua_laporan_qs.order_by("-tanggal").values_list("tanggal", flat=True).first()
    )

    rekap_sistem = rekap_sistem_harian(dipilih, ekspeditur)

    baris, realisasi_harian, target_harian = [], [], []
    total_ritase_sistem = 0

    for lap in tersimpan_per_kode.values():
        kode = lap.ekspeditur.kode
        sistem_kode = rekap_sistem["per_kode"].get(kode)
        ritase_sistem = sistem_kode["ritase"] if sistem_kode is not None else 0
        realisasi = (lap.volume, lap.operasi, lap.ritase)
        target = (lap.target_volume, lap.target_operasi, lap.target_ritase)

        realisasi_harian.append(realisasi)
        target_harian.append(target)
        total_ritase_sistem += ritase_sistem
        baris.append(
            _baris(
                lap.ekspeditur.nama,
                realisasi,
                target,
                ritase_sistem=ritase_sistem,
            )
        )

    total = None
    if baris and ekspeditur is None:
        total = _baris(
            "Total ekspeditur",
            tuple(map(sum, zip(*realisasi_harian))),
            tuple(map(sum, zip(*target_harian))),
            ritase_sistem=total_ritase_sistem,
        )

    laporan_vendor = (
        tersimpan_per_kode.get(ekspeditur.kode) if ekspeditur is not None else None
    )

    return {
        "hari_ini": hari_ini,
        "dipilih": dipilih,
        "laporan_vendor": laporan_vendor,
        "terakhir_tersimpan": terakhir_tersimpan,
        "baris": baris,
        "total": total,
        "tersimpan_per_kode": tersimpan_per_kode,
        "rekap_sistem": rekap_sistem,
    }


def ringkasan_grafik_laporan(riwayat, ekspeditur=None):
    """Susun grafik dan tabel ringkas untuk tanggal laporan yang dipilih."""
    tersimpan = riwayat["tersimpan_per_kode"]
    if not tersimpan:
        return []

    rekap_sistem = riwayat["rekap_sistem"]["per_kode"]
    baris = []
    for kode, nama, singkat in _katalog_ekspeditur(ekspeditur, tersimpan):
        lap = tersimpan.get(kode)
        sistem = rekap_sistem.get(kode)
        ritase_sistem = sistem["ritase"] if sistem is not None else 0
        if lap is not None:
            ready, operasi, ritase, volume = lap.ready, lap.operasi, lap.ritase, lap.volume
        else:
            ready = sistem["armada_aktif"] if sistem is not None else 0
            operasi = ritase = volume = 0
        baris.append({
            "nama": nama,
            "singkat": singkat,
            "ready": ready,
            "operasi": operasi,
            "ritase": ritase,
            "ritase_sistem": ritase_sistem,
            "volume": volume,
            "utilisasi": round(operasi * 100 / ready) if ready else 0,
            "rata_ritase": _rasio(ritase, operasi),
            "sudah_lapor": lap is not None,
        })
    return baris
