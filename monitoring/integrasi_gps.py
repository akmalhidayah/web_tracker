from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import ipaddress
import math
import re
from secrets import token_hex
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import NAMESPACE_DNS, uuid5

import requests
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.timezone import localtime

from .models import Ekspeditur, Pengemudi, PenugasanTruk, SesiShift, StatusTerakhirTruk, Truk
from .telemetri import (
    _serialisasi_state_mesin,
    _state_mesin_awal,
    siarkan_perubahan_armada,
    simpan_paket_telemetri,
    tutup_sesi_kedaluwarsa,
)

BATAS_DIAM_TUTUP_OTOMATIS = timedelta(hours=4)
_CACHE_SESI_API: dict[int, tuple[str, float]] = {}
_HOST_TERLARANG = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "db", "web", "caddy"}


class KesalahanIntegrasiGps(Exception):
    pass


@dataclass(frozen=True)
class BacaanUnitGps:
    pengenal: tuple[str, ...]
    label_unit: str
    lat: float
    lon: float
    kecepatan_mps: float
    arah: float
    waktu_gps: datetime
    acc_nyala: bool | None


def normalisasi_kunci_unit(teks: str | None) -> str:
    if not teks:
        return ""
    return re.sub(r"[^A-Z0-9]", "", str(teks).upper())


def validasi_url_gps_eksternal(url: str) -> str:
    bersih = (url or "").strip()
    if not bersih:
        raise KesalahanIntegrasiGps("URL Endpoint API GPS belum diisi.")
    bagian = urlsplit(bersih)
    host = (bagian.hostname or "").strip().lower()
    if not host or bagian.username or bagian.password:
        raise KesalahanIntegrasiGps("Format URL Endpoint API GPS tidak valid.")

    boleh_http_lokal = settings.DEBUG and host in {"127.0.0.1", "localhost"}
    if bagian.scheme != "https" and not boleh_http_lokal:
        raise KesalahanIntegrasiGps("URL Endpoint API GPS wajib menggunakan HTTPS.")

    if not boleh_http_lokal:
        if host in _HOST_TERLARANG or host.endswith(".internal") or host.endswith(".local"):
            raise KesalahanIntegrasiGps("Host URL Endpoint API GPS tidak diizinkan.")
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        if ip is not None and (
            ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast
        ):
            raise KesalahanIntegrasiGps("Alamat IP privat/lokal tidak diizinkan untuk Endpoint API GPS.")
    return bersih


def _parse_angka(nilai) -> float | None:
    if nilai is None or isinstance(nilai, bool):
        return None
    if isinstance(nilai, (int, float)):
        f = float(nilai)
        return f if math.isfinite(f) else None
    teks = str(nilai).strip().replace(",", ".")
    if not teks:
        return None
    try:
        f = float(teks)
        return f if math.isfinite(f) else None
    except ValueError:
        return None


def _parse_koordinat(lat_mentah, lon_mentah) -> tuple[float, float] | None:
    lat = _parse_angka(lat_mentah)
    lon = _parse_angka(lon_mentah)
    if lat is None or lon is None:
        return None
    if abs(lat) > 90 or abs(lon) > 180:
        lat = lat / 1_000_000.0
        lon = lon / 1_000_000.0
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    if abs(lat) < 0.0001 and abs(lon) < 0.0001:
        return None
    return lat, lon


def _parse_waktu_gps(mentah, sekarang: datetime) -> datetime:
    if isinstance(mentah, (int, float)) and mentah > 1_000_000_000:
        ts = float(mentah)
        if ts > 1_000_000_000_000:
            ts /= 1000.0
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    elif isinstance(mentah, str) and mentah.strip():
        teks = mentah.strip()
        dt = None
        for calon in (teks, teks.replace(" ", "T")):
            try:
                dt = datetime.fromisoformat(calon.replace("Z", "+00:00"))
                break
            except ValueError:
                continue
        if dt is None:
            for pola in ("%d/%m/%Y %H:%M:%S", "%d-%m-%Y %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
                try:
                    dt = datetime.strptime(teks, pola)
                    break
                except ValueError:
                    continue
        if dt is None:
            return sekarang
        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt, timezone.get_current_timezone())
    else:
        return sekarang

    if dt > sekarang + timedelta(minutes=5):
        return sekarang
    if dt < sekarang - timedelta(days=2):
        return sekarang
    return dt


