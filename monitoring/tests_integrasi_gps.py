from datetime import timedelta
import json
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .akun_sopir import VERSI_PERSETUJUAN_SOPIR, simpan_akun_dan_penugasan_sopir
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
        awal = timezone.now() - timedelta(minutes=10)
        tahapan = [
            # Masuk dan diam di Area Muat >= 10 detik
            (awal, -4.7860, 119.6500, 0),
            (awal + timedelta(seconds=15), -4.7860, 119.6500, 0),
            # Keluar dari Area Muat menuju pelabuhan (2 titik di luar poligon sesuai histeresis anti-jitter)
            (awal + timedelta(seconds=45), -4.7920, 119.6200, 38),
            (awal + timedelta(seconds=75), -4.8010, 119.5650, 42),
            # Masuk dan diam di Area Bongkar >= 10 detik -> ritase +1
            (awal + timedelta(seconds=120), -4.8100, 119.5200, 0),
            (awal + timedelta(seconds=135), -4.8100, 119.5200, 0),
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
    def test_halaman_data_master_integrasi_gps_menjaga_token_tersimpan(self, mock_session_cls):
        User = get_user_model()
        akun_vendor = User.objects.create_user(username="kalla_ops", password="PasswordKuat123!")
        AksesVendor.objects.create(pengguna=akun_vendor, ekspeditur=self.vendor)
        self.client.force_login(akun_vendor)

        url = reverse("monitoring:master_integrasi_gps")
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

        # Tambah pengemudi unit GPS tanpa nomor HP / PIN di Data Master > Pengemudi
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
