from datetime import datetime, timedelta
from io import StringIO
import json
from unittest.mock import MagicMock, patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .akun_sopir import VERSI_PERSETUJUAN_SOPIR, atur_pin, simpan_akun_dan_penugasan_sopir, simpan_penugasan
from .data_contoh import AREA, RUTE
from .akses_web_darurat import atur_status_web_darurat
from .ekspor_excel import analitik_cycle_time
from .enkripsi import AWALAN_TERENKRIPSI
from .integrasi_gps import (
    AKURASI_BAWAAN_GPS_PERANGKAT_M,
    KesalahanIntegrasiGps,
    proses_bacaan_gps_eksternal,
    tarik_data_gps_eksternal,
    urai_daftar_posisi_gps,
    validasi_url_gps_eksternal,
)
from .management.commands.sinkron_gps_eksternal import pengunci_siklus_sinkron_gps
from .models import (
    AksesVendor,
    AreaOperasi,
    Ekspeditur,
    Pengemudi,
    PersetujuanSopir,
    SesiShift,
    StatusTerakhirTruk,
    TitikGps,
    Truk,
)
from .riwayat_laporan import rekap_sistem_harian
from .telemetri import data_monitoring_armada, mulai_shift_sopir, selesai_shift_sopir, simpan_paket_telemetri, tutup_sesi_kedaluwarsa