def _parse_acc(item: dict) -> bool | None:
    for kunci in ("acc", "ACC", "ignition", "engine", "engine_status", "acc_status"):
        if kunci in item and item[kunci] is not None:
            val = item[kunci]
            if isinstance(val, bool):
                return val
            teks = str(val).strip().upper()
            if teks in {"1", "ON", "TRUE", "HIDUP", "ACC ON", "ACTIVE"}:
                return True
            if teks in {"0", "OFF", "FALSE", "MATI", "ACC OFF", "INACTIVE"}:
                return False
    # Bitmask s1 pada beberapa server VMS: bit 1 menandakan ACC ON
    if "s1" in item:
        s1 = _parse_angka(item.get("s1"))
        if s1 is not None:
            return bool(int(s1) & 2)
    return None


def _ambil_nilai_pertama(item: dict, daftar_kunci: tuple[str, ...]):
    peta_kecil = {str(k).lower(): v for k, v in item.items()}
    for k in daftar_kunci:
        val = peta_kecil.get(k.lower())
        if val is not None and str(val).strip() != "":
            return val
    return None


def urai_daftar_posisi_gps(payload: object, sekarang: datetime | None = None) -> list[BacaanUnitGps]:
    acuan = sekarang or timezone.now()
    daftar_mentah = None
    if isinstance(payload, list):
        daftar_mentah = payload
    elif isinstance(payload, dict):
        for kunci in ("Data", "data", "vehicles", "units", "status", "infos", "rows", "list", "records", "result_data"):
            if isinstance(payload.get(kunci), list):
                daftar_mentah = payload[kunci]
                break
        if daftar_mentah is None and any(k in payload for k in ("lat", "latitude", "mlat", "nopol", "no_pol", "plate_no")):
            daftar_mentah = [payload]
    if not isinstance(daftar_mentah, list):
        return []

    hasil: list[BacaanUnitGps] = []
    for item in daftar_mentah:
        if not isinstance(item, dict):
            continue
        kandidat_id: list[str] = []
        label_utama = ""
        for k in (
            "nopol",
            "no_pol",
            "no_polisi",
            "plate_no",
            "plate",
            "car_plate",
            "license_plate",
            "vehiidno",
            "vid",
            "devidno",
            "device_id",
            "imei",
            "no_lambung",
            "hull_no",
            "vehicle_no",
            "unit_no",
        ):
            val = _ambil_nilai_pertama(item, (k,))
            if val is not None:
                teks = str(val).strip()
                norm = normalisasi_kunci_unit(teks)
                if norm and norm not in kandidat_id:
                    kandidat_id.append(norm)
                    if not label_utama:
                        label_utama = teks
        if not kandidat_id:
            continue

        lat_mentah = _ambil_nilai_pertama(item, ("lat", "latitude", "mlat", "weidu", "gps_lat", "y"))
        lon_mentah = _ambil_nilai_pertama(item, ("lon", "lng", "longitude", "mlng", "jingdu", "gps_lon", "gps_lng", "x"))
        koord = _parse_koordinat(lat_mentah, lon_mentah)
        if koord is None:
            continue

        spd_mentah = _parse_angka(_ambil_nilai_pertama(item, ("speed", "spd", "kecepatan", "sp", "velocity"))) or 0.0
        # Beberapa server VMS memakai satuan 1/10 km/j pada field `sp` bila nilainya besar
        if "sp" in item and "speed" not in item and spd_mentah > 160:
            spd_kmj = spd_mentah / 10.0
        else:
            spd_kmj = max(0.0, spd_mentah)
        kecepatan_mps = min(44.0, round(spd_kmj / 3.6, 2))

        arah_mentah = _parse_angka(_ambil_nilai_pertama(item, ("course", "direction", "heading", "arah", "brg", "hx"))) or 0.0
        arah = round(arah_mentah % 360.0, 1)

        waktu_mentah = _ambil_nilai_pertama(
            item,
            ("gps_time", "gpstime", "tgl_gps", "gt", "datetime", "time", "last_update", "timestamp"),
        )
        waktu_gps = _parse_waktu_gps(waktu_mentah, acuan)
        acc = _parse_acc(item)

        hasil.append(
            BacaanUnitGps(
                pengenal=tuple(kandidat_id),
                label_unit=label_utama or kandidat_id[0],
                lat=koord[0],
                lon=koord[1],
                kecepatan_mps=kecepatan_mps,
                arah=arah,
                waktu_gps=waktu_gps,
                acc_nyala=acc,
            )
        )
    return hasil


