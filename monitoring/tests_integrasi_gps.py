from datetime import timedelta
import json
from unittest.mock import MagicMock, patch
from uuid import uuid4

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
from .enkripsi import AWALAN_TERENKRIPSI
from .integrasi_gps import (
    KesalahanIntegrasiGps,
    proses_bacaan_gps_eksternal,
    tarik_data_gps_eksternal,
    urai_daftar_posisi_gps,
    validasi_url_gps_eksternal,
)
from .models import (
    AksesVendor,
    AreaOperasi,
    Ekspeditur,
    Pengemudi,
    PersetujuanSopir,
    SesiShift,
    StatusTerakhirTruk,
    Truk,
)
from .telemetri import mulai_shift_sopir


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

    def test_lompatan_jarak_mustahil_haversine_ditolak_meski_spd_klien_kecil(self):
        # Uji pada truk mode aplikasi agar sopir HP bisa memulai sesi nyata
        truk_hp = Truk.objects.create(
            nomor="KL-HP01",
            ekspeditur=self.vendor,
            sumber_gps=Truk.SumberGps.APLIKASI,
            aktif=True,
        )
        sopir_hp = Pengemudi.objects.create(
            nama="Sopir Uji Anti Teleport",
            ekspeditur=self.vendor,
            nomor_hp="+6281355556666",
            aktif=True,
        )
        atur_pin(sopir_hp, sopir_hp.nomor_hp, "654321")
        simpan_penugasan(sopir_hp, {truk_hp.pk})
        sopir_hp.refresh_from_db()
        PersetujuanSopir.objects.create(akun=sopir_hp.akun_sopir, versi=VERSI_PERSETUJUAN_SOPIR)

        login_resp = self.client.post(
            reverse("api_masuk_sopir"),
            {"nomor_hp": "081355556666", "pin": "654321", "instalasi": str(uuid4())},
            content_type="application/json",
        )
        self.assertEqual(login_resp.status_code, 200)
        bearer = f"Bearer {login_resp.json()['token']}"

        awal = timezone.now().replace(microsecond=0) - timedelta(minutes=5)
        mulai_resp = self.client.post(
            reverse("api_mulai_shift_sopir"),
            {"truk_id": truk_hp.pk, "mulai": awal.isoformat()},
            content_type="application/json",
            HTTP_AUTHORIZATION=bearer,
        )
        self.assertEqual(mulai_resp.status_code, 201)
        kode_sesi = mulai_resp.json()["session_id"]

        # Klien nakal memalsukan spd=5.0 m/s padahal melompat ~14 km dari Muat ke Bongkar dalam 10 detik!
        titik_manipulasi = [
            {"seq": 0, "t": awal.isoformat(), "lat": -4.7860, "lon": 119.6500, "acc": 5.0, "spd": 0.0},
            {"seq": 1, "t": (awal + timedelta(seconds=12)).isoformat(), "lat": -4.7860, "lon": 119.6500, "acc": 5.0, "spd": 0.0},
            {"seq": 2, "t": (awal + timedelta(seconds=20)).isoformat(), "lat": -4.7980, "lon": 119.5850, "acc": 5.0, "spd": 5.0},
            {"seq": 3, "t": (awal + timedelta(seconds=28)).isoformat(), "lat": -4.7980, "lon": 119.5850, "acc": 5.0, "spd": 5.0},
            {"seq": 4, "t": (awal + timedelta(seconds=36)).isoformat(), "lat": -4.8100, "lon": 119.5200, "acc": 5.0, "spd": 0.0},
            {"seq": 5, "t": (awal + timedelta(seconds=50)).isoformat(), "lat": -4.8100, "lon": 119.5200, "acc": 5.0, "spd": 0.0},
        ]
        hasil = self.client.post(
            reverse("api_kirim_titik_sopir"),
            {"session_id": kode_sesi, "truck_id": truk_hp.pk, "points": titik_manipulasi},
            content_type="application/json",
            HTTP_AUTHORIZATION=bearer,
        )
        self.assertEqual(hasil.status_code, 200)
        data_hasil = hasil.json()
        # Ritase fiktif wajib tertahan di 0 dan sesi langsung ditandai perlu_dicek
        self.assertEqual(data_hasil["ritase"], 0)
        self.assertTrue(data_hasil["perlu_dicek"])

    def test_pemblokiran_sourcemap_symbols_dan_proteksi_unduh_apk(self):
        cache.clear()
        self.assertIsNone(finders.find("monitoring/unduhan/Tracker-Clinker-Tonasa.apk"))
        self.assertIsNone(finders.find("monitoring/go/flutter.js.map"))
        self.assertEqual(self.client.get("/go/flutter.js.map").status_code, 404)
        self.assertEqual(self.client.get("/go/canvaskit/canvaskit.js.symbols").status_code, 404)

        # Pastikan splash.js eksternal tersedia (bebas inline script untuk CSP ketat) dan sesi web 12 jam aktif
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

    def test_cold_start_wifi_ke_gps_satelit_saat_kosong_tetap_mulus(self):
        sekarang = timezone.now() - timedelta(minutes=25)
        # Titik 0 dari estimasi BTS/Wi-Fi jauh di Makassar, lalu 3 detik kemudian GPS satelit mengunci di Area Muat Tonasa
        tahapan = [
            (sekarang, -5.1477, 119.4327, 0),
            (sekarang + timedelta(seconds=3), -4.7860, 119.6500, 0),
            (sekarang + timedelta(seconds=8), -4.7860, 119.6500, 0),
            (sekarang + timedelta(seconds=20), -4.7860, 119.6500, 0),
        ]
        for t, lat, lon, spd in tahapan:
            bacaan = urai_daftar_posisi_gps(
                [{"nopol": "DD 8891 XY", "lat": lat, "lon": lon, "speed": spd, "acc": 1, "gps_time": t.isoformat()}],
                sekarang=t,
            )
            proses_bacaan_gps_eksternal(self.vendor, bacaan, sekarang=t)

        sesi = SesiShift.objects.get(truk=self.truk, selesai__isnull=True)
        self.assertEqual(sesi.tahap, "muat")
        self.assertFalse(sesi.perlu_dicek)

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
