from dataclasses import dataclass
import calendar
from datetime import date, datetime, time, timedelta
import math
from secrets import token_hex
import threading

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Max
from django.utils import timezone
from django.utils.timezone import localtime

from .akun_sopir import VERSI_PERSETUJUAN_SOPIR, truk_untuk_sopir
from .data_contoh import AREA, CABANG_RUTE, EKSPEDITUR, RUTE
from .ekspor_excel import JENIS_KENDALA_LAPANGAN
from .foto_profil import url_foto_pengemudi
from .models import (
    AreaOperasi,
    Ekspeditur,
    KejadianPerangkat,
    Pengemudi,
    RitasePerjalanan,
    SesiShift,
    StatusTerakhirTruk,
    TahapPerjalanan,
    TitikGps,
    Truk,
)


AMBANG_DIAM_MPS = 1.5
AKURASI_MAKSIMUM_M = 30.0
KECEPATAN_MAKSIMUM_MPS = 45.0
JARAK_MINIMUM_HAVERSINE_M = 250.0
JEDA_DATA_TIDAK_LENGKAP_DETIK = 600.0
JEDA_RESET_DWELL_DETIK = 180.0
VERSI_RUTE = 4

_KONDISI_STREAM_ARMADA = threading.Condition()
_VERSI_STREAM_ARMADA = 0


def siarkan_perubahan_armada():
    global _VERSI_STREAM_ARMADA
    with _KONDISI_STREAM_ARMADA:
        _VERSI_STREAM_ARMADA += 1
        _KONDISI_STREAM_ARMADA.notify_all()


def ambil_versi_stream_armada():
    with _KONDISI_STREAM_ARMADA:
        return _VERSI_STREAM_ARMADA


def tunggu_perubahan_armada(versi_sebelumnya, timeout_detik=2.0):
    with _KONDISI_STREAM_ARMADA:
        if _VERSI_STREAM_ARMADA == versi_sebelumnya:
            _KONDISI_STREAM_ARMADA.wait(timeout=timeout_detik)
        return _VERSI_STREAM_ARMADA


@dataclass(frozen=True)
class SpesifikasiArea:
    jenis: str
    nama: str
    lat_pin: float
    lon_pin: float
    poligon: list
    durasi_minimum_detik: int
    versi: int = 1


def _poligon_muat(lat, lon):
    lat_selatan = lat - 150.0 / 110_574.0
    lat_utara = lat + 100.0 / 110_574.0
    d_lon = 100.0 / (111_320.0 * math.cos(math.radians(lat)))
    return [
        [lat_selatan, lon - d_lon],
        [lat_selatan, lon + d_lon],
        [lat_utara, lon + d_lon],
        [lat_utara, lon - d_lon],
    ]


AREA_BAWAAN = (
    SpesifikasiArea(
        jenis=AreaOperasi.Jenis.MUAT,
        nama="Area Pengangkutan Clinker PT. Semen Tonasa",
        lat_pin=AREA[0]["posisi"][0],
        lon_pin=AREA[0]["posisi"][1],
        poligon=_poligon_muat(*AREA[0]["posisi"]),
        durasi_minimum_detik=4,
        versi=8,
    ),
    SpesifikasiArea(
        jenis=AreaOperasi.Jenis.BONGKAR,
        nama="Area Pembongkaran Clinker PT. Semen Tonasa",
        lat_pin=AREA[1]["posisi"][0],
        lon_pin=AREA[1]["posisi"][1],
        # Ikuti tepi dermaga dengan tambahan sekitar 10 m di sisi selatan.
        poligon=[
            [-4.8179988, 119.4814282],
            [-4.8180807, 119.4815300],
            [-4.8177703, 119.4852440],
            [-4.8174011, 119.4854002],
            [-4.8176876, 119.4814185],
        ],
        durasi_minimum_detik=10,
        versi=8,
    ),
)


def _jarak_meter(lat1, lon1, lat2, lon2):
    d_lat = (lat2 - lat1) * 111_195.0
    d_lon = (lon2 - lon1) * 111_195.0 * math.cos(math.radians((lat1 + lat2) * 0.5))
    return math.hypot(d_lat, d_lon)


def _hitung_arah_derajat(lat1, lon1, lat2, lon2):
    rad1 = math.radians(lat1)
    rad2 = math.radians(lat2)
    d_lon = math.radians(lon2 - lon1)
    y = math.sin(d_lon) * math.cos(rad2)
    x = math.cos(rad1) * math.sin(rad2) - math.sin(rad1) * math.cos(rad2) * math.cos(d_lon)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def pastikan_area_bawaan():
    dibuat = 0
    kode_bawaan = {
        AreaOperasi.Jenis.MUAT: "muat-crusher-2",
        AreaOperasi.Jenis.BONGKAR: "bongkar-biringkassi",
    }
    for item in AREA_BAWAAN:
        objek, baru = AreaOperasi.objects.get_or_create(
            kode=kode_bawaan[item.jenis],
            defaults={
                "nama": item.nama,
                "jenis": item.jenis,
                "lat_pin": item.lat_pin,
                "lon_pin": item.lon_pin,
                "poligon": item.poligon,
                "durasi_minimum_detik": item.durasi_minimum_detik,
                "versi": item.versi,
                "aktif": True,
            },
        )
        if not baru and objek.versi < item.versi:
            objek.nama = item.nama
            objek.lat_pin = item.lat_pin
            objek.lon_pin = item.lon_pin
            objek.poligon = item.poligon
            objek.durasi_minimum_detik = item.durasi_minimum_detik
            objek.versi = item.versi
            objek.save(
                update_fields=[
                    "nama",
                    "lat_pin",
                    "lon_pin",
                    "poligon",
                    "durasi_minimum_detik",
                    "versi",
                ]
            )
        dibuat += baru
    return dibuat


def ambil_area_aktif():
    tersimpan = list(AreaOperasi.objects.filter(aktif=True))
    if tersimpan or AreaOperasi.objects.exists():
        return tersimpan
    return list(AREA_BAWAAN)


def konfigurasi_telemetri(daftar_area=None):
    area = daftar_area if daftar_area is not None else ambil_area_aktif()
    versi_area = max((getattr(item, "versi", 1) for item in area), default=1)
    return {
        "config": {
            "record_moving_s": settings.SOPIR_REKAM_BERGERAK_DETIK,
            "record_idle_s": settings.SOPIR_REKAM_DIAM_DETIK,
            "upload_s": settings.SOPIR_UPLOAD_DETIK,
        },
        "area_version": versi_area,
        "route_version": VERSI_RUTE,
        "areas": [
            {
                "jenis": item.jenis,
                "nama": item.nama,
                "poligon": item.poligon,
                "durasi_minimum_detik": int(item.durasi_minimum_detik),
            }
            for item in area
            if item.jenis in (AreaOperasi.Jenis.MUAT, AreaOperasi.Jenis.BONGKAR)
        ],
    }


def titik_dalam_poligon(lat, lon, poligon):
    if len(poligon) < 3:
        return False
    di_dalam = False
    j = len(poligon) - 1
    for i in range(len(poligon)):
        yi, xi = poligon[i][0], poligon[i][1]
        yj, xj = poligon[j][0], poligon[j][1]
        if (yi > lat) != (yj > lat):
            batas_x = (xj - xi) * (lat - yi) / (yj - yi) + xi
            if lon < batas_x:
                di_dalam = not di_dalam
        j = i
    return di_dalam


def kualitas_titik_buruk(akurasi, kecepatan):
    if not (math.isfinite(akurasi) and math.isfinite(kecepatan)):
        return True
    return akurasi < 0 or akurasi > AKURASI_MAKSIMUM_M or abs(kecepatan) > KECEPATAN_MAKSIMUM_MPS


def tutup_sesi_kedaluwarsa(sekarang=None):
    waktu = sekarang or timezone.now()
    batas = timedelta(hours=settings.BATAS_SESI_JAM)
    return SesiShift.objects.filter(
        selesai__isnull=True,
        mulai__lte=waktu - batas,
    ).update(
        selesai=F("mulai") + batas,
        cara_selesai=SesiShift.CaraSelesai.OTOMATIS,
    )


