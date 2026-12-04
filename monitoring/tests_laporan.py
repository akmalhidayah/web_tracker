from datetime import datetime, time, timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import (
    AksesVendor,
    Ekspeditur,
    LaporanHarianEkspeditur,
    Pengemudi,
    SesiShift,
    Truk,
)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class LaporanPermanenDanRekonsiliasiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        pengguna = get_user_model().objects
        cls.admin = pengguna.create_superuser("admin-lap", password="Admin-Lap-12345")
        cls.akun_v1 = pengguna.create_user("vendor-fajar", password="Vendor-Lap-12345")
        cls.akun_v2 = pengguna.create_user("vendor-prima", password="Vendor-Lap-12345")

        cls.v1 = Ekspeditur.objects.create(
            kode="fajar", nama="PT. Fajar Trans Sejahtera", nama_singkat="Fajar"
        )
        cls.v2 = Ekspeditur.objects.create(
            kode="prima", nama="PT. Prima Karya Manunggal", nama_singkat="Prima"
        )
        AksesVendor.objects.create(pengguna=cls.akun_v1, ekspeditur=cls.v1)
        AksesVendor.objects.create(pengguna=cls.akun_v2, ekspeditur=cls.v2)

        cls.truk_v1_a = Truk.objects.create(nomor="DT-31", ekspeditur=cls.v1, kapasitas=30)
        cls.truk_v1_b = Truk.objects.create(nomor="DT-32", ekspeditur=cls.v1, kapasitas=30)
        cls.truk_v2_a = Truk.objects.create(nomor="DT-61", ekspeditur=cls.v2, kapasitas=30)

        cls.sopir_v1 = Pengemudi.objects.create(nama="Hasan", ekspeditur=cls.v1)
        cls.sopir_v2 = Pengemudi.objects.create(nama="Andi", ekspeditur=cls.v2)

    def test_pemisahan_input_vendor_dengan_ritase_otomatis_sistem(self):
        hari_ini = timezone.localdate()
        kemarin = hari_ini - timedelta(days=1)
        zona = timezone.get_current_timezone()
        mulai_kemarin = datetime.combine(kemarin, time(8, 0), tzinfo=zona)

        # Sesi GPS otomatis mencatat 2 ritase pada 1 truk milik Fajar di hari kemarin.
        sesi = SesiShift.objects.create(
            kode="shf_rekonsiliasi_1",
            pengemudi=self.sopir_v1,
            truk=self.truk_v1_a,
            ekspeditur=self.v1,
            instalasi=uuid4(),
            mulai=mulai_kemarin,
            selesai=mulai_kemarin + timedelta(hours=3),
            cara_selesai=SesiShift.CaraSelesai.MANUAL,
            ritase=2,
        )

        # Halaman Buat Laporan menampilkan pembanding otomatis GPS sebelum input manual disimpan.
        self.client.force_login(self.akun_v1)
        halaman_buat = self.client.get(
            reverse("monitoring:buat_laporan"), {"tanggal": kemarin.isoformat()}
        )
        self.assertEqual(halaman_buat.context["sistem"]["armada_aktif"], 2)
        self.assertEqual(halaman_buat.context["sistem"]["operasi"], 1)
        self.assertEqual(halaman_buat.context["sistem"]["ritase"], 2)
        self.assertEqual(halaman_buat.context["sistem"]["volume_estimasi"], 60)
        self.assertContains(halaman_buat, "data-isi-otomatis-gps")
        self.assertContains(halaman_buat, 'data-volume="60"')

        # Vendor menyimpan angka manual (ritase=3, volume=92 ton), lalu memperbaruinya menjadi ritase=4.
        isian = {
            "tanggal": kemarin.isoformat(),
            "ready": 2,
            "operasi": 1,
            "ritase": 3,
            "volume": 92,
            "target_volume": 120,
            "target_operasi": 2,
            "target_ritase": 4,
        }
        self.assertEqual(self.client.post(reverse("monitoring:buat_laporan"), isian).status_code, 302)
        self.assertEqual(
            self.client.post(
                reverse("monitoring:buat_laporan"), {**isian, "ritase": 4, "volume": 122}
            ).status_code,
            302,
        )
        self.assertEqual(LaporanHarianEkspeditur.objects.count(), 1)

        # Pastikan sesi GPS otomatis sama sekali tidak tertimpa oleh input manual Vendor.
        sesi.refresh_from_db()
        self.assertEqual(sesi.ritase, 2)

        # Admin melihat perbandingan Input Vendor (4 ret) vs Hitung Sistem GPS (2 ret -> Selisih +2),
        # sementara Prima yang belum mengisi tampil sebagai "Belum lapor" di ringkasan atas.
        self.client.force_login(self.admin)
        halaman_admin = self.client.get(
            reverse("monitoring:laporan"), {"tanggal": kemarin.isoformat()}
        )
        self.assertContains(halaman_admin, "Belum lapor")
        self.assertContains(halaman_admin, "Selisih +2")

        baris_harian, = halaman_admin.context["riwayat"]["baris"]
        self.assertEqual(baris_harian["nama"], self.v1.nama)
        self.assertEqual(baris_harian["metrik"][2]["nilai"], 4)
        self.assertEqual(baris_harian["ritase_sistem"], 2)
        self.assertEqual(baris_harian["selisih_ritase"], 2)

        ringkas_per_nama = {b["nama"]: b for b in halaman_admin.context["baris"]}
        self.assertTrue(ringkas_per_nama[self.v1.nama]["sudah_lapor"])
        self.assertEqual(ringkas_per_nama[self.v1.nama]["ritase"], 4)
        self.assertEqual(ringkas_per_nama[self.v1.nama]["ritase_sistem"], 2)
        self.assertFalse(ringkas_per_nama[self.v2.nama]["sudah_lapor"])
        self.assertEqual(ringkas_per_nama[self.v2.nama]["volume"], 0)
        self.assertEqual(halaman_admin.context["total"]["volume"], 122)

        # Pada hari ini (belum ada laporan manual), tabel harian tetap kosong (tidak menyalin angka kemarin)
        # namun memberi tautan ke laporan kemarin yang sudah tersimpan.
        kosong_hari_ini = self.client.get(
            reverse("monitoring:laporan"), {"tanggal": hari_ini.isoformat()}
        )
        self.assertEqual(kosong_hari_ini.context["baris"], [])
        self.assertEqual(kosong_hari_ini.context["riwayat"]["baris"], [])
        self.assertEqual(kosong_hari_ini.context["riwayat"]["terakhir_tersimpan"], kemarin)
        self.assertContains(kosong_hari_ini, f"?tanggal={kemarin.isoformat()}")
        self.assertContains(kosong_hari_ini, "Tren produksi 7 hari terakhir")
        self.assertEqual(kosong_hari_ini.context["tren_mingguan"]["total_volume"], 122)

        # Vendor 2 tidak boleh melihat akumulasi tren 7 hari milik Vendor 1.
        self.client.force_login(self.akun_v2)
        hal_v2 = self.client.get(
            reverse("monitoring:laporan"), {"tanggal": kemarin.isoformat()}
        )
        self.assertIsNone(hal_v2.context["tren_mingguan"])
