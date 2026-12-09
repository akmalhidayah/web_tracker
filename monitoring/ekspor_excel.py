from datetime import datetime, time, timedelta
from io import BytesIO
import math
import re
from xml.sax.saxutils import escape
import zipfile

from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from django.utils.timezone import localtime

from .models import KejadianPerangkat, RitasePerjalanan


_KONTROL_XML_ILEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_AWALAN_FORMULA_BERBAHAYA = ("=", "+", "-", "@")
_KARAKTER_NAMA_FILE = re.compile(r"[^A-Za-z0-9._-]+")
_KARAKTER_SHEET_ILEGAL = re.compile(r"[:\\/?*\[\]]+")

JENIS_KENDALA_LAPANGAN = (
    KejadianPerangkat.Jenis.KENDALA_BAN_MESIN,
    KejadianPerangkat.Jenis.KENDALA_ANTREAN,
    KejadianPerangkat.Jenis.KENDALA_JALAN,
    KejadianPerangkat.Jenis.ISTIRAHAT,
    KejadianPerangkat.Jenis.KENDALA_SELESAI,
)


def _nama_kolom(indeks_satu: int) -> str:
    hasil = []
    n = indeks_satu
    while n > 0:
        n, sisa = divmod(n - 1, 26)
        hasil.append(chr(65 + sisa))
    return "".join(reversed(hasil))


def _sanitasi_teks(nilai) -> str:
    teks = _KONTROL_XML_ILEGAL.sub("", str(nilai if nilai is not None else ""))
    potong_kiri = teks.lstrip()
    # Cegah Formula / CSV-Spreadsheet Injection (=, +, -, @) di Excel & Google Sheets.
    if potong_kiri.startswith(_AWALAN_FORMULA_BERBAHAYA):
        teks = "'" + teks
    return teks


