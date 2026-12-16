from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone as dt_timezone
import ipaddress
import math
import re
from secrets import token_hex
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import NAMESPACE_DNS, uuid5
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import (
    Ekspeditur,
    Pengemudi,
    PenugasanTruk,
    SesiShift,
    StatusTerakhirTruk,
    TahapPerjalanan,
    Truk,
)
from .telemetri import (
    _serialisasi_state_mesin,
    _state_mesin_awal,
    ambil_area_aktif,
    siarkan_perubahan_armada,
    simpan_paket_telemetri,
    titik_dalam_poligon,
    tutup_sesi_kedaluwarsa,
)

ZONA_WIB = ZoneInfo("Asia/Jakarta")
ZONA_WITA = ZoneInfo("Asia/Makassar")
ZONA_WIT = ZoneInfo("Asia/Jayapura")

AKURASI_BAWAAN_GPS_PERANGKAT_M = 10.0
TIMEOUT_HTTP_GPS = (5, 12)
BATAS_DIAM_TUTUP_OTOMATIS = timedelta(hours=6)
BATAS_USIA_BACAAN_SESI_BARU = timedelta(hours=24)
_CACHE_SESI_API: dict[int, tuple[str, float]] = {}
_HOST_TERLARANG = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "db", "web", "caddy", "gps_worker"}
_AKHIRAN_SATUAN_KECEPATAN = re.compile(r"\s*(?:km/h|km/jam|km/j|kmh|kph)\s*$", re.IGNORECASE)

_KUNCI_PEMBUNGKUS_LIST = (
    "Data",
    "data",
    "Result",
    "result",
    "items",
    "vehicles",
    "positions",
    "units",
    "status",
    "infos",
    "rows",
    "list",
    "records",
    "result_data",
)

_KUNCI_PLAT_NOMOR = (
    "NoPol",
    "nopol",
    "no_pol",
    "no_polisi",
    "plat_nomor",
    "plat",
    "VehicleNo",
    "vehicle_no",
    "plate_no",
    "plate",
    "car_plate",
    "license_plate",
    "vehiidno",
)

_KUNCI_ID_PERANGKAT = (
    "uniqueId",
    "unique_id",
    "imei",
    "IMEI",
    "gps_sn",
    "sn",
    "device_id",
    "deviceId",
    "devidno",
    "terminal_id",
    "gps_id",
    "vid",
    "id",
)

_KUNCI_NOMOR_LAMBUNG = (
    "no_lambung",
    "nomor_lambung",
    "hull_no",
    "unit_no",
    "vehicle_code",
)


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
    akurasi_meter: float = AKURASI_BAWAAN_GPS_PERANGKAT_M
    kontak_mesin: bool | None = None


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
    teks = str(nilai).strip()
    if not teks:
        return None
    teks = _AKHIRAN_SATUAN_KECEPATAN.sub("", teks).strip().replace(",", ".")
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


def _parse_waktu_gps(mentah, sekarang: datetime, *, zona_naive=ZONA_WIB) -> datetime:
    acuan = (
        timezone.make_aware(sekarang, timezone.get_current_timezone())
        if timezone.is_naive(sekarang)
        else sekarang
    )
    if isinstance(mentah, (int, float)) and not isinstance(mentah, bool) and mentah > 1_000_000_000:
        ts = float(mentah)
        if ts > 1_000_000_000_000:
            ts /= 1000.0
        dt = datetime.fromtimestamp(ts, tz=dt_timezone.utc)
    elif isinstance(mentah, str) and mentah.strip():
        teks = mentah.strip()
        zona_eksplisit = None
        atas = teks.upper()
        for akhiran, zona_map in (
            (" WITA", ZONA_WITA),
            (" WIB", ZONA_WIB),
            (" WIT", ZONA_WIT),
            (" UTC", dt_timezone.utc),
            (" GMT", dt_timezone.utc),
        ):
            if atas.endswith(akhiran):
                teks = teks[: -len(akhiran)].strip()
                zona_eksplisit = zona_map
                break

        dt = None
        for calon in (teks, teks.replace(" ", "T")):
            calon_iso = calon[:-1] + "+00:00" if calon.endswith(("Z", "z")) else calon
            try:
                dt = datetime.fromisoformat(calon_iso)
                break
            except ValueError:
                continue
        if dt is None:
            for pola in (
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M:%S.%f",
                "%d/%m/%Y %H:%M:%S",
                "%d-%m-%Y %H:%M:%S",
                "%Y/%m/%d %H:%M:%S",
                "%d/%m/%Y %H:%M",
                "%Y-%m-%d %H:%M",
            ):
                try:
                    dt = datetime.strptime(teks, pola)
                    break
                except ValueError:
                    continue
        if dt is None:
            return acuan
        if timezone.is_naive(dt):
            # Server EasyGo mengirim naive timestamp dalam WIB (Asia/Jakarta, UTC+7).
            dt = dt.replace(tzinfo=zona_eksplisit or zona_naive)
    else:
        return acuan

    dt_lokal = dt.astimezone(timezone.get_current_timezone())
    if dt_lokal > acuan + timedelta(minutes=5):
        return acuan
    return dt_lokal


