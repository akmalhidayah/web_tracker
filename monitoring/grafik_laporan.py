def grafik_armada(baris, total):
    """Siapkan koordinat SVG. Unit armada dan ritase memakai skala terpisah."""
    bawah, tinggi = 158, 132
    kiri = 44
    lebar_plot = max(172, 94 * len(baris))
    bagian = 5

    def sumbu(maksimum):
        minimum = max(1, (maksimum + bagian - 1) // bagian)
        orde = 10 ** (len(str(minimum)) - 1)
        langkah = next(orde * angka for angka in (1, 2, 5, 10) if orde * angka >= minimum)
        return lambda nilai: bawah - round(tinggi * nilai / (langkah * bagian))

    maksimum_unit = max((max(item["ready"], item["operasi"]) for item in baris), default=0)
    y_unit = sumbu(maksimum_unit)
    y_ritase = sumbu(max((item["ritase"] for item in baris), default=0))

    def batang(nilai, x):
        y = y_unit(nilai)
        label_di_dalam = bawah - y >= 20
        return {
            "x": x, "y": y, "nilai": nilai, "tinggi": bawah - y,
            "label_x": x + 11,
            "label_y": bawah - 6 if label_di_dalam else y - 5,
            "label_di_dalam": label_di_dalam,
        }

    grup = []
    for indeks, item in enumerate(baris):
        x = kiri + round((indeks + .5) * lebar_plot / len(baris))
        ritase_y = y_ritase(item["ritase"])
        grup.append({
            "nama": item["nama"], "singkat": item["singkat"], "x": x,
            "ready": batang(item["ready"], x - 25),
            "operasi": batang(item["operasi"], x + 3),
            "utilisasi": item["utilisasi"], "ritase": item["ritase"],
            "ritase_y": ritase_y, "ritase_label_y": ritase_y - 13,
        })

    return {
        "lebar": lebar_plot + 2 * kiri,
        "lebar_minimum": lebar_plot + kiri,
        "per_ekspeditur": grup,
        "garis_ritase": " ".join(f'{g["x"]},{g["ritase_y"]}' for g in grup),
        "total": total,
    }


def grafik_tren_7_hari(tren):
    """Bangun koordinat SVG batang volume (ton) & garis ritase (ret) 7 hari terakhir."""
    hari = tren["hari"]
    bawah, tinggi = 152, 118
    kiri = 36
    lebar_kolom = 76
    lebar_plot = lebar_kolom * len(hari)
    bagian = 4

    def sumbu(maksimum):
        minimum = max(1, (maksimum + bagian - 1) // bagian)
        orde = 10 ** (len(str(minimum)) - 1)
        langkah = next(orde * angka for angka in (1, 2, 5, 10) if orde * angka >= minimum)
        return lambda nilai: bawah - round(tinggi * nilai / (langkah * bagian))

    y_vol = sumbu(max((item["volume"] for item in hari), default=0))
    y_rit = sumbu(max((item["ritase"] for item in hari), default=0))

    titik_hari = []
    for idx, item in enumerate(hari):
        x = kiri + round((idx + 0.5) * lebar_kolom)
        vy = y_vol(item["volume"])
        ry = y_rit(item["ritase"])
        tinggi_batang = max(2, bawah - vy) if item["volume"] > 0 else 0
        titik_hari.append(
            {
                **item,
                "x": x,
                "batang_x": x - 18,
                "batang_y": bawah - tinggi_batang,
                "batang_tinggi": tinggi_batang,
                "vol_label": f'{item["volume"]:,}'.replace(",", "."),
                "vol_label_y": (bawah - 6) if tinggi_batang >= 22 else (bawah - tinggi_batang - 5),
                "vol_di_dalam": tinggi_batang >= 22,
                "rit_y": ry,
                "rit_label_y": ry - 11,
            }
        )

    return {
        **tren,
        "lebar": lebar_plot + 2 * kiri,
        "lebar_minimum": lebar_plot + kiri,
        "titik": titik_hari,
        "garis_ritase": " ".join(f'{t["x"]},{t["rit_y"]}' for t in titik_hari),
        "total_volume_str": f'{tren["total_volume"]:,}'.replace(",", "."),
    }
