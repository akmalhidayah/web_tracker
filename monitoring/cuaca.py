import math

import requests
from django.core.cache import cache
from django.utils import timezone

from .models import AreaOperasi


URL_OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
URL_NOMINATIM_REVERSE = "https://nominatim.openstreetmap.org/reverse"
KUNCI_CACHE_CUACA = "cuaca_koridor_tonasa_v3"
KUNCI_CACHE_CUACA_CADANGAN = "cuaca_koridor_tonasa_cadangan_v3"
KUNCI_CACHE_CUACA_GAGAL = "cuaca_koridor_tonasa_gagal_v3"
TTL_SEGAR_DETIK = 900
TTL_CADANGAN_DETIK = 21600
TTL_GAGAL_DETIK = 90
TTL_DAERAH_DETIK = 604800

KOORDINAT_BAWAAN = {
    "muat": (-4.7849, 119.6192, "Tambang Tonasa"),
    "bongkar": (-4.8035, 119.5050, "Dermaga Biringkassi"),
}
LOKASI_DEFAULT_SOPIR = "Bungoro, Kab. Pangkep"

# Peta referensi kecamatan & kabupaten/kota Sulawesi Selatan sebagai cadangan instan bila geocoder eksternal lambat/offline.
DAFTAR_KECAMATAN_SULSEL = (
    (-4.7849, 119.6192, 4.5, "Biring Ere, Kab. Pangkep"),
    (-4.8035, 119.5050, 4.0, "Biringkassi, Kab. Pangkep"),
    (-4.8065, 119.5610, 5.5, "Bungoro, Kab. Pangkep"),
    (-4.8350, 119.5460, 5.5, "Pangkajene, Kab. Pangkep"),
    (-4.8390, 119.5930, 6.0, "Minasatene, Kab. Pangkep"),
    (-4.9010, 119.6290, 7.0, "Balocci, Kab. Pangkep"),
    (-4.7560, 119.5490, 6.0, "Labakkang, Kab. Pangkep"),
    (-4.7020, 119.5650, 6.5, "Ma'rang, Kab. Pangkep"),
    (-4.6390, 119.5720, 6.5, "Segeri, Kab. Pangkep"),
    (-4.5850, 119.5850, 6.5, "Mandalle, Kab. Pangkep"),
    (-4.7750, 119.7250, 8.0, "Tondong Tallasa, Kab. Pangkep"),
    (-4.9770, 119.5740, 7.5, "Bontoa, Kab. Maros"),
    (-5.0050, 119.5720, 7.5, "Turikale, Kab. Maros"),
    (-5.0640, 119.5520, 7.5, "Mandai, Kab. Maros"),
    (-5.0950, 119.4950, 6.5, "Biringkanaya, Kota Makassar"),
    (-5.1350, 119.4920, 6.0, "Tamalanrea, Kota Makassar"),
)

DAFTAR_KABUPATEN_SULSEL = (
    (-4.7900, 119.5800, 26.0, "Kab. Pangkep"),
    (-5.0100, 119.6200, 26.0, "Kab. Maros"),
    (-5.1470, 119.4320, 16.0, "Kota Makassar"),
    (-4.4100, 119.6200, 32.0, "Kab. Barru"),
    (-4.0100, 119.6300, 16.0, "Kota Parepare"),
    (-5.3100, 119.5500, 28.0, "Kab. Gowa"),
    (-5.4200, 119.4500, 24.0, "Kab. Takalar"),
    (-4.5400, 120.1500, 42.0, "Kab. Bone"),
    (-4.3300, 119.8800, 28.0, "Kab. Soppeng"),
)

