from datetime import datetime, time, timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .data_contoh import WAKTU_CONTOH
from .models import (
    AksesVendor, AreaOperasi, Ekspeditur, KejadianPerangkat, LaporanHarianEkspeditur,
    PenugasanTruk, Pengemudi, RitasePerjalanan, SesiShift, TitikGps, Truk,
)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class DashboardVendorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        pengguna = get_user_model().objects
        cls.admin = pengguna.create_superuser("admin-uji", password="Tonasa-adm-5488")
        cls.vendor = pengguna.create_user("vendor-uji", password="Tonasa-vendor-5842")
        cls.vendor_lain = pengguna.create_user("vendor-lain")
        cls.ekspeditur = Ekspeditur.objects.create(kode="fajar", nama="Armada Satu", nama_singkat="Satu")
        cls.ekspeditur_lain = Ekspeditur.objects.create(kode="prima", nama="Armada Dua", nama_singkat="Dua")
        AksesVendor.objects.create(pengguna=cls.vendor, ekspeditur=cls.ekspeditur)
        AksesVendor.objects.create(pengguna=cls.vendor_lain, ekspeditur=cls.ekspeditur_lain)
        Truk.objects.create(nomor="UJI-01", ekspeditur=cls.ekspeditur)
        Truk.objects.create(nomor="UJI-02", ekspeditur=cls.ekspeditur_lain)

    def test_monitoring_vendor_memuat_armada_sendiri(self):
        self.client.force_login(self.vendor)
        respons = self.client.get(reverse("monitoring:monitoring"), {"ekspeditur": self.ekspeditur_lain.pk})
        self.assertContains(respons, "Dashboard Vendor")
        self.assertContains(respons, "Buat Laporan")
        self.assertContains(respons, "Lihat Laporan")
        self.assertContains(respons, "Data Master")
        self.assertContains(respons, f'href="{reverse("monitoring:master_pengemudi")}" title="Pengemudi"')
        self.assertContains(respons, f'href="{reverse("monitoring:master_nomor_lambung")}" title="Nomor Lambung"')
        self.assertNotContains(respons, 'title="User Panel"')
        self.assertNotContains(respons, 'title="Ekspeditur"')
        self.assertNotContains(respons, self.ekspeditur_lain.nama)
        self.assertEqual([unit["nomor"] for unit in respons.context["peta"]["truk"]], ["UJI-01"])
        self.assertEqual(self.client.get(reverse("admin:auth_user_changelist")).status_code, 302)

    def test_master_vendor_hanya_menampilkan_data_ekspeditur_akun(self):
        pengemudi = Pengemudi.objects.create(nama="Sopir Satu", ekspeditur=self.ekspeditur)
        Pengemudi.objects.create(nama="Sopir Dua", ekspeditur=self.ekspeditur_lain)
        truk = Truk.objects.get(nomor="UJI-01")
        truk_lain = Truk.objects.get(nomor="UJI-02")
        PenugasanTruk.objects.create(pengemudi=pengemudi, truk=truk)
        PenugasanTruk.objects.create(pengemudi=pengemudi, truk=truk_lain)

        alamat_pengemudi = reverse("monitoring:master_pengemudi")
        alamat_truk = reverse("monitoring:master_nomor_lambung")
        self.assertEqual(self.client.get(alamat_pengemudi).status_code, 302)
        self.client.force_login(self.vendor)
        filter_lain = {"ekspeditur": self.ekspeditur_lain.pk}
        respons = self.client.get(alamat_pengemudi, filter_lain)
        self.assertContains(respons, "Sopir Satu")
        self.assertContains(respons, "UJI-01")
        self.assertNotContains(respons, "Sopir Dua")
        self.assertNotContains(respons, "UJI-02")
        respons = self.client.get(alamat_truk, filter_lain)
        self.assertContains(respons, "UJI-01")
        self.assertNotContains(respons, "UJI-02")
        self.assertContains(self.client.get(alamat_truk, {"q": "UJI-02"}), "Tidak ada data yang cocok")
        self.assertEqual(self.client.post(alamat_pengemudi).status_code, 405)

        self.client.force_login(self.vendor_lain)
        respons = self.client.get(alamat_pengemudi)
        self.assertContains(respons, "Sopir Dua")
        self.assertNotContains(respons, "Sopir Satu")
        respons = self.client.get(alamat_truk)
        self.assertContains(respons, "UJI-02")
        self.assertNotContains(respons, "UJI-01")

    def test_grafik_dan_riwayat_vendor_terbatas_ke_ekspeditur(self):
        tanggal = timezone.localdate()
        for ekspeditur in (self.ekspeditur, self.ekspeditur_lain):
            LaporanHarianEkspeditur.objects.create(
                ekspeditur=ekspeditur, tanggal=tanggal, ready=2, operasi=1,
                ritase=1, volume=30, target_volume=60, target_operasi=2, target_ritase=2,
            )
        self.client.force_login(self.vendor)
        respons = self.client.get(reverse("monitoring:laporan"), {"tanggal": tanggal.isoformat()})
        self.assertEqual([baris["nama"] for baris in respons.context["baris"]], [self.ekspeditur.nama])
        self.assertEqual([baris["nama"] for baris in respons.context["riwayat"]["baris"]], [self.ekspeditur.nama])
        self.assertNotContains(respons, self.ekspeditur_lain.nama)

    def test_vendor_menambah_dan_mengubah_nomor_lambung_sendiri(self):
        self.client.force_login(self.vendor)
        tambah = reverse("monitoring:master_nomor_lambung_tambah")
        daftar = reverse("monitoring:master_nomor_lambung")
        truk_lain = Truk.objects.get(nomor="UJI-02")
        ubah_lain = reverse("monitoring:master_nomor_lambung_ubah", args=[truk_lain.pk])
        data = {"nomor": "UJI-03", "plat": "DD 1943 UJ", "kapasitas": "27.5", "aktif": "1",
                "ekspeditur": self.ekspeditur_lain.pk}
        self.assertEqual(self.client.get(ubah_lain).status_code, 404)
        self.assertEqual(self.client.post(ubah_lain, data).status_code, 404)
        self.assertContains(self.client.post(tambah, {**data, "nomor": "uji-02"}), "Nomor lambung ini sudah terdaftar.")

        respons = self.client.post(tambah, data)
        self.assertRedirects(respons, daftar)
        truk = Truk.objects.get(nomor="UJI-03")
        self.assertEqual(truk.ekspeditur, self.ekspeditur)
        self.assertEqual(str(truk.kapasitas), "27.50")
        ubah = reverse("monitoring:master_nomor_lambung_ubah", args=[truk.pk])
        self.assertRedirects(self.client.post(ubah, {**data, "aktif": "", "nomor": "UJI-04"}), daftar)
        truk.refresh_from_db()
        self.assertEqual(truk.nomor, "UJI-04")
        self.assertFalse(truk.aktif)
        self.assertEqual(truk.ekspeditur, self.ekspeditur)

        klien_csrf = Client(enforce_csrf_checks=True)
        klien_csrf.force_login(self.vendor)
        self.assertEqual(klien_csrf.post(tambah, data).status_code, 403)

    def test_vendor_mengelola_pengemudi_dengan_penugasan_dan_login_mobile(self):
        truk1 = Truk.objects.get(nomor="UJI-01")
        truk2 = Truk.objects.create(nomor="UJI-03", ekspeditur=self.ekspeditur)
        truk_lain = Truk.objects.get(nomor="UJI-02")
        sopir_lain = Pengemudi.objects.create(nama="Sopir Lain", ekspeditur=self.ekspeditur_lain)
        tambah = reverse("monitoring:master_pengemudi_tambah")
        daftar = reverse("monitoring:master_pengemudi")
        ubah_lain = reverse("monitoring:master_pengemudi_ubah", args=[sopir_lain.pk])
        data = {"nama": "Sopir Baru", "nomor_hp": "081234567890", "pin_baru": "010203", "aktif": "1",
                "truk_ditugaskan": [truk_lain.pk], "ekspeditur": self.ekspeditur_lain.pk}

        self.client.force_login(self.vendor)
        self.assertNotContains(self.client.get(tambah), truk_lain.nomor)
        self.assertEqual(self.client.get(ubah_lain).status_code, 404)
        self.assertEqual(self.client.post(ubah_lain, data).status_code, 404)
        respons = self.client.post(tambah, data)
        self.assertTrue(respons.context["form"]["truk_ditugaskan"].errors)
        self.assertFalse(Pengemudi.objects.filter(nama=data["nama"]).exists())

        data["truk_ditugaskan"] = [truk1.pk, truk2.pk]
        self.assertRedirects(self.client.post(tambah, data), daftar)
        sopir = Pengemudi.objects.get(nama=data["nama"])
        self.assertEqual(sopir.ekspeditur, self.ekspeditur)
        self.assertEqual(sopir.nomor_hp, "+6281234567890")
        masuk = reverse("api_masuk_sopir")
        login = {"nomor_hp": data["nomor_hp"], "pin": data["pin_baru"], "instalasi": str(uuid4())}
        respons = self.client.post(masuk, login, content_type="application/json")
        self.assertEqual(respons.status_code, 200)
        armada = reverse("api_truk_sopir")
        header = {"HTTP_AUTHORIZATION": f'Bearer {respons.json()["token"]}'}
        self.assertEqual({truk["id"] for truk in self.client.get(armada, **header).json()["truk"]}, {truk1.pk, truk2.pk})

        ubah = reverse("monitoring:master_pengemudi_ubah", args=[sopir.pk])
        data.update(nama="Nama Baru", pin_baru="040506", truk_ditugaskan=[truk2.pk])
        self.assertRedirects(self.client.post(ubah, data), daftar)
        sopir.refresh_from_db()
        self.assertEqual(sopir.nama, "Nama Baru")
        self.assertEqual(sopir.ekspeditur, self.ekspeditur)
        self.assertEqual(self.client.get(armada, **header).status_code, 401)
        self.assertEqual(list(sopir.penugasan_truk.filter(berakhir__isnull=True).values_list("truk_id", flat=True)), [truk2.pk])

    def _buat_sesi_laporan_armada(self, hari_wita):
        zona = timezone.get_current_timezone()
        awal_hari = datetime.combine(hari_wita, time(8, 0), tzinfo=zona)
        sopir_satu_a = Pengemudi.objects.create(nama="Hasan", ekspeditur=self.ekspeditur)
        sopir_satu_b = Pengemudi.objects.create(nama="Rizal", ekspeditur=self.ekspeditur)
        sopir_dua = Pengemudi.objects.create(nama="Bahrul", ekspeditur=self.ekspeditur_lain)
        dt31 = Truk.objects.create(nomor="DT-31", ekspeditur=self.ekspeditur, kapasitas=30)
        dt32 = Truk.objects.create(nomor="DT-32", ekspeditur=self.ekspeditur, kapasitas=30)
        dt07 = Truk.objects.create(nomor="DT-07", ekspeditur=self.ekspeditur_lain, kapasitas=30)
        dt_sim = Truk.objects.create(nomor="SIM-99", ekspeditur=self.ekspeditur, kapasitas=30)

        SesiShift.objects.create(
            kode="shf_lap_dt31",
            pengemudi=sopir_satu_a,
            truk=dt31,
            ekspeditur=self.ekspeditur,
            instalasi=uuid4(),
            mulai=awal_hari,
            selesai=awal_hari + timedelta(hours=6),
            cara_selesai=SesiShift.CaraSelesai.MANUAL,
            ritase=3,
        )
        SesiShift.objects.create(
            kode="shf_lap_dt32",
            pengemudi=sopir_satu_b,
            truk=dt32,
            ekspeditur=self.ekspeditur,
            instalasi=uuid4(),
            mulai=awal_hari + timedelta(minutes=30),
            selesai=awal_hari + timedelta(hours=5, minutes=30),
            cara_selesai=SesiShift.CaraSelesai.MANUAL,
            ritase=2,
        )
        SesiShift.objects.create(
            kode="shf_lap_dt07",
            pengemudi=sopir_dua,
            truk=dt07,
            ekspeditur=self.ekspeditur_lain,
            instalasi=uuid4(),
            mulai=awal_hari + timedelta(hours=1),
            selesai=awal_hari + timedelta(hours=7),
            cara_selesai=SesiShift.CaraSelesai.MANUAL,
            ritase=4,
        )
        # Sesi simulasi pada tanggal yang sama tidak boleh pernah masuk ke Laporan Armada.
        SesiShift.objects.create(
            kode="shf_lap_simulasi",
            pengemudi=sopir_satu_a,
            truk=dt_sim,
            ekspeditur=self.ekspeditur,
            instalasi=uuid4(),
            mulai=awal_hari + timedelta(hours=2),
            selesai=awal_hari + timedelta(hours=4),
            cara_selesai=SesiShift.CaraSelesai.MANUAL,
            ritase=9,
            simulasi=True,
        )

    def test_laporan_armada_tanggal_awal_wita_hari_ini_dan_cakupan_akun(self):
        hari_ini_wita = timezone.localdate()
        self._buat_sesi_laporan_armada(hari_ini_wita)
        alamat = reverse("monitoring:laporan_armada")
        self.assertEqual(self.client.get(alamat).status_code, 302)

        # Tanpa parameter ?tanggal, tanggal awal otomatis hari ini dalam WITA (bukan 17 Nov 2026).
        self.client.force_login(self.vendor)
        respons = self.client.get(alamat, {"ekspeditur": self.ekspeditur_lain.kode})
        self.assertEqual(respons.context["tanggal"], hari_ini_wita)
        self.assertNotContains(respons, "Data contoh")
        self.assertEqual({sesi["nomor"] for sesi in respons.context["sesi"]}, {"DT-31", "DT-32"})
        self.assertNotContains(respons, "DT-07")
        self.assertNotContains(respons, "SIM-99")
        self.assertNotContains(respons, 'aria-label="Filter ekspeditur"')
        respons = self.client.get(alamat, {"q": " dt-32 "})
        self.assertEqual([sesi["nomor"] for sesi in respons.context["sesi"]], ["DT-32"])
        respons_sopir = self.client.get(alamat, {"q": "hasan"})
        self.assertEqual([sesi["nomor"] for sesi in respons_sopir.context["sesi"]], ["DT-31"])

        self.client.force_login(self.admin)
        respons = self.client.get(alamat)
        self.assertEqual(respons.context["tanggal"], hari_ini_wita)
        self.assertContains(respons, "DT-07")
        self.assertContains(respons, "DT-32")
        self.assertNotContains(respons, "SIM-99")
        self.assertContains(respons, 'aria-current="true">Semua</a>')

    def test_detail_sesi_hanya_untuk_sesi_selesai_sesuai_cakupan_akun(self):
        self._buat_sesi_laporan_armada(timezone.localdate())
        alamat = reverse("monitoring:detail_sesi_armada", args=["shf_lap_dt31"])
        alamat_lain = reverse("monitoring:detail_sesi_armada", args=["shf_lap_dt07"])
        simulasi = reverse("monitoring:detail_sesi_armada", args=["shf_lap_simulasi"])
        SesiShift.objects.filter(kode="shf_lap_dt32").update(selesai=None)
        sesi_aktif = reverse("monitoring:detail_sesi_armada", args=["shf_lap_dt32"])
        self.assertEqual(self.client.get(alamat).status_code, 302)

        self.client.force_login(self.vendor)
        daftar = self.client.get(reverse("monitoring:laporan_armada"))
        self.assertContains(daftar, f'data-detail-sesi="{alamat}"')
        self.assertNotContains(daftar, "data-jejak-sesi")
        self.assertContains(self.client.get(alamat), "Hasan")
        self.assertEqual(self.client.get(alamat_lain, {"ekspeditur": self.ekspeditur_lain.kode}).status_code, 404)
        self.assertEqual(self.client.get(sesi_aktif).status_code, 404)

        self.client.force_login(self.admin)
        self.assertContains(self.client.get(alamat_lain), "Bahrul")
        self.assertEqual(self.client.get(simulasi).status_code, 404)
        self.assertEqual(self.client.get(sesi_aktif).status_code, 404)

    def test_detail_sesi_memisahkan_jejak_terputus_dan_merinci_ritase(self):
        self._buat_sesi_laporan_armada(timezone.localdate())
        sesi = SesiShift.objects.get(kode="shf_lap_dt31")
        sesi_lain = SesiShift.objects.get(kode="shf_lap_dt32")
        for data_sesi, seq, menit, lat, buruk in (
            (sesi, 1, 1, -4.78, False),
            (sesi, 2, 7, -4.79, True),
            (sesi, 3, 13, -4.80, False),
            (sesi, 4, 14, -4.81, False),
            (sesi_lain, 1, 1, -4.83, False),
        ):
            TitikGps.objects.create(
                sesi=data_sesi, seq=seq, waktu_gps=data_sesi.mulai + timedelta(minutes=menit),
                lat=lat, lon=119.6, akurasi=300 if buruk else 10, kualitas_buruk=buruk,
            )
        RitasePerjalanan.objects.create(
            sesi=sesi, truk=sesi.truk, urutan=1, masuk_muat=sesi.mulai,
            keluar_muat=sesi.mulai + timedelta(minutes=1),
            masuk_bongkar=sesi.mulai + timedelta(minutes=13),
            keluar_bongkar=sesi.mulai + timedelta(minutes=14),
            data_tidak_lengkap=True,
        )
        self.client.force_login(self.vendor)
        alamat = reverse("monitoring:detail_sesi_armada", args=[sesi.kode])
        respons = self.client.get(alamat)
        self.assertEqual(respons.context["jejak"]["segmen"], [[[-4.78, 119.6]], [[-4.80, 119.6], [-4.81, 119.6]]])
        self.assertContains(respons, "Jejak GPS terputus di 1 bagian.")
        self.assertContains(respons, "Ritase 1")
        self.assertContains(respons, "08:14")
        self.assertContains(respons, "90 ton")

        sesi.ritase = 0
        sesi.save(update_fields=["ritase"])
        sesi.daftar_ritase.all().delete()
        respons = self.client.get(alamat)
        self.assertContains(respons, "data-jejak-sesi")
        self.assertContains(respons, "Belum ada ritase yang tercatat")
        sesi.titik_gps.all().update(kualitas_buruk=True)
        self.assertContains(self.client.get(alamat), "Kualitas titik GPS terlalu rendah")
        sesi.titik_gps.all().delete()
        respons = self.client.get(alamat)
        self.assertContains(respons, "Belum ada titik GPS yang tercatat")
        self.assertNotContains(respons, "data-jejak-sesi")

    def test_tab_laporan_armada_admin_mengikuti_filter(self):
        hari_ini_wita = timezone.localdate()
        self._buat_sesi_laporan_armada(hari_ini_wita)
        self.client.force_login(self.admin)
        tanggal = hari_ini_wita.isoformat()
        query = {"tanggal": tanggal, "q": "dt-32", "ekspeditur": self.ekspeditur.kode}
        respons = self.client.get(reverse("monitoring:laporan_armada"), query)
        self.assertEqual([sesi["nomor"] for sesi in respons.context["sesi"]], ["DT-32"])
        self.assertContains(respons, 'aria-current="true">Satu</a>')
        self.assertContains(respons, 'type="hidden" name="ekspeditur" value="fajar"')
        tabs = {tab["label"]: tab["url"] for tab in respons.context["tab_ekspeditur"]}
        self.assertEqual(
            tabs["Semua"],
            reverse("monitoring:laporan_armada", query={"tanggal": tanggal, "q": "dt-32"}),
        )
        kosong = self.client.get(tabs["Dua"])
        self.assertEqual(kosong.context["sesi"], [])
        self.assertContains(kosong, 'aria-current="true">Dua</a>')
        semua = self.client.get(tabs["Semua"])
        self.assertEqual([sesi["nomor"] for sesi in semua.context["sesi"]], ["DT-32"])

    @patch("monitoring.views.timezone.localdate", return_value=WAKTU_CONTOH.date())
    def test_laporan_armada_menyaring_tanggal_mulai_wita(self, _):
        zona = timezone.get_current_timezone()
        tanggal = WAKTU_CONTOH.date() - timedelta(days=1)
        mulai_lintas = datetime.combine(tanggal, time(22, 15), tzinfo=zona)
        selesai_lintas = mulai_lintas + timedelta(hours=4, minutes=15)
        sopir = Pengemudi.objects.create(nama="Malam", ekspeditur=self.ekspeditur)
        truk = Truk.objects.get(nomor="UJI-01")
        SesiShift.objects.create(
            kode="shf_lintas_wita",
            pengemudi=sopir,
            truk=truk,
            ekspeditur=self.ekspeditur,
            instalasi=uuid4(),
            mulai=mulai_lintas,
            selesai=selesai_lintas,
            cara_selesai=SesiShift.CaraSelesai.MANUAL,
            ritase=2,
        )

        self.client.force_login(self.admin)
        alamat = reverse("monitoring:laporan_armada")
        respons = self.client.get(alamat, {"tanggal": tanggal.isoformat()})
        sesi, = respons.context["sesi"]
        self.assertEqual(sesi["selesai"].date(), WAKTU_CONTOH.date())
        self.assertEqual(sesi["durasi"], "4 j 15 m")
        self.assertContains(respons, 'datetime="2026-11-17T02:30:00+08:00"')

        respons = self.client.get(alamat, {"tanggal": (tanggal - timedelta(days=1)).isoformat()})
        self.assertEqual(respons.context["sesi"], [])
        self.assertContains(respons, "Belum ada data sesi")

    def test_laporan_armada_kalender_bulanan_dan_kartu_sesi_aktif_hijau(self):
        hari_ini = timezone.localdate()
        self._buat_sesi_laporan_armada(hari_ini)
        zona = timezone.get_current_timezone()

        # Tambahkan satu sesi aktif (belum selesai) untuk vendor utama dan satu sesi 0-ritase kemarin.
        sopir_aktif = Pengemudi.objects.create(nama="Kaharuddin", ekspeditur=self.ekspeditur)
        dt_aktif = Truk.objects.create(nomor="DT-88", ekspeditur=self.ekspeditur, kapasitas=30)
        SesiShift.objects.create(
            kode="shf_aktif_dt88",
            pengemudi=sopir_aktif,
            truk=dt_aktif,
            ekspeditur=self.ekspeditur,
            instalasi=uuid4(),
            mulai=timezone.now() - timedelta(minutes=25),
            selesai=None,
            ritase=1,
        )
        kemarin = hari_ini - timedelta(days=1)
        if kemarin.month == hari_ini.month:
            SesiShift.objects.create(
                kode="shf_kemarin_nol",
                pengemudi=sopir_aktif,
                truk=dt_aktif,
                ekspeditur=self.ekspeditur,
                instalasi=uuid4(),
                mulai=datetime.combine(kemarin, time(10, 0), tzinfo=zona),
                selesai=datetime.combine(kemarin, time(10, 15), tzinfo=zona),
                cara_selesai=SesiShift.CaraSelesai.MANUAL,
                ritase=0,
            )

        alamat = reverse("monitoring:laporan_armada")
        self.client.force_login(self.vendor)
        respons = self.client.get(alamat)
        self.assertEqual(respons.status_code, 200)

        # Konteks `sesi` tetap berisi sesi selesai, sedangkan `kartu_armada` memuat sesi aktif di urutan awal.
        self.assertEqual({s["nomor"] for s in respons.context["sesi"]}, {"DT-31", "DT-32"})
        nomor_kartu = [k["nomor"] for k in respons.context["kartu_armada"]]
        self.assertEqual(nomor_kartu[0], "DT-88")
        self.assertTrue(respons.context["kartu_armada"][0]["aktif"])
        self.assertEqual(respons.context["jumlah_aktif"], 1)
        self.assertEqual(respons.context["jumlah_selesai"], 2)

        # Kartu sesi aktif dirender dengan kelas hijau `is-aktif` dan atribut `data-detail-aktif`, serta tanpa SIM-99 / DT-07.
        self.assertContains(respons, "fleet-unit-card is-aktif")
        self.assertContains(respons, "data-detail-aktif=")
        self.assertContains(respons, "fleet-cal-card")
        self.assertNotContains(respons, "DT-07")
        self.assertNotContains(respons, "SIM-99")

        # Indikator kalender bulanan menandai hari ini sebagai `hijau` dan kemarin (0 ritase) sebagai `abu`.
        sel_per_tgl = {
            sel["tanggal"]: sel
            for baris in respons.context["kalender"]["minggu"]
            for sel in baris
            if sel.get("dalam_bulan")
        }
        self.assertEqual(sel_per_tgl[hari_ini]["indikator"], "hijau")
        self.assertTrue(sel_per_tgl[hari_ini]["dipilih"])
        if kemarin.month == hari_ini.month:
            self.assertEqual(sel_per_tgl[kemarin]["indikator"], "abu")

        # Pencarian nama sopir tetap menyaring kartu unit meskipun nama sopir tidak ditampilkan di wajah kartu.
        cari_aktif = self.client.get(alamat, {"q": "kaharuddin"})
        self.assertEqual([k["nomor"] for k in cari_aktif.context["kartu_armada"]], ["DT-88"])

    def test_laporan_vendor_tersimpan_permanen_dan_terbaca_admin(self):
        self.client.force_login(self.vendor)
        buat = reverse("monitoring:buat_laporan")
        tanggal = timezone.localdate().isoformat()
        data = {
            "tanggal": tanggal, "ready": 5, "operasi": 6, "ritase": 9, "volume": 1234,
            "target_volume": 1400, "target_operasi": 5, "target_ritase": 10,
            "ekspeditur": self.ekspeditur_lain.pk,
        }
        respons = self.client.post(buat, data)
        self.assertContains(respons, "Armada operasi maksimal sebanyak armada ready.")

        respons = self.client.post(buat, {**data, "operasi": 3}, follow=True)
        self.assertRedirects(respons, reverse("monitoring:laporan", query={"tanggal": tanggal}))
        baris, = respons.context["riwayat"]["baris"]
        self.assertEqual(baris["nama"], self.ekspeditur.nama)
        self.assertEqual(baris["metrik"][0]["nilai"], 1234)
        self.assertEqual(baris["rata_ritase"], 3)
        self.assertEqual(respons.context["baris"][0]["utilisasi"], 60)
        self.assertEqual(self.client.get(buat, {"tanggal": tanggal}).context["form"]["volume"].value(), 1234)

        self.client.post(reverse("monitoring:keluar"))

        # Vendor lain tetap terisolasi dan tidak melihat laporan milik Vendor Satu.
        self.client.force_login(self.vendor_lain)
        respons = self.client.get(reverse("monitoring:laporan"), {"tanggal": tanggal})
        self.assertIsNone(respons.context["riwayat"]["laporan_vendor"])
        self.assertEqual(respons.context["riwayat"]["baris"], [])

        # Vendor pemilik tetap melihat laporannya setelah login ulang.
        self.client.force_login(self.vendor)
        respons = self.client.get(reverse("monitoring:laporan"), {"tanggal": tanggal})
        self.assertIsNotNone(respons.context["riwayat"]["laporan_vendor"])
        self.assertEqual(respons.context["riwayat"]["baris"][0]["metrik"][0]["nilai"], 1234)

        # Admin melihat laporan yang telah disimpan Vendor.
        self.client.force_login(self.admin)
        respons = self.client.get(reverse("monitoring:laporan"), {"tanggal": tanggal})
        self.assertEqual([b["nama"] for b in respons.context["riwayat"]["baris"]], [self.ekspeditur.nama])
        self.assertEqual(respons.context["riwayat"]["total"]["metrik"][0]["nilai"], 1234)

    def test_admin_tetap_melihat_semua_ekspeditur(self):
        self.client.force_login(self.admin)
        Truk.objects.filter(nomor="UJI-01").update(nomor="DT-31")
        respons = self.client.get(reverse("monitoring:monitoring"))
        self.assertContains(respons, "Data Master")
        self.assertContains(respons, "Lihat Laporan")
        self.assertNotContains(respons, "Buat Laporan")
        peta = respons.context["peta"]
        self.assertEqual(peta["mode"], "operasional")
        self.assertEqual(
            {unit["nomor"]: unit["posisi"] for unit in peta["truk"]},
            {"DT-31": None, "UJI-02": None},
        )
        tanggal = WAKTU_CONTOH.date().isoformat()
        respons = self.client.get(reverse("monitoring:laporan"), {"tanggal": tanggal})
        self.assertEqual(respons.context["baris"], [])
        self.assertEqual(respons.context["riwayat"]["baris"], [])
        self.assertContains(respons, "Belum ada laporan manual")
        self.assertNotContains(respons, "Data contoh")
        respons = self.client.get(reverse("monitoring:laporan_armada"), {"tanggal": tanggal})
        self.assertEqual(respons.context["sesi"], [])
        self.assertContains(respons, "Belum ada data sesi")
        self.assertEqual(
            {tab["label"] for tab in respons.context["tab_ekspeditur"]}, {"Semua", "Satu", "Dua"}
        )
        self.assertEqual(self.client.post(reverse("monitoring:buat_laporan")).status_code, 403)

    def test_pemberitahuan_admin_saat_armada_mulai_dan_vendor_buat_laporan(self):
        sopir = Pengemudi.objects.create(nama="Sopir Notif", ekspeditur=self.ekspeditur)
        truk = Truk.objects.get(nomor="UJI-01")
        SesiShift.objects.create(
            kode="shf_notif_mulai",
            pengemudi=sopir,
            truk=truk,
            ekspeditur=self.ekspeditur,
            instalasi=uuid4(),
            mulai=timezone.now(),
        )

        self.client.force_login(self.vendor)
        tanggal = timezone.localdate().isoformat()
        self.client.post(
            reverse("monitoring:buat_laporan"),
            {
                "tanggal": tanggal,
                "ready": 4,
                "operasi": 3,
                "ritase": 8,
                "volume": 240,
                "target_volume": 300,
                "target_operasi": 4,
                "target_ritase": 10,
            },
        )

        self.client.force_login(self.admin)
        data = self.client.get(reverse("monitoring:pemberitahuan")).json()["item"]
        self.assertEqual({item["jenis"] for item in data}, {"mulai", "laporan"})
        self.assertTrue(any("UJI-01 mulai beroperasi" in item["judul"] for item in data))
        self.assertTrue(any("Laporan masuk · Satu" in item["judul"] for item in data))

        halaman = self.client.get(reverse("monitoring:monitoring"))
        self.assertContains(halaman, "UJI-01 mulai beroperasi")
        self.assertContains(halaman, "Laporan masuk · Satu")

        # Vendor lain tidak boleh menerima pemberitahuan ekspeditur lain.
        self.client.force_login(self.vendor_lain)
        pukul_pagi = datetime.combine(
            timezone.localdate(), time(10, 0), tzinfo=timezone.get_current_timezone()
        )
        with patch("monitoring.pemberitahuan.timezone.now", return_value=pukul_pagi):
            self.assertEqual(
                self.client.get(reverse("monitoring:pemberitahuan")).json()["item"], []
            )

    def test_pemberitahuan_vendor_mulai_shift_sendiri_dan_pengingat_jam_15_tiap_jam(self):
        zona = timezone.get_current_timezone()
        hari = WAKTU_CONTOH.date()
        sopir_sendiri = Pengemudi.objects.create(nama="Sopir Satu", ekspeditur=self.ekspeditur)
        sopir_lain = Pengemudi.objects.create(nama="Sopir Dua", ekspeditur=self.ekspeditur_lain)
        truk_sendiri = Truk.objects.get(nomor="UJI-01")
        truk_lain = Truk.objects.get(nomor="UJI-02")

        SesiShift.objects.create(
            kode="shf_vendor_sendiri",
            pengemudi=sopir_sendiri,
            truk=truk_sendiri,
            ekspeditur=self.ekspeditur,
            instalasi=uuid4(),
            mulai=datetime.combine(hari, time(13, 30), tzinfo=zona),
        )
        SesiShift.objects.create(
            kode="shf_vendor_asing",
            pengemudi=sopir_lain,
            truk=truk_lain,
            ekspeditur=self.ekspeditur_lain,
            instalasi=uuid4(),
            mulai=datetime.combine(hari, time(13, 45), tzinfo=zona),
        )

        self.client.force_login(self.vendor)
        # Sebelum pukul 15.00 WITA: hanya ada notif sopir ekspeditur sendiri klik Mulai, belum ada pengingat laporan.
        with patch(
            "monitoring.pemberitahuan.timezone.now",
            return_value=datetime.combine(hari, time(14, 59), tzinfo=zona),
        ):
            sebelum_15 = self.client.get(reverse("monitoring:pemberitahuan")).json()["item"]
        self.assertEqual([i["judul"] for i in sebelum_15], ["UJI-01 mulai beroperasi"])

        # Pukul 17.20 WITA (belum buat laporan): muncul pengingat jam 15.00, 16.00, dan 17.00 WITA.
        with patch(
            "monitoring.pemberitahuan.timezone.now",
            return_value=datetime.combine(hari, time(17, 20), tzinfo=zona),
        ):
            pukul_17 = self.client.get(reverse("monitoring:pemberitahuan")).json()["item"]
        judul_pengingat = [i["judul"] for i in pukul_17 if i["jenis"] == "pengingat"]
        self.assertEqual(
            judul_pengingat,
            [
                "Belum input laporan · 17.00 WITA",
                "Belum input laporan · 16.00 WITA",
                "Belum input laporan · 15.00 WITA",
            ],
        )
        self.assertFalse(any("UJI-02" in i["judul"] for i in pukul_17))

        # Begitu laporan hari tersebut dibuat, seluruh pengingat laporan langsung hilang.
        with patch("monitoring.views.timezone.localdate", return_value=hari):
            self.client.post(
                reverse("monitoring:buat_laporan"),
                {
                    "tanggal": hari.isoformat(),
                    "ready": 5,
                    "operasi": 4,
                    "ritase": 10,
                    "volume": 300,
                    "target_volume": 360,
                    "target_operasi": 5,
                    "target_ritase": 12,
                },
            )
        with patch(
            "monitoring.pemberitahuan.timezone.now",
            return_value=datetime.combine(hari, time(18, 15), tzinfo=zona),
        ):
            setelah_lapor = self.client.get(reverse("monitoring:pemberitahuan")).json()["item"]
        self.assertEqual([i["judul"] for i in setelah_lapor], ["UJI-01 mulai beroperasi"])

    def test_akun_tanpa_ekspeditur_aktif_tidak_dapat_membuka_data(self):
        self.ekspeditur.aktif = False
        self.ekspeditur.save(update_fields=["aktif"])
        respons = self.client.post(reverse("monitoring:masuk"), {"username": self.vendor.username, "password": "Tonasa-vendor-5842"})
        self.assertContains(respons, "Akun ini memerlukan Ekspeditur aktif")
        self.client.force_login(self.vendor)
        for menu in ("monitoring", "monitoring_armada_stream", "pemberitahuan", "laporan", "laporan_armada", "buat_laporan", "master_pengemudi", "master_nomor_lambung"):
            self.assertEqual(self.client.get(reverse(f"monitoring:{menu}")).status_code, 403)

    def test_user_panel_menyimpan_peran_dan_wajibkan_ekspeditur_vendor(self):
        self.client.force_login(self.admin)
        tambah = reverse("admin:auth_user_add")
        data = {
            "username": "vendor-baru", "usable_password": "true",
            "password1": "Akun-Baru!-4591", "password2": "Akun-Baru!-4591",
            "is_active": "on", "peran": "vendor",
        }
        respons = self.client.post(tambah, data)
        self.assertContains(respons, "Pilih Ekspeditur untuk akun Vendor.")
        respons = self.client.post(tambah, {**data, "ekspeditur": self.ekspeditur.pk})
        self.assertEqual(respons.status_code, 302)
        vendor = get_user_model().objects.get(username="vendor-baru")
        self.assertFalse(vendor.is_staff)
        self.assertEqual(vendor.akses_vendor.ekspeditur, self.ekspeditur)
        self.assertContains(self.client.get(reverse("admin:auth_user_changelist", query={"is_superuser__exact": "0"})), "vendor-baru")
        ubah = reverse("admin:auth_user_change", args=[vendor.pk])
        data_ubah = {"username": vendor.username, "is_active": "on", "peran": "admin", "date_joined_0": timezone.localdate().isoformat(), "date_joined_1": "08:00:00"}
        self.assertEqual(self.client.post(ubah, data_ubah).status_code, 302)
        vendor.refresh_from_db()
        self.assertTrue(vendor.is_superuser and vendor.is_staff)
        self.assertFalse(AksesVendor.objects.filter(pengguna=vendor).exists())

    def test_menu_area_operasi_admin_dan_peringatan_lokasi_palsu(self):
        area = AreaOperasi.objects.create(
            kode="muat-uji",
            nama="Area Muat Uji",
            jenis=AreaOperasi.Jenis.MUAT,
            lat_pin=-4.7849,
            lon_pin=119.6192,
            poligon=[[-4.785, 119.618], [-4.785, 119.620], [-4.784, 119.619]],
            durasi_minimum_detik=120,
            versi=1,
            aktif=True,
        )
        self.client.force_login(self.admin)
        url_area = reverse("admin:monitoring_areaoperasi_changelist")
        monitoring = self.client.get(reverse("monitoring:monitoring"))
        self.assertContains(monitoring, f'href="{url_area}" title="Area Operasi"')

        daftar_area = self.client.get(url_area)
        self.assertEqual(daftar_area.status_code, 200)
        self.assertContains(daftar_area, "Area Muat Uji")
        self.assertContains(daftar_area, "2 menit (120 dtk)")

        sopir = Pengemudi.objects.create(nama="Sopir Uji", ekspeditur=self.ekspeditur)
        truk = Truk.objects.get(nomor="UJI-01")
        mulai = timezone.now() - timedelta(minutes=30)
        sesi = SesiShift.objects.create(
            kode="shf_mock_uji",
            pengemudi=sopir,
            truk=truk,
            ekspeditur=self.ekspeditur,
            instalasi=uuid4(),
            mulai=mulai,
            selesai=mulai + timedelta(minutes=20),
            cara_selesai=SesiShift.CaraSelesai.MANUAL,
            perlu_dicek=True,
        )
        KejadianPerangkat.objects.create(
            sesi=sesi,
            waktu=mulai + timedelta(minutes=5),
            jenis=KejadianPerangkat.Jenis.LOKASI_PALSU,
        )
        KejadianPerangkat.objects.create(
            sesi=sesi,
            waktu=mulai + timedelta(minutes=2),
            jenis=KejadianPerangkat.Jenis.OPSI_PENGEMBANG,
        )

        notif = self.client.get(reverse("monitoring:pemberitahuan")).json()["item"]
        judul_notif = [item["judul"] for item in notif]
        self.assertIn("Lokasi palsu terdeteksi · UJI-01", judul_notif)
        self.assertIn("Opsi pengembang aktif · UJI-01", judul_notif)

        detail = self.client.get(reverse("monitoring:detail_sesi_armada", args=[sesi.kode]))
        self.assertContains(detail, "Terdeteksi penggunaan lokasi palsu (Fake GPS)")

        # Vendor lain tidak boleh melihat peringatan keamanan ekspeditur pertama.
        self.client.force_login(self.vendor_lain)
        notif_lain = self.client.get(reverse("monitoring:pemberitahuan")).json()["item"]
        self.assertFalse(any("UJI-01" in item["judul"] for item in notif_lain))
        self.assertEqual(area.versi, 1)
