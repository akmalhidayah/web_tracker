from datetime import datetime, time

from django.urls import reverse
from django.utils import timezone
from django.utils.timezone import localtime

from .akun import ekspeditur_akun
from .models import KejadianPerangkat, LaporanHarianEkspeditur, SesiShift


BULAN_SINGKAT = (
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
JAM_MULAI_PENGINGAT_LAPORAN = 15


def _format_waktu(waktu_lokal, hari_ini):
    jam = waktu_lokal.strftime("%H.%M")
    if waktu_lokal.date() == hari_ini:
        return f"Hari ini, {jam} WITA"
    return f"{waktu_lokal.day} {BULAN_SINGKAT[waktu_lokal.month]} {waktu_lokal.year}, {jam} WITA"


def ambil_pemberitahuan(pengguna, batas=15, sekarang=None):
    if not getattr(pengguna, "is_authenticated", False):
        return []

    ekspeditur = ekspeditur_akun(pengguna)
    adalah_admin = bool(pengguna.is_superuser)
    if not adalah_admin and ekspeditur is None:
        return []

    waktu_acuan = sekarang or timezone.now()
    zona = timezone.get_current_timezone()
    sekarang_wita = localtime(waktu_acuan, zona)
    hari_ini = sekarang_wita.date()
    url_monitoring = reverse("monitoring:monitoring")
    item_gabungan = []

    shift_qs = (
        SesiShift.objects.filter(simulasi=False, mulai__lte=waktu_acuan)
        .select_related("truk", "pengemudi", "ekspeditur")
        .order_by("-mulai", "-pk")
    )
    if not adalah_admin:
        shift_qs = shift_qs.filter(ekspeditur=ekspeditur)

    for sesi in shift_qs[:batas]:
        mulai_lokal = localtime(sesi.mulai, zona)
        status_teks = "sedang berjalan" if sesi.selesai is None else "dimulai"
        item_gabungan.append(
            {
                "id": f"mulai:{sesi.kode}",
                "jenis": "mulai",
                "judul": f"{sesi.truk.nomor} mulai beroperasi",
                "pesan": (
                    f"{sesi.pengemudi.nama} ({sesi.ekspeditur.nama_singkat}) "
                    f"klik Mulai · sesi {status_teks}."
                ),
                "waktu": _format_waktu(mulai_lokal, hari_ini),
                "ts": int(sesi.mulai.timestamp() * 1000),
                "url": url_monitoring,
            }
        )

    kejadian_qs = (
        KejadianPerangkat.objects.filter(
            sesi__simulasi=False,
            waktu__lte=waktu_acuan,
            jenis__in=(
                KejadianPerangkat.Jenis.LOKASI_PALSU,
                KejadianPerangkat.Jenis.OPSI_PENGEMBANG,
                KejadianPerangkat.Jenis.KENDALA_BAN_MESIN,
                KejadianPerangkat.Jenis.KENDALA_ANTREAN,
                KejadianPerangkat.Jenis.KENDALA_JALAN,
                KejadianPerangkat.Jenis.ISTIRAHAT,
            ),
        )
        .select_related("sesi__truk", "sesi__pengemudi", "sesi__ekspeditur")
        .order_by("-waktu", "-pk")
    )
    if not adalah_admin:
        kejadian_qs = kejadian_qs.filter(sesi__ekspeditur=ekspeditur)

    for kej in kejadian_qs[:batas]:
        sesi = kej.sesi
        waktu_lokal = localtime(kej.waktu, zona)
        url_tujuan = (
            url_monitoring
            if sesi.selesai is None
            else reverse("monitoring:laporan_armada")
        )
        prefix_id = "kendala"
        jenis_notif = "pengingat"
        if kej.jenis == KejadianPerangkat.Jenis.LOKASI_PALSU:
            prefix_id = "keamanan"
            judul = f"Lokasi palsu terdeteksi · {sesi.truk.nomor}"
            pesan = (
                f"{sesi.pengemudi.nama} ({sesi.ekspeditur.nama_singkat}) "
                "terdeteksi memakai Fake GPS · sesi dihentikan paksa."
            )
        elif kej.jenis == KejadianPerangkat.Jenis.OPSI_PENGEMBANG:
            prefix_id = "keamanan"
            judul = f"Opsi pengembang aktif · {sesi.truk.nomor}"
            pesan = (
                f"HP {sesi.pengemudi.nama} ({sesi.ekspeditur.nama_singkat}) "
                "mengaktifkan Opsi Pengembang · sesi dihentikan paksa."
            )
        elif kej.jenis == KejadianPerangkat.Jenis.KENDALA_BAN_MESIN:
            judul = f"Kendala ban/mesin · {sesi.truk.nomor}"
            pesan = (
                f"{sesi.pengemudi.nama} ({sesi.ekspeditur.nama_singkat}) "
                "melaporkan kendala ban atau mesin di lapangan."
            )
        elif kej.jenis == KejadianPerangkat.Jenis.KENDALA_JALAN:
            judul = f"Hambatan jalur/cuaca · {sesi.truk.nomor}"
            pesan = (
                f"{sesi.pengemudi.nama} ({sesi.ekspeditur.nama_singkat}) "
                "melaporkan hambatan jalur atau cuaca."
            )
        elif kej.jenis == KejadianPerangkat.Jenis.KENDALA_ANTREAN:
            jenis_notif = "laporan"
            judul = f"Antrean padat · {sesi.truk.nomor}"
            pesan = (
                f"{sesi.pengemudi.nama} ({sesi.ekspeditur.nama_singkat}) "
                "melaporkan antrean muat/bongkar padat."
            )
        else:
            jenis_notif = "laporan"
            judul = f"Sopir istirahat · {sesi.truk.nomor}"
            pesan = (
                f"{sesi.pengemudi.nama} ({sesi.ekspeditur.nama_singkat}) "
                "melaporkan berhenti istirahat sejenak."
            )
        item_gabungan.append(
            {
                "id": f"{prefix_id}:{kej.pk}",
                "jenis": jenis_notif,
                "judul": judul,
                "pesan": pesan,
                "waktu": _format_waktu(waktu_lokal, hari_ini),
                "ts": int(kej.waktu.timestamp() * 1000),
                "url": url_tujuan,
            }
        )

    if adalah_admin:
        laporan_qs = LaporanHarianEkspeditur.objects.select_related("ekspeditur").order_by(
            "-diperbarui_pada", "-pk"
        )[:batas]
        for lap in laporan_qs:
            simpan_lokal = localtime(lap.diperbarui_pada, zona)
            tgl_str = lap.tanggal.strftime("%d/%m/%Y")
            vol_str = f"{lap.volume:,}".replace(",", ".")
            item_gabungan.append(
                {
                    "id": f"laporan:{lap.pk}:{int(lap.diperbarui_pada.timestamp())}",
                    "jenis": "laporan",
                    "judul": f"Laporan masuk · {lap.ekspeditur.nama_singkat}",
                    "pesan": (
                        f"Tanggal {tgl_str} · {lap.operasi} unit operasi, "
                        f"{lap.ritase} ritase ({vol_str} ton)."
                    ),
                    "waktu": _format_waktu(simpan_lokal, hari_ini),
                    "ts": int(lap.diperbarui_pada.timestamp() * 1000),
                    "url": reverse(
                        "monitoring:laporan", query={"tanggal": lap.tanggal.isoformat()}
                    ),
                }
            )
    else:
        sudah_lapor_hari_ini = LaporanHarianEkspeditur.objects.filter(
            ekspeditur=ekspeditur,
            tanggal=hari_ini,
        ).exists()
        if not sudah_lapor_hari_ini and sekarang_wita.hour >= JAM_MULAI_PENGINGAT_LAPORAN:
            tgl_str = hari_ini.strftime("%d/%m/%Y")
            url_buat = reverse(
                "monitoring:buat_laporan", query={"tanggal": hari_ini.isoformat()}
            )
            for jam in range(JAM_MULAI_PENGINGAT_LAPORAN, sekarang_wita.hour + 1):
                waktu_slot = datetime.combine(hari_ini, time(jam, 0), tzinfo=zona)
                item_gabungan.append(
                    {
                        "id": f"pengingat:{ekspeditur.kode}:{hari_ini.isoformat()}:{jam:02d}",
                        "jenis": "pengingat",
                        "judul": f"Belum input laporan · {jam:02d}.00 WITA",
                        "pesan": (
                            f"Laporan harian {tgl_str} untuk {ekspeditur.nama_singkat} "
                            f"belum diinput. Klik untuk membuat laporan."
                        ),
                        "waktu": f"Hari ini, {jam:02d}.00 WITA",
                        "ts": int(waktu_slot.timestamp() * 1000),
                        "url": url_buat,
                    }
                )

    item_gabungan.sort(key=lambda item: (-item["ts"], item["id"]))
    return item_gabungan[:batas]