def _format_menit_ringkas(menit_float):
    if menit_float is None:
        return "—"
    bulat = round(menit_float, 1)
    if bulat >= 60:
        jam = int(bulat // 60)
        sisa = round(bulat - jam * 60)
        return f"{jam} j {sisa:02d} m"
    teks = f"{bulat:.1f}".replace(".", ",")
    if teks.endswith(",0"):
        teks = teks[:-2]
    return f"{teks} mnt"


def analitik_cycle_time(tanggal, kode_ekspeditur=None, cari=""):
    """Hitung metrik durasi Muat, Hauling, Bongkar, dan titik antrean terpadat."""
    zona = timezone.get_current_timezone()
    awal = datetime.combine(tanggal, time.min, tzinfo=zona)
    akhir = awal + timedelta(days=1)

    qs = (
        RitasePerjalanan.objects.filter(
            Q(
                sesi__selesai__isnull=False,
                sesi__mulai__gte=awal,
                sesi__mulai__lt=akhir,
            )
            | Q(
                sesi__kode__startswith="gps_",
                keluar_bongkar__gte=awal,
                keluar_bongkar__lt=akhir,
            ),
            sesi__simulasi=False,
        )
        .select_related("sesi__pengemudi", "sesi__ekspeditur", "truk")
        .order_by("sesi__mulai", "sesi__pk", "urutan")
    )
    if kode_ekspeditur is not None:
        qs = qs.filter(sesi__ekspeditur__kode=kode_ekspeditur)

    kata = cari.strip().casefold()
    rincian = []
    per_vendor = {}

    for item in qs:
        nomor = item.truk.nomor
        sopir_obj = getattr(item.sesi, "pengemudi", None) if getattr(item.sesi, "pengemudi_id", None) else None
        sopir = (getattr(sopir_obj, "nama", None) or "").strip() or f"Unit GPS · {nomor}"
        if kata and kata not in sopir.casefold() and kata not in nomor.casefold():
            continue

        muat_mnt = max(0.0, (item.keluar_muat - item.masuk_muat).total_seconds() / 60.0)
        jalan_mnt = max(0.0, (item.masuk_bongkar - item.keluar_muat).total_seconds() / 60.0)
        bongkar_mnt = max(0.0, (item.keluar_bongkar - item.masuk_bongkar).total_seconds() / 60.0)
        siklus_mnt = max(0.0, (item.keluar_bongkar - item.masuk_muat).total_seconds() / 60.0)
        ton = float(item.ton_estimasi) if item.ton_estimasi is not None else (
            float(item.truk.kapasitas) if item.truk.kapasitas is not None else 30.0
        )
        nama_vendor = item.sesi.ekspeditur.nama
        singkat_vendor = item.sesi.ekspeditur.nama_singkat

        rincian.append(
            {
                "kode_sesi": item.sesi.kode,
                "nomor": nomor,
                "pengemudi": sopir,
                "ekspeditur": singkat_vendor,
                "ekspeditur_lengkap": nama_vendor,
                "urutan": item.urutan,
                "masuk_muat": localtime(item.masuk_muat, zona),
                "keluar_muat": localtime(item.keluar_muat, zona),
                "masuk_bongkar": localtime(item.masuk_bongkar, zona),
                "keluar_bongkar": localtime(item.keluar_bongkar, zona),
                "muat_mnt": round(muat_mnt, 1),
                "jalan_mnt": round(jalan_mnt, 1),
                "bongkar_mnt": round(bongkar_mnt, 1),
                "siklus_mnt": round(siklus_mnt, 1),
                "ton": round(ton, 1),
                "perlu_dicek": item.data_tidak_lengkap,
            }
        )

        grup = per_vendor.setdefault(
            nama_vendor,
            {"nama": nama_vendor, "jumlah": 0, "muat": 0.0, "jalan": 0.0, "bongkar": 0.0, "siklus": 0.0},
        )
        grup["jumlah"] += 1
        grup["muat"] += muat_mnt
        grup["jalan"] += jalan_mnt
        grup["bongkar"] += bongkar_mnt
        grup["siklus"] += siklus_mnt

    jml = len(rincian)
    if jml == 0:
        return {
            "jumlah_ritase": 0,
            "rata_muat_mnt": None,
            "rata_jalan_mnt": None,
            "rata_bongkar_mnt": None,
            "rata_siklus_mnt": None,
            "label_muat": "—",
            "label_jalan": "—",
            "label_bongkar": "—",
            "label_siklus": "—",
            "titik_antrean": None,
            "rincian": [],
            "rekap_vendor": [],
        }

    rata_muat = sum(r["muat_mnt"] for r in rincian) / jml
    rata_jalan = sum(r["jalan_mnt"] for r in rincian) / jml
    rata_bongkar = sum(r["bongkar_mnt"] for r in rincian) / jml
    rata_siklus = sum(r["siklus_mnt"] for r in rincian) / jml

    if rata_muat >= rata_bongkar and rata_muat > 0:
        titik_antrean = f"Area Muat ({_format_menit_ringkas(rata_muat)}/ret)"
    elif rata_bongkar > 0:
        titik_antrean = f"Area Bongkar ({_format_menit_ringkas(rata_bongkar)}/ret)"
    else:
        titik_antrean = None

    rekap_vendor = [
        {
            "nama": g["nama"],
            "jumlah": g["jumlah"],
            "rata_muat": round(g["muat"] / g["jumlah"], 1),
            "rata_jalan": round(g["jalan"] / g["jumlah"], 1),
            "rata_bongkar": round(g["bongkar"] / g["jumlah"], 1),
            "rata_siklus": round(g["siklus"] / g["jumlah"], 1),
        }
        for g in sorted(per_vendor.values(), key=lambda x: x["nama"].casefold())
    ]

    return {
        "jumlah_ritase": jml,
        "rata_muat_mnt": round(rata_muat, 1),
        "rata_jalan_mnt": round(rata_jalan, 1),
        "rata_bongkar_mnt": round(rata_bongkar, 1),
        "rata_siklus_mnt": round(rata_siklus, 1),
        "label_muat": _format_menit_ringkas(rata_muat),
        "label_jalan": _format_menit_ringkas(rata_jalan),
        "label_bongkar": _format_menit_ringkas(rata_bongkar),
        "label_siklus": _format_menit_ringkas(rata_siklus),
        "titik_antrean": titik_antrean,
        "rincian": rincian,
        "rekap_vendor": rekap_vendor,
    }


def _bangun_sel_xml(ref: str, nilai, gaya: int) -> str:
    if isinstance(nilai, bool):
        nilai = "Ya" if nilai else "Tidak"
    if isinstance(nilai, (int, float)) and not isinstance(nilai, bool) and math.isfinite(nilai):
        return f'<c r="{ref}" s="{gaya}"><v>{nilai}</v></c>'
    aman = escape(_sanitasi_teks(nilai))
    return f'<c r="{ref}" t="inlineStr" s="{gaya}"><is><t xml:space="preserve">{aman}</t></is></c>'


def _bangun_sheet_xml(judul: str, subjudul: str, header: list[str], baris_data: list[list], baris_total: list | None = None) -> str:
    jml_kolom = max(1, len(header))
    lebar_kolom = [max(10, len(str(h)) + 4) for h in header]

    for baris in baris_data:
        for idx, nilai in enumerate(baris[:jml_kolom]):
            lebar_kolom[idx] = min(44, max(lebar_kolom[idx], len(str(nilai if nilai is not None else "")) + 4))
    if baris_total:
        for idx, nilai in enumerate(baris_total[:jml_kolom]):
            lebar_kolom[idx] = min(44, max(lebar_kolom[idx], len(str(nilai if nilai is not None else "")) + 4))

    cols_xml = "".join(
        f'<col min="{i}" max="{i}" width="{lebar}" customWidth="1"/>'
        for i, lebar in enumerate(lebar_kolom, start=1)
    )

    daftar_baris_xml = []
    # Baris 1: Judul
    daftar_baris_xml.append(f'<row r="1" ht="22" customHeight="1">{_bangun_sel_xml("A1", judul, 1)}</row>')
    # Baris 2: Subjudul
    daftar_baris_xml.append(f'<row r="2" ht="18" customHeight="1">{_bangun_sel_xml("A2", subjudul, 2)}</row>')
    # Baris 4: Header tabel
    sel_header = "".join(
        _bangun_sel_xml(f"{_nama_kolom(kol)}4", teks, 3)
        for kol, teks in enumerate(header, start=1)
    )
    daftar_baris_xml.append(f'<row r="4" ht="22" customHeight="1">{sel_header}</row>')

    nomor_baris = 5
    for baris in baris_data:
        sel = []
        for kol, nilai in enumerate(baris[:jml_kolom], start=1):
            if isinstance(nilai, int) and not isinstance(nilai, bool):
                gaya = 5
            elif isinstance(nilai, float) and math.isfinite(nilai):
                gaya = 6
            else:
                gaya = 4
            sel.append(_bangun_sel_xml(f"{_nama_kolom(kol)}{nomor_baris}", nilai, gaya))
        daftar_baris_xml.append(f'<row r="{nomor_baris}" ht="19" customHeight="1">{"".join(sel)}</row>')
        nomor_baris += 1

    if baris_total:
        sel_total = []
        for kol, nilai in enumerate(baris_total[:jml_kolom], start=1):
            if isinstance(nilai, int) and not isinstance(nilai, bool):
                gaya = 8
            elif isinstance(nilai, float) and math.isfinite(nilai):
                gaya = 9
            else:
                gaya = 7
            sel_total.append(_bangun_sel_xml(f"{_nama_kolom(kol)}{nomor_baris}", nilai, gaya))
        daftar_baris_xml.append(f'<row r="{nomor_baris}" ht="21" customHeight="1">{"".join(sel_total)}</row>')

    kol_akhir = _nama_kolom(jml_kolom)
    merge_xml = (
        f'<mergeCells count="2">'
        f'<mergeCell ref="A1:{kol_akhir}1"/>'
        f'<mergeCell ref="A2:{kol_akhir}2"/>'
        f'</mergeCells>'
        if jml_kolom > 1
        else ""
    )

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="4" topLeftCell="A5" activePane="bottomLeft" state="frozen"/>'
        '</sheetView></sheetViews>'
        f'<cols>{cols_xml}</cols>'
        f'<sheetData>{"".join(daftar_baris_xml)}</sheetData>'
        f'{merge_xml}'
        '</worksheet>'
    )


_STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<numFmts count="2">'
    '<numFmt numFmtId="164" formatCode="#,##0"/>'
    '<numFmt numFmtId="165" formatCode="#,##0.0"/>'
    '</numFmts>'
    '<fonts count="5">'
    '<font><sz val="10"/><color rgb="FF15191E"/><name val="Calibri"/></font>'
    '<font><b/><sz val="13"/><color rgb="FF211952"/><name val="Calibri"/></font>'
    '<font><sz val="10"/><color rgb="FF5B636D"/><name val="Calibri"/></font>'
    '<font><b/><sz="10"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>'
    '<font><b/><sz val="10"/><color rgb="FF15191E"/><name val="Calibri"/></font>'
    '</fonts>'
    '<fills count="4">'
    '<fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill>'
    '<fill><patternFill patternType="solid"><fgColor rgb="FF30256D"/></patternFill></fill>'
    '<fill><patternFill patternType="solid"><fgColor rgb="FFFFF3DF"/></patternFill></fill>'
    '</fills>'
    '<borders count="2">'
    '<border><left/><right/><top/><bottom/><diagonal/></border>'
    '<border>'
    '<left style="thin"><color rgb="FFD0D5DD"/></left>'
    '<right style="thin"><color rgb="FFD0D5DD"/></right>'
    '<top style="thin"><color rgb="FFD0D5DD"/></top>'
    '<bottom style="thin"><color rgb="FFD0D5DD"/></bottom>'
    '<diagonal/>'
    '</border>'
    '</borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="10">'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
    '<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
    '<xf numFmtId="0" fontId="3" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"/>'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"/>'
    '<xf numFmtId="164" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1"/>'
    '<xf numFmtId="165" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1"/>'
    '<xf numFmtId="0" fontId="4" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"/>'
    '<xf numFmtId="164" fontId="4" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1"/>'
    '<xf numFmtId="165" fontId="4" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1"/>'
    '</cellXfs>'
    '</styleSheet>'
).replace('<sz="10"/>', '<sz val="10"/>')