def _normalisasi_waktu_mulai(waktu_klien, sekarang):
    if waktu_klien is None:
        return sekarang
    batas_maju = sekarang + timedelta(minutes=5)
    batas_mundur = sekarang - timedelta(hours=settings.BATAS_SESI_JAM)
    if waktu_klien > batas_maju:
        return sekarang
    if waktu_klien < batas_mundur:
        return batas_mundur
    return waktu_klien


def mulai_shift_sopir(akun, *, truk_id, instalasi, waktu_mulai=None, simulasi=False):
    if simulasi and not getattr(settings, "SOPIR_IZINKAN_SIMULASI", False):
        return None, "Pelacakan simulasi hanya diizinkan pada lingkungan demo.", 403

    sekarang = timezone.now()
    tutup_sesi_kedaluwarsa(sekarang)
    if not akun.persetujuan.filter(versi=VERSI_PERSETUJUAN_SOPIR).exists():
        return None, "Setujui kebijakan privasi sebelum memulai sesi.", 409

    with transaction.atomic():
        pengemudi = Pengemudi.objects.select_for_update().get(pk=akun.pengemudi_id)
        truk = (
            truk_untuk_sopir(pengemudi)
            .select_related("ekspeditur")
            .select_for_update()
            .filter(pk=truk_id)
            .first()
        )
        if truk is None:
            return None, "Truk ini tidak lagi ditugaskan kepada Anda.", 409

        if (
            truk.pakai_gps_perangkat
            and truk.ekspeditur.gps_api_aktif
            and truk.ekspeditur.kredensial_gps_lengkap
        ):
            return (
                None,
                "Unit ini sudah dipantau otomatis melalui alat GPS kendaraan. Anda tidak perlu memulai perekaman GPS dari HP.",
                409,
            )

        sesi_sopir = (
            SesiShift.objects.select_for_update()
            .select_related("truk")
            .filter(pengemudi=pengemudi, selesai__isnull=True)
            .first()
        )
        if sesi_sopir is not None:
            if sesi_sopir.truk_id == truk.pk and sesi_sopir.simulasi == bool(simulasi):
                return sesi_sopir, None, 200
            return None, "Selesaikan sesi aktif sebelumnya terlebih dahulu.", 409

        if SesiShift.objects.select_for_update().filter(truk=truk, selesai__isnull=True).exists():
            return None, "Nomor lambung ini sedang digunakan pada sesi aktif lain.", 409

        mulai = _normalisasi_waktu_mulai(waktu_mulai, sekarang)
        try:
            sesi = SesiShift.objects.create(
                kode=f"shf_{token_hex(8)}",
                pengemudi=pengemudi,
                truk=truk,
                ekspeditur_id=pengemudi.ekspeditur_id,
                instalasi=instalasi,
                mulai=mulai,
                simulasi=bool(simulasi),
                state_mesin=_serialisasi_state_mesin(_state_mesin_awal()),
            )
        except IntegrityError:
            return None, "Sesi aktif sudah berjalan. Muat ulang dan coba lagi.", 409

        if akun.truk_terpilih_id != truk.pk:
            akun.truk_terpilih = truk
            akun.save(update_fields=["truk_terpilih"])

        if not sesi.simulasi:
            StatusTerakhirTruk.objects.update_or_create(
                truk=truk,
                defaults={
                    "sesi": sesi,
                    "pengemudi": pengemudi,
                    "lat": None,
                    "lon": None,
                    "arah": 0.0,
                    "kecepatan": 0.0,
                    "akurasi": None,
                    "waktu_gps": None,
                    "tahap": TahapPerjalanan.KOSONG,
                    "ritase_sesi": 0,
                    "baterai": None,
                    "sedang_dicas": None,
                },
            )
            transaction.on_commit(siarkan_perubahan_armada)
        return sesi, None, 201


def selesai_shift_sopir(akun, *, kode_sesi, waktu_selesai=None, otomatis=False):
    sekarang = timezone.now()
    tutup_sesi_kedaluwarsa(sekarang)
    with transaction.atomic():
        sesi = (
            SesiShift.objects.select_for_update()
            .select_related("truk")
            .filter(kode=kode_sesi, pengemudi_id=akun.pengemudi_id)
            .first()
        )
        if sesi is None:
            return None, "Sesi shift tidak ditemukan.", 404
        if sesi.selesai is not None:
            if (
                sesi.cara_selesai == SesiShift.CaraSelesai.OTOMATIS
                and not otomatis
                and waktu_selesai is not None
            ):
                akhir_asli = max(sesi.mulai, waktu_selesai)
                if akhir_asli < sesi.selesai:
                    sesi.selesai = akhir_asli
                    sesi.cara_selesai = SesiShift.CaraSelesai.MANUAL
                    sesi.save(update_fields=["selesai", "cara_selesai"])
                    if not sesi.simulasi:
                        transaction.on_commit(siarkan_perubahan_armada)
            return sesi, None, 200

        akhir = waktu_selesai or sekarang
        batas_maks = sesi.mulai + timedelta(hours=settings.BATAS_SESI_JAM)
        if akhir < sesi.mulai:
            akhir = sesi.mulai
        if akhir > batas_maks:
            akhir = batas_maks
            otomatis = True

        sesi.selesai = akhir
        sesi.cara_selesai = (
            SesiShift.CaraSelesai.OTOMATIS if otomatis else SesiShift.CaraSelesai.MANUAL
        )
        sesi.save(update_fields=["selesai", "cara_selesai"])
        if not sesi.simulasi:
            transaction.on_commit(siarkan_perubahan_armada)
        return sesi, None, 200


def _state_mesin_awal():
    return {
        "versi": 1,
        "tahap": TahapPerjalanan.KOSONG,
        "area_durasi_min": None,
        "masuk_area": None,
        "diam_sejak": None,
        "valid": False,
        "di_luar": 0,
        "baru_selesai_bongkar": False,
        "siklus_muat": None,
        "siklus_tidak_lengkap": False,
        "perlu_dicek": False,
        "terakhir_waktu": None,
        "terakhir_posisi_valid": None,
        "kandidat_jangkar_awal": None,
        "ack_seq": -1,
        "pemuatan_terakhir_ms": None,
    }


