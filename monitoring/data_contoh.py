from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


WAKTU_CONTOH = datetime(2026, 11, 17, 13, 0, tzinfo=ZoneInfo("Asia/Makassar"))

EKSPEDITUR = {
    "fajar": ("PT. Fajar Trans Sejahtera", "Fajar Trans"),
    "koperasi": ("Koperasi Produsen Karyawan Semen Tonasa", "Koperasi ST"),
    "topabiring": ("PT. Topabiring Trans Logistik", "Topabiring"),
    "prima": ("PT. Prima Karya Manunggal", "Prima Karya"),
    "tambahan": ("Armada Tambahan", "Armada Tambahan"),
}

# Ready, operasi, ritase, volume (ton penuh), dan target (ton) dari laporan.
LAPORAN = {
    "fajar": (45, 38, 68, 2288, 6075),
    "koperasi": (17, 11, 21, 611, 2040),
    "topabiring": (12, 10, 21, 627, 1800),
    "prima": (15, 10, 17, 513, 2250),
    "tambahan": (5, 0, 0, 0, 600),
}

TARGET_RITASE_CONTOH = {
    "fajar": 203, "koperasi": 68, "topabiring": 60, "prima": 75, "tambahan": 20,
}

# Volume ton penuh, armada operasi, dan jumlah ritase dari laporan harian.
LAPORAN_HARIAN = {
    date(2026, 11, 13): {
        "fajar": (6490, 46, 186), "koperasi": (1329, 15, 45),
        "topabiring": (1616, 12, 55), "prima": (2549, 16, 85),
        "tambahan": (181, 3, 6),
    },
    date(2026, 11, 14): {
        "fajar": (6801, 43, 208), "koperasi": (1821, 17, 63),
        "topabiring": (1690, 11, 59), "prima": (1829, 15, 62),
        "tambahan": (189, 3, 7),
    },
    date(2026, 11, 15): {
        "fajar": (6753, 50, 187), "koperasi": (2054, 17, 72),
        "topabiring": (1221, 8, 40), "prima": (1751, 11, 59),
        "tambahan": (89, 3, 3),
    },
    date(2026, 11, 16): {
        "fajar": (4819, 47, 141), "koperasi": (781, 15, 26),
        "topabiring": (986, 10, 33), "prima": (1749, 12, 58),
        "tambahan": (0, 0, 0),
    },
    WAKTU_CONTOH.date(): {
        kode: (volume, operasi, ritase)
        for kode, (_, operasi, ritase, volume, _) in LAPORAN.items()
    },
}

# Koordinat pin hasil mapping.
AREA = [
    {
        "nama": "Muat · Area Pengangkutan Clinker PT. Semen Tonasa",
        "jenis": "muat",
        "posisi": (-4.7849554, 119.6192747),
    },
    {
        "nama": "Bongkar · Area Pembongkaran Clinker PT. Semen Tonasa",
        "jenis": "bongkar",
        "posisi": (-4.817798227401875, 119.48166950161819),
    },
]

# Rute demo berdasarkan OSRM/FOSSGIS dan data jalan OpenStreetMap.
# Segmen dari ujung jalan servis ke titik bongkar mengikuti garis dermaga pada peta.
RUTE = (
    AREA[0]["posisi"],
    (-4.787019, 119.619387), (-4.787206, 119.618777), (-4.788369, 119.618620),
    (-4.787516, 119.617588), (-4.787467, 119.615357), (-4.788838, 119.615167),
    (-4.789808, 119.611832), (-4.799642, 119.607357), (-4.800599, 119.606003),
    (-4.802312, 119.597268), (-4.800588, 119.587864), (-4.801320, 119.580551),
    (-4.806854, 119.573131), (-4.809870, 119.557159), (-4.812198, 119.553396),
    (-4.813123, 119.549421), (-4.814974, 119.545397), (-4.813215, 119.540819),
    (-4.8146665, 119.5221265), (-4.8161176, 119.5034342),
    (-4.8162035, 119.5022881), (-4.8168396, 119.4938008),
    (-4.816887, 119.493670), (-4.817560, 119.485430),
    (-4.817530, 119.485300), AREA[1]["posisi"],
)

# Dua jalur alternatif keluar-masuk Area Muat yang bertemu dan menyatu di Jalan Utama.
CABANG_RUTE = (
    # Jalur Atas (lewat jalur utara dekat area bengkel/truk -> Jalan Utama -> menyatu di RUTE[7])
    (
        AREA[0]["posisi"],
        (-4.784945, 119.618373),
        (-4.784640, 119.617800),
        (-4.783676, 119.616450),
        (-4.783676, 119.615921),
        (-4.783692, 119.615330),
        (-4.783686, 119.614557),
        (-4.784736, 119.614080),
        (-4.785914, 119.613563),
        (-4.787156, 119.612985),
        (-4.788377, 119.612448),
        (-4.789234, 119.612056),
        (-4.789808, 119.611832),
    ),
    # Jalur Tengah (lewat jalan tengah pabrik -> simpang tengah Jalan Utama)
    (
        (-4.784945, 119.618373),
        (-4.785405, 119.616350),
        (-4.785405, 119.616028),
        (-4.785539, 119.615835),
        (-4.785807, 119.615599),
        (-4.786128, 119.615303),
        (-4.786450, 119.615030),
        (-4.786664, 119.614917),
        (-4.786878, 119.614955),
        (-4.787139, 119.615062),
        (-4.787237, 119.614579),
        (-4.787215, 119.614042),
        (-4.787274, 119.613505),
        (-4.787156, 119.612985),
    ),
)