def bangun_berkas_xlsx(lembar_kerja: list[dict]) -> bytes:
    """Bangun berkas .xlsx biner murni di memori dari daftar spesifikasi sheet."""
    penyangga = BytesIO()
    with zipfile.ZipFile(penyangga, mode="w", compression=zipfile.ZIP_DEFLATED) as arsip:
        override_sheets = "".join(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
            f'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for i in range(1, len(lembar_kerja) + 1)
        )
        arsip.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            f'{override_sheets}</Types>',
        )
        arsip.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/>'
            '</Relationships>',
        )

        sheets_tag = []
        rels_tag = [
            '<Relationship Id="rIdStyles" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
            'Target="styles.xml"/>'
        ]
        for i, info in enumerate(lembar_kerja, start=1):
            nama_aman = escape(_KARAKTER_SHEET_ILEGAL.sub(" ", info["nama"]).strip()[:31] or f"Sheet{i}")
            sheets_tag.append(f'<sheet name="{nama_aman}" sheetId="{i}" r:id="rIdSheet{i}"/>')
            rels_tag.append(
                f'<Relationship Id="rIdSheet{i}" '
                f'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="worksheets/sheet{i}.xml"/>'
            )
            arsip.writestr(
                f"xl/worksheets/sheet{i}.xml",
                _bangun_sheet_xml(
                    judul=info["judul"],
                    subjudul=info["subjudul"],
                    header=info["header"],
                    baris_data=info["baris"],
                    baris_total=info.get("total"),
                ),
            )

        arsip.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets>{"".join(sheets_tag)}</sheets></workbook>',
        )
        arsip.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{"".join(rels_tag)}</Relationships>',
        )
        arsip.writestr("xl/styles.xml", _STYLES_XML)

    return penyangga.getvalue()


def respons_unduh_excel(isi_bytes: bytes, nama_berkas: str) -> HttpResponse:
    nama_aman = _KARAKTER_NAMA_FILE.sub("-", nama_berkas).strip("-")
    if not nama_aman.endswith(".xlsx"):
        nama_aman += ".xlsx"
    respons = HttpResponse(
        isi_bytes,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    respons["Content-Disposition"] = f'attachment; filename="{nama_aman}"'
    return respons