PETA_KODE_WMO = {
    0: ("Cerah", "cerah"),
    1: ("Cerah berawan", "cerah_berawan"),
    2: ("Berawan", "berawan"),
    3: ("Berawan tebal", "berawan"),
    45: ("Berkabut", "kabut"),
    48: ("Berkabut tebal", "kabut"),
    51: ("Gerimis ringan", "gerimis"),
    53: ("Gerimis", "gerimis"),
    55: ("Gerimis rapat", "gerimis"),
    56: ("Gerimis dingin", "gerimis"),
    57: ("Gerimis dingin", "gerimis"),
    61: ("Hujan ringan", "hujan"),
    63: ("Hujan sedang", "hujan"),
    65: ("Hujan lebat", "hujan_lebat"),
    66: ("Hujan dingin", "hujan"),
    67: ("Hujan lebat", "hujan_lebat"),
    71: ("Hujan es ringan", "hujan"),
    73: ("Hujan es", "hujan_lebat"),
    75: ("Hujan es lebat", "hujan_lebat"),
    77: ("Butiran es", "hujan"),
    80: ("Hujan lokal", "hujan"),
    81: ("Hujan sedang", "hujan"),
    82: ("Hujan deras", "hujan_lebat"),
    85: ("Hujan deras", "hujan_lebat"),
    86: ("Hujan sangat deras", "hujan_lebat"),
    95: ("Hujan petir", "petir"),
    96: ("Badai petir", "petir"),
    99: ("Badai petir lebat", "petir"),
}


def _jarak_km(lat1, lon1, lat2, lon2):
    rad = math.pi / 180.0
    dlat = (lat2 - lat1) * rad
    dlon = (lon2 - lon1) * rad
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1 * rad) * math.cos(lat2 * rad) * math.sin(dlon / 2) ** 2
    )
    return 6371.0 * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _normalisasi_koordinat_sopir(lat_mentah, lon_mentah):
    if lat_mentah is None or lon_mentah is None:
        return None
    try:
        lat = float(lat_mentah)
        lon = float(lon_mentah)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return None
    # Batas wajar wilayah Indonesia agar tidak dapat disalahgunakan untuk koordinat sembarang.
    if not (-12.0 <= lat <= 7.0 and 94.0 <= lon <= 142.0):
        return None
    return round(lat, 3), round(lon, 3)


def _format_kabupaten_kota(teks_mentah):
    teks = (teks_mentah or "").strip()
    if not teks:
        return ""
    rendah = teks.casefold()
    if "pangkajene" in rendah or rendah == "pangkep":
        return "Kab. Pangkep"
    if rendah.startswith("kota "):
        return f"Kota {teks[5:].strip()}"
    if rendah.startswith("kabupaten "):
        return f"Kab. {teks[10:].strip()}"
    if rendah.startswith("kab. "):
        return teks
    return f"Kab. {teks}"


def _bersihkan_nama_lokal(teks_mentah):
    teks = (teks_mentah or "").strip()
    for awalan in ("Kecamatan ", "Kec. ", "Kelurahan ", "Kel. ", "Desa "):
        if teks.casefold().startswith(awalan.casefold()):
            teks = teks[len(awalan) :].strip()
    return teks


def _cadangan_nama_wilayah(lat, lon):
    terdekat_kec = None
    jarak_min_kec = float("inf")
    for lat_k, lon_k, radius_km, label in DAFTAR_KECAMATAN_SULSEL:
        j = _jarak_km(lat, lon, lat_k, lon_k)
        if j <= radius_km and j < jarak_min_kec:
            jarak_min_kec = j
            terdekat_kec = label
    if terdekat_kec:
        return terdekat_kec

    terdekat_kab = None
    jarak_min_kab = float("inf")
    for lat_b, lon_b, radius_km, label in DAFTAR_KABUPATEN_SULSEL:
        j = _jarak_km(lat, lon, lat_b, lon_b)
        if j <= radius_km and j < jarak_min_kab:
            jarak_min_kab = j
            terdekat_kab = label
    return terdekat_kab or LOKASI_DEFAULT_SOPIR


