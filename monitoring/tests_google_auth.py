from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock, patch
from uuid import uuid4

from django.contrib.auth import SESSION_KEY, get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .akses_web_darurat import atur_status_web_darurat
from .akun_sopir import atur_pin, simpan_penugasan
from .google_auth import IdentitasGoogleTidakValid, verifikasi_identitas_google
from .models import AksesVendor, AkunGoogleWeb, Ekspeditur, Pengemudi, Truk
from .views_google import KUNCI_ALUR_GOOGLE


@override_settings(
    DEBUG=True,
    GOOGLE_CLIENT_ID="tracker.example.apps.googleusercontent.com",
    GOOGLE_CLIENT_SECRET="test-client-secret",
    GOOGLE_REDIRECT_URI="http://127.0.0.1:8000/auth/google/callback/",
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class AutentikasiGoogleTests(TestCase):
    sandi = "Sandi-Tr4cker-Test"
    pin = "123456"
    email = "akun@example.com"
    sub = "google-subject-1"

    @classmethod
    def setUpTestData(cls):
        pengguna = get_user_model()
        cls.admin = pengguna.objects.create_superuser("admin-uji", cls.email, cls.sandi)
        cls.vendor = pengguna.objects.create_user("vendor-uji", password=cls.sandi)
        cls.ekspeditur = Ekspeditur.objects.create(
            kode="satu", nama="Vendor Satu", nama_singkat="Satu",
        )
        AksesVendor.objects.create(pengguna=cls.vendor, ekspeditur=cls.ekspeditur)
        cls.sopir = Pengemudi.objects.create(
            nama="Sopir Uji", ekspeditur=cls.ekspeditur, email=cls.email,
        )
        cls.akun = atur_pin(cls.sopir, "+6281234567890", cls.pin)
        cls.truk = Truk.objects.create(nomor="DT-01", ekspeditur=cls.ekspeditur)
        simpan_penugasan(cls.sopir, {cls.truk.pk})

    def setUp(self):
        cache.clear()

    def _mulai(self, hubungkan=False, **data):
        rute = "hubungkan_google" if hubungkan else "masuk_google"
        respons = self.client.post(reverse(f"monitoring:{rute}"), data)
        uri = urlsplit(respons.url)
        self.assertEqual(uri.netloc, "accounts.google.com")
        parameter = parse_qs(uri.query)
        self.assertEqual(parameter["code_challenge_method"], ["S256"])
        self.assertEqual(parameter["scope"], ["openid email"])
        self.assertEqual(parameter["redirect_uri"], ["http://127.0.0.1:8000/auth/google/callback/"])
        return self.client.session[KUNCI_ALUR_GOOGLE]

    def _callback(self, alur, *, state=None, nonce=None, email=None, sub=None):
        with (
            patch("monitoring.views_google.tukar_kode_google", return_value="id-token") as tukar,
            patch("monitoring.views_google.verifikasi_identitas_google", return_value={
                "sub": self.sub if sub is None else sub,
                "email": self.email if email is None else email,
                "nonce": alur["nonce"] if nonce is None else nonce,
            }),
        ):
            respons = self.client.get(reverse("monitoring:callback_google"), {
                "state": alur["state"] if state is None else state, "code": "uji",
            })
        return respons, tukar

    def _kirim(self, rute, *, token=None, **data):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
        return self.client.post(reverse(rute), data, content_type="application/json", **headers)

    def test_dashboard_membutuhkan_csrf_dan_konfigurasi(self):
        halaman = reverse("monitoring:masuk")
        respons_masuk = self.client.get(halaman)
        self.assertContains(respons_masuk, "Masuk dengan Google")
        self.assertContains(respons_masuk, 'id="dialog-unduh-apk"')
        self.assertContains(respons_masuk, reverse("monitoring:unduh_apk"))
        unduh = self.client.get(reverse("monitoring:unduh_apk"))
        self.assertEqual(unduh.status_code, 200)
        self.assertIn("Tracker-Clinker-Tonasa.apk", unduh["Content-Disposition"])
        self.assertIn("noindex", unduh["X-Robots-Tag"])
        unduh.close()
        with self.settings(GOOGLE_CLIENT_SECRET=""):
            self.assertNotContains(self.client.get(halaman), "Masuk dengan Google")
        csrf_client = Client(enforce_csrf_checks=True)
        self.assertEqual(csrf_client.post(reverse("monitoring:masuk_google")).status_code, 403)

    def test_email_terdaftar_otomatis_masuk_sedangkan_email_asing_ditolak(self):
        # Email Google yang tidak terdaftar di User Panel tetap ditolak.
        respons_asing, tukar_asing = self._callback(self._mulai(), email="asing@example.com")
        self.assertRedirects(respons_asing, reverse("monitoring:masuk"))
        self.assertNotIn(SESSION_KEY, self.client.session)
        tukar_asing.assert_called_once()

        # Email yang sudah didaftarkan di User Panel langsung berhasil masuk & tertaut otomatis.
        respons_cocok, tukar_cocok = self._callback(
            self._mulai(), email=self.email.upper(), sub="sub-otomatis-admin"
        )
        self.assertRedirects(
            respons_cocok, reverse("monitoring:monitoring"), fetch_redirect_response=False
        )
        self.assertEqual(self.client.session[SESSION_KEY], str(self.admin.pk))
        self.assertEqual(AkunGoogleWeb.objects.get(pengguna=self.admin).sub, "sub-otomatis-admin")
        tukar_cocok.assert_called_once()

    def test_dashboard_membedakan_kredensial_google_ditolak_dari_gangguan_layanan(self):
        kasus = (
            (401, {"error": "invalid_client"}, "Google menolak konfigurasi login"),
            (503, {}, "Google belum dapat dihubungi"),
        )
        for status, data, pesan in kasus:
            with self.subTest(status=status):
                alur = self._mulai()
                respons_google = Mock(status_code=status)
                respons_google.json.return_value = data
                with (
                    patch("monitoring.google_auth.requests.post", return_value=respons_google),
                    patch("monitoring.views_google.verifikasi_identitas_google") as verifikasi,
                    self.assertLogs("monitoring.google_auth", level="WARNING") as log,
                ):
                    respons = self.client.get(reverse("monitoring:callback_google"), {
                        "state": alur["state"], "code": "kode-rahasia-uji",
                    }, follow=True)
                self.assertContains(respons, pesan)
                self.assertNotIn("kode-rahasia-uji", log.output[0])
                verifikasi.assert_not_called()
                self.assertNotIn(SESSION_KEY, self.client.session)

    def test_dashboard_memeriksa_password_state_nonce_dan_memakai_akun_terhubung(self):
        self.client.force_login(self.admin)
        hubungkan = reverse("monitoring:hubungkan_google")
        self.assertRedirects(
            self.client.post(hubungkan, {"password": "salah"}),
            reverse("monitoring:profil"),
        )
        self.assertNotIn(KUNCI_ALUR_GOOGLE, self.client.session)
        alur = self._mulai(hubungkan=True, password=self.sandi)
        _, tukar = self._callback(alur, state="salah")
        tukar.assert_not_called()
        self._callback(alur, nonce="salah")
        self.assertFalse(AkunGoogleWeb.objects.exists())
        self.assertNotIn(KUNCI_ALUR_GOOGLE, self.client.session)
        alur = self._mulai(hubungkan=True, password=self.sandi)
        respons, tukar = self._callback(alur)
        self.assertRedirects(respons, reverse("monitoring:profil"))
        tukar.assert_called_once_with("uji", alur["verifier"])
        self.assertEqual(AkunGoogleWeb.objects.get().pengguna, self.admin)
        self.client.logout()

        respons, _ = self._callback(self._mulai(next="https://example.com/"))
        self.assertRedirects(respons, reverse("monitoring:monitoring"), fetch_redirect_response=False)
        self.assertEqual(self.client.session[SESSION_KEY], str(self.admin.pk))

    def test_vendor_terhubung_mengikuti_akses_ekspeditur(self):
        AkunGoogleWeb.objects.create(pengguna=self.vendor, sub=self.sub)
        self._callback(self._mulai())
        self.assertEqual(self.client.session[SESSION_KEY], str(self.vendor.pk))
        self.client.logout()
        self.ekspeditur.aktif = False
        self.ekspeditur.save(update_fields=["aktif"])
        self._callback(self._mulai())
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_sopir_harus_menghubungkan_dengan_pin_dan_menerima_sesi_tracker(self):
        self.assertEqual(
            self.client.get(reverse("api_konfigurasi_google_sopir")).json(),
            {"client_id": "tracker.example.apps.googleusercontent.com"},
        )
        with self.settings(GOOGLE_CLIENT_ID=""):
            self.assertEqual(
                self.client.get(reverse("api_konfigurasi_google_sopir")).json(),
                {"client_id": None},
            )
        masuk_google = {"id_token": "id-token", "instalasi": str(uuid4())}
        tautkan = {"id_token": "id-token", "pin_lama": self.pin}
        # Email Google yang tidak terdaftar pada Data Pengemudi ditolak.
        with patch("monitoring.api_sopir.verifikasi_identitas_google", return_value={
            "sub": "sub-asing", "email": "asing@example.com",
        }):
            self.assertEqual(self._kirim("api_masuk_google_sopir", **masuk_google).status_code, 401)
            self.assertEqual(self._kirim("api_hubungkan_google_sopir", **tautkan).status_code, 401)

        # Pengemudi baru yang baru didaftarkan dengan email saja (tanpa PIN) langsung bisa Masuk dengan Google.
        sopir_email = Pengemudi.objects.create(
            nama="Sopir Google", ekspeditur=self.ekspeditur, email="sopir.google@example.com",
        )
        simpan_penugasan(sopir_email, {self.truk.pk})
        with patch("monitoring.api_sopir.verifikasi_identitas_google", return_value={
            "sub": "sub-sopir-email", "email": "SOPIR.GOOGLE@example.com",
        }):
            langsung = self._kirim("api_masuk_google_sopir", **masuk_google)
            self.assertEqual(langsung.status_code, 200)
            self.assertEqual(langsung.json()["pengemudi"]["id"], sopir_email.pk)
            self.assertTrue(langsung.json()["pengemudi"]["google_terhubung"])

        # Penautan manual via Profil dengan PIN untuk email berbeda juga tetap berfungsi.
        self.sopir.email = ""
        self.sopir.save(update_fields=["email"])
        with patch("monitoring.api_sopir.verifikasi_identitas_google", return_value={
            "sub": self.sub, "email": self.email,
        }):
            self.assertEqual(self._kirim("api_masuk_google_sopir", **masuk_google).status_code, 401)
            login = self._kirim(
                "api_masuk_sopir", nomor_hp=self.akun.nomor_hp, pin=self.pin,
                instalasi=str(uuid4()),
            ).json()
            token = login["token"]
            self.assertEqual(self._kirim(
                "api_hubungkan_google_sopir", token=token, id_token="id-token", pin_lama="999999",
            ).status_code, 400)
            self.assertEqual(self._kirim(
                "api_setuju_sopir", token=token, versi=login["versi_persetujuan"],
            ).status_code, 204)
            profil = self._kirim("api_hubungkan_google_sopir", token=token, **tautkan)
            self.assertEqual(profil.status_code, 200)
            self.assertTrue(profil.json()["pengemudi"]["google_terhubung"])

            respons = self._kirim("api_masuk_google_sopir", **masuk_google)
            self.assertEqual(respons.status_code, 200)
            profil = respons.json()
            self.assertEqual(profil["pengemudi"]["id"], self.sopir.pk)
            self.assertEqual([truk["id"] for truk in profil["truk"]], [self.truk.pk])
            self.assertTrue(profil["sudah_setuju"])
            self.assertEqual(self._kirim("api_sesi_sopir", token=token).status_code, 401)
            self.assertEqual(self._kirim("api_sesi_sopir", token=profil["token"]).status_code, 200)
            self.sopir.aktif = False
            self.sopir.save(update_fields=["aktif"])
            self.assertEqual(self._kirim("api_masuk_google_sopir", **masuk_google).status_code, 401)

    def test_verifikasi_mewajibkan_audience_web_dan_email_terverifikasi(self):
        with patch("monitoring.google_auth.id_token.verify_oauth2_token") as verifikasi:
            verifikasi.return_value = {"sub": self.sub, "email_verified": True}
            self.assertEqual(verifikasi_identitas_google("token")["sub"], self.sub)
            self.assertEqual(verifikasi.call_args.args[2], "tracker.example.apps.googleusercontent.com")
            verifikasi.return_value["email_verified"] = False
            with self.assertRaises(IdentitasGoogleTidakValid):
                verifikasi_identitas_google("token")

    def test_alur_google_oauth_sopir_pwa_satu_kali_pakai(self):
        sopir_pwa = Pengemudi.objects.create(
            nama="Sopir iPhone PWA",
            ekspeditur=self.ekspeditur,
            email="iphone.pwa@example.com",
        )
        simpan_penugasan(sopir_pwa, {self.truk.pk})

        self.assertEqual(
            self.client.get(reverse("monitoring:masuk_google_sopir"), {"kembali": "/go/"}).status_code,
            403,
        )
        konf_go = atur_status_web_darurat(aktif=True)
        self.client.get(f"/go/?akses={konf_go.token_akses}")

        mulai = self.client.get(reverse("monitoring:masuk_google_sopir"), {"kembali": "/go/"})
        self.assertEqual(mulai.status_code, 302)
        bagian = urlsplit(mulai["Location"])
        self.assertEqual(bagian.netloc, "accounts.google.com")
        parameter = parse_qs(bagian.query)
        state = parameter["state"][0]
        nonce = parameter["nonce"][0]

        with (
            patch("monitoring.views_google.tukar_kode_google", return_value="id-token-pwa"),
            patch(
                "monitoring.views_google.verifikasi_identitas_google",
                return_value={
                    "sub": "sub-iphone-pwa",
                    "email": "iphone.pwa@example.com",
                    "nonce": nonce,
                },
            ),
        ):
            cb = self.client.get(
                reverse("monitoring:callback_google"),
                {"state": state, "code": "kode-oauth-pwa"},
            )
        self.assertEqual(cb.status_code, 302)
        self.assertTrue(cb["Location"].startswith("/go/#google_tiket="))
        tiket = parse_qs(urlsplit(cb["Location"]).fragment)["google_tiket"][0]

        hasil = self._kirim(
            "api_tukar_tiket_google_pwa",
            tiket=tiket,
            instalasi=str(uuid4()),
        )
        self.assertEqual(hasil.status_code, 200)
        self.assertEqual(hasil.json()["pengemudi"]["id"], sopir_pwa.pk)

        # Tiket hanya berlaku satu kali pakai.
        ulang = self._kirim(
            "api_tukar_tiket_google_pwa",
            tiket=tiket,
            instalasi=str(uuid4()),
        )
        self.assertEqual(ulang.status_code, 401)