def _login_sesi_subuser(ekspeditur: Ekspeditur, base_url: str, sesi_http: requests.Session) -> str:
    sekarang_ts = timezone.now().timestamp()
    tersimpan = _CACHE_SESI_API.get(ekspeditur.pk)
    if tersimpan and tersimpan[1] > sekarang_ts:
        return tersimpan[0]

    bagian = urlsplit(base_url)
    akar = f"{bagian.scheme}://{bagian.netloc}"
    url_login = (
        base_url
        if "login" in bagian.path.lower()
        else f"{akar}/StandardApiAction_login.action"
    )
    resp = sesi_http.post(
        url_login,
        data={"account": ekspeditur.gps_api_username.strip(), "password": ekspeditur.gps_api_password},
        timeout=10,
        allow_redirects=False,
    )
    if resp.status_code != 200:
        raise KesalahanIntegrasiGps(f"Login akun API GPS ditolak (HTTP {resp.status_code}).")
    try:
        data = resp.json()
    except ValueError as err:
        raise KesalahanIntegrasiGps("Respons login API GPS bukan JSON yang valid.") from err
    token_sesi = data.get("jsession") or data.get("JSESSIONID") or data.get("token")
    if not isinstance(token_sesi, str) or not token_sesi.strip():
        kode = data.get("result")
        raise KesalahanIntegrasiGps(f"Gagal memperoleh sesi login API GPS (kode result: {kode}).")
    _CACHE_SESI_API[ekspeditur.pk] = (token_sesi.strip(), sekarang_ts + 1200)
    return token_sesi.strip()


def _header_autentikasi_token(token_mentah: str, host: str) -> dict[str, str]:
    bersih = token_mentah.strip()
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if bersih.lower().startswith("bearer "):
        nilai = bersih[7:].strip()
        headers["Authorization"] = f"Bearer {nilai}"
        headers["Token"] = nilai
    elif "easygo" in host.lower():
        headers["Token"] = bersih
    else:
        headers["Token"] = bersih
        headers["Authorization"] = f"Bearer {bersih}"
    return headers


