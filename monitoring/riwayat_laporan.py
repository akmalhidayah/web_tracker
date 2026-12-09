from datetime import date, datetime, time, timedelta

from django.db.models import Count, Q
from django.utils import timezone
from django.utils.timezone import localtime

from .models import Ekspeditur, LaporanHarianEkspeditur, RitasePerjalanan, SesiShift, Truk
from .telemetri import tutup_sesi_kedaluwarsa

BULAN_PENDEK = (
    "",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "Mei",
    "Jun",
    "Jul",
    "Agu",
    "Sep",
    "Okt",
    "Nov",
    "Des",
)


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
    sesi_qs = (
        SesiShift.objects.filter(simulasi=False, mulai__gte=awal, mulai__lt=akhir)
        .exclude(kode__startswith="gps_")
        .select_related("truk", "ekspeditur")
    )
    sesi_gps_qs = SesiShift.objects.filter(
        Q(mulai__gte=awal, mulai__lt=akhir)
        | Q(
            mulai__lt=awal,
            waktu_titik_terakhir__gte=awal,
        ),
        simulasi=False,
        kode__startswith="gps_",
    ).select_related("truk", "ekspeditur")
    ritase_gps_qs = RitasePerjalanan.objects.filter(
        sesi__simulasi=False,
        sesi__kode__startswith="gps_",
        keluar_bongkar__gte=awal,
        keluar_bongkar__lt=akhir,
    ).select_related("sesi__ekspeditur", "truk")
    if ekspeditur is not None:
        truk_qs = truk_qs.filter(ekspeditur=ekspeditur)
        sesi_qs = sesi_qs.filter(ekspeditur=ekspeditur)
        sesi_gps_qs = sesi_gps_qs.filter(ekspeditur=ekspeditur)
        ritase_gps_qs = ritase_gps_qs.filter(sesi__ekspeditur=ekspeditur)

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

    sesi_gps_punya_rincian = set()
    for rit in ritase_gps_qs:
        sesi_gps_punya_rincian.add(rit.sesi_id)
        kode = rit.sesi.ekspeditur.kode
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
        ton = (
            float(rit.ton_estimasi)
            if rit.ton_estimasi is not None
            else (float(rit.truk.kapasitas) if rit.truk.kapasitas is not None else 30.0)
        )
        entri["ritase"] += 1
        entri["volume_estimasi"] += round(ton)
        entri["_truk_unik"].add(rit.truk_id)

    for sesi_gps in sesi_gps_qs:
        kode = sesi_gps.ekspeditur.kode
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
        entri["_truk_unik"].add(sesi_gps.truk_id)
        if (
            sesi_gps.pk not in sesi_gps_punya_rincian
            and sesi_gps.mulai >= awal
            and sesi_gps.ritase > 0
            and not sesi_gps.daftar_ritase.exists()
        ):
            kapasitas = float(sesi_gps.truk.kapasitas) if sesi_gps.truk.kapasitas is not None else 30.0
            entri["ritase"] += sesi_gps.ritase
            entri["volume_estimasi"] += round(sesi_gps.ritase * kapasitas)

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