class IntegrasiGpsEksternalTest(TestCase):
    def setUp(self):
        self.vendor = Ekspeditur.objects.create(
            kode="kalla",
            nama="PT Kalla Transport & Logistics",
            nama_singkat="Kalla",
            warna=Ekspeditur.Warna.TOSKA,
            sumber_gps=Ekspeditur.ModeGps.PERANGKAT,
            gps_penyedia="EasyGo",
            gps_api_url="https://gps-vendor.example.com/api/v1/LastPosition",
            gps_api_token="rahasia-api-123",
            gps_api_aktif=True,
        )
        self.sopir = Pengemudi.objects.create(
            nama="Hendra Wijaya",
            ekspeditur=self.vendor,
            aktif=True,
        )
        self.truk = Truk.objects.create(
            nomor="KL-101",
            ekspeditur=self.vendor,
            plat="DD 8891 XY",
            kapasitas=30,
            sumber_gps=Truk.SumberGps.IKUTI,
            pengemudi_tetap=self.sopir,
            aktif=True,
        )
        self.area_muat, _ = AreaOperasi.objects.update_or_create(
            kode="pabrik-muat-uji",
            defaults={
                "nama": "Silo Clinker Uji",
                "jenis": AreaOperasi.Jenis.MUAT,
                "lat_pin": -4.7860,
                "lon_pin": 119.6500,
                "poligon": [
                    [-4.7850, 119.6490],
                    [-4.7850, 119.6510],
                    [-4.7870, 119.6510],
                    [-4.7870, 119.6490],
                ],
                "durasi_minimum_detik": 10,
                "aktif": True,
            },
        )
        self.area_bongkar, _ = AreaOperasi.objects.update_or_create(
            kode="pelabuhan-bongkar-uji",
            defaults={
                "nama": "Dermaga Biringkassi Uji",
                "jenis": AreaOperasi.Jenis.BONGKAR,
                "lat_pin": -4.8100,
                "lon_pin": 119.5200,
                "poligon": [
                    [-4.8090, 119.5190],
                    [-4.8090, 119.5210],
                    [-4.8110, 119.5210],
                    [-4.8110, 119.5190],
                ],
                "durasi_minimum_detik": 10,
                "aktif": True,
            },
        )

    @override_settings(DEBUG=False)
    def test_validasi_url_menolak_http_dan_ip_privat(self):
        self.assertEqual(
            validasi_url_gps_eksternal("https://gps-vendor.example.com/api/posisi"),
            "https://gps-vendor.example.com/api/posisi",
        )
        for url_buruk in (
            "http://gps-vendor.example.com/api",
            "https://localhost/api",
            "https://127.0.0.1/api",
            "https://10.0.0.5/api",
            "https://192.168.1.20/api",
            "https://169.254.169.254/latest/meta-data",
        ):
            with self.assertRaises(KesalahanIntegrasiGps):
                validasi_url_gps_eksternal(url_buruk)

    def test_urai_format_rest_token_dan_vms_fixed_point(self):
        sekarang = timezone.now()
        payload_rest = {
            "ResponseCode": 1,
            "Data": [
                {
                    "nopol": "DD 8891 XY",
                    "lat": "-4.7860",
                    "lon": "119.6500",
                    "speed": 36,
                    "course": 270,
                    "acc": "ON",
                    "gps_time": sekarang.isoformat(),
                }
            ],
        }
        hasil_rest = urai_daftar_posisi_gps(payload_rest, sekarang=sekarang)
        self.assertEqual(len(hasil_rest), 1)
        self.assertIn("DD8891XY", hasil_rest[0].pengenal)
        self.assertAlmostEqual(hasil_rest[0].kecepatan_mps, 10.0, places=1)
        self.assertTrue(hasil_rest[0].acc_nyala)
        self.assertIs(hasil_rest[0].kontak_mesin, True)

        payload_vms = {
            "result": 0,
            "status": [
                {
                    "vehiIdno": "KL-101",
                    "mlat": -4786000,
                    "mlng": 119650000,
                    "sp": 360,
                    "hx": 180,
                    "s1": 2,
                }
            ],
        }
        hasil_vms = urai_daftar_posisi_gps(payload_vms, sekarang=sekarang)
        self.assertEqual(len(hasil_vms), 1)
        self.assertIn("KL101", hasil_vms[0].pengenal)
        self.assertAlmostEqual(hasil_vms[0].lat, -4.786, places=4)
        self.assertAlmostEqual(hasil_vms[0].lon, 119.65, places=4)
        self.assertAlmostEqual(hasil_vms[0].kecepatan_mps, 10.0, places=1)
        self.assertTrue(hasil_vms[0].acc_nyala)

    def test_auto_shift_dan_perhitungan_ritase_dari_gps_kendaraan(self):
        awal = timezone.now() - timedelta(minutes=20)
        tahapan = [
            # Masuk dan diam di Area Muat >= 10 detik
            (awal, -4.7860, 119.6500, 0),
            (awal + timedelta(seconds=15), -4.7860, 119.6500, 0),
            # Keluar dari Area Muat menuju pelabuhan dengan durasi perjalanan realistis (< 45 m/s)
            (awal + timedelta(seconds=180), -4.7920, 119.6200, 38),
            (awal + timedelta(seconds=390), -4.8010, 119.5650, 42),
            # Masuk dan diam di Area Bongkar >= 10 detik -> ritase +1
            (awal + timedelta(seconds=600), -4.8100, 119.5200, 0),
            (awal + timedelta(seconds=615), -4.8100, 119.5200, 0),
        ]

        for waktu_titik, lat, lon, spd_kmj in tahapan:
            bacaan = urai_daftar_posisi_gps(
                [
                    {
                        "nopol": "DD 8891 XY",
                        "lat": lat,
                        "lon": lon,
                        "speed": spd_kmj,
                        "course": 250,
                        "acc": 1,
                        "gps_time": waktu_titik.isoformat(),
                    }
                ],
                sekarang=waktu_titik,
            )
            proses_bacaan_gps_eksternal(self.vendor, bacaan, sekarang=waktu_titik)

        sesi = SesiShift.objects.get(truk=self.truk, selesai__isnull=True)
        self.assertTrue(sesi.kode.startswith("gps_"))
        self.assertEqual(sesi.pengemudi, self.sopir)
        self.assertEqual(sesi.ritase, 1)
        self.assertTrue(sesi.titik_gps.exists())
        self.assertFalse(sesi.titik_gps.exclude(kontak_mesin=True).exists())

        st = StatusTerakhirTruk.objects.get(truk=self.truk)
        self.assertEqual(st.ritase_sesi, 1)
        self.assertEqual(st.pengemudi, self.sopir)

    def test_unit_tanpa_pengemudi_membuat_identitas_unit_gps_otomatis(self):
        truk_baru = Truk.objects.create(
            nomor="KL-205",
            ekspeditur=self.vendor,
            plat="DD 9025 XX",
            aktif=True,
        )
        sekarang = timezone.now()
        bacaan = urai_daftar_posisi_gps(
            [{"nopol": "DD9025XX", "lat": -4.79, "lon": 119.60, "speed": 25, "acc": 1}],
            sekarang=sekarang,
        )
        ringkasan = proses_bacaan_gps_eksternal(self.vendor, bacaan, sekarang=sekarang)
        self.assertEqual(ringkasan["sesi_baru"], 1)
        sesi = SesiShift.objects.get(truk=truk_baru, selesai__isnull=True)
        self.assertEqual(sesi.pengemudi.nama, "Unit GPS · KL-205")

    def test_cegah_sesi_ganda_dari_aplikasi_hp_bila_gps_kendaraan_aktif(self):
        sopir_hp = Pengemudi.objects.create(
            nama="Sopir Cadangan",
            ekspeditur=self.vendor,
            nomor_hp="081234567890",
            aktif=True,
        )
        simpan_akun_dan_penugasan_sopir(
            sopir_hp,
            pin_baru="123456",
            truk_ids={self.truk.pk},
            ekspeditur_sebelumnya=None,
        )
        sopir_hp.refresh_from_db()
        PersetujuanSopir.objects.create(akun=sopir_hp.akun_sopir, versi=VERSI_PERSETUJUAN_SOPIR)

        sesi, galat, status_http = mulai_shift_sopir(
            sopir_hp.akun_sopir,
            truk_id=self.truk.pk,
            instalasi=uuid4(),
        )
        self.assertIsNone(sesi)
        self.assertEqual(status_http, 409)
        self.assertIn("alat GPS kendaraan", galat)

    def test_webhook_push_memvalidasi_token_dan_menyimpan_posisi(self):
        url = reverse("api_webhook_gps_eksternal", kwargs={"kode_ekspeditur": self.vendor.kode})
        payload = json.dumps(
            {"Data": [{"nopol": "DD 8891 XY", "lat": -4.791, "lon": 119.612, "speed": 28, "acc": 1}]}
        )

        # Belum ada secret webhook -> 403
        resp_nonaktif = self.client.post(url, data=payload, content_type="application/json")
        self.assertEqual(resp_nonaktif.status_code, 403)

        self.vendor.gps_webhook_secret = "whk_rahasia_kalla_999"
        self.vendor.save(update_fields=["gps_webhook_secret"])

        # Token salah -> 401
        resp_tolak = self.client.post(
            url,
            data=payload,
            content_type="application/json",
            HTTP_X_GPS_TOKEN="token-salah",
        )
        self.assertEqual(resp_tolak.status_code, 401)

        # Token benar -> 200 & titik tersimpan
        resp_ok = self.client.post(
            url,
            data=payload,
            content_type="application/json",
            HTTP_X_GPS_TOKEN="whk_rahasia_kalla_999",
        )
        self.assertEqual(resp_ok.status_code, 200)
        data = resp_ok.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["unit_cocok"], 1)
        self.assertEqual(data["titik_disimpan"], 1)

    @patch("monitoring.integrasi_gps.requests.Session")
    def test_halaman_data_master_integrasi_gps_khusus_superadmin_dan_jaga_token(self, mock_session_cls):
        User = get_user_model()
        akun_vendor = User.objects.create_user(username="kalla_ops", password="PasswordKuat123!")
        AksesVendor.objects.create(pengguna=akun_vendor, ekspeditur=self.vendor)
        self.client.force_login(akun_vendor)

        # Role Vendor dilarang mengakses halaman Integrasi GPS (403) dan tidak melihat pengaturan integrasi
        url_integrasi_dasar = reverse("monitoring:master_integrasi_gps")
        self.assertEqual(self.client.get(url_integrasi_dasar).status_code, 403)
        self.assertEqual(self.client.post(url_integrasi_dasar, {"aksi": "tes"}).status_code, 403)

        halaman_sopir_vendor = self.client.get(reverse("monitoring:master_pengemudi"))
        self.assertEqual(halaman_sopir_vendor.status_code, 200)
        self.assertNotContains(halaman_sopir_vendor, "Integrasi GPS")
        self.assertNotContains(halaman_sopir_vendor, "Sumber GPS")

        halaman_truk_vendor = self.client.get(reverse("monitoring:master_nomor_lambung_tambah"))
        self.assertEqual(halaman_truk_vendor.status_code, 200)
        self.assertNotContains(halaman_truk_vendor, 'name="sumber_gps"')
        self.assertNotContains(halaman_truk_vendor, 'name="id_gps_eksternal"')
        self.assertNotContains(halaman_truk_vendor, 'name="pengemudi_tetap"')

        # Vendor tetap bisa menambah pengemudi seperti biasa
        resp_sopir = self.client.post(
            reverse("monitoring:master_pengemudi_tambah"),
            {
                "nama": "Rusdianto",
                "email": "",
                "nomor_hp": "",
                "pin_baru": "",
                "aktif": "on",
                "truk_ditugaskan": [str(self.truk.pk)],
            },
        )
        self.assertEqual(resp_sopir.status_code, 302)
        self.assertTrue(Pengemudi.objects.filter(ekspeditur=self.vendor, nama="Rusdianto").exists())

        # Hanya Super Admin yang dapat mengelola Integrasi GPS
        akun_admin = User.objects.create_superuser(
            username="admin_gps_utama",
            email="admingps@tonasa.test",
            password="AdminGpsPassword123!",
        )
        self.client.force_login(akun_admin)

        url = f"{url_integrasi_dasar}?ekspeditur={self.vendor.kode}"
        resp_get = self.client.get(url)
        self.assertEqual(resp_get.status_code, 200)
        self.assertContains(resp_get, "KL-101")
        self.assertContains(resp_get, "Hendra Wijaya")

        # Simpan perubahan tanpa mengisi ulang token_api_baru -> token lama tetap terjaga
        resp_simpan = self.client.post(
            url,
            {
                "aksi": "simpan",
                "sumber_gps": Ekspeditur.ModeGps.PERANGKAT,
                "gps_penyedia": "Platform Armada Kalla",
                "gps_mode_auth": Ekspeditur.MetodeAuthGps.TOKEN,
                "gps_api_url": "https://gps-vendor.example.com/api/v2/positions",
                "token_api_baru": "",
                "gps_api_username": "",
                "password_api_baru": "",
                "token_webhook_baru": "",
                "gps_api_aktif": "on",
            },
        )
        self.assertEqual(resp_simpan.status_code, 302)
        self.vendor.refresh_from_db()
        self.assertEqual(self.vendor.gps_api_token, "rahasia-api-123")
        self.assertEqual(self.vendor.gps_penyedia, "Platform Armada Kalla")

        # Bila dikembalikan ke Aplikasi Sopir (Tracker Go), sinkronisasi otomatis ikut nonaktif
        resp_aplikasi = self.client.post(
            url,
            {
                "aksi": "simpan",
                "sumber_gps": Ekspeditur.ModeGps.APLIKASI,
                "gps_mode_auth": Ekspeditur.MetodeAuthGps.TOKEN,
                "gps_api_aktif": "on",
            },
        )
        self.assertEqual(resp_aplikasi.status_code, 302)
        self.vendor.refresh_from_db()
        self.assertEqual(self.vendor.sumber_gps, Ekspeditur.ModeGps.APLIKASI)
        self.assertFalse(self.vendor.gps_api_aktif)

        # Kembalikan ke mode perangkat untuk menguji Tes Koneksi
        self.vendor.sumber_gps = Ekspeditur.ModeGps.PERANGKAT
        self.vendor.gps_api_aktif = True
        self.vendor.save(update_fields=["sumber_gps", "gps_api_aktif"])

        # Uji tombol Tes Koneksi API dengan mock HTTP response
        sesi_mock = MagicMock()
        mock_session_cls.return_value.__enter__.return_value = sesi_mock
        resp_http = MagicMock(status_code=200)
        resp_http.json.return_value = {
            "Data": [{"nopol": "DD 8891 XY", "lat": -4.788, "lon": 119.63, "speed": 18, "acc": "ON"}]
        }
        sesi_mock.post.return_value = resp_http

        bacaan = tarik_data_gps_eksternal(self.vendor)
        self.assertEqual(len(bacaan), 1)

        resp_tes = self.client.post(url, {"aksi": "tes"}, follow=True)
        self.assertEqual(resp_tes.status_code, 200)
        self.assertContains(resp_tes, "Terhubung")

    def test_halaman_admin_dan_tab_integrasi_gps_superuser(self):
        User = get_user_model()
        admin_user = User.objects.create_superuser(
            username="admin_tonasa",
            email="admin@tonasa.test",
            password="AdminPassword123!",
        )
        self.client.force_login(admin_user)

        for url_admin in (
            f"{reverse('monitoring:master_integrasi_gps')}?ekspeditur={self.vendor.kode}",
            reverse("admin:monitoring_ekspeditur_changelist"),
            reverse("admin:monitoring_ekspeditur_change", args=[self.vendor.pk]),
            reverse("admin:monitoring_truk_changelist"),
            reverse("admin:monitoring_truk_change", args=[self.truk.pk]),
            reverse("admin:monitoring_pengemudi_changelist"),
            reverse("admin:monitoring_pengemudi_change", args=[self.sopir.pk]),
            reverse("admin:monitoring_areaoperasi_change", args=[self.area_muat.pk]),
            reverse("admin:auth_user_change", args=[admin_user.pk]),
            reverse("admin:auth_group_add"),
        ):
            resp = self.client.get(url_admin)
            self.assertEqual(resp.status_code, 200, f"Gagal membuka {url_admin}")

        # Pastikan di halaman Ubah Pengemudi, truk dari ekspeditur lain tersembunyi (hidden)
        vendor_lain = Ekspeditur.objects.create(
            kode="lain",
            nama="PT Armada Lain",
            nama_singkat="Armada Lain",
        )
        truk_lain = Truk.objects.create(nomor="LN-999", ekspeditur=vendor_lain, aktif=True)
        resp_ubah_sopir = self.client.get(reverse("admin:monitoring_pengemudi_change", args=[self.sopir.pk]))
        html = resp_ubah_sopir.content.decode("utf-8")
        self.assertIn("data-pemilih-truk", html)
        self.assertNotIn("FilteredSelectMultiple", html)
        # Kartu milik Kalla tampil tanpa atribut hidden, sedangkan LN-999 memiliki hidden
        self.assertRegex(
            html,
            rf'data-ekspeditur-id="{self.vendor.pk}"[^>]*>\s*<input[^>]*value="{self.truk.pk}"',
        )
        self.assertRegex(
            html,
            rf'data-ekspeditur-id="{vendor_lain.pk}"[^>]*hidden>\s*<input[^>]*value="{truk_lain.pk}"',
        )

    def test_kredensial_gps_tersimpan_terenkripsi_di_database_mentah(self):
        self.vendor.gps_api_token = "tok_sangat_rahasia_98765"
        self.vendor.gps_api_password = "SandiSubUser!2026"
        self.vendor.save()
        Ekspeditur.objects.filter(pk=self.vendor.pk).update(
            gps_webhook_secret="whk_push_rahasia_54321"
        )

        with connection.cursor() as cursor:
            cursor.execute(
                f"SELECT gps_api_token, gps_api_password, gps_webhook_secret "
                f"FROM {Ekspeditur._meta.db_table} WHERE id = %s",
                [self.vendor.pk],
            )
            mentah_token, mentah_sandi, mentah_whk = cursor.fetchone()

        for mentah, asli in (
            (mentah_token, "tok_sangat_rahasia_98765"),
            (mentah_sandi, "SandiSubUser!2026"),
            (mentah_whk, "whk_push_rahasia_54321"),
        ):
            self.assertTrue(str(mentah).startswith(AWALAN_TERENKRIPSI))
            self.assertNotIn(asli, str(mentah))

        segar = Ekspeditur.objects.get(pk=self.vendor.pk)
        self.assertEqual(segar.gps_api_token, "tok_sangat_rahasia_98765")
        self.assertEqual(segar.gps_api_password, "SandiSubUser!2026")
        self.assertEqual(segar.gps_webhook_secret, "whk_push_rahasia_54321")

    def test_pemblokiran_sourcemap_symbols_dan_proteksi_unduh_apk(self):
        cache.clear()
        self.assertIsNone(finders.find("monitoring/unduhan/Tracker-Clinker-Tonasa.apk"))
        self.assertIsNone(finders.find("monitoring/go/index.html"))
        self.assertIsNone(finders.find("monitoring/go/flutter.js.map"))
        self.assertEqual(self.client.get("/static/monitoring/go/index.html").status_code, 404)
        self.assertEqual(self.client.get("/go/splash.js").status_code, 403)

        konf_go = atur_status_web_darurat(aktif=True)
        self.client.get(f"/go/?akses={konf_go.token_akses}")
        self.assertEqual(self.client.get("/go/flutter.js.map").status_code, 404)
        self.assertEqual(self.client.get("/go/canvaskit/canvaskit.js.symbols").status_code, 404)

        # Pastikan splash.js eksternal tersedia saat /go/ ON (bebas inline script untuk CSP ketat) dan sesi web 12 jam aktif
        r_splash = self.client.get("/go/splash.js")
        self.assertEqual(r_splash.status_code, 200)
        r_splash.close()
        self.assertEqual(settings.SESSION_COOKIE_AGE, 43200)
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        self.assertTrue(settings.SECURE_CONTENT_TYPE_NOSNIFF)

        url_unduh = reverse("monitoring:unduh_apk")
        # Request HEAD (preflight browser) tidak menghabiskan kuota unduhan Wi-Fi bersama
        self.assertEqual(self.client.head(url_unduh).status_code, 200)
        for _ in range(60):
            r = self.client.get(url_unduh)
            if r.status_code == 404:
                return
            self.assertEqual(r.status_code, 200)
            r.close()

        # Permintaan ke-61 dari IP anonim yang sama ditahan rate-limit 429
        r_batas = self.client.get(url_unduh)
        self.assertEqual(r_batas.status_code, 429)

    def test_batas_5_kali_salah_password_web_tahan_1_menit_khusus_ip_tersebut(self):
        cache.clear()
        User = get_user_model()
        admin = User.objects.create_superuser(
            username="admin_uji_batas",
            email="batas@tonasa.test",
            password="SandiBenarTonasa2026!",
        )
        url_masuk = reverse("monitoring:masuk")

        # Pintu /admin/login/ otomatis dialihkan ke satu pintu /masuk/
        r_admin_login = self.client.get("/admin/login/?next=/admin/")
        self.assertRedirects(r_admin_login, f"{url_masuk}?next=%2Fadmin%2F")

        # 4 kali salah pertama dari IP 203.0.113.10 masih respons form biasa (200)
        for _ in range(4):
            r_gagal = self.client.post(
                url_masuk,
                {"username": admin.username, "password": "SandiSalah!"},
                REMOTE_ADDR="203.0.113.10",
            )
            self.assertEqual(r_gagal.status_code, 200)

        # Percobaan gagal ke-5 dari IP 203.0.113.10 langsung ditahan 1 menit (HTTP 429)
        r_ke5 = self.client.post(
            url_masuk,
            {"username": admin.username, "password": "SandiSalah!"},
            REMOTE_ADDR="203.0.113.10",
        )
        self.assertEqual(r_ke5.status_code, 429)
        self.assertEqual(r_ke5["Retry-After"], "60")

        # Selama ditahan 1 menit, IP 203.0.113.10 tetap ditolak 429
        r_ditahan = self.client.post(
            url_masuk,
            {"username": admin.username, "password": "SandiBenarTonasa2026!"},
            REMOTE_ADDR="203.0.113.10",
        )
        self.assertEqual(r_ditahan.status_code, 429)

        # Sementara itu, Admin asli dari IP lain (198.51.100.77) tetap langsung bisa masuk normal!
        r_ip_lain = self.client.post(
            url_masuk,
            {"username": admin.username, "password": "SandiBenarTonasa2026!"},
            REMOTE_ADDR="198.51.100.77",
        )
        self.assertEqual(r_ip_lain.status_code, 302)

    def test_isolasi_lintas_ekspeditur_dan_isi_master_hanya_bila_kosong(self):
        jml_truk_awal = Truk.objects.count()
        call_command("isi_master_contoh", hanya_bila_kosong=True)
        self.assertEqual(Truk.objects.count(), jml_truk_awal)

        vendor_asing = Ekspeditur.objects.create(
            kode="asing",
            nama="PT Ekspeditur Asing",
            nama_singkat="Asing",
        )
        sopir_asing = Pengemudi.objects.create(
            nama="Sopir Rahasia Asing",
            ekspeditur=vendor_asing,
            foto_profil=b"\xff\xd8\xff\xd9",
        )
        truk_asing = Truk.objects.create(nomor="AS-777", ekspeditur=vendor_asing)
        sesi_asing = SesiShift.objects.create(
            kode="shf_asing_01",
            pengemudi=sopir_asing,
            truk=truk_asing,
            ekspeditur=vendor_asing,
            instalasi=uuid4(),
            mulai=timezone.now() - timedelta(hours=2),
            selesai=timezone.now() - timedelta(hours=1),
        )

        User = get_user_model()
        akun_kalla = User.objects.create_user(username="kalla_idor_test", password="PasswordKuat123!")
        AksesVendor.objects.create(pengguna=akun_kalla, ekspeditur=self.vendor)
        self.client.force_login(akun_kalla)

        for url_terlarang in (
            reverse("monitoring:foto_pengemudi", args=[sopir_asing.pk]),
            reverse("monitoring:master_pengemudi_ubah", args=[sopir_asing.pk]),
            reverse("monitoring:master_nomor_lambung_ubah", args=[truk_asing.pk]),
            reverse("monitoring:detail_sesi_armada", args=[sesi_asing.kode]),
        ):
            self.assertEqual(self.client.get(url_terlarang).status_code, 404)

    @patch("monitoring.integrasi_gps.requests.Session")
    def test_easygo_open_api_post_token_zona_wib_ke_wita_filter_plat_dan_ritase_kontinu(self, mock_session_cls):
        self.vendor.gps_api_url = "https://vtsapi.easygo-gps.co.id/api/do/v1/LastPosition"
        self.vendor.gps_api_token = "EG-KALLA-TOKEN-2026"
        self.vendor.gps_penyedia = "EasyGo"
        self.vendor.save()

        # Tambahkan truk Kalla tanpa pengemudi tetap untuk menguji fallback bersih "Unit GPS · <nomor>"
        truk_tanpa_sopir = Truk.objects.create(
            nomor="KL-202",
            ekspeditur=self.vendor,
            plat="DD 8512 XY",
            kapasitas=32,
            aktif=True,
        )
        # Tambahkan truk milik ekspeditur lain (tidak boleh pernah tersentuh oleh sinkronisasi Kalla)
        vendor_lain = Ekspeditur.objects.create(
            kode="fajar_uji",
            nama="PT Fajar Trans Uji",
            nama_singkat="Fajar Uji",
            sumber_gps=Ekspeditur.ModeGps.PERANGKAT,
            aktif=True,
        )
        truk_vendor_lain = Truk.objects.create(
            nomor="FJ-77",
            ekspeditur=vendor_lain,
            plat="DD 7777 FJ",
            aktif=True,
        )

        # Waktu acuan: 10 Desember 2026 pukul 10:15:40 WITA (Asia/Makassar, UTC+8)
        # Di server EasyGo (Jakarta, WIB UTC+7), jam yang sama dikirim naive sebagai "2026-12-10 09:15:30"
        zona_wita = ZoneInfo("Asia/Makassar")
        acuan_wita = datetime(2026, 12, 10, 10, 15, 40, tzinfo=zona_wita)

        sesi_http = MagicMock()
        mock_session_cls.return_value.__enter__.return_value = sesi_http
        balasan_easygo = MagicMock(status_code=200)
        balasan_easygo.json.return_value = {
            "ResponseCode": 1,
            "ResponseMsg": "Success",
            "Data": [
                {
                    "NoPol": "DD8891XY",  # Tanpa spasi, harus cocok dengan "DD 8891 XY" (KL-101)
                    "IMEI": "358761090112233",
                    "Lat": -4.7860,
                    "Lon": 119.6500,
                    "Speed": 0,
                    "Direction": 185,
                    "Acc": 1,  # Status kontak mesin ON (bukan 1 meter akurasi GPS!)
                    "GpsTime": "2026-12-10 09:15:00",  # WIB (09:15 WIB == 10:15 WITA)
                },
                {
                    "NoPol": "dd-8512-xy",  # Huruf kecil + tanda hubung, cocok dengan "DD 8512 XY" (KL-202)
                    "Lat": -4.7950,
                    "Lng": 119.5900,
                    "Speed": "36",  # 36 km/jam == 10.0 m/s -> tampil 36.0 km/j di peta live
                    "Direction": 240,
                    "Acc": 0,  # Kontak mesin OFF namun kecepatan > 0 tetap valid & tidak error float
                    "GpsTime": "2026-12-10 09:15:30",
                },
                {
                    "NoPol": "B 9123 KLA",  # Unit Kalla proyek luar Tonasa (tidak ada di Data Master) -> abaikan aman
                    "Lat": -6.2000,
                    "Lon": 106.8166,
                    "Speed": 45,
                    "Acc": 1,
                    "GpsTime": "2026-12-10 09:15:20",
                },
                {
                    "NoPol": "DD7777FJ",  # Plat milik Vendor Lain -> isolasi ketat, wajib diabaikan
                    "Lat": -4.7900,
                    "Lon": 119.6100,
                    "Speed": 30,
                    "Acc": 1,
                    "GpsTime": "2026-12-10 09:15:25",
                },
            ],
        }
        sesi_http.post.return_value = balasan_easygo

        with patch("monitoring.integrasi_gps.timezone.now", return_value=acuan_wita):
            daftar_bacaan = tarik_data_gps_eksternal(self.vendor)
        self.assertEqual(len(daftar_bacaan), 4)

        # Pastikan klien HTTP EasyGo memanggil POST dengan body JSON {} dan header Token murni
        sesi_http.post.assert_called_once()
        _, kwargs_post = sesi_http.post.call_args
        self.assertEqual(kwargs_post["json"], {})
        self.assertEqual(kwargs_post["headers"]["Token"], "EG-KALLA-TOKEN-2026")
        self.assertNotIn("Authorization", kwargs_post["headers"])

        # Cek hasil konversi WIB -> WITA dan pemisahan Acc kontak mesin vs akurasi GPS 10.0m
        b_kl101 = daftar_bacaan[0]
        self.assertTrue(b_kl101.acc_nyala)
        self.assertEqual(b_kl101.akurasi_meter, AKURASI_BAWAAN_GPS_PERANGKAT_M)
        self.assertEqual(
            b_kl101.waktu_gps.astimezone(zona_wita),
            datetime(2026, 12, 10, 10, 15, 0, tzinfo=zona_wita),
        )
        b_kl202 = daftar_bacaan[1]
        self.assertFalse(b_kl202.acc_nyala)
        self.assertEqual(b_kl202.akurasi_meter, 10.0)
        self.assertAlmostEqual(b_kl202.kecepatan_mps, 10.0, places=3)

        ringkasan_awal = proses_bacaan_gps_eksternal(self.vendor, daftar_bacaan, sekarang=acuan_wita)
        self.assertEqual(ringkasan_awal["terbaca_api"], 4)
        self.assertEqual(ringkasan_awal["unit_cocok"], 2)  # Hanya KL-101 dan KL-202 milik Kalla
        self.assertEqual(ringkasan_awal["titik_disimpan"], 2)
        self.assertFalse(SesiShift.objects.filter(truk=truk_vendor_lain).exists())

        # Pastikan titik tersimpan dengan akurasi 10.0m (bukan 1m/0m dari Acc!) dan sedang_dicas merekam status Acc
        titik_kl101 = TitikGps.objects.get(sesi__truk=self.truk, seq=0)
        self.assertEqual(titik_kl101.akurasi, 10.0)
        self.assertTrue(titik_kl101.sedang_dicas)

        # Pastikan peta Live Monitoring menampilkan kecepatan 36.0 km/jam dan fallback sopir "Unit GPS · KL-202"
        peta_live = data_monitoring_armada(self.vendor, sertakan_geometri=False)
        info_kl202 = next(u for u in peta_live["truk"] if u["nomor"] == "KL-202")
        self.assertEqual(info_kl202["kecepatanKmh"], 36.0)
        self.assertEqual(info_kl202["pengemudi"], "Unit GPS · KL-202")
        self.assertEqual(info_kl202["sumberGps"], "perangkat")

        # Simulasikan perjalanan kontinu KL-101 melintasi batas > 16 jam & lewat tengah malam TANPA potong shift:
        # 1) Genapkan durasi muat >= 10 detik di Area Muat pada 09:15:15 WIB (10:15:15 WITA)
        # 2) Perjalanan panjang hingga keesokan hari (> 17 jam kemudian, melewati 00:00 WITA!) masih dalam sesi yang SAMA
        # 3) Masuk & bongkar >= 10 detik di Dermaga Biringkassi -> ritase bertambah +1 tanpa terputus!
        sesi_awal_kode = SesiShift.objects.get(truk=self.truk, selesai__isnull=True).kode
        langkah_lanjut = [
            ("2026-12-10 09:15:15", -4.7860, 119.6500, 0, 1, datetime(2026, 12, 10, 10, 15, 20, tzinfo=zona_wita)),
            ("2026-12-10 22:55:00", -4.7960, 119.5950, 36, 1, datetime(2026, 12, 10, 23, 55, 5, tzinfo=zona_wita)),
            ("2026-12-11 01:45:00", -4.8030, 119.5550, 38, 1, datetime(2026, 12, 11, 2, 45, 5, tzinfo=zona_wita)),
            ("2026-12-11 02:30:00", -4.8100, 119.5200, 0, 1, datetime(2026, 12, 11, 3, 30, 5, tzinfo=zona_wita)),
            ("2026-12-11 02:30:12", -4.8100, 119.5200, 0, 1, datetime(2026, 12, 11, 3, 30, 15, tzinfo=zona_wita)),
        ]
        for gps_time_wib, lat, lon, spd_kmj, acc_val, waktu_server in langkah_lanjut:
            tutup_sesi_kedaluwarsa(waktu_server)
            bacaan_langkah = urai_daftar_posisi_gps(
                {
                    "ResponseCode": 1,
                    "Data": [
                        {
                            "NoPol": "DD8891XY",
                            "Lat": lat,
                            "Lon": lon,
                            "Speed": spd_kmj,
                            "Direction": 250,
                            "Acc": acc_val,
                            "GpsTime": gps_time_wib,
                        }
                    ],
                },
                sekarang=waktu_server,
            )
            proses_bacaan_gps_eksternal(self.vendor, bacaan_langkah, sekarang=waktu_server)

        sesi_akhir = SesiShift.objects.get(truk=self.truk, selesai__isnull=True)
        self.assertEqual(sesi_akhir.kode, sesi_awal_kode)
        self.assertIsNone(sesi_akhir.selesai)
        self.assertEqual(sesi_akhir.ritase, 1)

        # Pastikan rekap harian & analitik Cycle Time Excel pada tanggal selesai bongkar (11 Des 2026 WITA) mencatat 1 ritase sah
        tgl_11 = datetime(2026, 12, 11, tzinfo=zona_wita).date()
        rekap_11 = rekap_sistem_harian(tgl_11, self.vendor)
        self.assertEqual(rekap_11["per_kode"][self.vendor.kode]["ritase"], 1)
        analitik_11 = analitik_cycle_time(tgl_11, self.vendor.kode)
        self.assertEqual(analitik_11["jumlah_ritase"], 1)
        self.assertEqual(analitik_11["rincian"][0]["nomor"], "KL-101")
        self.assertEqual(analitik_11["rincian"][0]["pengemudi"], "Hendra Wijaya")

    @patch("monitoring.integrasi_gps.requests.Session")
    def test_fallback_get_ke_post_dan_penolakan_token_salah_easygo(self, mock_session_cls):
        # 1. Domain kustom non-EasyGo yang menolak GET dengan 405 harus otomatis fallback ke POST JSON {}
        self.vendor.gps_penyedia = "Vendor Kustom"
        self.vendor.gps_api_url = "https://telematics.vendor-armada.co.id/v2/fleet"
        self.vendor.save()

        sesi_http = MagicMock()
        mock_session_cls.return_value.__enter__.return_value = sesi_http
        sesi_http.get.return_value = MagicMock(status_code=405)
        resp_post_ok = MagicMock(status_code=200)
        resp_post_ok.json.return_value = {
            "Result": [
                {
                    "VehicleNo": "DD 8891 XY",
                    "Lat": -4.7860,
                    "Lon": 119.6500,
                    "Speed": 18,
                    "Direction": 90,
                    "Acc": True,
                }
            ]
        }
        sesi_http.post.return_value = resp_post_ok

        hasil = tarik_data_gps_eksternal(self.vendor)
        self.assertEqual(len(hasil), 1)
        sesi_http.get.assert_called_once()
        sesi_http.post.assert_called_once()

        # 2. EasyGo mengembalikan HTTP 200 tetapi ResponseCode=0 & Data=null (Invalid Token) -> wajib raise KesalahanIntegrasiGps
        self.vendor.gps_api_url = "https://vtsapi.easygo-gps.co.id/api/do/v1/LastPosition"
        self.vendor.save()
        sesi_http.reset_mock()
        resp_token_salah = MagicMock(status_code=200)
        resp_token_salah.json.return_value = {
            "ResponseCode": 0,
            "ResponseMsg": "Invalid Token!",
            "Data": None,
        }
        sesi_http.post.return_value = resp_token_salah
        with self.assertRaises(KesalahanIntegrasiGps):
            tarik_data_gps_eksternal(self.vendor)

    def test_anti_double_counting_dua_arah_hybrid_dan_pengunci_worker(self):
        # Siapkan sopir dengan akun aplikasi HP pada truk yang sama
        atur_pin(self.sopir, "+6281277776666", "123456")
        simpan_penugasan(self.sopir, {self.truk.pk})
        self.sopir.refresh_from_db()
        PersetujuanSopir.objects.create(akun=self.sopir.akun_sopir, versi=VERSI_PERSETUJUAN_SOPIR)

        # Arah 1: Saat truk beralih ke mode Aplikasi dan sopir sedang aktif menjalankan shift HP (shf_*),
        # lalu tiba-tiba masuk bacaan GPS eksternal (misal webhook/sinkron), GPS eksternal TIDAK BOLEH menimpa sesi HP.
        self.vendor.sumber_gps = Ekspeditur.ModeGps.APLIKASI
        self.vendor.gps_api_aktif = False
        self.vendor.save()

        sesi_hp, galat_hp, kode_hp = mulai_shift_sopir(
            self.sopir.akun_sopir,
            truk_id=self.truk.pk,
            instalasi=uuid4(),
        )
        self.assertEqual(kode_hp, 201)
        self.assertTrue(sesi_hp.kode.startswith("shf_"))

        # Walaupun truk kemudian diset ke perangkat sementara sesi HP masih berjalan, GPS eksternal wajib menunggu sesi HP selesai
        self.truk.sumber_gps = Truk.SumberGps.PERANGKAT
        self.truk.save(update_fields=["sumber_gps"])
        sekarang = timezone.now()
        bacaan_ext = urai_daftar_posisi_gps(
            [{"NoPol": "DD8891XY", "Lat": -4.786, "Lon": 119.650, "Speed": 20, "Acc": 1}],
            sekarang=sekarang,
        )
        ringkasan = proses_bacaan_gps_eksternal(self.vendor, bacaan_ext, sekarang=sekarang)
        self.assertEqual(ringkasan["titik_disimpan"], 0)
        self.assertEqual(ringkasan["sesi_baru"], 0)
        self.assertEqual(TitikGps.objects.filter(sesi=sesi_hp).count(), 0)

        # Tutup sesi HP, lalu biarkan GPS eksternal membuka sesi otomatis (gps_*)
        selesai_shift_sopir(self.sopir.akun_sopir, kode_sesi=sesi_hp.kode)
        ringkasan_2 = proses_bacaan_gps_eksternal(self.vendor, bacaan_ext, sekarang=sekarang)
        self.assertEqual(ringkasan_2["sesi_baru"], 1)
        sesi_gps = SesiShift.objects.get(truk=self.truk, selesai__isnull=True)
        self.assertTrue(sesi_gps.kode.startswith("gps_"))

        # Arah 2: Selama sesi gps_* masih aktif (meskipun gps_api_aktif dimatikan), aplikasi HP sopir yang sama
        # tetap ditolak membuka shift ganda, menyuntikkan titik, ataupun menutup sesi gps_*.
        self.truk.sumber_gps = Truk.SumberGps.APLIKASI
        self.truk.save(update_fields=["sumber_gps"])

        sesi_tolak, _, status_mulai = mulai_shift_sopir(
            self.sopir.akun_sopir,
            truk_id=self.truk.pk,
            instalasi=uuid4(),
        )
        self.assertIsNone(sesi_tolak)
        self.assertEqual(status_mulai, 409)

        _, _, status_titik = simpan_paket_telemetri(
            self.sopir.akun_sopir,
            kode_sesi=sesi_gps.kode,
            truk_id=self.truk.pk,
            titik=[{"seq": 99, "t": sekarang, "lat": -4.79, "lon": 119.61, "acc": 8.0}],
        )
        self.assertEqual(status_titik, 409)

        _, _, status_stop = selesai_shift_sopir(self.sopir.akun_sopir, kode_sesi=sesi_gps.kode)
        self.assertEqual(status_stop, 409)

        # Uji pengunci anti-tumpang-tindih & loop worker sinkron_gps_eksternal
        with pengunci_siklus_sinkron_gps() as kunci_pertama:
            self.assertTrue(kunci_pertama)
            with pengunci_siklus_sinkron_gps() as kunci_tumpang_tindih:
                self.assertFalse(kunci_tumpang_tindih)

        out = StringIO()
        call_command("sinkron_gps_eksternal", "--loop", "--interval", "25", "--maks-siklus", "1", stdout=out)
        self.assertIn("interval 25 detik", out.getvalue())
        self.assertIn("berhenti dengan aman", out.getvalue())

    def test_traccar_client_iphone_push_langsung_ke_webhook_lokal(self):
        self.truk.id_gps_eksternal = "90570501"
        self.truk.save(update_fields=["id_gps_eksternal"])
        self.vendor.gps_webhook_secret = "whk_traccar_iphone_90570501"
        self.vendor.save(update_fields=["gps_webhook_secret"])

        url_push = f"{reverse('api_webhook_gps_eksternal', kwargs={'kode_ekspeditur': self.vendor.kode})}?token=whk_traccar_iphone_90570501"
        sekarang_iso = timezone.now().isoformat()
        payload_traccar_ios = {
            "device_id": "90570501",
            "location": {
                "timestamp": sekarang_iso,
                "coords": {
                    "latitude": -4.7860,
                    "longitude": 119.6500,
                    "accuracy": 6.5,
                    "speed": 10.0,
                    "heading": 180.0,
                },
                "is_moving": True,
                "battery": {"level": 0.91, "is_charging": False},
            },
        }
        r = self.client.post(
            url_push,
            data=json.dumps(payload_traccar_ios),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["unit_cocok"], 1)
        self.assertEqual(r.json()["titik_disimpan"], 1)
        st = StatusTerakhirTruk.objects.get(truk=self.truk)
        self.assertAlmostEqual(st.kecepatan, 10.0, places=2)
        self.assertIsNone(TitikGps.objects.get(sesi=st.sesi).kontak_mesin)