def tarik_data_gps_eksternal(ekspeditur: Ekspeditur, daftar_nopol: list[str] | None = None) -> list[BacaanUnitGps]:
    if not ekspeditur.kredensial_gps_lengkap:
        raise KesalahanIntegrasiGps("URL Endpoint atau kredensial API GPS untuk ekspeditur ini belum dilengkapi.")
    url = validasi_url_gps_eksternal(ekspeditur.gps_api_url)
    bagian_url = urlsplit(url)
    host = bagian_url.hostname or ""

    try:
        with requests.Session() as sesi_http:
            if ekspeditur.gps_mode_auth == Ekspeditur.MetodeAuthGps.AKUN:
                token_sesi = _login_sesi_subuser(ekspeditur, url, sesi_http)
                akar = f"{bagian_url.scheme}://{bagian_url.netloc}"
                url_status = (
                    f"{akar}/StandardApiAction_vehicleStatus.action"
                    if "login" in bagian_url.path.lower() or bagian_url.path in ("", "/")
                    else url
                )
                params = {"jsession": token_sesi, "toMap": "2"}
                if daftar_nopol:
                    params["vehiIdno"] = ",".join(daftar_nopol)
                resp = sesi_http.get(url_status, params=params, timeout=12, allow_redirects=False)
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict) and data.get("result") == 5:
                        _CACHE_SESI_API.pop(ekspeditur.pk, None)
                        token_sesi = _login_sesi_subuser(ekspeditur, url, sesi_http)
                        params["jsession"] = token_sesi
                        resp = sesi_http.get(url_status, params=params, timeout=12, allow_redirects=False)
            else:
                headers = _header_autentikasi_token(ekspeditur.gps_api_token, host)
                body = {"list_nopol": daftar_nopol} if daftar_nopol else {}
                resp = sesi_http.post(url, json=body, headers=headers, timeout=12, allow_redirects=False)
                if resp.status_code in (404, 405):
                    headers_get = {k: v for k, v in headers.items() if k != "Content-Type"}
                    resp = sesi_http.get(url, headers=headers_get, timeout=12, allow_redirects=False)
    except KesalahanIntegrasiGps:
        raise
    except requests.RequestException as err:
        raise KesalahanIntegrasiGps(f"Server penyedia GPS belum dapat dihubungi ({type(err).__name__}).") from err
    except ValueError as err:
        raise KesalahanIntegrasiGps("Respons API penyedia GPS bukan format JSON yang valid.") from err

    if resp.status_code in (401, 403):
        raise KesalahanIntegrasiGps("Token / Kredensial API GPS ditolak (HTTP 401/403). Periksa kembali Token API.")
    if resp.status_code != 200:
        raise KesalahanIntegrasiGps(f"Endpoint API GPS mengembalikan HTTP {resp.status_code}.")

    try:
        payload = resp.json()
    except ValueError as err:
        raise KesalahanIntegrasiGps("Respons API penyedia GPS bukan format JSON yang valid.") from err

    if isinstance(payload, dict):
        kode_err = payload.get("ResponseCode") or payload.get("code")
        if kode_err not in (None, 0, 1, 200, "0", "1", "200", "OK", "ok"):
            pesan = payload.get("ResponseMsg") or payload.get("message") or f"Kode {kode_err}"
            raise KesalahanIntegrasiGps(f"API penyedia GPS menolak permintaan: {pesan}")

    return urai_daftar_posisi_gps(payload)


def peta_pencocokan_truk_gps(ekspeditur: Ekspeditur) -> dict[str, Truk]:
    daftar_truk = (
        Truk.objects.filter(ekspeditur=ekspeditur, aktif=True)
        .select_related("ekspeditur", "pengemudi_tetap")
        .order_by("pk")
    )
    peta: dict[str, Truk] = {}
    for truk in daftar_truk:
        if not truk.pakai_gps_perangkat:
            continue
        for mentah in (truk.id_gps_eksternal, truk.plat, truk.nomor):
            kunci = normalisasi_kunci_unit(mentah)
            if kunci and kunci not in peta:
                peta[kunci] = truk
    return peta


def _tentukan_pengemudi_untuk_truk_gps(truk: Truk) -> Pengemudi:
    kandidat: list[Pengemudi] = []
    if truk.pengemudi_tetap_id and truk.pengemudi_tetap and truk.pengemudi_tetap.aktif:
        if truk.pengemudi_tetap.ekspeditur_id == truk.ekspeditur_id:
            kandidat.append(truk.pengemudi_tetap)

    penugasan = (
        PenugasanTruk.objects.filter(
            truk=truk,
            berakhir__isnull=True,
            pengemudi__aktif=True,
            pengemudi__ekspeditur_id=truk.ekspeditur_id,
        )
        .select_related("pengemudi")
        .order_by("mulai")
    )
    for item in penugasan:
        if all(p.pk != item.pengemudi_id for p in kandidat):
            kandidat.append(item.pengemudi)

    for sopir in kandidat:
        sedang_pakai_truk_lain = (
            SesiShift.objects.filter(pengemudi=sopir, selesai__isnull=True)
            .exclude(truk=truk)
            .exists()
        )
        if not sedang_pakai_truk_lain:
            return sopir

    nama_otomatis = f"Unit GPS · {truk.nomor}"
    sopir_unit, _ = Pengemudi.objects.get_or_create(
        ekspeditur_id=truk.ekspeditur_id,
        nama=nama_otomatis,
        defaults={"aktif": True},
    )
    if not sopir_unit.aktif:
        sopir_unit.aktif = True
        sopir_unit.save(update_fields=["aktif"])
    return sopir_unit