def _jarak_haversine_meter(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r_bumi = 6_371_000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r_bumi * math.asin(min(1.0, math.sqrt(a)))


def _serialisasi_state_mesin(state):
    siklus = state["siklus_muat"]
    pos_valid = state.get("terakhir_posisi_valid")
    kandidat = state.get("kandidat_jangkar_awal")
    return {
        "versi": 1,
        "tahap": state["tahap"],
        "area_durasi_min": state["area_durasi_min"],
        "masuk_area": state["masuk_area"].isoformat() if state["masuk_area"] else None,
        "diam_sejak": state["diam_sejak"].isoformat() if state["diam_sejak"] else None,
        "valid": bool(state["valid"]),
        "di_luar": int(state["di_luar"]),
        "baru_selesai_bongkar": bool(state.get("baru_selesai_bongkar", False)),
        "siklus_muat": [siklus[0].isoformat(), siklus[1].isoformat()] if siklus else None,
        "siklus_tidak_lengkap": bool(state["siklus_tidak_lengkap"]),
        "perlu_dicek": bool(state["perlu_dicek"]),
        "terakhir_waktu": (
            state["terakhir_waktu"].isoformat() if state["terakhir_waktu"] else None
        ),
        "terakhir_posisi_valid": (
            [float(pos_valid[0]), float(pos_valid[1]), pos_valid[2].isoformat()]
            if pos_valid and len(pos_valid) == 3 and pos_valid[2] is not None
            else None
        ),
        "kandidat_jangkar_awal": (
            [float(kandidat[0]), float(kandidat[1]), kandidat[2].isoformat()]
            if kandidat and len(kandidat) == 3 and kandidat[2] is not None
            else None
        ),
        "ack_seq": int(state["ack_seq"]),
        "pemuatan_terakhir_ms": state["pemuatan_terakhir_ms"],
    }


def _urai_state_mesin(mentah):
    if not isinstance(mentah, dict) or mentah.get("versi") != 1:
        return None
    urai_waktu = lambda nilai: datetime.fromisoformat(nilai) if nilai else None
    siklus = mentah.get("siklus_muat")

    def _urai_pos(data_pos):
        if isinstance(data_pos, list) and len(data_pos) == 3 and data_pos[2]:
            try:
                return (float(data_pos[0]), float(data_pos[1]), urai_waktu(data_pos[2]))
            except (TypeError, ValueError):
                return None
        return None

    return {
        "versi": 1,
        "tahap": mentah.get("tahap", TahapPerjalanan.KOSONG),
        "area_durasi_min": mentah.get("area_durasi_min"),
        "masuk_area": urai_waktu(mentah.get("masuk_area")),
        "diam_sejak": urai_waktu(mentah.get("diam_sejak")),
        "valid": bool(mentah.get("valid", False)),
        "di_luar": int(mentah.get("di_luar", 0)),
        "baru_selesai_bongkar": bool(mentah.get("baru_selesai_bongkar", False)),
        "siklus_muat": (
            (urai_waktu(siklus[0]), urai_waktu(siklus[1]))
            if isinstance(siklus, list) and len(siklus) == 2
            else None
        ),
        "siklus_tidak_lengkap": bool(mentah.get("siklus_tidak_lengkap", False)),
        "perlu_dicek": bool(mentah.get("perlu_dicek", False)),
        "terakhir_waktu": urai_waktu(mentah.get("terakhir_waktu")),
        "terakhir_posisi_valid": _urai_pos(mentah.get("terakhir_posisi_valid")),
        "kandidat_jangkar_awal": _urai_pos(mentah.get("kandidat_jangkar_awal")),
        "ack_seq": int(mentah.get("ack_seq", -1)),
        "pemuatan_terakhir_ms": mentah.get("pemuatan_terakhir_ms"),
    }


def _proses_titik_inkremental(daftar_titik, daftar_area=None, state_awal=None, *, cek_lompatan=True):
    area = daftar_area if daftar_area is not None else ambil_area_aktif()
    area_muat = [item for item in area if item.jenis == AreaOperasi.Jenis.MUAT]
    area_bongkar = [item for item in area if item.jenis == AreaOperasi.Jenis.BONGKAR]

    state = dict(state_awal) if state_awal is not None else _state_mesin_awal()
    tahap = state["tahap"]
    area_durasi_min = state["area_durasi_min"]
    masuk_area = state["masuk_area"]
    diam_sejak = state["diam_sejak"]
    valid = state["valid"]
    di_luar = state["di_luar"]
    baru_selesai_bongkar = bool(state.get("baru_selesai_bongkar", False))
    siklus_muat = state["siklus_muat"]
    siklus_tidak_lengkap = state["siklus_tidak_lengkap"]
    perlu_dicek = state["perlu_dicek"]
    terakhir_waktu = state["terakhir_waktu"]
    terakhir_posisi_valid = state.get("terakhir_posisi_valid")
    kandidat_jangkar_awal = state.get("kandidat_jangkar_awal")
    ack_seq = state["ack_seq"]
    pemuatan_terakhir_ms = state["pemuatan_terakhir_ms"]
    ritase_sah = []
    seq_lompatan_mustahil: list[int] = []

    for titik in daftar_titik:
        if titik.seq > ack_seq:
            ack_seq = titik.seq
        if terakhir_waktu is not None:
            if titik.waktu_gps <= terakhir_waktu:
                continue
            selisih = (titik.waktu_gps - terakhir_waktu).total_seconds()
            if selisih > JEDA_DATA_TIDAK_LENGKAP_DETIK:
                perlu_dicek = True
                if tahap != TahapPerjalanan.KOSONG:
                    siklus_tidak_lengkap = True
            if selisih > JEDA_RESET_DWELL_DETIK:
                diam_sejak = None
        terakhir_waktu = titik.waktu_gps

        if titik.kualitas_buruk:
            continue

        if cek_lompatan and terakhir_posisi_valid is not None:
            lat_lama, lon_lama, waktu_lama = terakhir_posisi_valid
            dt_valid = (titik.waktu_gps - waktu_lama).total_seconds()
            jarak_m = _jarak_haversine_meter(lat_lama, lon_lama, titik.lat, titik.lon)
            lompatan_cepat = dt_valid <= 0 or (
                jarak_m > JARAK_MINIMUM_HAVERSINE_M
                and (jarak_m / dt_valid) > KECEPATAN_MAKSIMUM_MPS
            )
            if lompatan_cepat:
                # Cold-start recovery (khusus saat masih KOSONG sebelum muat):
                # bila titik awal berasal dari estimasi Wi-Fi/BTS yang jauh lalu GPS satelit asli mengunci
                # konsisten >= 2 titik beruntun, pindahkan jangkar ke GPS satelit tanpa memutus sesi.
                if tahap == TahapPerjalanan.KOSONG and siklus_muat is None:
                    if kandidat_jangkar_awal is not None:
                        dt_k = (titik.waktu_gps - kandidat_jangkar_awal[2]).total_seconds()
                        jarak_k = _jarak_haversine_meter(
                            kandidat_jangkar_awal[0], kandidat_jangkar_awal[1], titik.lat, titik.lon
                        )
                        if dt_k > 0 and (
                            jarak_k <= JARAK_MINIMUM_HAVERSINE_M
                            or (jarak_k / dt_k) <= KECEPATAN_MAKSIMUM_MPS
                        ):
                            terakhir_posisi_valid = (titik.lat, titik.lon, titik.waktu_gps)
                            kandidat_jangkar_awal = None
                        else:
                            kandidat_jangkar_awal = (titik.lat, titik.lon, titik.waktu_gps)
                            continue
                    else:
                        kandidat_jangkar_awal = (titik.lat, titik.lon, titik.waktu_gps)
                        continue
                else:
                    perlu_dicek = True
                    titik.kualitas_buruk = True
                    seq_lompatan_mustahil.append(titik.seq)
                    continue
            else:
                kandidat_jangkar_awal = None
                terakhir_posisi_valid = (titik.lat, titik.lon, titik.waktu_gps)
        else:
            kandidat_jangkar_awal = None
            terakhir_posisi_valid = (titik.lat, titik.lon, titik.waktu_gps)

        muat = next(
            (item for item in area_muat if titik_dalam_poligon(titik.lat, titik.lon, item.poligon)),
            None,
        )
        bongkar = next(
            (
                item
                for item in area_bongkar
                if titik_dalam_poligon(titik.lat, titik.lon, item.poligon)
            ),
            None,
        )
        if bongkar is None:
            baru_selesai_bongkar = False

        if muat is not None and tahap in (TahapPerjalanan.BERMUATAN, TahapPerjalanan.BONGKAR):
            perlu_dicek = True
            tahap = TahapPerjalanan.MUAT
            area_durasi_min = muat.durasi_minimum_detik
            masuk_area = titik.waktu_gps
            diam_sejak = titik.waktu_gps
            valid = muat.durasi_minimum_detik == 0
            di_luar = 0
            baru_selesai_bongkar = False
            siklus_muat = None
            siklus_tidak_lengkap = False
            continue

        if tahap == TahapPerjalanan.KOSONG:
            if muat is not None:
                tahap = TahapPerjalanan.MUAT
                area_durasi_min = muat.durasi_minimum_detik
                masuk_area = titik.waktu_gps
                diam_sejak = titik.waktu_gps
                valid = muat.durasi_minimum_detik == 0
                di_luar = 0
                baru_selesai_bongkar = False
                siklus_tidak_lengkap = False
            elif bongkar is not None and not baru_selesai_bongkar:
                perlu_dicek = True
            continue

        if tahap == TahapPerjalanan.BERMUATAN:
            if bongkar is not None:
                tahap = TahapPerjalanan.BONGKAR
                area_durasi_min = bongkar.durasi_minimum_detik
                masuk_area = titik.waktu_gps
                diam_sejak = titik.waktu_gps
                di_luar = 0
                if bongkar.durasi_minimum_detik == 0 and siklus_muat is not None:
                    ritase_sah.append({
                        "masuk_muat": siklus_muat[0],
                        "keluar_muat": siklus_muat[1],
                        "masuk_bongkar": masuk_area,
                        "keluar_bongkar": titik.waktu_gps,
                        "data_tidak_lengkap": siklus_tidak_lengkap,
                    })
                    tahap = TahapPerjalanan.KOSONG
                    valid = False
                    area_durasi_min = None
                    siklus_muat = None
                    siklus_tidak_lengkap = False
                    baru_selesai_bongkar = True
                else:
                    valid = False
            continue

        sedang_muat = tahap == TahapPerjalanan.MUAT
        di_dalam = muat if sedang_muat else bongkar
        durasi_min = (
            di_dalam.durasi_minimum_detik
            if di_dalam is not None
            else (area_durasi_min if area_durasi_min is not None else (4 if sedang_muat else 10))
        )
        if di_dalam is not None:
            di_luar = 0
            area_durasi_min = di_dalam.durasi_minimum_detik
            if diam_sejak is None:
                diam_sejak = titik.waktu_gps
            if (titik.waktu_gps - diam_sejak).total_seconds() >= durasi_min:
                if sedang_muat:
                    valid = True
                elif siklus_muat is not None:
                    ritase_sah.append({
                        "masuk_muat": siklus_muat[0],
                        "keluar_muat": siklus_muat[1],
                        "masuk_bongkar": masuk_area,
                        "keluar_bongkar": titik.waktu_gps,
                        "data_tidak_lengkap": siklus_tidak_lengkap,
                    })
                    tahap = TahapPerjalanan.KOSONG
                    valid = False
                    diam_sejak = None
                    area_durasi_min = None
                    siklus_muat = None
                    siklus_tidak_lengkap = False
                    baru_selesai_bongkar = True
            continue

        diam_sejak = None
        di_luar += 1
        if di_luar < 2:
            continue

        if sedang_muat:
            if valid:
                tahap = TahapPerjalanan.BERMUATAN
                siklus_muat = (masuk_area, titik.waktu_gps)
                pemuatan_terakhir_ms = int(titik.waktu_gps.timestamp() * 1000)
            else:
                tahap = TahapPerjalanan.KOSONG
                siklus_muat = None
                siklus_tidak_lengkap = False
        else:
            if valid and siklus_muat is not None:
                ritase_sah.append({
                    "masuk_muat": siklus_muat[0],
                    "keluar_muat": siklus_muat[1],
                    "masuk_bongkar": masuk_area,
                    "keluar_bongkar": titik.waktu_gps,
                    "data_tidak_lengkap": siklus_tidak_lengkap,
                })
                tahap = TahapPerjalanan.KOSONG
                siklus_muat = None
                siklus_tidak_lengkap = False
            else:
                tahap = TahapPerjalanan.BERMUATAN
        valid = False
        di_luar = 0
        area_durasi_min = None

    state_akhir = {
        "versi": 1,
        "tahap": tahap,
        "area_durasi_min": area_durasi_min,
        "masuk_area": masuk_area,
        "diam_sejak": diam_sejak,
        "valid": valid,
        "di_luar": di_luar,
        "baru_selesai_bongkar": baru_selesai_bongkar,
        "siklus_muat": siklus_muat,
        "siklus_tidak_lengkap": siklus_tidak_lengkap,
        "perlu_dicek": perlu_dicek,
        "terakhir_waktu": terakhir_waktu,
        "terakhir_posisi_valid": terakhir_posisi_valid,
        "kandidat_jangkar_awal": kandidat_jangkar_awal,
        "seq_lompatan_mustahil": seq_lompatan_mustahil,
        "ack_seq": ack_seq,
        "pemuatan_terakhir_ms": pemuatan_terakhir_ms,
    }
    return state_akhir, ritase_sah


def evaluasi_ritase_titik(daftar_titik, daftar_area=None):
    state_akhir, ritase_sah = _proses_titik_inkremental(daftar_titik, daftar_area)
    return {
        "tahap": state_akhir["tahap"],
        "ritase": ritase_sah,
        "perlu_dicek": state_akhir["perlu_dicek"],
        "ack_seq": state_akhir["ack_seq"],
    }


def _rekonsiliasi_ritase_penuh(sesi, daftar_ritase):
    tersimpan = {baris.urutan: baris for baris in sesi.daftar_ritase.all()}
    kapasitas = sesi.truk.kapasitas
    baru = []

    for urutan, data in enumerate(daftar_ritase, start=1):
        lama = tersimpan.get(urutan)
        if lama is None:
            baru.append(
                RitasePerjalanan(
                    sesi=sesi,
                    truk=sesi.truk,
                    urutan=urutan,
                    masuk_muat=data["masuk_muat"],
                    keluar_muat=data["keluar_muat"],
                    masuk_bongkar=data["masuk_bongkar"],
                    keluar_bongkar=data["keluar_bongkar"],
                    ton_estimasi=kapasitas,
                    data_tidak_lengkap=data["data_tidak_lengkap"],
                )
            )
            continue

        berubah = (
            lama.masuk_muat != data["masuk_muat"]
            or lama.keluar_muat != data["keluar_muat"]
            or lama.masuk_bongkar != data["masuk_bongkar"]
            or lama.keluar_bongkar != data["keluar_bongkar"]
            or lama.ton_estimasi != kapasitas
            or lama.data_tidak_lengkap != data["data_tidak_lengkap"]
        )
        if berubah:
            lama.masuk_muat = data["masuk_muat"]
            lama.keluar_muat = data["keluar_muat"]
            lama.masuk_bongkar = data["masuk_bongkar"]
            lama.keluar_bongkar = data["keluar_bongkar"]
            lama.ton_estimasi = kapasitas
            lama.data_tidak_lengkap = data["data_tidak_lengkap"]
            lama.save(
                update_fields=[
                    "masuk_muat",
                    "keluar_muat",
                    "masuk_bongkar",
                    "keluar_bongkar",
                    "ton_estimasi",
                    "data_tidak_lengkap",
                ]
            )

    if baru:
        RitasePerjalanan.objects.bulk_create(baru)
    if len(tersimpan) > len(daftar_ritase):
        sesi.daftar_ritase.filter(urutan__gt=len(daftar_ritase)).delete()


def simpan_paket_telemetri(
    akun, *, kode_sesi, truk_id=None, titik=(), kejadian=(), simulasi=False
):
    if simulasi and not getattr(settings, "SOPIR_IZINKAN_SIMULASI", False):
        return None, "Pelacakan simulasi tidak diproses pada server operasional.", 403

    daftar_area = ambil_area_aktif()
    with transaction.atomic():
        sesi = (
            SesiShift.objects.select_for_update()
            .select_related("truk", "pengemudi")
            .filter(kode=kode_sesi, pengemudi_id=akun.pengemudi_id)
            .first()
        )
        if sesi is None:
            return None, "Sesi shift tidak ditemukan.", 404
        if sesi.simulasi and not getattr(settings, "SOPIR_IZINKAN_SIMULASI", False):
            return None, "Pelacakan simulasi tidak diproses pada server operasional.", 403
        if truk_id is not None and sesi.truk_id != truk_id:
            return None, "Nomor lambung tidak sesuai dengan sesi shift.", 409

        objek_titik_baru = []
        if titik:
            per_seq = {}
            for item in titik:
                per_seq.setdefault(item["seq"], item)
            seq_sudah_ada = set(
                TitikGps.objects.filter(sesi=sesi, seq__in=list(per_seq.keys()))
                .order_by()
                .values_list("seq", flat=True)
            )
            objek_titik_baru = [
                TitikGps(
                    sesi=sesi,
                    seq=item["seq"],
                    waktu_gps=item["t"],
                    lat=item["lat"],
                    lon=item["lon"],
                    akurasi=item["acc"],
                    kecepatan=item.get("spd", 0.0),
                    arah=item.get("brg", 0.0),
                    baterai=item.get("bat"),
                    sedang_dicas=item.get("chg"),
                    kualitas_buruk=kualitas_titik_buruk(
                        item["acc"], item.get("spd", 0.0)
                    ),
                )
                for seq, item in per_seq.items()
                if seq not in seq_sudah_ada
            ]
            if objek_titik_baru:
                TitikGps.objects.bulk_create(objek_titik_baru)

        ada_gangguan_perangkat = False
        if kejadian:
            sekarang_kejadian = timezone.now()
            KejadianPerangkat.objects.bulk_create(
                [
                    KejadianPerangkat(
                        sesi=sesi,
                        waktu=min(item["t"], sekarang_kejadian),
                        jenis=item["type"],
                    )
                    for item in kejadian
                ],
                ignore_conflicts=True,
            )
            ada_gangguan_perangkat = any(
                item["type"]
                in (
                    KejadianPerangkat.Jenis.GPS_MATI,
                    KejadianPerangkat.Jenis.IZIN_DICABUT,
                    KejadianPerangkat.Jenis.OPSI_PENGEMBANG,
                    KejadianPerangkat.Jenis.LOKASI_PALSU,
                )
                for item in kejadian
            )

        # Jalur cepat idempoten: paket ulang tanpa titik baru tidak membaca ulang histori.
        if not objek_titik_baru:
            if ada_gangguan_perangkat and not sesi.perlu_dicek:
                sesi.perlu_dicek = True
                sesi.save(update_fields=["perlu_dicek"])
            if kejadian and not sesi.simulasi:
                transaction.on_commit(siarkan_perubahan_armada)
            return (
                {
                    "session_id": sesi.kode,
                    "ack_seq": sesi.ack_seq,
                    "pemuatan_terakhir_ms": (sesi.state_mesin or {}).get("pemuatan_terakhir_ms"),
                    "status": sesi.tahap,
                    "ritase": sesi.ritase,
                    "perlu_dicek": sesi.perlu_dicek,
                    **konfigurasi_telemetri(daftar_area),
                },
                None,
                200,
            )

        objek_titik_baru.sort(key=lambda item: (item.waktu_gps, item.seq))
        state_tersimpan = (
            _state_mesin_awal()
            if sesi.waktu_titik_terakhir is None
            else _urai_state_mesin(sesi.state_mesin)
        )
        bisa_inkremental = state_tersimpan is not None and (
            sesi.waktu_titik_terakhir is None
            or objek_titik_baru[0].waktu_gps > sesi.waktu_titik_terakhir
        )

        if bisa_inkremental:
            state_akhir, ritase_baru = _proses_titik_inkremental(
                objek_titik_baru,
                daftar_area,
                state_awal=state_tersimpan,
                cek_lompatan=not sesi.simulasi,
            )
            if state_akhir["seq_lompatan_mustahil"]:
                TitikGps.objects.filter(
                    sesi=sesi, seq__in=state_akhir["seq_lompatan_mustahil"]
                ).update(kualitas_buruk=True)
            urutan_awal = sesi.ritase + 1
            if ritase_baru:
                RitasePerjalanan.objects.bulk_create([
                    RitasePerjalanan(
                        sesi=sesi,
                        truk=sesi.truk,
                        urutan=indeks,
                        masuk_muat=baris["masuk_muat"],
                        keluar_muat=baris["keluar_muat"],
                        masuk_bongkar=baris["masuk_bongkar"],
                        keluar_bongkar=baris["keluar_bongkar"],
                        ton_estimasi=sesi.truk.kapasitas,
                        data_tidak_lengkap=baris["data_tidak_lengkap"],
                    )
                    for indeks, baris in enumerate(ritase_baru, start=urutan_awal)
                ])
            sesi.tahap = state_akhir["tahap"]
            sesi.ritase = sesi.ritase + len(ritase_baru)
            sesi.perlu_dicek = (
                sesi.perlu_dicek or state_akhir["perlu_dicek"] or ada_gangguan_perangkat
            )
            sesi.ack_seq = max(sesi.ack_seq, state_akhir["ack_seq"])
            sesi.waktu_titik_terakhir = state_akhir["terakhir_waktu"]
            sesi.state_mesin = _serialisasi_state_mesin(state_akhir)
            seq_ditolak = set(state_akhir["seq_lompatan_mustahil"])
            titik_terbaru = next(
                (t for t in reversed(objek_titik_baru) if t.seq not in seq_ditolak),
                None,
            )
        else:
            # Titik datang terlambat (out-of-order) di dalam sesi: hitung ulang kronologis.
            semua_titik = list(sesi.titik_gps.order_by("waktu_gps", "seq"))
            for item_t in semua_titik:
                item_t.kualitas_buruk = kualitas_titik_buruk(item_t.akurasi, item_t.kecepatan)
            state_akhir, semua_ritase = _proses_titik_inkremental(
                semua_titik,
                daftar_area,
                state_awal=None,
                cek_lompatan=not sesi.simulasi,
            )
            if state_akhir["seq_lompatan_mustahil"]:
                TitikGps.objects.filter(
                    sesi=sesi, seq__in=state_akhir["seq_lompatan_mustahil"]
                ).update(kualitas_buruk=True)
            ada_kejadian_gangguan = ada_gangguan_perangkat or sesi.kejadian.filter(
                jenis__in=(
                    KejadianPerangkat.Jenis.GPS_MATI,
                    KejadianPerangkat.Jenis.IZIN_DICABUT,
                    KejadianPerangkat.Jenis.OPSI_PENGEMBANG,
                    KejadianPerangkat.Jenis.LOKASI_PALSU,
                )
            ).exists()
            _rekonsiliasi_ritase_penuh(sesi, semua_ritase)
            sesi.tahap = state_akhir["tahap"]
            sesi.ritase = len(semua_ritase)
            sesi.perlu_dicek = state_akhir["perlu_dicek"] or ada_kejadian_gangguan
            sesi.ack_seq = state_akhir["ack_seq"]
            sesi.waktu_titik_terakhir = state_akhir["terakhir_waktu"]
            sesi.state_mesin = _serialisasi_state_mesin(state_akhir)
            seq_ditolak = set(state_akhir["seq_lompatan_mustahil"])
            titik_terbaru = next(
                (t for t in reversed(semua_titik) if t.seq not in seq_ditolak),
                None,
            )

        sesi.save(
            update_fields=[
                "tahap",
                "ritase",
                "perlu_dicek",
                "ack_seq",
                "waktu_titik_terakhir",
                "state_mesin",
            ]
        )

        if not sesi.simulasi:
            status_truk, _ = StatusTerakhirTruk.objects.select_for_update().get_or_create(
                truk=sesi.truk,
                defaults={
                    "sesi": sesi,
                    "pengemudi": sesi.pengemudi,
                    "tahap": sesi.tahap,
                    "ritase_sesi": sesi.ritase,
                },
            )
            perbarui_posisi = titik_terbaru is not None and (
                status_truk.waktu_gps is None
                or titik_terbaru.waktu_gps >= status_truk.waktu_gps
            )
            if perbarui_posisi:
                arah_efektif = float(titik_terbaru.arah or 0.0)
                if arah_efektif == 0.0:
                    titik_acuan = None
                    for kandidat in reversed(objek_titik_baru[:-1]):
                        if _jarak_meter(
                            kandidat.lat, kandidat.lon, titik_terbaru.lat, titik_terbaru.lon
                        ) >= 2.0:
                            titik_acuan = (kandidat.lat, kandidat.lon)
                            break
                    if (
                        titik_acuan is None
                        and status_truk.sesi_id == sesi.pk
                        and status_truk.lat is not None
                        and status_truk.lon is not None
                        and _jarak_meter(
                            status_truk.lat,
                            status_truk.lon,
                            titik_terbaru.lat,
                            titik_terbaru.lon,
                        )
                        >= 2.0
                    ):
                        titik_acuan = (status_truk.lat, status_truk.lon)
                    if titik_acuan is not None:
                        arah_efektif = round(
                            _hitung_arah_derajat(
                                titik_acuan[0],
                                titik_acuan[1],
                                titik_terbaru.lat,
                                titik_terbaru.lon,
                            ),
                            1,
                        )
                    elif status_truk.sesi_id == sesi.pk and status_truk.arah:
                        arah_efektif = status_truk.arah
                status_truk.lat = titik_terbaru.lat
                status_truk.lon = titik_terbaru.lon
                status_truk.arah = arah_efektif
                status_truk.kecepatan = titik_terbaru.kecepatan
                status_truk.akurasi = titik_terbaru.akurasi
                status_truk.waktu_gps = titik_terbaru.waktu_gps
                if titik_terbaru.baterai is not None:
                    status_truk.baterai = titik_terbaru.baterai
                if titik_terbaru.sedang_dicas is not None:
                    status_truk.sedang_dicas = titik_terbaru.sedang_dicas
            if status_truk.sesi_id in (None, sesi.pk) or perbarui_posisi:
                status_truk.sesi = sesi
                status_truk.pengemudi = sesi.pengemudi
                status_truk.tahap = sesi.tahap
                status_truk.ritase_sesi = sesi.ritase
            status_truk.save()
            transaction.on_commit(siarkan_perubahan_armada)

        balasan = {
            "session_id": sesi.kode,
            "ack_seq": sesi.ack_seq,
            "pemuatan_terakhir_ms": state_akhir["pemuatan_terakhir_ms"],
            "status": sesi.tahap,
            "ritase": sesi.ritase,
            "perlu_dicek": sesi.perlu_dicek,
            **konfigurasi_telemetri(daftar_area),
        }
        return balasan, None, 200


def sidik_jari_monitoring_armada(ekspeditur=None):
    tutup_sesi_kedaluwarsa()
    status_qs = StatusTerakhirTruk.objects.all()
    shift_qs = SesiShift.objects.filter(simulasi=False)
    kejadian_qs = KejadianPerangkat.objects.filter(
        sesi__simulasi=False,
        sesi__selesai__isnull=True,
        jenis__in=JENIS_KENDALA_LAPANGAN,
    )
    if ekspeditur is not None:
        status_qs = status_qs.filter(truk__ekspeditur=ekspeditur)
        shift_qs = shift_qs.filter(ekspeditur=ekspeditur)
        kejadian_qs = kejadian_qs.filter(sesi__ekspeditur=ekspeditur)
    terbaru = status_qs.aggregate(maks=Max("waktu_terima"))["maks"]
    selesai_terbaru = shift_qs.aggregate(maks=Max("selesai"))["maks"]
    kejadian_terbaru = kejadian_qs.aggregate(maks=Max("dibuat_pada"))["maks"]
    aktif_jml = shift_qs.filter(selesai__isnull=True).count()
    ts_terima = int(terbaru.timestamp() * 1_000_000) if terbaru is not None else 0
    ts_selesai = int(selesai_terbaru.timestamp() * 1_000_000) if selesai_terbaru is not None else 0
    ts_kejadian = (
        int(kejadian_terbaru.timestamp() * 1_000_000) if kejadian_terbaru is not None else 0
    )
    return (ts_terima, ts_selesai, aktif_jml, ts_kejadian)


def data_monitoring_armada(ekspeditur=None, *, sertakan_geometri=True):
    sekarang = timezone.now()
    tutup_sesi_kedaluwarsa(sekarang)

    vendor_qs = Ekspeditur.objects.filter(aktif=True).order_by("pk")
    unit_qs = (
        Truk.objects.filter(aktif=True, ekspeditur__aktif=True)
        .select_related(
            "ekspeditur",
            "pengemudi_tetap",
            "status_terakhir__pengemudi",
            "status_terakhir__sesi",
        )
        .order_by("ekspeditur_id", "nomor")
    )
    if ekspeditur is not None:
        vendor_qs = vendor_qs.filter(pk=ekspeditur.pk)
        unit_qs = unit_qs.filter(ekspeditur=ekspeditur)

    daftar_vendor = list(vendor_qs.values_list("kode", "nama", "nama_singkat", "warna"))
    daftar_unit = list(unit_qs)
    hari_ini = timezone.localdate(sekarang).isoformat()
    sesi_aktif_per_truk = {
        sesi.truk_id: sesi
        for sesi in SesiShift.objects.filter(
            simulasi=False,
            selesai__isnull=True,
            truk_id__in=[u.pk for u in daftar_unit],
        ).select_related("pengemudi")
    }
    kendala_aktif_per_sesi = {}
    if sesi_aktif_per_truk:
        id_sesi_aktif = [sesi.pk for sesi in sesi_aktif_per_truk.values()]
        sudah_tercatat = set()
        for kej in KejadianPerangkat.objects.filter(
            sesi_id__in=id_sesi_aktif,
            jenis__in=JENIS_KENDALA_LAPANGAN,
        ).order_by("-waktu", "-pk"):
            if kej.sesi_id in sudah_tercatat:
                continue
            sudah_tercatat.add(kej.sesi_id)
            if kej.jenis != KejadianPerangkat.Jenis.KENDALA_SELESAI:
                kendala_aktif_per_sesi[kej.sesi_id] = {
                    "kode": kej.jenis,
                    "label": kej.get_jenis_display(),
                    "waktu": localtime(kej.waktu).isoformat(),
                }

    daftar_area = None
    if sertakan_geometri:
        area_aktif = ambil_area_aktif()
        daftar_area = [
            {
                "nama": f"{'Muat' if item.jenis == AreaOperasi.Jenis.MUAT else 'Bongkar'} · {item.nama}",
                "jenis": item.jenis,
                "posisi": (item.lat_pin, item.lon_pin),
                "poligon": item.poligon,
            }
            for item in area_aktif
            if item.jenis in (AreaOperasi.Jenis.MUAT, AreaOperasi.Jenis.BONGKAR)
        ]

    daftar_truk = []
    total_per_vendor = {}
    aktif_per_vendor = {}
    for unit in daftar_unit:
        kode_vendor = unit.ekspeditur.kode
        sesi_aktif = sesi_aktif_per_truk.get(unit.pk)
        sedang_aktif = sesi_aktif is not None
        total_per_vendor[kode_vendor] = total_per_vendor.get(kode_vendor, 0) + 1
        if sedang_aktif:
            aktif_per_vendor[kode_vendor] = aktif_per_vendor.get(kode_vendor, 0) + 1

        st = getattr(unit, "status_terakhir", None)
        if st is not None and st.sesi is not None and st.sesi.simulasi:
            st = None

        if sedang_aktif:
            sesi_acuan = sesi_aktif
            punya_posisi = (
                st is not None
                and st.sesi_id == sesi_aktif.pk
                and st.waktu_gps is not None
                and st.lat is not None
                and st.lon is not None
            )
        else:
            sesi_acuan = (
                st.sesi
                if st is not None and st.sesi is not None and not st.sesi.simulasi
                else None
            )
            punya_posisi = (
                st is not None
                and st.waktu_gps is not None
                and st.lat is not None
                and st.lon is not None
            )

        sopir_tetap = (
            unit.pengemudi_tetap
            if unit.pengemudi_tetap_id and unit.pengemudi_tetap and unit.pengemudi_tetap.aktif
            else None
        )
        sopir_acuan = (
            sesi_acuan.pengemudi
            if sesi_acuan is not None and sesi_acuan.pengemudi_id
            else (st.pengemudi if st is not None and st.pengemudi else sopir_tetap)
        )
        nama_sopir = sopir_acuan.nama if sopir_acuan is not None else None
        foto_sopir = url_foto_pengemudi(sopir_acuan)
        sumber_gps = (
            "perangkat"
            if (sesi_acuan is not None and sesi_acuan.kode.startswith("gps_"))
            or unit.pakai_gps_perangkat
            else "aplikasi"
        )
        mulai_iso = localtime(sesi_acuan.mulai).isoformat() if sesi_acuan is not None else None
        selesai_iso = (
            localtime(sesi_acuan.selesai).isoformat()
            if sesi_acuan is not None and sesi_acuan.selesai is not None
            else None
        )

        kendala_unit = (
            kendala_aktif_per_sesi.get(sesi_aktif.pk) if sedang_aktif else None
        )
        if not punya_posisi:
            item_truk = {
                "nomor": unit.nomor,
                "ekspeditur": kode_vendor,
                "posisi": None,
                "kecepatanKmh": None,
                "pengemudi": nama_sopir,
                "fotoPengemudi": foto_sopir,
                "sesiAktif": sedang_aktif,
                "mulaiSesi": mulai_iso,
                "selesaiSesi": selesai_iso,
                "ritase": sesi_acuan.ritase if sesi_acuan is not None else None,
                "kendala": kendala_unit,
                "sumberGps": sumber_gps,
                "nyata": True,
            }
        else:
            item_truk = {
                "nomor": unit.nomor,
                "ekspeditur": kode_vendor,
                "tahap": st.tahap,
                "posisi": [st.lat, st.lon],
                "arah": st.arah,
                "kecepatanKmh": round(max(0.0, float(st.kecepatan or 0.0)) * 3.6, 1),
                "ritase": st.ritase_sesi,
                "baterai": st.baterai,
                "terakhir": localtime(st.waktu_gps).isoformat(),
                "pengemudi": nama_sopir,
                "fotoPengemudi": foto_sopir,
                "sesiAktif": sedang_aktif,
                "mulaiSesi": mulai_iso,
                "selesaiSesi": selesai_iso,
                "kendala": kendala_unit,
                "sumberGps": sumber_gps,
                "nyata": True,
            }
        daftar_truk.append(item_truk)

    hasil = {
        "mode": "operasional",
        "waktu": localtime(sekarang).isoformat(),
        "hariIni": hari_ini,
        "cakupanVendor": ekspeditur is not None,
        "ekspeditur": [
            {
                "id": kode,
                "nama": nama,
                "singkat": singkat,
                "warna": warna,
                "aktif": aktif_per_vendor.get(kode, 0),
                "total": total_per_vendor.get(kode, 0),
            }
            for kode, nama, singkat, warna in daftar_vendor
        ],
        "truk": daftar_truk,
    }
    if sertakan_geometri:
        hasil["rute"] = RUTE
        hasil["cabangRute"] = CABANG_RUTE
        hasil["area"] = daftar_area
    return hasil


def ringkasan_sesi_shift(sesi):
    mulai = localtime(sesi.mulai)
    selesai = localtime(sesi.selesai)
    jam, menit = divmod(max(0, (selesai - mulai) // timedelta(minutes=1)), 60)
    kapasitas = float(sesi.truk.kapasitas) if sesi.truk.kapasitas is not None else 30.0
    return {
        "kode": sesi.kode,
        "pengemudi": sesi.pengemudi.nama,
        "nomor": sesi.truk.nomor,
        "mulai": mulai,
        "selesai": selesai,
        "lintas_hari": selesai.date() != mulai.date(),
        "durasi": f"{jam} j {menit:02d} m",
        "ritase": sesi.ritase,
        "estimasi_muatan": round(sesi.ritase * kapasitas),
        "perlu_dicek": bool(sesi.perlu_dicek),
    }


def jejak_gps_sesi(sesi):
    segmen = []
    titik_mentah = []
    waktu_sebelumnya = None
    ada_titik = False
    zona = timezone.get_current_timezone()
    titik = sesi.titik_gps.values_list(
        "lat", "lon", "waktu_gps", "kecepatan", "kualitas_buruk"
    )
    for lat, lon, waktu, kecepatan, kualitas_buruk in titik.iterator():
        ada_titik = True
        if kualitas_buruk:
            continue
        if waktu_sebelumnya is None or waktu - waktu_sebelumnya > timedelta(
            seconds=JEDA_DATA_TIDAK_LENGKAP_DETIK
        ):
            segmen.append([])
        segmen[-1].append([lat, lon])
        titik_mentah.append((lat, lon, waktu, kecepatan))
        waktu_sebelumnya = waktu

    batas_playback = 600
    jml_valid = len(titik_mentah)
    if jml_valid <= batas_playback:
        terpilih = titik_mentah
    else:
        langkah = (jml_valid - 1) / (batas_playback - 1)
        terpilih = [titik_mentah[round(i * langkah)] for i in range(batas_playback)]

    titik_waktu = [
        [
            round(lat, 6),
            round(lon, 6),
            localtime(waktu, zona).strftime("%H:%M:%S"),
            round(max(0.0, float(kecepatan or 0.0)) * 3.6, 1),
        ]
        for lat, lon, waktu, kecepatan in terpilih
    ]

    return {
        "segmen": segmen,
        "titik_waktu": titik_waktu,
        "ada_titik": ada_titik,
        "jumlah_jeda": max(0, len(segmen) - 1),
    }


def jejak_singkat_truk_aktif(nomor, ekspeditur=None, durasi_menit=25, batas_titik=120):
    sekarang = timezone.now()
    tutup_sesi_kedaluwarsa(sekarang)
    sesi_qs = SesiShift.objects.filter(
        simulasi=False,
        selesai__isnull=True,
        truk__nomor=nomor,
        truk__aktif=True,
        truk__ekspeditur__aktif=True,
    )
    if ekspeditur is not None:
        sesi_qs = sesi_qs.filter(ekspeditur=ekspeditur)
    sesi = sesi_qs.first()
    if sesi is None:
        return []

    batas_waktu = sekarang - timedelta(minutes=durasi_menit)
    mentah = list(
        sesi.titik_gps.filter(kualitas_buruk=False, waktu_gps__gte=batas_waktu)
        .order_by("waktu_gps", "seq")
        .values_list("lat", "lon")
    )
    if len(mentah) < 2:
        terbaru = list(
            sesi.titik_gps.filter(kualitas_buruk=False)
            .order_by("-waktu_gps", "-seq")
            .values_list("lat", "lon")[:20]
        )
        mentah = list(reversed(terbaru))

    jml = len(mentah)
    if jml <= batas_titik:
        terpilih = mentah
    else:
        langkah = (jml - 1) / (batas_titik - 1)
        terpilih = [mentah[round(i * langkah)] for i in range(batas_titik)]
    return [[round(lat, 6), round(lon, 6)] for lat, lon in terpilih]


NAMA_BULAN_INDONESIA = (
    "",
    "Januari",
    "Februari",
    "Maret",
    "April",
    "Mei",
    "Juni",
    "Juli",
    "Agustus",
    "September",
    "Oktober",
    "November",
    "Desember",
)

NAMA_HARI_KALENDER = ("Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min")


def sesi_shift_harian(tanggal, kode_ekspeditur=None, cari="", nama_ekspeditur=None):
    tutup_sesi_kedaluwarsa()
    zona = timezone.get_current_timezone()
    awal = datetime.combine(tanggal, time.min, tzinfo=zona)
    akhir = awal + timedelta(days=1)
    qs = (
        SesiShift.objects.filter(
            simulasi=False, mulai__gte=awal, mulai__lt=akhir, selesai__isnull=False
        )
        .select_related("pengemudi", "ekspeditur", "truk")
        .order_by("-mulai", "-pk")
    )
    if kode_ekspeditur is not None:
        qs = qs.filter(ekspeditur__kode=kode_ekspeditur)

    kata = cari.casefold()
    peta_nama = nama_ekspeditur or {}
    daftar_sesi = []
    for sesi in qs:
        nama_sopir = sesi.pengemudi.nama
        nomor = sesi.truk.nomor
        if kata and kata not in nama_sopir.casefold() and kata not in nomor.casefold():
            continue
        daftar_sesi.append(sesi)

    id_sesi_p2h = (
        set(
            KejadianPerangkat.objects.filter(
                sesi_id__in=[s.pk for s in daftar_sesi],
                jenis=KejadianPerangkat.Jenis.P2H_LAYAK,
            ).values_list("sesi_id", flat=True)
        )
        if daftar_sesi
        else set()
    )

    hasil = []
    for sesi in daftar_sesi:
        kode = sesi.ekspeditur.kode
        ringkasan = ringkasan_sesi_shift(sesi)
        ringkasan["p2h_layak"] = sesi.pk in id_sesi_p2h
        ringkasan["ekspeditur"] = (
            peta_nama.get(kode)
            or sesi.ekspeditur.nama_singkat
            or EKSPEDITUR.get(kode, ("", kode))[1]
        )
        hasil.append(ringkasan)
    return hasil


def kartu_sesi_armada_harian(
    tanggal,
    hari_ini,
    kode_ekspeditur=None,
    cari="",
    nama_ekspeditur=None,
    sesi_selesai=None,
):
    if sesi_selesai is None:
        sesi_selesai = sesi_shift_harian(
            tanggal, kode_ekspeditur, cari, nama_ekspeditur
        )
    else:
        tutup_sesi_kedaluwarsa()

    zona = timezone.get_current_timezone()
    awal = datetime.combine(tanggal, time.min, tzinfo=zona)
    akhir = awal + timedelta(days=1)
    sekarang = localtime(timezone.now(), zona)

    qs_aktif = SesiShift.objects.filter(
        simulasi=False,
        selesai__isnull=True,
        mulai__lt=akhir,
    ).select_related("pengemudi", "ekspeditur", "truk").order_by("-mulai", "-pk")
    if tanggal < hari_ini:
        qs_aktif = qs_aktif.filter(mulai__gte=awal)
    if kode_ekspeditur is not None:
        qs_aktif = qs_aktif.filter(ekspeditur__kode=kode_ekspeditur)

    kata = cari.casefold()
    peta_nama = nama_ekspeditur or {}
    sesi_aktif_terpilih = []
    for sesi in qs_aktif:
        nama_sopir = sesi.pengemudi.nama
        nomor = sesi.truk.nomor
        if kata and kata not in nama_sopir.casefold() and kata not in nomor.casefold():
            continue
        sesi_aktif_terpilih.append(sesi)

    id_aktif_p2h = (
        set(
            KejadianPerangkat.objects.filter(
                sesi_id__in=[s.pk for s in sesi_aktif_terpilih],
                jenis=KejadianPerangkat.Jenis.P2H_LAYAK,
            ).values_list("sesi_id", flat=True)
        )
        if sesi_aktif_terpilih
        else set()
    )

    kartu = []
    for sesi in sesi_aktif_terpilih:
        kode = sesi.ekspeditur.kode
        mulai = localtime(sesi.mulai, zona)
        jam, menit = divmod(max(0, (sekarang - mulai) // timedelta(minutes=1)), 60)
        kapasitas = float(sesi.truk.kapasitas) if sesi.truk.kapasitas is not None else 30.0
        label_vendor = (
            peta_nama.get(kode)
            or sesi.ekspeditur.nama_singkat
            or EKSPEDITUR.get(kode, ("", kode))[1]
        )
        kartu.append(
            {
                "kode": sesi.kode,
                "aktif": True,
                "pengemudi": sesi.pengemudi.nama,
                "nomor": sesi.truk.nomor,
                "ekspeditur": label_vendor,
                "ekspeditur_lengkap": sesi.ekspeditur.nama,
                "mulai": mulai,
                "selesai": None,
                "lintas_hari": False,
                "durasi": f"{jam} j {menit:02d} m",
                "ritase": sesi.ritase,
                "estimasi_muatan": round(sesi.ritase * kapasitas),
                "perlu_dicek": bool(sesi.perlu_dicek),
                "p2h_layak": sesi.pk in id_aktif_p2h,
            }
        )

    for item in sesi_selesai:
        kartu.append({**item, "aktif": False})

    return kartu


def _geser_bulan_kalender(tanggal_acuan, selisih_bulan, hari_ini):
    total_bulan = (tanggal_acuan.year * 12 + (tanggal_acuan.month - 1)) + selisih_bulan
    tahun_baru, indeks_bulan = divmod(total_bulan, 12)
    bulan_baru = indeks_bulan + 1
    hari_maks = calendar.monthrange(tahun_baru, bulan_baru)[1]
    target = date(tahun_baru, bulan_baru, min(tanggal_acuan.day, hari_maks))
    return min(target, hari_ini)


def kalender_sesi_bulanan(tanggal_dipilih, hari_ini, kode_ekspeditur=None):
    zona = timezone.get_current_timezone()
    tahun = tanggal_dipilih.year
    bulan = tanggal_dipilih.month
    awal_bulan = datetime(tahun, bulan, 1, 0, 0, tzinfo=zona)
    if bulan == 12:
        akhir_bulan = datetime(tahun + 1, 1, 1, 0, 0, tzinfo=zona)
    else:
        akhir_bulan = datetime(tahun, bulan + 1, 1, 0, 0, tzinfo=zona)

    qs = SesiShift.objects.filter(
        simulasi=False,
        mulai__gte=awal_bulan,
        mulai__lt=akhir_bulan,
    )
    if kode_ekspeditur is not None:
        qs = qs.filter(ekspeditur__kode=kode_ekspeditur)

    rekap_per_hari = {}
    for mulai_sesi, selesai_sesi, ritase_sesi in qs.values_list("mulai", "selesai", "ritase"):
        tgl_lokal = localtime(mulai_sesi, zona).date()
        entri = rekap_per_hari.setdefault(
            tgl_lokal, {"sesi": 0, "ritase": 0, "aktif": False}
        )
        entri["sesi"] += 1
        entri["ritase"] += int(ritase_sesi or 0)
        if selesai_sesi is None:
            entri["aktif"] = True

    if hari_ini.year == tahun and hari_ini.month == bulan:
        qs_aktif_lintas = SesiShift.objects.filter(
            simulasi=False,
            selesai__isnull=True,
            mulai__lt=akhir_bulan,
        )
        if kode_ekspeditur is not None:
            qs_aktif_lintas = qs_aktif_lintas.filter(ekspeditur__kode=kode_ekspeditur)
        if qs_aktif_lintas.exists():
            entri_kini = rekap_per_hari.setdefault(
                hari_ini, {"sesi": 0, "ritase": 0, "aktif": False}
            )
            entri_kini["aktif"] = True
            entri_kini["sesi"] = max(1, entri_kini["sesi"])

    minggu_mentah = calendar.Calendar(firstweekday=0).monthdatescalendar(tahun, bulan)
    daftar_minggu = []
    for baris in minggu_mentah:
        sel_minggu = []
        for tgl in baris:
            if tgl.month != bulan:
                sel_minggu.append({"dalam_bulan": False})
                continue
            info = rekap_per_hari.get(tgl)
            if info and (info["ritase"] > 0 or info["aktif"]):
                indikator = "hijau"
            elif info and info["sesi"] > 0:
                indikator = "abu"
            else:
                indikator = ""
            sel_minggu.append(
                {
                    "dalam_bulan": True,
                    "tanggal": tgl,
                    "tanggal_iso": tgl.isoformat(),
                    "angka": tgl.day,
                    "dipilih": tgl == tanggal_dipilih,
                    "hari_ini": tgl == hari_ini,
                    "bisa_diklik": tgl <= hari_ini,
                    "indikator": indikator,
                    "jumlah_sesi": info["sesi"] if info else 0,
                    "jumlah_ritase": info["ritase"] if info else 0,
                    "ada_aktif": bool(info["aktif"]) if info else False,
                }
            )
        daftar_minggu.append(sel_minggu)

    tgl_sebelum = _geser_bulan_kalender(tanggal_dipilih, -1, hari_ini)
    bisa_berikut = (tahun, bulan) < (hari_ini.year, hari_ini.month)
    tgl_berikut = _geser_bulan_kalender(tanggal_dipilih, 1, hari_ini) if bisa_berikut else None

    return {
        "judul_bulan": f"{NAMA_BULAN_INDONESIA[bulan]} {tahun}",
        "nama_hari": NAMA_HARI_KALENDER,
        "minggu": daftar_minggu,
        "tanggal_sebelum": tgl_sebelum,
        "tanggal_berikut": tgl_berikut,
    }