def _ambil_nilai_pertama(item: dict, daftar_kunci: tuple[str, ...]):
    for k in daftar_kunci:
        if k in item and item[k] is not None and str(item[k]).strip() != "":
            return item[k]
    peta_kecil = {str(k).lower(): v for k, v in item.items()}
    for k in daftar_kunci:
        val = peta_kecil.get(k.lower())
        if val is not None and str(val).strip() != "":
            return val
    return None


def _parse_acc(item: dict) -> bool | None:
    """Membaca status kunci kontak mesin (Acc/Ignition), BUKAN akurasi meter GPS."""
    val = _ambil_nilai_pertama(
        item,
        ("Acc", "acc", "ACC", "ignition", "engine", "engine_status", "acc_status", "status_mesin"),
    )
    if val is not None:
        if isinstance(val, bool):
            return val
        if isinstance(val, (int, float)):
            if val == 1:
                return True
            if val == 0:
                return False
        teks = str(val).strip().upper()
        if teks in {"1", "ON", "TRUE", "HIDUP", "ACC ON", "ACTIVE", "YA", "YES"}:
            return True
        if teks in {"0", "OFF", "FALSE", "MATI", "ACC OFF", "INACTIVE", "TIDAK", "NO"}:
            return False

    # Bitmask s1 pada beberapa server VMS: bit 1 menandakan ACC ON
    if "s1" in item:
        s1 = _parse_angka(item.get("s1"))
        if s1 is not None:
            return bool(int(s1) & 2)
    return None


def _parse_akurasi_meter(item: dict) -> float:
    """Membaca akurasi horizontal GPS dalam meter bila tersedia; tidak pernah membaca field Acc kontak mesin."""
    mentah = _ambil_nilai_pertama(
        item,
        ("accuracy", "gps_accuracy", "horizontal_accuracy", "akurasi", "hdop_meter"),
    )
    angka = _parse_angka(mentah)
    if angka is not None and 0.5 <= angka <= 5000.0:
        return round(angka, 2)
    return AKURASI_BAWAAN_GPS_PERANGKAT_M