def _nama_daerah_koordinat(lat, lon):
    kunci = f"nama_daerah_cuaca_v1:{lat:.2f}:{lon:.2f}"
    tersimpan = cache.get(kunci)
    if isinstance(tersimpan, str) and tersimpan:
        return tersimpan

    kunci_gagal = "nama_daerah_cuaca_nominatim_gagal_v1"
    if not cache.get(kunci_gagal):
        try:
            respons = requests.get(
                URL_NOMINATIM_REVERSE,
                params={
                    "format": "jsonv2",
                    "lat": f"{lat:.4f}",
                    "lon": f"{lon:.4f}",
                    "zoom": "14",
                    "addressdetails": "1",
                    "accept-language": "id",
                },
                timeout=2.2,
                headers={
                    "Accept": "application/json",
                    "User-Agent": "TrackerClinkerTonasa/1.0 (https://tracker.dept-pmms.com)",
                },
            )
            respons.raise_for_status()
            data = respons.json()
            alamat = data.get("address") if isinstance(data, dict) else None
            if isinstance(alamat, dict):
                daerah = ""
                for kolom in (
                    "village",
                    "suburb",
                    "town",
                    "city_district",
                    "municipality",
                    "hamlet",
                    "neighbourhood",
                ):
                    kandidat = _bersihkan_nama_lokal(alamat.get(kolom))
                    if kandidat:
                        daerah = kandidat
                        break

                kab_mentah = ""
                if alamat.get("city"):
                    kota = str(alamat["city"]).strip()
                    kab_mentah = kota if kota.casefold().startswith("kota ") else f"Kota {kota}"
                elif alamat.get("county") or alamat.get("regency"):
                    kab_mentah = _format_kabupaten_kota(
                        alamat.get("county") or alamat.get("regency")
                    )
                elif alamat.get("state_district"):
                    kab_mentah = _format_kabupaten_kota(alamat.get("state_district"))

                if daerah and kab_mentah and daerah.casefold() not in kab_mentah.casefold():
                    label = f"{daerah}, {kab_mentah}"
                elif kab_mentah:
                    label = kab_mentah
                elif daerah:
                    label = daerah
                elif alamat.get("state"):
                    label = str(alamat["state"]).strip()
                else:
                    label = ""

                if label:
                    cache.set(kunci, label, timeout=TTL_DAERAH_DETIK)
                    return label
        except Exception:
            cache.set(kunci_gagal, True, timeout=120)

    cadangan = _cadangan_nama_wilayah(lat, lon)
    cache.set(kunci, cadangan, timeout=3600)
    return cadangan


def _titik_koridor():
    hasil = dict(KOORDINAT_BAWAAN)
    try:
        for area in AreaOperasi.objects.filter(aktif=True, jenis__in=("muat", "bongkar")):
            label_bawaan = KOORDINAT_BAWAAN[area.jenis][2]
            nama_bersih = (area.nama or "").replace("Muat ·", "").replace("Bongkar ·", "").strip()
            hasil[area.jenis] = (float(area.lat), float(area.lon), nama_bersih or label_bawaan)
    except Exception:
        pass
    return hasil["muat"], hasil["bongkar"]


def _urai_titik_cuaca(item, nama_lokasi, jam_wita):
    saat_ini = item.get("current") if isinstance(item, dict) else None
    if not isinstance(saat_ini, dict):
        return None
    suhu = saat_ini.get("temperature_2m")
    kode = saat_ini.get("weather_code")
    if not isinstance(suhu, (int, float)) or not isinstance(kode, (int, float)):
        return None

    kondisi, kategori = PETA_KODE_WMO.get(int(kode), ("Berawan", "berawan"))
    angin = saat_ini.get("wind_speed_10m")
    angin_kmh = max(0, round(float(angin))) if isinstance(angin, (int, float)) else 0
    siang = bool(saat_ini.get("is_day", 1))

    peluang_hujan = 0
    per_jam = item.get("hourly")
    if isinstance(per_jam, dict):
        daftar_peluang = per_jam.get("precipitation_probability")
        if isinstance(daftar_peluang, list) and 0 <= jam_wita < len(daftar_peluang):
            nilai_peluang = daftar_peluang[jam_wita]
            if isinstance(nilai_peluang, (int, float)):
                peluang_hujan = max(0, min(100, round(float(nilai_peluang))))

    return {
        "nama": nama_lokasi,
        "suhu_c": round(float(suhu)),
        "kondisi": kondisi,
        "kategori": kategori,
        "peluang_hujan": peluang_hujan,
        "angin_kmh": angin_kmh,
        "siang": siang,
    }