def _tutup_sesi_gps_bila_perlu(sesi: SesiShift, bacaan: BacaanUnitGps, sekarang: datetime) -> bool:
    hari_mulai = localtime(sesi.mulai).date()
    hari_bacaan = localtime(bacaan.waktu_gps).date()
    ganti_hari = hari_bacaan > hari_mulai

    terakhir = sesi.waktu_titik_terakhir or sesi.mulai
    diam_lama = (
        (sekarang - terakhir) >= BATAS_DIAM_TUTUP_OTOMATIS
        and bacaan.acc_nyala is False
        and bacaan.kecepatan_mps < 0.5
    )
    if not (ganti_hari or diam_lama):
        return False

    waktu_tutup = terakhir if terakhir >= sesi.mulai else sesi.mulai
    sesi.selesai = min(sekarang, max(sesi.mulai, waktu_tutup))
    sesi.cara_selesai = SesiShift.CaraSelesai.OTOMATIS
    sesi.save(update_fields=["selesai", "cara_selesai"])
    StatusTerakhirTruk.objects.filter(truk_id=sesi.truk_id, sesi=sesi).update(sesi=None)
    return True


def proses_bacaan_gps_eksternal(
    ekspeditur: Ekspeditur,
    daftar_bacaan: list[BacaanUnitGps],
    sekarang: datetime | None = None,
) -> dict[str, int]:
    acuan = sekarang or timezone.now()
    tutup_sesi_kedaluwarsa(acuan)
    peta_truk = peta_pencocokan_truk_gps(ekspeditur)

    cocok = 0
    titik_masuk = 0
    sesi_dibuka = 0
    truk_sudah_diproses: set[int] = set()

    for bacaan in daftar_bacaan:
        truk = None
        for kunci in bacaan.pengenal:
            truk = peta_truk.get(kunci)
            if truk is not None:
                break
        if truk is None or truk.pk in truk_sudah_diproses:
            continue
        truk_sudah_diproses.add(truk.pk)
        cocok += 1

        with transaction.atomic():
            truk_kunci = Truk.objects.select_for_update().get(pk=truk.pk)
            sesi = (
                SesiShift.objects.select_for_update()
                .select_related("pengemudi", "truk")
                .filter(truk=truk_kunci, selesai__isnull=True)
                .first()
            )
            if sesi is not None and _tutup_sesi_gps_bila_perlu(sesi, bacaan, acuan):
                sesi = None

            if sesi is None:
                # Jangan membuka sesi baru bila kontak mesin mati dan kendaraan diam total
                if bacaan.acc_nyala is False and bacaan.kecepatan_mps < 0.8:
                    continue
                pengemudi = _tentukan_pengemudi_untuk_truk_gps(truk_kunci)
                instalasi = uuid5(NAMESPACE_DNS, f"gps-perangkat.tonasa.truk.{truk_kunci.pk}")
                try:
                    sesi = SesiShift.objects.create(
                        kode=f"gps_{token_hex(8)}",
                        pengemudi=pengemudi,
                        truk=truk_kunci,
                        ekspeditur=ekspeditur,
                        instalasi=instalasi,
                        mulai=min(acuan, bacaan.waktu_gps),
                        simulasi=False,
                        state_mesin=_serialisasi_state_mesin(_state_mesin_awal()),
                    )
                    sesi_dibuka += 1
                except IntegrityError:
                    continue

            # Hindari duplikasi titik dengan timestamp yang sama persis dari cache polling API
            if sesi.waktu_titik_terakhir is not None and bacaan.waktu_gps <= sesi.waktu_titik_terakhir:
                continue

            seq_baru = max(0, sesi.ack_seq + 1)
            akun_semu = SimpleNamespace(pengemudi_id=sesi.pengemudi_id)
            hasil, galat, status_http = simpan_paket_telemetri(
                akun_semu,
                kode_sesi=sesi.kode,
                truk_id=truk_kunci.pk,
                titik=[
                    {
                        "seq": seq_baru,
                        "t": bacaan.waktu_gps,
                        "lat": bacaan.lat,
                        "lon": bacaan.lon,
                        "acc": 8.0,
                        "spd": bacaan.kecepatan_mps,
                        "brg": bacaan.arah,
                        "bat": None,
                        "chg": bacaan.acc_nyala,
                    }
                ],
            )
            if status_http == 200 and hasil is not None and not galat:
                titik_masuk += 1

    if titik_masuk or sesi_dibuka:
        siarkan_perubahan_armada()

    return {
        "terbaca_api": len(daftar_bacaan),
        "unit_cocok": cocok,
        "titik_disimpan": titik_masuk,
        "sesi_baru": sesi_dibuka,
    }