def tren_produksi_7_hari(dipilih, ekspeditur=None):
    """Hitung tren volume & ritase selama 7 hari terakhir (WITA) yang berakhir pada tanggal dipilih."""
    daftar_tanggal = [dipilih - timedelta(days=i) for i in range(6, -1, -1)]
    awal_tgl = daftar_tanggal[0]
    zona = timezone.get_current_timezone()

    lap_qs = LaporanHarianEkspeditur.objects.filter(
        tanggal__gte=awal_tgl, tanggal__lte=dipilih
    )
    awal_dt = datetime.combine(awal_tgl, time.min, tzinfo=zona)
    akhir_dt = datetime.combine(dipilih + timedelta(days=1), time.min, tzinfo=zona)
    sesi_qs = (
        SesiShift.objects.filter(simulasi=False, mulai__gte=awal_dt, mulai__lt=akhir_dt)
        .exclude(kode__startswith="gps_")
        .select_related("truk")
    )
    ritase_gps_qs = RitasePerjalanan.objects.filter(
        sesi__simulasi=False,
        sesi__kode__startswith="gps_",
        keluar_bongkar__gte=awal_dt,
        keluar_bongkar__lt=akhir_dt,
    ).select_related("truk")

    if ekspeditur is not None:
        lap_qs = lap_qs.filter(ekspeditur=ekspeditur)
        sesi_qs = sesi_qs.filter(ekspeditur=ekspeditur)
        ritase_gps_qs = ritase_gps_qs.filter(sesi__ekspeditur=ekspeditur)

    lap_per_tgl = {}
    for lap in lap_qs:
        entri = lap_per_tgl.setdefault(lap.tanggal, {"volume": 0, "ritase": 0, "jml": 0})
        entri["volume"] += lap.volume
        entri["ritase"] += lap.ritase
        entri["jml"] += 1

    gps_per_tgl = {}
    for sesi in sesi_qs:
        tgl_lokal = localtime(sesi.mulai, zona).date()
        if tgl_lokal < awal_tgl or tgl_lokal > dipilih:
            continue
        entri = gps_per_tgl.setdefault(tgl_lokal, {"volume": 0, "ritase": 0})
        kapasitas = float(sesi.truk.kapasitas) if sesi.truk.kapasitas is not None else 30.0
        entri["ritase"] += sesi.ritase
        entri["volume"] += round(sesi.ritase * kapasitas)

    for rit in ritase_gps_qs:
        tgl_lokal = localtime(rit.keluar_bongkar, zona).date()
        if tgl_lokal < awal_tgl or tgl_lokal > dipilih:
            continue
        entri = gps_per_tgl.setdefault(tgl_lokal, {"volume": 0, "ritase": 0})
        ton = (
            float(rit.ton_estimasi)
            if rit.ton_estimasi is not None
            else (float(rit.truk.kapasitas) if rit.truk.kapasitas is not None else 30.0)
        )
        entri["ritase"] += 1
        entri["volume"] += round(ton)

    hari = []
    for tgl in daftar_tanggal:
        info_lap = lap_per_tgl.get(tgl)
        info_gps = gps_per_tgl.get(tgl, {"volume": 0, "ritase": 0})
        sudah_lapor = info_lap is not None and info_lap["jml"] > 0
        volume = info_lap["volume"] if sudah_lapor else info_gps["volume"]
        ritase = info_lap["ritase"] if sudah_lapor else info_gps["ritase"]
        hari.append(
            {
                "tanggal": tgl,
                "iso": tgl.isoformat(),
                "label": f"{tgl.day} {BULAN_PENDEK[tgl.month]}",
                "volume": volume,
                "ritase": ritase,
                "sudah_lapor": sudah_lapor,
                "estimasi_gps": (not sudah_lapor) and (volume > 0 or ritase > 0),
                "aktif": tgl == dipilih,
            }
        )

    ada_data = any(item["volume"] > 0 or item["ritase"] > 0 for item in hari)
    kini_vol = hari[-1]["volume"]
    kemarin_vol = hari[-2]["volume"]
    if kemarin_vol > 0:
        persen = round((kini_vol - kemarin_vol) * 100 / kemarin_vol)
        if persen > 0:
            label_delta = f"+{persen}% dari hari sebelumnya"
            nada_delta = "naik"
        elif persen < 0:
            label_delta = f"{persen}% dari hari sebelumnya"
            nada_delta = "turun"
        else:
            label_delta = "Stabil dibanding hari sebelumnya"
            nada_delta = "stabil"
    elif kini_vol > 0:
        label_delta = f"{kini_vol:,}".replace(",", ".") + " ton tercatat"
        nada_delta = "naik"
    else:
        label_delta = None
        nada_delta = "stabil"

    return {
        "ada_data": ada_data,
        "hari": hari,
        "total_volume": sum(item["volume"] for item in hari),
        "total_ritase": sum(item["ritase"] for item in hari),
        "ada_estimasi_gps": any(item["estimasi_gps"] for item in hari),
        "label_delta": label_delta,
        "nada_delta": nada_delta,
    }