def _normalisasi_item_traccar_client(item: dict) -> list[dict]:
    """Mengurai payload bersarang Traccar Client iOS/Android (`location.coords` atau `locations[]`)."""
    id_perangkat = (
        item.get("device_id")
        or item.get("deviceId")
        or item.get("id")
        or item.get("uniqueId")
    )
    daftar_loc = None
    if isinstance(item.get("locations"), list):
        daftar_loc = item["locations"]
    elif isinstance(item.get("location"), dict):
        daftar_loc = [item["location"]]
    elif isinstance(item.get("coords"), dict):
        daftar_loc = [item]

    if not daftar_loc:
        # Periksa atribut bersarang Traccar Server (`attributes.ignition` / `attributes.motion`)
        atribut = item.get("attributes")
        if isinstance(atribut, dict) and _parse_acc(item) is None:
            salinan = dict(item)
            if "ignition" in atribut:
                salinan["ignition"] = atribut["ignition"]
            elif atribut.get("motion") is True:
                salinan["ignition"] = True
                salinan["_kontak_diperkirakan"] = True
            return [salinan]
        return [item]

    hasil_norm: list[dict] = []
    for loc in daftar_loc:
        if not isinstance(loc, dict):
            continue
        coords = loc.get("coords") if isinstance(loc.get("coords"), dict) else loc
        spd_mps = _parse_angka(coords.get("speed"))
        spd_kmj = max(0.0, spd_mps) * 3.6 if (spd_mps is not None and spd_mps >= 0) else 0.0
        hdg = _parse_angka(coords.get("heading") if "heading" in coords else coords.get("course"))
        arah = hdg if (hdg is not None and hdg >= 0) else 0.0
        acc_m = _parse_angka(coords.get("accuracy"))
        bergerak = loc.get("is_moving")
        baterai_info = loc.get("battery") if isinstance(loc.get("battery"), dict) else {}
        dicas = baterai_info.get("is_charging")
        kontak_terukur = _parse_acc(loc)
        if kontak_terukur is None and coords is not loc:
            kontak_terukur = _parse_acc(coords)
        status_kontak = kontak_terukur
        if status_kontak is None and (bergerak is True or dicas is True or spd_kmj > 0.5):
            status_kontak = True

        datar = {
            "device_id": id_perangkat or loc.get("device_id") or loc.get("id"),
            "latitude": coords.get("latitude") if "latitude" in coords else coords.get("lat"),
            "longitude": coords.get("longitude") if "longitude" in coords else coords.get("lon"),
            "speed": round(spd_kmj, 3),
            "heading": arah,
            "gps_time": loc.get("timestamp") or item.get("timestamp"),
        }
        if acc_m is not None and acc_m > 0:
            datar["accuracy"] = acc_m
        if status_kontak is not None:
            datar["ignition"] = status_kontak
            if kontak_terukur is None:
                datar["_kontak_diperkirakan"] = True
        hasil_norm.append(datar)
    return hasil_norm or [item]


def _ekstrak_list_kendaraan(payload: object) -> list | None:
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return None

    for kunci in _KUNCI_PEMBUNGKUS_LIST:
        isi = payload.get(kunci)
        if isinstance(isi, list):
            return isi
    peta_kecil = {str(k).lower(): v for k, v in payload.items()}
    for kunci in _KUNCI_PEMBUNGKUS_LIST:
        isi = peta_kecil.get(kunci.lower())
        if isinstance(isi, list):
            return isi
    for kunci in _KUNCI_PEMBUNGKUS_LIST:
        isi = peta_kecil.get(kunci.lower())
        if isinstance(isi, dict):
            sub = _ekstrak_list_kendaraan(isi)
            if sub is not None:
                return sub

    semua_kunci_kecil = set(peta_kecil.keys())
    if ("location" in semua_kunci_kecil or "locations" in semua_kunci_kecil or "coords" in semua_kunci_kecil) and (
        semua_kunci_kecil & {"device_id", "deviceid", "id", "uniqueid"}
    ):
        return [payload]
    if semua_kunci_kecil & {"lat", "latitude", "mlat"} and semua_kunci_kecil & {
        "nopol",
        "no_pol",
        "plat_nomor",
        "vehicleno",
        "vehicle_no",
        "plate_no",
        "plate",
        "imei",
        "gps_sn",
        "device_id",
        "deviceid",
        "uniqueid",
        "id",
        "vehiidno",
    }:
        return [payload]
    return None