# Nomor lambung, ekspeditur, tahap, posisi, umur dalam menit, ritase, baterai.
TRUK = (
    ("DT-31", "fajar", "muat", RUTE[0], 2, 3, 84),
    ("DT-32", "fajar", "bermuatan", RUTE[7], 3, 2, 91),
    ("DT-51", "koperasi", "kosong", RUTE[9], 3, 3, 77),
    ("DT-52", "koperasi", "bermuatan", RUTE[11], 2, 2, 86),
    ("DT-03", "topabiring", "kosong", RUTE[13], 1, 2, 74),
    ("DT-07", "topabiring", "bongkar", AREA[1]["posisi"], 2, 3, 92),
    ("DT-61", "prima", "bermuatan", RUTE[14], 2, 2, 58),
    ("DT-63", "prima", "kosong", RUTE[18], 4, 2, 71),
    ("DT-91", "tambahan", "kosong", RUTE[19], 15, 1, 49),
    ("DT-92", "tambahan", "bermuatan", RUTE[10], 3, 2, 82),
)

# Sesi selesai simulasi. Nama dan nomor lambung mengikuti akun serta armada demo.
# Pengemudi, ekspeditur, nomor lambung, jam mulai WITA, jam selesai WITA, ritase.
SESI_ARMADA_CONTOH = {
    WAKTU_CONTOH.date(): (
        ("Rahmat", "topabiring", "DT-07", time(6, 0), time(9, 25), 3),
        ("Rahmat", "topabiring", "DT-03", time(9, 50), time(12, 20), 2),
        ("Hasan", "fajar", "DT-31", time(5, 55), time(9, 15), 3),
        ("Hasan", "fajar", "DT-32", time(9, 35), time(12, 40), 2),
        ("Yusuf", "koperasi", "DT-51", time(6, 10), time(10, 5), 3),
        ("Yusuf", "koperasi", "DT-52", time(10, 24), time(12, 52), 2),
        ("Andi", "prima", "DT-61", time(6, 20), time(9, 40), 2),
        ("Andi", "prima", "DT-63", time(10, 0), time(12, 35), 2),
        ("Dedi", "tambahan", "DT-91", time(7, 0), time(9, 30), 1),
        ("Dedi", "tambahan", "DT-92", time(9, 50), time(12, 30), 2),
    ),
    WAKTU_CONTOH.date() - timedelta(days=1): (
        ("Rahmat", "topabiring", "DT-07", time(22, 15), time(2, 30), 3),
    ),
}


def sesi_armada_contoh(tanggal, kode_ekspeditur, cari, nama_ekspeditur):
    hasil = []
    kata = cari.casefold()
    kapasitas_ton = 30
    for pengemudi, kode, nomor, jam_mulai, jam_selesai, ritase in SESI_ARMADA_CONTOH.get(tanggal, ()):
        if kode_ekspeditur is not None and kode != kode_ekspeditur:
            continue
        if kata not in pengemudi.casefold() and kata not in nomor.casefold():
            continue
        mulai = datetime.combine(tanggal, jam_mulai, WAKTU_CONTOH.tzinfo)
        selesai = datetime.combine(tanggal, jam_selesai, WAKTU_CONTOH.tzinfo)
        if selesai < mulai:
            selesai += timedelta(days=1)
        jam, menit = divmod((selesai - mulai) // timedelta(minutes=1), 60)
        hasil.append({
            "pengemudi": pengemudi,
            "ekspeditur": nama_ekspeditur.get(kode, EKSPEDITUR[kode][1]),
            "nomor": nomor,
            "mulai": mulai,
            "selesai": selesai,
            "lintas_hari": selesai.date() != tanggal,
            "durasi": f"{jam} j {menit:02d} m",
            "ritase": ritase,
            "estimasi_muatan": ritase * kapasitas_ton,
        })
    return sorted(hasil, key=lambda sesi: sesi["mulai"], reverse=True)


def data_peta(daftar_ekspeditur, daftar_truk):
    posisi_contoh = {
        (nomor, kode): {
            "tahap": tahap,
            "posisi": posisi,
            "ritase": ritase,
            "baterai": baterai,
            "terakhir": (WAKTU_CONTOH - timedelta(minutes=umur)).isoformat(),
        }
        for nomor, kode, tahap, posisi, umur, ritase, baterai in TRUK
    }
    return {
        "waktu": WAKTU_CONTOH.isoformat(),
        "ekspeditur": [
            {"id": kode, "nama": nama, "singkat": singkat, "warna": warna}
            for kode, nama, singkat, warna in daftar_ekspeditur
        ],
        "rute": RUTE,
        "cabangRute": CABANG_RUTE,
        "area": AREA,
        "truk": [
            {
                "nomor": nomor,
                "ekspeditur": kode,
                **posisi_contoh.get((nomor.upper(), kode), {"posisi": None}),
            }
            for nomor, kode in daftar_truk
        ],
    }
