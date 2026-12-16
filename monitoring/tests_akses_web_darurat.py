from datetime import timedelta
import json
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .akses_web_darurat import (
    NAMA_COOKIE_WEB_DARURAT,
    UMUR_COOKIE_WEB_DARURAT_DETIK,
    ambil_konfigurasi_web_darurat,
    validasi_token_web_darurat,
)
from .akun_sopir import VERSI_PERSETUJUAN_SOPIR, atur_pin, simpan_penugasan
from .enkripsi import AWALAN_TERENKRIPSI
from .models import AksesVendor, Ekspeditur, KonfigurasiAksesWebDarurat, Pengemudi, TitikGps, Truk


class AksesWebDaruratGoTests(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.admin = User.objects.create_superuser(
            username="admin_utama_go",
            email="admin.go@tonasa.test",
            password="SandiAdminKuat2026!",
        )
        self.ekspeditur = Ekspeditur.objects.create(
            nama="PT Armada Nusantara",
            nama_singkat="Armada Nusantara",
            kode="armada_nusantara",
        )
        self.akun_vendor = User.objects.create_user(
            username="vendor_armada",
            email="vendor.go@tonasa.test",
            password="SandiVendorKuat2026!",
        )
        AksesVendor.objects.create(pengguna=self.akun_vendor, ekspeditur=self.ekspeditur)

        self.truk = Truk.objects.create(
            nomor="DT-88",
            plat="DD 8801 TN",
            ekspeditur=self.ekspeditur,
            kapasitas=30,
        )
        self.sopir = Pengemudi.objects.create(
            nama="Daeng Baso",
            nomor_hp="+6281299998888",
            ekspeditur=self.ekspeditur,
        )
        simpan_penugasan(self.sopir, {self.truk.pk})
        self.akun_sopir = atur_pin(self.sopir, "+6281299998888", "246810")
        self.akun_sopir.persetujuan.get_or_create(versi=VERSI_PERSETUJUAN_SOPIR)

    def test_default_off_menutup_semua_jalur_go_dan_aset_statis(self):
        konf = ambil_konfigurasi_web_darurat()
        self.assertFalse(konf.aktif)
        self.assertEqual(konf.token_akses, "")

        for jalur in (
            "/go",
            "/go/",
            "/go/index.html",
            "/go/manifest.json",
            "/go/flutter_bootstrap.js",
            "/go/main.dart.js",
            "/go/halaman-dalam",
            reverse("monitoring:masuk_google_sopir"),
        ):
            respons = self.client.get(jalur)
            self.assertEqual(respons.status_code, 403, f"Jalur {jalur} harus tertutup (403) saat OFF")
            self.assertIn("private", respons["Cache-Control"])
            self.assertIn("no-store", respons["Cache-Control"])

        # Bypass lewat URL statis langsung harus gagal total (404 & tidak terdaftar di staticfiles)
        self.assertIsNone(finders.find("monitoring/go/index.html"))
        self.assertIsNone(finders.find("monitoring/go/main.dart.js"))
        self.assertEqual(self.client.get("/static/monitoring/go/index.html").status_code, 404)
        self.assertEqual(self.client.get("/static/monitoring/go/main.dart.js").status_code, 404)

    def test_hanya_admin_yang_melihat_ikon_topbar_dan_mengubah_saklar(self):
        url_saklar = reverse("monitoring:atur_akses_web_darurat")

        # Anonim tidak bisa menyalakan saklar
        r_anon = self.client.post(
            url_saklar,
            data=json.dumps({"aktif": True}),
            content_type="application/json",
        )
        self.assertEqual(r_anon.status_code, 302)
        self.assertFalse(ambil_konfigurasi_web_darurat().aktif)

        # Akun Vendor/Ekspeditur TIDAK pernah melihat tombol di topbar dan ditolak 403 bila menembak endpoint
        klien_vendor = Client()
        klien_vendor.force_login(self.akun_vendor)
        html_vendor = klien_vendor.get(reverse("monitoring:monitoring"))
        self.assertEqual(html_vendor.status_code, 200)
        self.assertNotContains(html_vendor, "data-go-menu")
        self.assertNotContains(html_vendor, "Akses Web Darurat (/go/)")

        r_vendor = klien_vendor.post(
            url_saklar,
            data=json.dumps({"aktif": True}),
            content_type="application/json",
        )
        self.assertEqual(r_vendor.status_code, 403)
        self.assertFalse(ambil_konfigurasi_web_darurat().aktif)

        # Akun Superuser Admin melihat tombol ikon & popover di topbar dan bisa mengubah ON/OFF
        klien_admin = Client()
        klien_admin.force_login(self.admin)
        html_admin = klien_admin.get(reverse("monitoring:monitoring"))
        self.assertEqual(html_admin.status_code, 200)
        self.assertContains(html_admin, "data-go-menu")
        self.assertContains(html_admin, "Akses Web Darurat (/go/)")
        self.assertContains(html_admin, "Salin Link Token")

        r_on = klien_admin.post(
            url_saklar,
            data=json.dumps({"aktif": True}),
            content_type="application/json",
        )
        self.assertEqual(r_on.status_code, 200)
        data_on = r_on.json()
        self.assertTrue(data_on["ok"])
        self.assertTrue(data_on["aktif"])
        self.assertTrue(data_on["url_token"].startswith("https://testserver/go/?akses="))

        # Pastikan token tersimpan terenkripsi Fernet di tabel database mentah
        with connection.cursor() as cursor:
            cursor.execute(
                f"SELECT token_akses FROM {KonfigurasiAksesWebDarurat._meta.db_table} WHERE id = 1"
            )
            (token_mentah,) = cursor.fetchone()
        self.assertTrue(str(token_mentah).startswith(AWALAN_TERENKRIPSI))

    @override_settings(GUNAKAN_HTTPS=True)
    def test_link_token_cookie_koneksi_browser_putus_saat_off_dan_rotasi_token_baru(self):
        url_saklar = reverse("monitoring:atur_akses_web_darurat")
        klien_admin = Client()
        klien_admin.force_login(self.admin)

        # 1. Admin menyalakan saklar OFF -> ON
        data_on_1 = klien_admin.post(
            url_saklar,
            data=json.dumps({"aktif": True}),
            content_type="application/json",
        ).json()
        token_1 = parse_qs(urlsplit(data_on_1["url_token"]).query)["akses"][0]
        self.assertGreaterEqual(len(token_1), 32)

        # Token berlaku terus tanpa kedaluwarsa waktu selama saklar tetap ON
        self.assertTrue(validasi_token_web_darurat(token_1))

        # 2. Browser tanpa token atau token salah tetap ditolak 403 walau saklar ON
        browser_tanpa_izin = Client()
        self.assertEqual(browser_tanpa_izin.get("/go/").status_code, 403)
        self.assertEqual(browser_tanpa_izin.get("/go/?akses=token_palsu_123").status_code, 403)
        self.assertEqual(
            browser_tanpa_izin.post(
                reverse("api_masuk_sopir"),
                data=json.dumps(
                    {
                        "nomor_hp": "081299998888",
                        "pin": "246810",
                        "instalasi": str(uuid4()),
                    }
                ),
                content_type="application/json",
                HTTP_ORIGIN="https://testserver",
                HTTP_SEC_FETCH_SITE="same-origin",
            ).status_code,
            403,
        )

        # 3. Browser sopir membuka link ?akses=<token_1> -> set cookie aman & redirect bersih ke /go/
        browser_sopir = Client()
        r_masuk_go = browser_sopir.get(f"/go/?akses={token_1}", secure=True)
        self.assertEqual(r_masuk_go.status_code, 302)
        self.assertEqual(r_masuk_go["Location"], "/go/")
        self.assertEqual(r_masuk_go["Cache-Control"], "private, no-store")

        morsel = r_masuk_go.cookies[NAMA_COOKIE_WEB_DARURAT]
        self.assertEqual(morsel.value, token_1)
        self.assertTrue(morsel["httponly"])
        self.assertEqual(morsel["samesite"], "Lax")
        self.assertTrue(morsel["secure"])
        self.assertEqual(int(morsel["max-age"]), UMUR_COOKIE_WEB_DARURAT_DETIK)
        self.assertEqual(morsel["path"], "/")

        # Sekarang browser sopir bisa memuat HTML & bootstrap /go/ (dengan Cache-Control: private, no-store)
        r_html = browser_sopir.get("/go/", secure=True)
        self.assertEqual(r_html.status_code, 200)
        self.assertEqual(r_html["Cache-Control"], "private, no-store")
        r_html.close()

        r_boot = browser_sopir.get("/go/flutter_bootstrap.js", secure=True)
        self.assertEqual(r_boot.status_code, 200)
        self.assertEqual(r_boot["Cache-Control"], "private, no-store")
        isi_boot = b"".join(r_boot.streaming_content).decode("utf-8")
        self.assertIn('"useLocalCanvasKit":true', isi_boot)
        r_boot.close()

        r_ck_js = browser_sopir.get("/go/canvaskit/canvaskit.js", secure=True)
        self.assertEqual(r_ck_js.status_code, 200)
        r_ck_js.close()

        r_ck_wasm = browser_sopir.get("/go/canvaskit/canvaskit.wasm", secure=True)
        self.assertEqual(r_ck_wasm.status_code, 200)
        self.assertEqual(r_ck_wasm["Content-Type"], "application/wasm")
        r_ck_wasm.close()

        # Browser sopir juga bisa mengakses api_sopir.py dengan header browser (Origin / Referer / Sec-Fetch-Site)
        instalasi_web = str(uuid4())
        r_login_web = browser_sopir.post(
            reverse("api_masuk_sopir"),
            data=json.dumps(
                {
                    "nomor_hp": "081299998888",
                    "pin": "246810",
                    "instalasi": instalasi_web,
                }
            ),
            content_type="application/json",
            secure=True,
            HTTP_ORIGIN="https://testserver",
            HTTP_REFERER="https://testserver/go/",
            HTTP_SEC_FETCH_SITE="same-origin",
        )
        self.assertEqual(r_login_web.status_code, 200)
        bearer_web = r_login_web.json()["token"]

        r_sesi_on = browser_sopir.post(
            reverse("api_sesi_sopir"),
            data="{}",
            content_type="application/json",
            secure=True,
            HTTP_AUTHORIZATION=f"Bearer {bearer_web}",
            HTTP_SEC_FETCH_SITE="same-origin",
        )
        self.assertEqual(r_sesi_on.status_code, 200)

        # 4. Admin mematikan saklar ON -> OFF: akses /go/ dan api_sopir.py dari browser langsung putus (403)
        r_off = klien_admin.post(
            url_saklar,
            data=json.dumps({"aktif": False}),
            content_type="application/json",
        )
        self.assertEqual(r_off.status_code, 200)
        self.assertFalse(r_off.json()["aktif"])
        self.assertEqual(r_off.json()["url_token"], "")
        self.assertFalse(validasi_token_web_darurat(token_1))

        # Browser sopir masih mengirim cookie token_1 & Bearer token valid, namun langsung ditolak 403!
        self.assertEqual(browser_sopir.get("/go/", secure=True).status_code, 403)
        self.assertEqual(browser_sopir.get(f"/go/?akses={token_1}", secure=True).status_code, 403)
        for header_browser in (
            {"HTTP_ORIGIN": "https://testserver"},
            {"HTTP_SEC_FETCH_SITE": "same-origin"},
            {"HTTP_REFERER": "https://testserver/go/"},
        ):
            r_blokir_api = browser_sopir.post(
                reverse("api_sesi_sopir"),
                data="{}",
                content_type="application/json",
                secure=True,
                HTTP_AUTHORIZATION=f"Bearer {bearer_web}",
                **header_browser,
            )
            self.assertEqual(r_blokir_api.status_code, 403)

        # 5. Admin menyalakan ulang OFF -> ON: wajib keluar token BARU, token lama tetap hangus
        data_on_2 = klien_admin.post(
            url_saklar,
            data=json.dumps({"aktif": True}),
            content_type="application/json",
        ).json()
        token_2 = parse_qs(urlsplit(data_on_2["url_token"]).query)["akses"][0]
        self.assertNotEqual(token_1, token_2)

        # Cookie lama (token_1) dan link lama (?akses=token_1) tetap ditolak 403
        self.assertEqual(browser_sopir.get("/go/", secure=True).status_code, 403)
        self.assertEqual(browser_sopir.get(f"/go/?akses={token_1}", secure=True).status_code, 403)
        self.assertEqual(
            browser_sopir.post(
                reverse("api_sesi_sopir"),
                data="{}",
                content_type="application/json",
                secure=True,
                HTTP_AUTHORIZATION=f"Bearer {bearer_web}",
                HTTP_ORIGIN="https://testserver",
            ).status_code,
            403,
        )

        # Link token baru (?akses=token_2) kembali memulihkan akses
        r_masuk_baru = browser_sopir.get(f"/go/?akses={token_2}", secure=True)
        self.assertEqual(r_masuk_baru.status_code, 302)
        self.assertEqual(browser_sopir.get("/go/", secure=True).status_code, 200)
        self.assertEqual(
            browser_sopir.post(
                reverse("api_sesi_sopir"),
                data="{}",
                content_type="application/json",
                secure=True,
                HTTP_AUTHORIZATION=f"Bearer {bearer_web}",
                HTTP_ORIGIN="https://testserver",
            ).status_code,
            200,
        )

    def test_aplikasi_native_apk_tetap_jalan_normal_saat_saklar_go_off(self):
        # Pastikan saklar /go/ benar-benar OFF
        self.assertFalse(ambil_konfigurasi_web_darurat().aktif)
        self.assertEqual(self.client.get("/go/").status_code, 403)

        klien_apk = Client(HTTP_USER_AGENT="Dart/3.14 (dart:io)")
        instalasi_apk = str(uuid4())

        # 1. Cek versi aplikasi native
        r_versi = klien_apk.get(reverse("api_versi_aplikasi_sopir"))
        self.assertEqual(r_versi.status_code, 200)

        # 2. Login sopir dari APK native (tanpa header Origin / Sec-Fetch-*)
        r_login = klien_apk.post(
            reverse("api_masuk_sopir"),
            data=json.dumps(
                {
                    "nomor_hp": "081299998888",
                    "pin": "246810",
                    "instalasi": instalasi_apk,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(r_login.status_code, 200)
        token_apk = r_login.json()["token"]
        auth = {"HTTP_AUTHORIZATION": f"Bearer {token_apk}"}

        # 3. Pulihkan sesi & daftar truk
        self.assertEqual(
            klien_apk.post(
                reverse("api_sesi_sopir"),
                data="{}",
                content_type="application/json",
                **auth,
            ).status_code,
            200,
        )
        self.assertEqual(klien_apk.get(reverse("api_truk_sopir"), **auth).status_code, 200)

        # 4. Mulai shift, kirim paket telemetri GPS (termasuk uji lompatan koordinat cepat setelah Haversine dicabut), lalu selesai shift
        mulai_ts = (timezone.now().replace(microsecond=0) - timedelta(minutes=5))
        r_mulai = klien_apk.post(
            reverse("api_mulai_shift_sopir"),
            data=json.dumps({"truk_id": self.truk.pk, "mulai": mulai_ts.isoformat()}),
            content_type="application/json",
            **auth,
        )
        self.assertEqual(r_mulai.status_code, 201)
        kode_sesi = r_mulai.json()["session_id"]

        r_titik = klien_apk.post(
            reverse("api_kirim_titik_sopir"),
            data=json.dumps(
                {
                    "session_id": kode_sesi,
                    "truck_id": self.truk.pk,
                    "points": [
                        {
                            "seq": 1,
                            "t": (mulai_ts + timedelta(seconds=5)).isoformat(),
                            "lat": -4.7860,
                            "lon": 119.6540,
                            "spd": 8.0,
                            "hdg": 180.0,
                            "acc": 10.0,
                        },
                        {
                            "seq": 2,
                            "t": (mulai_ts + timedelta(seconds=10)).isoformat(),
                            "lat": -4.8300,
                            "lon": 119.6540,
                            "spd": 11.0,
                            "hdg": 180.0,
                            "acc": 8.0,
                        },
                    ],
                    "events": [],
                }
            ),
            content_type="application/json",
            **auth,
        )
        self.assertEqual(r_titik.status_code, 200)
        self.assertEqual(r_titik.json()["ack_seq"], 2)
        self.assertEqual(TitikGps.objects.filter(sesi__kode=kode_sesi).count(), 2)

        r_selesai = klien_apk.post(
            reverse("api_selesai_shift_sopir"),
            data=json.dumps(
                {
                    "session_id": kode_sesi,
                    "selesai": (mulai_ts + timedelta(minutes=2)).isoformat(),
                    "otomatis": False,
                }
            ),
            content_type="application/json",
            **auth,
        )
        self.assertEqual(r_selesai.status_code, 200)