def urai_daftar_posisi_gps(payload: object, sekarang: datetime | None = None) -> list[BacaanUnitGps]:
    acuan = sekarang or timezone.now()
    daftar_mentah = _ekstrak_list_kendaraan(payload)
    if not isinstance(daftar_mentah, list):
        return []

    hasil: list[BacaanUnitGps] = []
    daftar_terurai: list[dict] = []
    for mentah_item in daftar_mentah:
        if isinstance(mentah_item, dict):
            daftar_terurai.extend(_normalisasi_item_traccar_client(mentah_item))

    for item in daftar_terurai:

        kandidat_id: list[str] = []
        label_plat = ""
        label_cadangan = ""

        # Prioritaskan ID perangkat/IMEI lalu Nomor Polisi lalu Nomor Lambung pada daftar pengenal
        for grup_kunci, adalah_plat in (
            (_KUNCI_ID_PERANGKAT, False),
            (_KUNCI_PLAT_NOMOR, True),
            (_KUNCI_NOMOR_LAMBUNG, False),
        ):
            for k in grup_kunci:
                val = _ambil_nilai_pertama(item, (k,))
                if val is None:
                    continue
                teks = str(val).strip()
                norm = normalisasi_kunci_unit(teks)
                if not norm:
                    continue
                if norm not in kandidat_id:
                    kandidat_id.append(norm)
                if adalah_plat and not label_plat:
                    label_plat = teks
                elif not label_cadangan:
                    label_cadangan = teks

        if not kandidat_id:
            continue
        label_utama = label_plat or label_cadangan or kandidat_id[0]

        lat_mentah = _ambil_nilai_pertama(
            item,
            ("Lat", "lat", "latitude", "Latitude", "mlat", "weidu", "gps_lat", "y"),
        )
        lon_mentah = _ambil_nilai_pertama(
            item,
            ("Lon", "Lng", "lon", "lng", "longitude", "Longitude", "mlng", "jingdu", "gps_lon", "gps_lng", "x"),
        )
        koord = _parse_koordinat(lat_mentah, lon_mentah)
        if koord is None:
            continue

        spd_mentah = (
            _parse_angka(
                _ambil_nilai_pertama(item, ("Speed", "speed", "spd", "kecepatan", "velocity", "sp"))
            )
            or 0.0
        )
        peta_kecil = {str(k).lower() for k in item.keys()}
        # Beberapa server VMS memakai satuan 1/10 km/j pada field `sp` bila nilainya besar
        if "sp" in peta_kecil and "speed" not in peta_kecil and spd_mentah > 160:
            spd_kmj = spd_mentah / 10.0
        else:
            spd_kmj = max(0.0, spd_mentah)
        # telemetri.py memproses kecepatan dalam m/s dan mengalikan 3.6 saat menampilkan km/jam di peta live
        kecepatan_mps = min(44.5, round(spd_kmj / 3.6, 4))

        arah_mentah = (
            _parse_angka(
                _ambil_nilai_pertama(
                    item,
                    ("Direction", "direction", "Course", "course", "Heading", "heading", "arah", "brg", "bearing", "hx"),
                )
            )
            or 0.0
        )
        arah = round(arah_mentah % 360.0, 1)

        waktu_utc_mentah = _ambil_nilai_pertama(item, ("GpsTimeUtc", "gps_time_utc", "gpstime_utc", "utc_time"))
        if waktu_utc_mentah is not None:
            waktu_gps = _parse_waktu_gps(waktu_utc_mentah, acuan, zona_naive=dt_timezone.utc)
        else:
            waktu_mentah = _ambil_nilai_pertama(
                item,
                (
                    "GpsTime",
                    "gps_time",
                    "gpstime",
                    "fixTime",
                    "fix_time",
                    "deviceTime",
                    "tgl_gps",
                    "gps_datetime",
                    "position_time",
                    "device_time",
                    "gt",
                    "datetime",
                    "time",
                    "last_update",
                    "server_time",
                    "timestamp",
                ),
            )
            waktu_gps = _parse_waktu_gps(waktu_mentah, acuan, zona_naive=ZONA_WIB)

        acc = _parse_acc(item)
        akurasi_m = _parse_akurasi_meter(item)

        hasil.append(
            BacaanUnitGps(
                pengenal=tuple(kandidat_id),
                label_unit=label_utama,
                lat=koord[0],
                lon=koord[1],
                kecepatan_mps=kecepatan_mps,
                arah=arah,
                waktu_gps=waktu_gps,
                acc_nyala=acc,
                akurasi_meter=akurasi_m,
                kontak_mesin=None if item.get("_kontak_diperkirakan") else acc,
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
        timeout=TIMEOUT_HTTP_GPS,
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


def _apakah_endpoint_easygo(url: str, penyedia: str = "") -> bool:
    bagian = urlsplit(url)
    host = (bagian.hostname or "").lower()
    jalur = (bagian.path or "").lower()
    nama_penyedia = (penyedia or "").lower()
    return (
        "easygo" in host
        or "easygo" in nama_penyedia
        or "lastposition" in jalur
    )


def _bersihkan_token_mentah(token_mentah: str) -> tuple[str, bool]:
    bersih = (token_mentah or "").strip()
    rendah = bersih.lower()
    if rendah.startswith("bearer "):
        return bersih[7:].strip(), True
    if rendah.startswith("token:"):
        return bersih[6:].strip(), False
    if rendah.startswith("token "):
        return bersih[6:].strip(), False
    return bersih, False


def _header_autentikasi_token(token_mentah: str, *, mode_easygo: bool) -> dict[str, str]:
    nilai, eksplisit_bearer = _bersihkan_token_mentah(token_mentah)
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if eksplisit_bearer:
        headers["Authorization"] = f"Bearer {nilai}"
        headers["Token"] = nilai
    elif mode_easygo:
        headers["Token"] = nilai
    else:
        headers["Token"] = nilai
        headers["Authorization"] = f"Bearer {nilai}"
        headers["X-API-Key"] = nilai
    return headers


def tarik_data_gps_eksternal(ekspeditur: Ekspeditur, daftar_nopol: list[str] | None = None) -> list[BacaanUnitGps]:
    if not ekspeditur.kredensial_gps_lengkap:
        raise KesalahanIntegrasiGps("URL Endpoint atau kredensial API GPS untuk ekspeditur ini belum dilengkapi.")
    url = validasi_url_gps_eksternal(ekspeditur.gps_api_url)
    bagian_url = urlsplit(url)
    mode_easygo = _apakah_endpoint_easygo(url, ekspeditur.gps_penyedia)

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
                resp = sesi_http.get(
                    url_status,
                    params=params,
                    timeout=TIMEOUT_HTTP_GPS,
                    allow_redirects=False,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict) and data.get("result") == 5:
                        _CACHE_SESI_API.pop(ekspeditur.pk, None)
                        token_sesi = _login_sesi_subuser(ekspeditur, url, sesi_http)
                        params["jsession"] = token_sesi
                        resp = sesi_http.get(
                            url_status,
                            params=params,
                            timeout=TIMEOUT_HTTP_GPS,
                            allow_redirects=False,
                        )
            else:
                headers = _header_autentikasi_token(ekspeditur.gps_api_token, mode_easygo=mode_easygo)
                headers_get = {k: v for k, v in headers.items() if k != "Content-Type"}
                body = {"list_nopol": daftar_nopol} if daftar_nopol else {}

                if mode_easygo:
                    # EasyGo Open API membutuhkan HTTP POST dengan body JSON {} dan header Token
                    resp = sesi_http.post(
                        url,
                        json=body,
                        headers=headers,
                        timeout=TIMEOUT_HTTP_GPS,
                        allow_redirects=False,
                    )
                    if not isinstance(resp.status_code, int) or resp.status_code in (404, 405):
                        resp = sesi_http.get(
                            url,
                            headers=headers_get,
                            timeout=TIMEOUT_HTTP_GPS,
                            allow_redirects=False,
                        )
                else:
                    # Vendor umum: coba GET terlebih dahulu, lalu fallback otomatis ke POST JSON {} bila 404/405
                    resp = sesi_http.get(
                        url,
                        headers=headers_get,
                        timeout=TIMEOUT_HTTP_GPS,
                        allow_redirects=False,
                    )
                    jalur_bersih = bagian_url.path.rstrip("/").lower()
                    if resp.status_code == 401 and jalur_bersih.endswith("/api/positions"):
                        # Traccar Server mendukung penukaran API token ke cookie sesi lewat /api/session?token=...
                        akar_traccar = f"{bagian_url.scheme}://{bagian_url.netloc}"
                        token_murni, _ = _bersihkan_token_mentah(ekspeditur.gps_api_token)
                        r_sesi = sesi_http.get(
                            f"{akar_traccar}/api/session",
                            params={"token": token_murni},
                            timeout=TIMEOUT_HTTP_GPS,
                            allow_redirects=False,
                        )
                        if r_sesi.status_code == 200:
                            resp = sesi_http.get(
                                url,
                                headers={"Accept": "application/json"},
                                timeout=TIMEOUT_HTTP_GPS,
                                allow_redirects=False,
                            )
                    elif not isinstance(resp.status_code, int) or resp.status_code in (400, 404, 405, 415):
                        resp = sesi_http.post(
                            url,
                            json=body,
                            headers=headers,
                            timeout=TIMEOUT_HTTP_GPS,
                            allow_redirects=False,
                        )
            if (
                resp.status_code == 200
                and bagian_url.path.rstrip("/").lower().endswith("/api/positions")
            ):
                # Perkaya daftar posisi Traccar Server (/api/positions) dengan uniqueId & name dari /api/devices
                try:
                    data_pos = resp.json()
                    if isinstance(data_pos, list) and any(
                        isinstance(p, dict) and "deviceId" in p and "uniqueId" not in p
                        for p in data_pos
                    ):
                        akar_traccar = f"{bagian_url.scheme}://{bagian_url.netloc}"
                        hdr_dev = (
                            {"Accept": "application/json"}
                            if sesi_http.cookies
                            else {
                                k: v
                                for k, v in _header_autentikasi_token(
                                    ekspeditur.gps_api_token, mode_easygo=False
                                ).items()
                                if k != "Content-Type"
                            }
                        )
                        r_dev = sesi_http.get(
                            f"{akar_traccar}/api/devices",
                            headers=hdr_dev,
                            timeout=TIMEOUT_HTTP_GPS,
                            allow_redirects=False,
                        )
                        peta_dev = {}
                        if r_dev.status_code == 200 and isinstance(r_dev.json(), list):
                            for d in r_dev.json():
                                if isinstance(d, dict) and "id" in d:
                                    peta_dev[d["id"]] = d
                        diperkaya = []
                        for p in data_pos:
                            if not isinstance(p, dict):
                                continue
                            salin_p = dict(p)
                            info_d = peta_dev.get(p.get("deviceId"))
                            if info_d:
                                if info_d.get("uniqueId"):
                                    salin_p["uniqueId"] = str(info_d["uniqueId"])
                                if info_d.get("name"):
                                    salin_p.setdefault("nopol", str(info_d["name"]))
                            # Traccar Server menyimpan speed dalam satuan knots (1 knot = 1.852 km/jam)
                            if "protocol" in salin_p and isinstance(salin_p.get("speed"), (int, float)):
                                salin_p["speed"] = round(float(salin_p["speed"]) * 1.852, 3)
                            diperkaya.append(salin_p)
                        return urai_daftar_posisi_gps(diperkaya)
                except Exception:
                    pass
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
        ada_response_code = "ResponseCode" in payload
        kode_err = payload["ResponseCode"] if ada_response_code else payload.get("code")
        pesan_resp = str(payload.get("ResponseMsg") or payload.get("message") or "").strip()
        # EasyGo mengembalikan HTTP 200 dengan ResponseCode=0 & Data=null saat Token tidak valid
        if ada_response_code and kode_err in (0, "0") and _ekstrak_list_kendaraan(payload) is None:
            if pesan_resp.lower() not in {"", "ok", "success", "berhasil", "no data"}:
                raise KesalahanIntegrasiGps(f"API penyedia GPS menolak permintaan: {pesan_resp}")
        if kode_err not in (None, 0, 1, 200, "0", "1", "200", "OK", "ok", True):
            raise KesalahanIntegrasiGps(
                f"API penyedia GPS menolak permintaan: {pesan_resp or f'Kode {kode_err}'}"
            )

    return urai_daftar_posisi_gps(payload)


def peta_pencocokan_truk_gps(ekspeditur: Ekspeditur) -> dict[str, Truk]:
    if not ekspeditur.aktif:
        return {}
    daftar_truk = [
        truk
        for truk in (
            Truk.objects.filter(ekspeditur=ekspeditur, aktif=True)
            .select_related("ekspeditur", "pengemudi_tetap")
            .order_by("pk")
        )
        if truk.pakai_gps_perangkat
    ]
    peta: dict[str, Truk] = {}
    # Prioritas 1: ID Alat / IMEI khusus, Prioritas 2: Nomor Polisi (termasuk normalisasi tanpa spasi), Prioritas 3: Nomor Lambung
    for atribut in ("id_gps_eksternal", "plat", "nomor"):
        for truk in daftar_truk:
            kunci = normalisasi_kunci_unit(getattr(truk, atribut, ""))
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


def _boleh_tutup_sesi_gps_parkir_lama(
    sesi: SesiShift,
    bacaan: BacaanUnitGps,
    sekarang: datetime,
    daftar_area,
) -> bool:
    """
    Sesi GPS eksternal berjalan kontinu tanpa pemotongan jam shift / pergantian hari.
    Sesi hanya ditutup rapi apabila truk benar-benar parkir mesin mati dalam waktu sangat lama,
    berstatus KOSONG (tidak sedang mengangkut muatan / habis muat), dan berada di luar poligon area.
    """
    if sesi.tahap != TahapPerjalanan.KOSONG:
        return False
    state_mentah = sesi.state_mesin if isinstance(sesi.state_mesin, dict) else {}
    if state_mentah.get("siklus_muat") is not None or state_mentah.get("masuk_area") is not None:
        return False

    terakhir = sesi.waktu_titik_terakhir or sesi.mulai
    diam_lama = (
        (sekarang - terakhir) >= BATAS_DIAM_TUTUP_OTOMATIS
        and bacaan.acc_nyala is False
        and bacaan.kecepatan_mps < 0.5
    )
    if not diam_lama:
        return False

    for area in daftar_area:
        if area.jenis in (AreaOperasiJenis_MUAT := "muat", "bongkar"):
            if titik_dalam_poligon(bacaan.lat, bacaan.lon, area.poligon):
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
    if not peta_truk:
        return {
            "terbaca_api": len(daftar_bacaan),
            "unit_cocok": 0,
            "titik_disimpan": 0,
            "sesi_baru": 0,
        }

    daftar_area = ambil_area_aktif()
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

        try:
            with transaction.atomic():
                truk_kunci = (
                    Truk.objects.select_for_update()
                    .select_related("ekspeditur", "pengemudi_tetap")
                    .filter(pk=truk.pk, ekspeditur=ekspeditur, aktif=True)
                    .first()
                )
                if truk_kunci is None or not truk_kunci.pakai_gps_perangkat:
                    continue

                sesi = (
                    SesiShift.objects.select_for_update()
                    .select_related("pengemudi", "truk")
                    .filter(truk=truk_kunci, selesai__isnull=True)
                    .first()
                )
                if sesi is not None:
                    # Anti-Double Counting: bila truk masih memiliki sesi aktif dari aplikasi HP (shf_*),
                    # jangan menyuntikkan titik GPS eksternal atau membuka sesi kembar.
                    if not sesi.kode.startswith("gps_"):
                        continue
                    if _boleh_tutup_sesi_gps_parkir_lama(sesi, bacaan, acuan, daftar_area):
                        sesi = None

                if sesi is None:
                    # Jangan membuka sesi baru dari posisi cache kadaluwarsa (>24 jam) atau saat mesin mati & diam
                    if bacaan.waktu_gps < acuan - BATAS_USIA_BACAAN_SESI_BARU:
                        continue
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

                # Hindari duplikasi titik dengan timestamp yang sama/mundur dari cache polling API
                if sesi.waktu_titik_terakhir is not None and bacaan.waktu_gps <= sesi.waktu_titik_terakhir:
                    continue

                seq_baru = max(0, sesi.ack_seq + 1)
                akun_semu = SimpleNamespace(pengemudi_id=sesi.pengemudi_id, _internal_gps_eksternal=True)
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
                            "acc": bacaan.akurasi_meter,
                            "spd": bacaan.kecepatan_mps,
                            "brg": bacaan.arah,
                            "bat": None,
                            "chg": bacaan.acc_nyala,
                            "kontak_mesin": bacaan.kontak_mesin,
                        }
                    ],
                )
                if status_http == 200 and hasil is not None and not galat:
                    titik_masuk += 1
        except Exception:
            # Jangan pernah menghentikan sinkronisasi unit lain bila terjadi anomali pada 1 unit
            continue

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
    try:
        # Tarik seluruh unit pada token vendor (body JSON {}) lalu cocokkan lokal dengan normalisasi plat/IMEI
        daftar_bacaan = tarik_data_gps_eksternal(ekspeditur)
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
    daftar = Ekspeditur.objects.filter(aktif=True, gps_api_aktif=True).order_by("pk")
    for eksp in daftar:
        if not eksp.kredensial_gps_lengkap:
            continue
        try:
            info = sinkronkan_gps_ekspeditur(eksp)
            hasil.append((eksp.nama_singkat, str(info["pesan"])))
        except Exception as err:
            hasil.append((eksp.nama_singkat, f"Gagal: {err}"))
    return hasil