def _susun_pesan_k3(*daftar_titik):
    valid = [t for t in daftar_titik if isinstance(t, dict)]
    kategori_set = {t["kategori"] for t in valid}
    peluang_maks = max((t["peluang_hujan"] for t in valid), default=0)
    angin_maks = max((t["angin_kmh"] for t in valid), default=0)
    suhu_maks = max((t["suhu_c"] for t in valid), default=28)

    if kategori_set & {"petir", "hujan_lebat"}:
        return (
            "bahaya",
            "Hujan lebat di koridor rute · Nyalakan lampu utama, kurangi kecepatan & pastikan terpal bak clinker tertutup rapat.",
        )
    if kategori_set & {"hujan", "gerimis"}:
        return (
            "waspada",
            "Jalur hauling basah · Jaga jarak pengereman aman & periksa kerapatan terpal penutup clinker.",
        )
    if kategori_set & {"kabut"}:
        return (
            "waspada",
            "Jarak pandang berkurang · Nyalakan lampu dekat dan hindari mendahului di tikungan jalur tambang.",
        )
    if peluang_maks >= 65 or angin_maks >= 32:
        return (
            "waspada",
            "Potensi hujan/angin dermaga cukup tinggi · Pastikan ikatan terpal bak clinker kencang sebelum jalan.",
        )
    if suhu_maks >= 33:
        return (
            "normal",
            "Cuaca terik di koridor tambang · Pastikan air radiator aman & cukupi air minum selama shift.",
        )
    return (
        "normal",
        "Cuaca rute kondusif · Patuhi batas kecepatan operasional & gunakan sabuk keselamatan.",
    )


def _ambil_dasar_koridor():
    segar = cache.get(KUNCI_CACHE_CUACA)
    if isinstance(segar, dict):
        return segar

    if cache.get(KUNCI_CACHE_CUACA_GAGAL):
        cadangan = cache.get(KUNCI_CACHE_CUACA_CADANGAN)
        return cadangan if isinstance(cadangan, dict) else None

    (lat_m, lon_m, nama_m), (lat_b, lon_b, nama_b) = _titik_koridor()
    try:
        respons = requests.get(
            URL_OPEN_METEO,
            params={
                "latitude": f"{lat_m:.4f},{lat_b:.4f}",
                "longitude": f"{lon_m:.4f},{lon_b:.4f}",
                "current": "temperature_2m,weather_code,wind_speed_10m,is_day",
                "hourly": "precipitation_probability",
                "forecast_days": "1",
                "timezone": "Asia/Makassar",
            },
            timeout=3.5,
            headers={"Accept": "application/json", "User-Agent": "TrackerClinkerTonasa/1.0"},
        )
        respons.raise_for_status()
        mentah = respons.json()
        if not isinstance(mentah, list) or len(mentah) < 2:
            raise ValueError("Format respons cuaca koridor tidak lengkap.")

        sekarang_wita = timezone.localtime()
        jam_wita = sekarang_wita.hour
        info_muat = _urai_titik_cuaca(mentah[0], nama_m, jam_wita)
        info_bongkar = _urai_titik_cuaca(mentah[1], nama_b, jam_wita)
        if info_muat is None or info_bongkar is None:
            raise ValueError("Data titik cuaca tidak valid.")

        tingkat, pesan_k3 = _susun_pesan_k3(info_muat, info_bongkar)
        hasil = {
            "tersedia": True,
            "diperbarui": f"{sekarang_wita:%H:%M} WITA",
            "tingkat": tingkat,
            "pesan_k3": pesan_k3,
            "lokasi_anda": {**info_muat, "nama": LOKASI_DEFAULT_SOPIR},
            "muat": info_muat,
            "bongkar": info_bongkar,
        }
        cache.set(KUNCI_CACHE_CUACA, hasil, timeout=TTL_SEGAR_DETIK)
        cache.set(KUNCI_CACHE_CUACA_CADANGAN, hasil, timeout=TTL_CADANGAN_DETIK)
        return hasil
    except Exception:
        cache.set(KUNCI_CACHE_CUACA_GAGAL, True, timeout=TTL_GAGAL_DETIK)
        cadangan = cache.get(KUNCI_CACHE_CUACA_CADANGAN)
        return cadangan if isinstance(cadangan, dict) else None