def sinkronkan_gps_ekspeditur(ekspeditur: Ekspeditur) -> dict[str, object]:
    sekarang = timezone.now()
    peta_truk = peta_pencocokan_truk_gps(ekspeditur)
    daftar_plat = [
        (t.id_gps_eksternal or t.plat).strip()
        for t in {v.pk: v for v in peta_truk.values()}.values()
        if (t.id_gps_eksternal or t.plat).strip()
    ]
    try:
        daftar_bacaan = tarik_data_gps_eksternal(ekspeditur, daftar_nopol=daftar_plat or None)
        ringkasan = proses_bacaan_gps_eksternal(ekspeditur, daftar_bacaan, sekarang=sekarang)
        contoh_unit = [b.label_unit for b in daftar_bacaan[:6]]
        status_teks = (
            f"OK · {ringkasan['terbaca_api']} unit dari API GPS, "
            f"{ringkasan['unit_cocok']} cocok dengan Nomor Lambung, "
            f"{ringkasan['titik_disimpan']} titik baru."
        )
        Ekspeditur.objects.filter(pk=ekspeditur.pk).update(
            gps_sinkron_terakhir=sekarang,
            gps_status_terakhir=status_teks[:255],
        )
        ekspeditur.gps_sinkron_terakhir = sekarang
        ekspeditur.gps_status_terakhir = status_teks[:255]
        return {**ringkasan, "contoh_unit": contoh_unit, "pesan": status_teks}
    except KesalahanIntegrasiGps as err:
        pesan_err = f"Gagal · {err}"[:255]
        Ekspeditur.objects.filter(pk=ekspeditur.pk).update(
            gps_status_terakhir=pesan_err,
        )
        ekspeditur.gps_status_terakhir = pesan_err
        raise


def tes_koneksi_gps_eksternal(ekspeditur: Ekspeditur) -> dict[str, object]:
    daftar_bacaan = tarik_data_gps_eksternal(ekspeditur)
    peta_truk = peta_pencocokan_truk_gps(ekspeditur)
    cocok = sum(
        1
        for b in daftar_bacaan
        if any(k in peta_truk for k in b.pengenal)
    )
    contoh = [b.label_unit for b in daftar_bacaan[:8]]
    sekarang = timezone.now()
    pesan = f"Terhubung · {len(daftar_bacaan)} kendaraan terbaca dari API GPS ({cocok} cocok dengan Nomor Lambung)."
    Ekspeditur.objects.filter(pk=ekspeditur.pk).update(
        gps_sinkron_terakhir=sekarang,
        gps_status_terakhir=pesan[:255],
    )
    ekspeditur.gps_sinkron_terakhir = sekarang
    ekspeditur.gps_status_terakhir = pesan[:255]
    return {
        "terbaca_api": len(daftar_bacaan),
        "unit_cocok": cocok,
        "contoh_unit": contoh,
        "pesan": pesan,
    }


def sinkronkan_semua_gps_eksternal_aktif() -> list[tuple[str, str]]:
    hasil: list[tuple[str, str]] = []
    daftar = Ekspeditur.objects.filter(aktif=True, gps_api_aktif=True)
    for eksp in daftar:
        if not eksp.kredensial_gps_lengkap:
            continue
        try:
            info = sinkronkan_gps_ekspeditur(eksp)
            hasil.append((eksp.nama_singkat, str(info["pesan"])))
        except Exception as err:
            hasil.append((eksp.nama_singkat, f"Gagal: {err}"))
    return hasil
