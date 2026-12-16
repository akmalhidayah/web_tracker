from datetime import datetime, timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .dashboard_operasional import data_dashboard_operasional
from .models import (
    AksesVendor, Ekspeditur, KejadianPerangkat, Pengemudi, RitasePerjalanan,
    SesiShift, TitikGps, Truk,
)


class DashboardOperasionalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.awal = timezone.make_aware(datetime(2026, 12, 12))
        cls.acuan = cls.awal + timedelta(minutes=26)
        pengguna = get_user_model().objects
        cls.admin = pengguna.create_superuser(username="admin-dashboard")
        cls.vendor = pengguna.create_user(username="vendor-dashboard")
        cls.tanpa_akses = pengguna.create_user(username="tanpa-ekspeditur")
        eksp_a = Ekspeditur.objects.create(kode="uji-a", nama="Ekspeditur A", nama_singkat="Armada A")
        eksp_b = Ekspeditur.objects.create(kode="uji-b", nama="Ekspeditur B", nama_singkat="Armada B")
        AksesVendor.objects.create(pengguna=cls.vendor, ekspeditur=eksp_a)
        cls.eksp_a = eksp_a

        def sesi(ekspeditur, nomor, kode, mulai, **opsi):
            truk = Truk.objects.create(nomor=nomor, ekspeditur=ekspeditur)
            sopir = Pengemudi.objects.create(nama=f"Pengemudi {nomor}", ekspeditur=ekspeditur)
            return SesiShift.objects.create(
                kode=kode, truk=truk, pengemudi=sopir, ekspeditur=ekspeditur,
                instalasi=uuid4(), mulai=cls.awal + timedelta(minutes=mulai), **opsi,
            )

        gps = sesi(eksp_a, "DT-UJI-GPS", "gps_uji", -5)
        hp = sesi(eksp_a, "DT-UJI-HP", "shf_uji", 0)
        sesi(eksp_b, "DT-LINTAS", "gps_lintas", -30)
        simulasi = sesi(eksp_a, "DT-SIMULASI", "shf_demo_uji", -50, simulasi=True)

        def titik(shift, seq, menit, kecepatan=0, kontak=None, buruk=False):
            return TitikGps.objects.create(
                sesi=shift, seq=seq, waktu_gps=cls.awal + timedelta(minutes=menit),
                lat=-4.78, lon=119.62, akurasi=5, kecepatan=kecepatan,
                kontak_mesin=kontak, kualitas_buruk=buruk, sedang_dicas=True,
            )

        titik(gps, 0, -2, kecepatan=8, kontak=True)
        titik(gps, 1, 5, kontak=True)
        titik(gps, 2, 19, kontak=False)
        titik(gps, 3, 23, kecepatan=5, kontak=True, buruk=True)
        titik(gps, 4, 27, kecepatan=8, kontak=True)
        titik(hp, 0, 2)

        def ritase(shift, urutan, menit_selesai, tonase, tidak_lengkap=False):
            akhir = cls.awal + timedelta(minutes=menit_selesai)
            return RitasePerjalanan.objects.create(
                sesi=shift, truk=shift.truk, urutan=urutan, keluar_bongkar=akhir,
                masuk_muat=akhir - timedelta(minutes=4), keluar_muat=akhir - timedelta(minutes=3),
                masuk_bongkar=akhir - timedelta(minutes=1), ton_estimasi=tonase,
                data_tidak_lengkap=tidak_lengkap,
            )

        ritase(gps, 1, -1, Decimal("11"))
        ritase(gps, 2, 0, Decimal("15"))
        ritase(hp, 1, 12, None, tidak_lengkap=True)
        ritase(simulasi, 1, 5, Decimal("25"))
        ritase(gps, 3, 27, Decimal("30"))

        for jenis, menit in (
            (KejadianPerangkat.Jenis.KENDALA_BAN_MESIN, 20),
            (KejadianPerangkat.Jenis.KENDALA_SELESAI, 21),
            (KejadianPerangkat.Jenis.KENDALA_ANTREAN, 28),
        ):
            KejadianPerangkat.objects.create(sesi=gps, jenis=jenis, waktu=cls.awal + timedelta(minutes=menit))

    def test_durasi_wita_dibagi_menurut_gerak_kontak_dan_kesegaran_gps(self):
        data = data_dashboard_operasional(self.awal.date(), self.acuan, self.eksp_a)
        unit = {item["nomor"]: item for item in data["unit"]}
        gps = unit["DT-UJI-GPS"]
        hp = unit["DT-UJI-HP"]
        self.assertEqual(gps["durasi"], {
            "jalan": 300, "idle": 600, "terlambat": 240, "parkir": 240, "gps_meragukan": 180,
        })
        self.assertEqual(gps["status"], "gps_meragukan")
        self.assertEqual(hp["durasi"], {"tanpa_posisi": 120, "diam": 600, "terlambat": 840})
        self.assertEqual(hp["status"], "terlambat")
        self.assertEqual(data["detik_durasi"], 3120)
        self.assertEqual(data["terlambat"], 1)
        self.assertEqual(data["aktif"], 2)
        self.assertEqual(data["perhatian"][1]["kendala"], "")
        self.assertEqual(data["ritase"], 2)
        self.assertEqual(data["per_jam"][0]["nilai"], 2)
        self.assertEqual(data["tonase"], Decimal("15"))
        self.assertEqual(data["ritase_tanpa_ton"], 1)
        self.assertEqual(data["vendor"][0]["rata_siklus"], "4 mnt")

    def test_tanggal_historis_memakai_status_akhir_hari_dan_ritase_hari_itu(self):
        tanggal = self.awal.date() - timedelta(days=1)
        data = data_dashboard_operasional(tanggal, self.acuan, self.eksp_a)
        self.assertTrue(data["historis"])
        self.assertEqual(data["ritase"], 1)
        self.assertEqual(data["per_jam"][23]["nilai"], 1)
        self.assertEqual(data["tonase"], Decimal("11"))
        gps = data["unit"][0]
        self.assertEqual(gps["status"], "jalan")
        self.assertEqual(gps["durasi"], {"tanpa_posisi": 180, "jalan": 120})

    def test_ekspor_dan_dashboard_membatasi_vendor_serta_filter_status(self):
        url = reverse("monitoring:dashboard")
        ekspor = reverse("monitoring:ekspor_dashboard")
        self.client.force_login(self.tanpa_akses)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(ekspor).status_code, 403)

        self.client.force_login(self.vendor)
        with patch("monitoring.views.timezone.now", return_value=self.acuan):
            respons = self.client.get(url, {"ekspeditur": "uji-b", "status": "terlambat"})
            self.assertEqual(respons.status_code, 200)
            self.assertContains(respons, "Aktivitas per armada")
            self.assertContains(respons, "DT-UJI-HP")
            self.assertNotContains(respons, "DT-LINTAS")
            self.assertNotContains(respons, "DT-SIMULASI")
            self.assertEqual([item["nomor"] for item in respons.context["halaman"]], ["DT-UJI-HP"])
            self.assertEqual(respons.context["data"]["jumlah_unit"], 2)
            unduh = self.client.get(ekspor, {"ekspeditur": "uji-b", "status": "terlambat"})
            self.assertEqual(unduh.status_code, 200)
            with ZipFile(BytesIO(unduh.content)) as arsip:
                aktivitas = arsip.read("xl/worksheets/sheet2.xml").decode()
            self.assertIn("DT-UJI-HP", aktivitas)
            self.assertNotIn("DT-UJI-GPS", aktivitas)
            self.assertNotIn("DT-LINTAS", aktivitas)

    def test_admin_dapat_memilih_ekspeditur_dan_monitoring_memvalidasi_nomor_lambung(self):
        self.client.force_login(self.admin)
        with patch("monitoring.views.timezone.now", return_value=self.acuan):
            respons = self.client.get(reverse("monitoring:dashboard"), {"ekspeditur": "uji-b"})
        self.assertContains(respons, "DT-LINTAS")
        self.assertEqual([item["nomor"] for item in respons.context["halaman"]], ["DT-LINTAS"])

        self.client.force_login(self.vendor)
        with patch("monitoring.views.timezone.now", return_value=self.acuan):
            monitoring = reverse("monitoring:monitoring")
            cocok = self.client.get(monitoring, {"unit": "DT-UJI-HP"})
            asing = self.client.get(monitoring, {"unit": "DT-LINTAS"})
        self.assertEqual(cocok.context["peta"]["nomorDipilih"], "DT-UJI-HP")
        self.assertIsNone(asing.context["peta"]["nomorDipilih"])