def _ambil_titik_lokal(lat_bulat, lon_bulat, label_lokasi):
    kunci = f"cuaca_lokal_v2:{lat_bulat:.2f}:{lon_bulat:.2f}"
    segar = cache.get(kunci)
    if isinstance(segar, dict):
        return {**segar, "nama": label_lokasi}
    if cache.get(KUNCI_CACHE_CUACA_GAGAL):
        return None
    try:
        respons = requests.get(
            URL_OPEN_METEO,
            params={
                "latitude": f"{lat_bulat:.2f}",
                "longitude": f"{lon_bulat:.2f}",
                "current": "temperature_2m,weather_code,wind_speed_10m,is_day",
                "hourly": "precipitation_probability",
                "forecast_days": "1",
                "timezone": "Asia/Makassar",
            },
            timeout=3.0,
            headers={"Accept": "application/json", "User-Agent": "TrackerClinkerTonasa/1.0"},
        )
        respons.raise_for_status()
        mentah = respons.json()
        objek = mentah[0] if isinstance(mentah, list) and mentah else mentah
        info = _urai_titik_cuaca(objek, label_lokasi, timezone.localtime().hour)
        if info is not None:
            cache.set(kunci, info, timeout=TTL_SEGAR_DETIK)
        return info
    except Exception:
        return None


def ambil_cuaca_koridor_tonasa(lat_sopir=None, lon_sopir=None):
    dasar = _ambil_dasar_koridor()
    if dasar is None:
        return {"tersedia": False}

    koordinat = _normalisasi_koordinat_sopir(lat_sopir, lon_sopir)
    if koordinat is None:
        return dasar

    lat_s, lon_s = koordinat
    (lat_m, lon_m, _), (lat_b, lon_b, _) = _titik_koridor()
    jarak_muat = _jarak_km(lat_s, lon_s, lat_m, lon_m)
    jarak_bongkar = _jarak_km(lat_s, lon_s, lat_b, lon_b)
    label_daerah = _nama_daerah_koordinat(lat_s, lon_s)

    if jarak_muat <= 3.5:
        lokasi_anda = {**dasar["muat"], "nama": label_daerah}
    elif jarak_bongkar <= 3.5:
        lokasi_anda = {**dasar["bongkar"], "nama": label_daerah}
    else:
        lokasi_anda = _ambil_titik_lokal(round(lat_s, 2), round(lon_s, 2), label_daerah) or {
            **dasar["muat"],
            "nama": label_daerah,
        }

    tingkat, pesan_k3 = _susun_pesan_k3(lokasi_anda, dasar["muat"], dasar["bongkar"])
    return {
        **dasar,
        "tingkat": tingkat,
        "pesan_k3": pesan_k3,
        "lokasi_anda": lokasi_anda,
    }
