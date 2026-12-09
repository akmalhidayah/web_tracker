from datetime import timedelta
from io import BytesIO
from unittest.mock import patch
from uuid import uuid4
import xml.etree.ElementTree as ET
import zipfile

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .akses_web_darurat import atur_status_web_darurat
from .akun_sopir import VERSI_PERSETUJUAN_SOPIR, atur_pin, simpan_penugasan
from .data_contoh import AREA, RUTE
from .models import (
    AksesVendor,
    AreaOperasi,
    Ekspeditur,
    KejadianPerangkat,
    Pengemudi,
    RitasePerjalanan,
    SesiShift,
    StatusTerakhirTruk,
    TitikGps,
    Truk,
)
from .telemetri import jejak_gps_sesi, pastikan_area_bawaan, sidik_jari_monitoring_armada


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class TelemetriDanShiftTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        pastikan_area_bawaan()
        pengguna = get_user_model().objects
        cls.admin = pengguna.create_superuser("admin-tel", password="Admin-Tel-12345")
        cls.akun_vendor1 = pengguna.create_user("vendor-satu", password="Vendor-Tel-12345")
        cls.akun_vendor2 = pengguna.create_user("vendor-dua", password="Vendor-Tel-12345")

        cls.vendor1 = Ekspeditur.objects.create(kode="fajar", nama="Vendor Satu", nama_singkat="Satu")
        cls.vendor2 = Ekspeditur.objects.create(kode="prima", nama="Vendor Dua", nama_singkat="Dua")
        AksesVendor.objects.create(pengguna=cls.akun_vendor1, ekspeditur=cls.vendor1)
        AksesVendor.objects.create(pengguna=cls.akun_vendor2, ekspeditur=cls.vendor2)

        cls.truk1 = Truk.objects.create(nomor="DT-31", ekspeditur=cls.vendor1, kapasitas=30)
        cls.truk2 = Truk.objects.create(nomor="DT-32", ekspeditur=cls.vendor1, kapasitas=30)
        cls.truk_lain = Truk.objects.create(nomor="DT-61", ekspeditur=cls.vendor2, kapasitas=30)

        cls.sopir1 = Pengemudi.objects.create(
            nama="Hasan", ekspeditur=cls.vendor1, nomor_hp="+6281234567891"
        )
        cls.sopir2 = Pengemudi.objects.create(
            nama="Rizal", ekspeditur=cls.vendor1, nomor_hp="+6281234567899"
        )
        atur_pin(cls.sopir1, cls.sopir1.nomor_hp, "123456")
        atur_pin(cls.sopir2, cls.sopir2.nomor_hp, "123456")
        simpan_penugasan(cls.sopir1, {cls.truk1.pk, cls.truk2.pk})
        simpan_penugasan(cls.sopir2, {cls.truk1.pk})

    def setUp(self):
        cache.clear()

    def masuk_sopir(self, nomor_hp="081234567891", pin="123456", setuju=True):
        respons = self.client.post(
            reverse("api_masuk_sopir"),
            {"nomor_hp": nomor_hp, "pin": pin, "instalasi": str(uuid4())},
            content_type="application/json",
        )
        self.assertEqual(respons.status_code, 200)
        token = respons.json()["token"]
        if setuju:
            self.kirim("api_setuju_sopir", token, versi=VERSI_PERSETUJUAN_SOPIR)
        return token

    def kirim(self, nama_url, token, **payload):
        return self.client.post(
            reverse(nama_url),
            payload,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )

    def test_area_yang_dinonaktifkan_tidak_muncul_lagi_di_mulai_shift_dan_ack(self):
        token = self.masuk_sopir()
        mulai = self.kirim("api_mulai_shift_sopir", token, truk_id=self.truk1.pk)
        self.assertEqual(mulai.status_code, 201)
        self.assertTrue(mulai.json()["areas"])

        AreaOperasi.objects.update(aktif=False)
        kode_sesi = mulai.json()["session_id"]
        lanjut = self.kirim("api_mulai_shift_sopir", token, truk_id=self.truk1.pk)
        self.assertEqual(lanjut.status_code, 200)
        self.assertEqual(lanjut.json()["areas"], [])

        titik_muat_bawaan = RUTE[0]
        ack = self.kirim(
            "api_kirim_titik_sopir",
            token,
            session_id=kode_sesi,
            truck_id=self.truk1.pk,
            points=[{
                "seq": 0,
                "t": timezone.now().isoformat(),
                "lat": titik_muat_bawaan[0],
                "lon": titik_muat_bawaan[1],
                "acc": 5,
                "spd": 0,
            }],
        )
        self.assertEqual(ack.status_code, 200)
        self.assertEqual(ack.json()["areas"], [])
        self.assertEqual(ack.json()["status"], "kosong")

    def test_alur_shift_ritase_idempoten_dan_cakupan_monitoring(self):
        token1 = self.masuk_sopir("081234567891")
        token2 = self.masuk_sopir("081234567899")
        awal = timezone.now().replace(microsecond=0) - timedelta(minutes=8)

        mulai = self.kirim(
            "api_mulai_shift_sopir", token1, truk_id=self.truk1.pk, mulai=awal.isoformat()
        )
        self.assertEqual(mulai.status_code, 201)
        data_mulai = mulai.json()
        kode_sesi = data_mulai["session_id"]
        self.assertIn("record_moving_s", data_mulai["config"])
        self.assertEqual({a["jenis"] for a in data_mulai["areas"]}, {"muat", "bongkar"})

        # Idempoten untuk sopir dan truk yang sama, tetapi blok truk berbeda / sopir lain.
        self.assertEqual(
            self.kirim("api_mulai_shift_sopir", token1, truk_id=self.truk1.pk).status_code, 200
        )
        self.assertEqual(
            self.kirim("api_mulai_shift_sopir", token1, truk_id=self.truk2.pk).status_code, 409
        )
        self.assertEqual(
            self.kirim("api_mulai_shift_sopir", token2, truk_id=self.truk1.pk).status_code, 409
        )
        # Logout ditolak selama shift aktif.
        self.assertEqual(self.kirim("api_keluar_sopir", token1).status_code, 409)

        muat = RUTE[0]
        jalan = RUTE[len(RUTE) // 2]
        bongkar = AREA[1]["posisi"]

        def buat_titik(seq, detik, pos, spd=0.0, acc=6.0, bat=81):
            return {
                "seq": seq,
                "t": (awal + timedelta(seconds=detik)).isoformat(),
                "lat": pos[0],
                "lon": pos[1],
                "acc": acc,
                "spd": spd,
                "brg": 210.0,
                "bat": bat,
                "chg": True,
            }

        paket = [
            buat_titik(0, 0, muat, spd=0.0),
            buat_titik(1, 30, muat, spd=0.0),
            buat_titik(2, 60, jalan, spd=9.0),
            buat_titik(3, 90, jalan, spd=9.5),
            # Sampel akurasi buruk (>30m) di tengah jalan tidak boleh membatalkan siklus bermuatan.
            buat_titik(4, 120, muat, spd=0.0, acc=48.0),
            buat_titik(5, 150, bongkar, spd=0.0),
            buat_titik(6, 180, bongkar, spd=0.0),
            buat_titik(7, 210, jalan, spd=8.5),
            buat_titik(8, 240, jalan, spd=8.5, bat=79),
        ]

        for _ in range(2):
            balasan = self.kirim(
                "api_kirim_titik_sopir",
                token1,
                session_id=kode_sesi,
                truck_id=self.truk1.pk,
                points=paket,
                events=[{"t": (awal + timedelta(seconds=200)).isoformat(), "type": "low_battery"}],
            )
            self.assertEqual(balasan.status_code, 200)
            isi = balasan.json()
            self.assertEqual(isi["ack_seq"], 8)
            self.assertEqual(
                isi["pemuatan_terakhir_ms"],
                int((awal + timedelta(seconds=90)).timestamp() * 1000),
            )
            self.assertEqual(isi["areas"], data_mulai["areas"])
            self.assertEqual(isi["ritase"], 1)
            self.assertEqual(isi["status"], "kosong")

        self.assertEqual(TitikGps.objects.filter(sesi__kode=kode_sesi).count(), 9)
        self.assertTrue(TitikGps.objects.get(sesi__kode=kode_sesi, seq=4).kualitas_buruk)
        self.assertEqual(KejadianPerangkat.objects.filter(sesi__kode=kode_sesi).count(), 1)
        self.assertEqual(RitasePerjalanan.objects.filter(sesi__kode=kode_sesi).count(), 1)

        # Cek endpoint JSON Monitoring untuk Admin, Vendor pemilik, dan Vendor lain.
        self.client.force_login(self.admin)
        data_admin = self.client.get(reverse("monitoring:monitoring_armada")).json()
        self.assertEqual(data_admin["mode"], "operasional")
        peta_admin = {u["nomor"]: u for u in data_admin["truk"]}
        vendor_admin = {v["id"]: (v["aktif"], v["total"]) for v in data_admin["ekspeditur"]}
        self.assertEqual(vendor_admin, {"fajar": (1, 2), "prima": (0, 1)})
        self.assertEqual(set(peta_admin), {"DT-31", "DT-32", "DT-61"})
        self.assertEqual(peta_admin["DT-31"]["ritase"], 1)
        self.assertEqual(peta_admin["DT-31"]["pengemudi"], "Hasan")
        self.assertEqual(peta_admin["DT-31"]["baterai"], 79)
        self.assertTrue(peta_admin["DT-31"]["sesiAktif"])
        self.assertIsNotNone(peta_admin["DT-31"]["mulaiSesi"])
        self.assertIsNone(peta_admin["DT-31"]["selesaiSesi"])
        self.assertIsNone(peta_admin["DT-61"]["posisi"])

        self.client.force_login(self.akun_vendor1)
        data_v1 = self.client.get(reverse("monitoring:monitoring_armada")).json()
        self.assertEqual({u["nomor"] for u in data_v1["truk"]}, {"DT-31", "DT-32"})

        self.client.force_login(self.akun_vendor2)
        data_v2 = self.client.get(reverse("monitoring:monitoring_armada")).json()
        self.assertEqual([u["nomor"] for u in data_v2["truk"]], ["DT-61"])
        self.assertIsNone(data_v2["truk"][0]["posisi"])

        # Verifikasi stream satu arah SSE (Server-Sent Events) tercakup per peran & ringan tanpa geometri statis.
        stream_v1 = b"".join(
            self.client.get(reverse("monitoring:monitoring_armada_stream"), {"sekali": "1"}).streaming_content
        ).decode("utf-8")
        self.assertIn("event: armada", stream_v1)
        self.assertIn('"DT-61"', stream_v1)
        self.assertNotIn('"DT-31"', stream_v1)
        self.assertNotIn('"rute"', stream_v1)

        # Selesaikan shift, periksa idempotensi, logout, dan kemunculan di Laporan Armada.
        selesai = self.kirim(
            "api_selesai_shift_sopir",
            token1,
            session_id=kode_sesi,
            selesai=(awal + timedelta(minutes=65)).isoformat(),
        )
        self.assertEqual(selesai.status_code, 200)
        self.assertEqual(
            self.kirim("api_selesai_shift_sopir", token1, session_id=kode_sesi).status_code, 200
        )

        self.client.force_login(self.admin)
        data_setelah_selesai = self.client.get(reverse("monitoring:monitoring_armada")).json()
        self.assertEqual(
            {v["id"]: (v["aktif"], v["total"]) for v in data_setelah_selesai["ekspeditur"]},
            {"fajar": (0, 2), "prima": (0, 1)},
        )
        peta_setelah = {u["nomor"]: u for u in data_setelah_selesai["truk"]}
        self.assertFalse(peta_setelah["DT-31"]["sesiAktif"])
        self.assertIsNotNone(peta_setelah["DT-31"]["selesaiSesi"])
        self.assertIsNotNone(peta_setelah["DT-31"]["posisi"])
        self.assertEqual(peta_setelah["DT-31"]["pengemudi"], "Hasan")
        self.assertEqual(peta_setelah["DT-31"]["ritase"], 1)

        # Saat sopir berikutnya memulai shift baru pada truk yang sama, koordinat shift lama direset
        # sehingga truk tidak mewarisi titik/jam basi milik shift sebelumnya.
        mulai_baru = self.kirim("api_mulai_shift_sopir", token2, truk_id=self.truk1.pk)
        self.assertEqual(mulai_baru.status_code, 201)
        kode_sesi_baru = mulai_baru.json()["session_id"]
        data_shift_baru = self.client.get(reverse("monitoring:monitoring_armada")).json()
        peta_shift_baru = {u["nomor"]: u for u in data_shift_baru["truk"]}
        self.assertTrue(peta_shift_baru["DT-31"]["sesiAktif"])
        self.assertIsNone(peta_shift_baru["DT-31"]["selesaiSesi"])
        self.assertIsNone(peta_shift_baru["DT-31"]["posisi"])
        self.assertEqual(peta_shift_baru["DT-31"]["pengemudi"], "Rizal")
        self.kirim("api_selesai_shift_sopir", token2, session_id=kode_sesi_baru)

        tanggal_lokal = timezone.localtime(awal).date().isoformat()
        laporan_sesi = self.client.get(
            reverse("monitoring:laporan_armada"), {"tanggal": tanggal_lokal}
        )
        baris_dt31 = [
            b for b in laporan_sesi.context["sesi"]
            if b["nomor"] == "DT-31" and b["pengemudi"] == "Hasan"
        ]
        self.assertEqual(len(baris_dt31), 1)
        self.assertEqual(baris_dt31[0]["ritase"], 1)
        self.assertEqual(baris_dt31[0]["estimasi_muatan"], 30)

        self.assertEqual(self.kirim("api_keluar_sopir", token1).status_code, 204)

    def test_paket_terlambat_diproses_berurutan_tanpa_menimpa_posisi_terbaru(self):
        token = self.masuk_sopir("081234567891")
        awal = timezone.now().replace(microsecond=0) - timedelta(minutes=10)
        kode_sesi = self.kirim(
            "api_mulai_shift_sopir", token, truk_id=self.truk1.pk, mulai=awal.isoformat()
        ).json()["session_id"]

        muat, jalan, bongkar = RUTE[0], RUTE[10], AREA[1]["posisi"]

        def pt(seq, detik, pos, spd=0.0):
            return {
                "seq": seq,
                "t": (awal + timedelta(seconds=detik)).isoformat(),
                "lat": pos[0],
                "lon": pos[1],
                "acc": 5.0,
                "spd": spd,
                "brg": 90.0,
                "bat": 65,
                "chg": False,
            }

        # Paket akhir (bongkar -> keluar) datang lebih dulu sebelum paket awal (muat -> keluar).
        paket_akhir = [
            pt(4, 120, bongkar, 0.0),
            pt(5, 150, bongkar, 0.0),
            pt(6, 180, jalan, 8.0),
            pt(7, 210, jalan, 8.0),
        ]
        r1 = self.kirim("api_kirim_titik_sopir", token, session_id=kode_sesi, points=paket_akhir)
        self.assertEqual(r1.json()["ritase"], 0)
        st = StatusTerakhirTruk.objects.get(truk=self.truk1)
        waktu_terbaru = st.waktu_gps

        # Paket awal yang terlambat masuk kemudian -> ritase tetap terhitung 1, posisi terakhir tetap t=210s.
        paket_awal_terlambat = [
            pt(0, 0, muat, 0.0),
            pt(1, 30, muat, 0.0),
            pt(2, 60, jalan, 8.0),
            pt(3, 90, jalan, 8.0),
        ]
        r2 = self.kirim(
            "api_kirim_titik_sopir", token, session_id=kode_sesi, points=paket_awal_terlambat
        )
        self.assertEqual(r2.json()["ritase"], 1)
        st.refresh_from_db()
        self.assertEqual(st.waktu_gps, waktu_terbaru)
        self.assertAlmostEqual(st.lat, jalan[0])

    def test_sesi_16_jam_ditutup_otomatis(self):
        token = self.masuk_sopir("081234567891")
        mulai_lama = timezone.now() - timedelta(hours=17)
        with patch("monitoring.telemetri.timezone.now", return_value=mulai_lama):
            kode = self.kirim("api_mulai_shift_sopir", token, truk_id=self.truk1.pk).json()[
                "session_id"
            ]

        self.client.force_login(self.admin)
        self.client.get(reverse("monitoring:monitoring_armada"))
        sesi = SesiShift.objects.get(kode=kode)
        self.assertEqual(sesi.cara_selesai, SesiShift.CaraSelesai.OTOMATIS)
        self.assertEqual(sesi.selesai, sesi.mulai + timedelta(hours=16))

        # Jika HP sopir baru online kembali membawa waktu selesai manual yang terjadi sebelum 16 jam,
        # server mengoreksi jam selesai ke waktu manual sebenarnya secara idempoten.
        selesai_manual = sesi.mulai + timedelta(hours=7, minutes=30)
        koreksi = self.kirim(
            "api_selesai_shift_sopir",
            token,
            session_id=kode,
            selesai=selesai_manual.isoformat(),
            otomatis=False,
        )
        self.assertEqual(koreksi.status_code, 200)
        sesi.refresh_from_db()
        self.assertEqual(sesi.cara_selesai, SesiShift.CaraSelesai.MANUAL)
        self.assertEqual(sesi.selesai, selesai_manual)

    def test_interval_produksi_30_detik_dan_inkremental_tanpa_hapus_ulang_ritase(self):
        self.assertEqual(settings.SOPIR_REKAM_BERGERAK_DETIK, 5)
        self.assertEqual(settings.SOPIR_REKAM_DIAM_DETIK, 120)
        self.assertEqual(settings.SOPIR_UPLOAD_DETIK, 5)

        token = self.masuk_sopir("081234567891")
        awal = timezone.now().replace(microsecond=0) - timedelta(minutes=15)
        mulai = self.kirim(
            "api_mulai_shift_sopir", token, truk_id=self.truk1.pk, mulai=awal.isoformat()
        ).json()
        kode_sesi = mulai["session_id"]
        self.assertEqual(
            mulai["config"],
            {"record_moving_s": 5, "record_idle_s": 120, "upload_s": 5},
        )

        muat, jalan, bongkar = RUTE[0], RUTE[len(RUTE) // 2], AREA[1]["posisi"]

        def pt(seq, detik, pos, spd=0.0):
            return {
                "seq": seq,
                "t": (awal + timedelta(seconds=detik)).isoformat(),
                "lat": pos[0],
                "lon": pos[1],
                "acc": 5.0,
                "spd": spd,
                "brg": 180.0,
                "bat": 90,
                "chg": True,
            }

        paket_siklus_1 = [
            pt(0, 0, muat, 0.0),
            pt(1, 30, muat, 0.0),
            pt(2, 60, jalan, 9.0),
            pt(3, 90, jalan, 9.0),
            pt(4, 120, bongkar, 0.0),
            pt(5, 150, bongkar, 0.0),
            pt(6, 180, jalan, 9.0),
            pt(7, 210, jalan, 9.0),
        ]
        r1 = self.kirim("api_kirim_titik_sopir", token, session_id=kode_sesi, points=paket_siklus_1)
        self.assertEqual(r1.json()["ritase"], 1)
        id_ritase_pertama = RitasePerjalanan.objects.get(sesi__kode=kode_sesi, urutan=1).pk

        paket_siklus_2 = [
            pt(8, 240, muat, 0.0),
            pt(9, 270, muat, 0.0),
            pt(10, 300, jalan, 9.0),
            pt(11, 330, jalan, 9.0),
            pt(12, 360, bongkar, 0.0),
            pt(13, 390, bongkar, 0.0),
            pt(14, 420, jalan, 9.0),
            pt(15, 450, jalan, 9.0),
        ]
        with CaptureQueriesContext(connection) as kueri_rutin:
            r2 = self.kirim(
                "api_kirim_titik_sopir", token, session_id=kode_sesi, points=paket_siklus_2
            )
        self.assertEqual(r2.json()["ritase"], 2)
        sql_rutin = [q["sql"].upper() for q in kueri_rutin.captured_queries]
        # Tidak boleh menghapus ulang tabel ritase atau membaca seluruh histori titik sesi.
        self.assertFalse(any("DELETE FROM" in s and "RITASEPERJALANAN" in s for s in sql_rutin))
        self.assertFalse(any("TITIKGPS" in s and "ORDER BY" in s for s in sql_rutin))
        self.assertEqual(
            RitasePerjalanan.objects.get(sesi__kode=kode_sesi, urutan=1).pk,
            id_ritase_pertama,
        )

        # Kiriman duplikat diproses jalur cepat tanpa INSERT/UPDATE/DELETE ulang.
        with CaptureQueriesContext(connection) as kueri_duplikat:
            r_dup = self.kirim(
                "api_kirim_titik_sopir", token, session_id=kode_sesi, points=paket_siklus_2
            )
        self.assertEqual(r_dup.json()["ritase"], 2)
        self.assertEqual(r_dup.json()["ack_seq"], 15)
        sql_duplikat = [
            q["sql"].upper()
            for q in kueri_duplikat.captured_queries
            if "SESILOGINSOPIR" not in q["sql"].upper()
        ]
        self.assertFalse(any(s.startswith(("INSERT", "UPDATE", "DELETE")) for s in sql_duplikat))
        self.assertEqual(TitikGps.objects.filter(sesi__kode=kode_sesi).count(), 16)

    def test_bongkar_10_detik_langsung_kosong_tanpa_syarat_kecepatan_dan_tanpa_keluar(self):
        token = self.masuk_sopir("081234567891")
        awal = timezone.now().replace(microsecond=0) - timedelta(minutes=5)
        kode_sesi = self.kirim(
            "api_mulai_shift_sopir", token, truk_id=self.truk1.pk, mulai=awal.isoformat()
        ).json()["session_id"]

        muat, jalan, bongkar = RUTE[0], RUTE[len(RUTE) // 2], AREA[1]["posisi"]

        def pt(seq, detik, pos, spd=9.5):
            return {
                "seq": seq,
                "t": (awal + timedelta(seconds=detik)).isoformat(),
                "lat": pos[0],
                "lon": pos[1],
                "acc": 5.0,
                "spd": spd,
                "brg": 200.0,
                "bat": 85,
                "chg": False,
            }

        # Kecepatan tinggi (9.5 m/s) tetap sah di Muat, dan 9 detik di Bongkar masih berstatus 'bongkar'.
        belum_10_detik = [
            pt(0, 0, muat, 9.5),
            pt(1, 5, muat, 9.5),
            pt(2, 10, jalan, 11.0),
            pt(3, 15, jalan, 11.0),
            pt(4, 20, bongkar, 8.0),
            pt(5, 29, bongkar, 8.0),
        ]
        r_tunggu = self.kirim(
            "api_kirim_titik_sopir", token, session_id=kode_sesi, points=belum_10_detik
        ).json()
        self.assertEqual(r_tunggu["status"], "bongkar")
        self.assertEqual(r_tunggu["ritase"], 0)

        # Begitu genap >= 10 detik di dalam poligon Bongkar (t=30s), langsung menjadi 'kosong' + 1 ritase tanpa keluar poligon!
        genap_10_detik_dan_parkir = [
            pt(6, 30, bongkar, 7.0),
            pt(7, 40, bongkar, 0.0),
        ]
        r_selesai = self.kirim(
            "api_kirim_titik_sopir", token, session_id=kode_sesi, points=genap_10_detik_dan_parkir
        ).json()
        self.assertEqual(r_selesai["status"], "kosong")
        self.assertEqual(r_selesai["ritase"], 1)
        self.assertFalse(r_selesai["perlu_dicek"])

    def test_isolasi_simulasi_dari_monitoring_dan_laporan_operasional(self):
        # Saat database operasional kosong pun, Monitoring tetap mode operasional (bukan simulasi).
        self.client.force_login(self.admin)
        awal_kosong = self.client.get(reverse("monitoring:monitoring_armada")).json()
        self.assertEqual(awal_kosong["mode"], "operasional")
        self.assertTrue(all(u["posisi"] is None for u in awal_kosong["truk"]))

        token = self.masuk_sopir("081234567891")
        # Server operasional bawaan menolak pembukaan shift simulasi.
        ditolak = self.kirim(
            "api_mulai_shift_sopir", token, truk_id=self.truk1.pk, simulasi=True
        )
        self.assertEqual(ditolak.status_code, 403)

        # Bahkan bila dijalankan di lingkungan demo eksplisit, data simulasi tidak mencemari operasional.
        awal = timezone.now().replace(microsecond=0) - timedelta(minutes=10)
        with override_settings(SOPIR_IZINKAN_SIMULASI=True):
            kode_sim = self.kirim(
                "api_mulai_shift_sopir",
                token,
                truk_id=self.truk1.pk,
                mulai=awal.isoformat(),
                simulasi=True,
            ).json()["session_id"]
            muat, jalan, bongkar = RUTE[0], RUTE[len(RUTE) // 2], AREA[1]["posisi"]
            titik_sim = [
                {"seq": i, "t": (awal + timedelta(seconds=i * 30)).isoformat(), "lat": pos[0], "lon": pos[1], "acc": 5.0, "spd": spd}
                for i, (pos, spd) in enumerate([
                    (muat, 0.0), (muat, 0.0), (jalan, 9.0), (jalan, 9.0),
                    (bongkar, 0.0), (bongkar, 0.0), (jalan, 9.0), (jalan, 9.0),
                ])
            ]
            balasan_sim = self.kirim(
                "api_kirim_titik_sopir",
                token,
                session_id=kode_sim,
                points=titik_sim,
                simulasi=True,
            )
            self.assertEqual(balasan_sim.json()["ritase"], 1)
            self.kirim(
                "api_selesai_shift_sopir",
                token,
                session_id=kode_sim,
                selesai=(awal + timedelta(minutes=30)).isoformat(),
            )

        self.assertFalse(StatusTerakhirTruk.objects.filter(truk=self.truk1).exists())
        peta_setelah = self.client.get(reverse("monitoring:monitoring_armada")).json()
        peta_dt31 = next(u for u in peta_setelah["truk"] if u["nomor"] == "DT-31")
        self.assertIsNone(peta_dt31["posisi"])

        tanggal_lokal = timezone.localtime(awal).date().isoformat()
        lap = self.client.get(reverse("monitoring:laporan_armada"), {"tanggal": tanggal_lokal})
        self.assertEqual(lap.context["sesi"], [])

    def test_info_versi_aplikasi_sopir_dan_halaman_masuk(self):
        respons = self.client.get(reverse("api_versi_aplikasi_sopir"))
        self.assertEqual(respons.status_code, 200)
        data = respons.json()
        self.assertEqual(data["versi"], "1.0.14")
        self.assertEqual(data["build"], 16)
        if data["tersedia"]:
            self.assertTrue(data["url_unduh"].endswith(reverse("monitoring:unduh_apk")))

        masuk_html = self.client.get(reverse("monitoring:masuk"))
        self.assertEqual(masuk_html.status_code, 200)
        self.assertNotContains(masuk_html, "Ketuk untuk mengunduh APK resmi")
        self.assertNotContains(masuk_html, "Unduh APK Sopir")
        if data["tersedia"]:
            self.assertContains(masuk_html, "Versi 1.0.14")
        self.assertContains(masuk_html, "data-toggle-tema")
        self.assertContains(masuk_html, "tema.js")

        self.assertEqual(self.client.get("/go/").status_code, 403)
        konf_go = atur_status_web_darurat(aktif=True)
        masuk_go = self.client.get(f"/go/?akses={konf_go.token_akses}")
        self.assertEqual(masuk_go.status_code, 302)

        pwa_html = self.client.get("/go/")
        self.assertEqual(pwa_html.status_code, 200)
        self.assertEqual(pwa_html["Cache-Control"], "private, no-store")
        isi_pwa = b"".join(pwa_html.streaming_content).decode("utf-8")
        self.assertIn('<base href="/go/">', isi_pwa)
        self.assertIn("Tracker Go", isi_pwa)
        pwa_html.close()

        pwa_manifest = self.client.get("/go/manifest.json")
        self.assertEqual(pwa_manifest.status_code, 200)
        self.assertEqual(pwa_manifest["Content-Type"], "application/manifest+json")
        pwa_manifest.close()

        self.client.force_login(self.admin)
        dash_html = self.client.get(reverse("monitoring:monitoring"))
        self.assertEqual(dash_html.status_code, 200)
        self.assertContains(dash_html, "data-toggle-tema")
        self.assertContains(dash_html, "tema.js")

    def test_lapor_kendala_tanpa_titik_gps_live_monitoring_notifikasi_dan_selesai(self):
        token = self.masuk_sopir("081234567891")
        awal = timezone.now().replace(microsecond=0) - timedelta(minutes=10)
        kode_sesi = self.kirim(
            "api_mulai_shift_sopir", token, truk_id=self.truk1.pk, mulai=awal.isoformat()
        ).json()["session_id"]

        sidik_awal = sidik_jari_monitoring_armada()

        # Kirim kendala tanpa titik GPS, bahkan dengan jam HP maju 2 menit (harus di-clamp ke sekarang).
        waktu_hp_maju = (timezone.now() + timedelta(minutes=2)).isoformat()
        balasan = self.kirim(
            "api_kirim_titik_sopir",
            token,
            session_id=kode_sesi,
            points=[],
            events=[{"t": waktu_hp_maju, "type": "issue_mechanical"}],
        )
        self.assertEqual(balasan.status_code, 200)

        sidik_kendala = sidik_jari_monitoring_armada()
        self.assertNotEqual(sidik_awal, sidik_kendala)

        # Admin melihat kendala pada peta & lonceng notifikasi langsung tanpa tertunda jam HP maju.
        self.client.force_login(self.admin)
        armada_admin = self.client.get(reverse("monitoring:monitoring_armada")).json()
        dt31 = next(u for u in armada_admin["truk"] if u["nomor"] == "DT-31")
        self.assertEqual(dt31["kendala"]["kode"], "issue_mechanical")
        self.assertEqual(dt31["kendala"]["label"], "Kendala ban / mesin")

        notif_admin = self.client.get(reverse("monitoring:pemberitahuan")).json()["item"]
        self.assertTrue(any(item["judul"] == "Kendala ban/mesin · DT-31" for item in notif_admin))

        # Vendor pemilik melihatnya, sedangkan Vendor 2 terisolasi penuh.
        self.client.force_login(self.akun_vendor1)
        notif_v1 = self.client.get(reverse("monitoring:pemberitahuan")).json()["item"]
        self.assertTrue(any(item["judul"] == "Kendala ban/mesin · DT-31" for item in notif_v1))

        self.client.force_login(self.akun_vendor2)
        notif_v2 = self.client.get(reverse("monitoring:pemberitahuan")).json()["item"]
        self.assertFalse(any("DT-31" in item["judul"] for item in notif_v2))

        # Sopir menekan "Kendala selesai · lanjut jalan" -> lencana kendala langsung hilang di peta.
        balasan_selesai = self.kirim(
            "api_kirim_titik_sopir",
            token,
            session_id=kode_sesi,
            points=[],
            events=[{"t": timezone.now().isoformat(), "type": "issue_resolved"}],
        )
        self.assertEqual(balasan_selesai.status_code, 200)
        self.client.force_login(self.admin)
        armada_normal = self.client.get(reverse("monitoring:monitoring_armada")).json()
        dt31_normal = next(u for u in armada_normal["truk"] if u["nomor"] == "DT-31")
        self.assertIsNone(dt31_normal["kendala"])

    def test_ekspor_excel_proteksi_formula_injection_isolasi_vendor_dan_cycle_time(self):
        mulai = timezone.now().replace(microsecond=0) - timedelta(hours=2)
        sopir_injeksi = Pengemudi.objects.create(
            nama="=CMD|' /C calc'!A0", ekspeditur=self.vendor1
        )
        sopir_vendor2 = Pengemudi.objects.create(
            nama="Budi Vendor Rahasia", ekspeditur=self.vendor2
        )
        sesi1 = SesiShift.objects.create(
            kode="shf_xlsx_1",
            pengemudi=sopir_injeksi,
            truk=self.truk1,
            ekspeditur=self.vendor1,
            instalasi=uuid4(),
            mulai=mulai,
            selesai=mulai + timedelta(minutes=90),
            cara_selesai=SesiShift.CaraSelesai.MANUAL,
            ritase=1,
            perlu_dicek=True,
        )
        RitasePerjalanan.objects.create(
            sesi=sesi1,
            truk=self.truk1,
            urutan=1,
            masuk_muat=mulai + timedelta(minutes=5),
            keluar_muat=mulai + timedelta(minutes=20),
            masuk_bongkar=mulai + timedelta(minutes=50),
            keluar_bongkar=mulai + timedelta(minutes=62),
            ton_estimasi=30,
            data_tidak_lengkap=False,
        )
        sesi2 = SesiShift.objects.create(
            kode="shf_xlsx_2",
            pengemudi=sopir_vendor2,
            truk=self.truk_lain,
            ekspeditur=self.vendor2,
            instalasi=uuid4(),
            mulai=mulai,
            selesai=mulai + timedelta(minutes=80),
            cara_selesai=SesiShift.CaraSelesai.MANUAL,
            ritase=1,
        )
        RitasePerjalanan.objects.create(
            sesi=sesi2,
            truk=self.truk_lain,
            urutan=1,
            masuk_muat=mulai + timedelta(minutes=10),
            keluar_muat=mulai + timedelta(minutes=22),
            masuk_bongkar=mulai + timedelta(minutes=52),
            keluar_bongkar=mulai + timedelta(minutes=64),
            ton_estimasi=30,
        )

        tanggal_str = timezone.localtime(mulai).date().isoformat()
        self.client.force_login(self.admin)

        # 1. Halaman Laporan Armada memuat kartu Analitik Cycle Time & Antrean + tautan Unduh Excel.
        hal_armada = self.client.get(reverse("monitoring:laporan_armada"), {"tanggal": tanggal_str})
        self.assertContains(hal_armada, "Analitik Cycle Time &amp; Antrean")
        self.assertContains(hal_armada, "Unduh Excel")
        self.assertEqual(hal_armada.context["analitik"]["jumlah_ritase"], 2)

        # 2. Berkas Excel Laporan Armada & Lihat Laporan valid secara ZIP + XML ECMA-376 & kebal Formula Injection.
        unduh_armada = self.client.get(
            reverse("monitoring:ekspor_laporan_armada"), {"tanggal": tanggal_str}
        )
        self.assertEqual(unduh_armada.status_code, 200)
        self.assertEqual(
            unduh_armada["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        with zipfile.ZipFile(BytesIO(unduh_armada.content)) as arsip:
            sheet1_xml = arsip.read("xl/worksheets/sheet1.xml").decode("utf-8")
            sheet2_xml = arsip.read("xl/worksheets/sheet2.xml").decode("utf-8")
            ET.fromstring(sheet1_xml)
            ET.fromstring(sheet2_xml)
            ET.fromstring(arsip.read("xl/styles.xml"))
            # Pastikan karakter '=' diawali tanda kutip tunggal agar tidak dieksekusi Excel.
            self.assertIn("'=CMD|' /C calc'!A0", sheet1_xml)
            self.assertIn("Perlu dicek", sheet1_xml)
            self.assertIn("Budi Vendor Rahasia", sheet1_xml)

        unduh_harian = self.client.get(
            reverse("monitoring:ekspor_laporan"), {"tanggal": tanggal_str}
        )
        self.assertEqual(unduh_harian.status_code, 200)
        with zipfile.ZipFile(BytesIO(unduh_harian.content)) as arsip_harian:
            ET.fromstring(arsip_harian.read("xl/worksheets/sheet1.xml"))
            ET.fromstring(arsip_harian.read("xl/worksheets/sheet2.xml"))

        # 3. Isolasi ketat Vendor: Vendor 1 tidak boleh mengekspor data Vendor 2 meski memanipulasi query ?ekspeditur=.
        self.client.force_login(self.akun_vendor1)
        unduh_v1 = self.client.get(
            reverse("monitoring:ekspor_laporan_armada"),
            {"tanggal": tanggal_str, "ekspeditur": self.vendor2.kode},
        )
        with zipfile.ZipFile(BytesIO(unduh_v1.content)) as arsip_v1:
            isi_s1 = arsip_v1.read("xl/worksheets/sheet1.xml").decode("utf-8")
            isi_s2 = arsip_v1.read("xl/worksheets/sheet2.xml").decode("utf-8")
            self.assertNotIn("Budi Vendor Rahasia", isi_s1)
            self.assertNotIn("DT-61", isi_s1)
            self.assertNotIn("Budi Vendor Rahasia", isi_s2)

        unduh_harian_v1 = self.client.get(
            reverse("monitoring:ekspor_laporan"), {"tanggal": tanggal_str}
        )
        with zipfile.ZipFile(BytesIO(unduh_harian_v1.content)) as arsip_hv1:
            isi_hv1 = arsip_hv1.read("xl/worksheets/sheet1.xml").decode("utf-8")
            self.assertIn("Vendor Satu", isi_hv1)
            self.assertNotIn("Vendor Dua", isi_hv1)

    def test_playback_rute_gps_downsampling_dan_catatan_status_lapangan(self):
        mulai = timezone.now().replace(microsecond=0) - timedelta(hours=3)
        sesi = SesiShift.objects.create(
            kode="shf_playback_650",
            pengemudi=self.sopir1,
            truk=self.truk1,
            ekspeditur=self.vendor1,
            instalasi=uuid4(),
            mulai=mulai,
            selesai=mulai + timedelta(hours=2),
            cara_selesai=SesiShift.CaraSelesai.MANUAL,
            ritase=1,
        )
        TitikGps.objects.bulk_create([
            TitikGps(
                sesi=sesi,
                seq=i,
                waktu_gps=mulai + timedelta(seconds=i * 10),
                lat=-4.7840 - i * 0.00005,
                lon=119.6190 - i * 0.0001,
                akurasi=5.0,
                kecepatan=8.5,
                arah=210.0,
                kualitas_buruk=False,
            )
            for i in range(650)
        ])
        KejadianPerangkat.objects.create(
            sesi=sesi,
            waktu=mulai + timedelta(minutes=15),
            jenis=KejadianPerangkat.Jenis.KENDALA_ANTREAN,
        )
        KejadianPerangkat.objects.create(
            sesi=sesi,
            waktu=mulai + timedelta(minutes=32),
            jenis=KejadianPerangkat.Jenis.KENDALA_SELESAI,
        )

        jejak = jejak_gps_sesi(sesi)
        self.assertEqual(len(jejak["titik_waktu"]), 600)
        self.assertAlmostEqual(jejak["titik_waktu"][0][0], -4.7840, places=5)
        self.assertAlmostEqual(jejak["titik_waktu"][-1][0], round(-4.7840 - 649 * 0.00005, 6), places=5)

        self.client.force_login(self.admin)
        detail = self.client.get(reverse("monitoring:detail_sesi_armada", args=[sesi.kode]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "data-playback-sesi")
        self.assertContains(detail, 'id="data-titik-waktu-sesi"')
        self.assertContains(detail, "Catatan status lapangan")
        self.assertContains(detail, "Antrean muat / bongkar padat")
        self.assertContains(detail, "Kendala selesai · lanjut jalan")

    def test_jejak_truk_aktif_kecepatan_kmh_isolasi_vendor_dan_kepatuhan_p2h(self):
        token = self.masuk_sopir("081234567891")
        awal = timezone.now().replace(microsecond=0) - timedelta(minutes=10)
        kode_sesi = self.kirim(
            "api_mulai_shift_sopir", token, truk_id=self.truk1.pk, mulai=awal.isoformat()
        ).json()["session_id"]

        titik = [
            {
                "seq": 0,
                "t": (awal + timedelta(minutes=1)).isoformat(),
                "lat": -4.7849,
                "lon": 119.6192,
                "acc": 5.0,
                "spd": 8.0,
            },
            {
                "seq": 1,
                "t": (awal + timedelta(minutes=2)).isoformat(),
                "lat": -4.7900,
                "lon": 119.6100,
                "acc": 5.0,
                "spd": 10.0,
            },
        ]
        ack = self.kirim(
            "api_kirim_titik_sopir",
            token,
            session_id=kode_sesi,
            points=titik,
            events=[{"t": awal.isoformat(), "type": "pre_trip_ok"}],
        )
        self.assertEqual(ack.status_code, 200)

        # 1. Monitoring armada menampilkan kecepatan km/jam (10 m/s = 36.0 km/j) & jejak singkat.
        self.client.force_login(self.admin)
        armada = self.client.get(reverse("monitoring:monitoring_armada")).json()
        self.assertIn("urlJejakDasar", armada)
        dt31 = next(u for u in armada["truk"] if u["nomor"] == "DT-31")
        self.assertEqual(dt31["kecepatanKmh"], 36.0)

        jejak_admin = self.client.get(
            reverse("monitoring:jejak_truk_aktif", args=["DT-31"])
        ).json()
        self.assertEqual(len(jejak_admin["titik"]), 2)

        # Vendor pemilik dapat mengambil ekor jejak truknya, sedangkan Vendor lain wajib kosong.
        self.client.force_login(self.akun_vendor1)
        jejak_v1 = self.client.get(
            reverse("monitoring:jejak_truk_aktif", args=["DT-31"])
        ).json()
        self.assertEqual(len(jejak_v1["titik"]), 2)

        self.client.force_login(self.akun_vendor2)
        jejak_v2 = self.client.get(
            reverse("monitoring:jejak_truk_aktif", args=["DT-31"])
        ).json()
        self.assertEqual(jejak_v2["titik"], [])

        # 2. Setelah sesi selesai, P2H tercatat di Detail Sesi dan Ekspor Excel Laporan Armada.
        self.kirim(
            "api_selesai_shift_sopir",
            token,
            session_id=kode_sesi,
            selesai=(awal + timedelta(minutes=30)).isoformat(),
        )
        self.client.force_login(self.admin)
        detail = self.client.get(reverse("monitoring:detail_sesi_armada", args=[kode_sesi]))
        self.assertContains(detail, "Pemeriksaan K3 (P2H) terverifikasi")

        tanggal_str = timezone.localtime(awal).date().isoformat()
        unduh = self.client.get(
            reverse("monitoring:ekspor_laporan_armada"), {"tanggal": tanggal_str}
        )
        with zipfile.ZipFile(BytesIO(unduh.content)) as arsip:
            sheet1_xml = arsip.read("xl/worksheets/sheet1.xml").decode("utf-8")
            self.assertIn("Pemeriksaan K3 (P2H)", sheet1_xml)
            self.assertIn("Terverifikasi", sheet1_xml)

    def test_info_versi_aplikasi_sopir_selalu_https_di_domain_publik_belakang_proxy(self):
        from django.test import override_settings

        url = reverse("api_versi_aplikasi_sopir")
        lokal = self.client.get(url).json()
        self.assertIn("versi", lokal)
        self.assertIn("build", lokal)
        if lokal["tersedia"]:
            self.assertTrue(lokal["url_unduh"].startswith("http://testserver/"))

        with override_settings(
            DEBUG=False,
            ALLOWED_HOSTS=["tracker.dept-pmms.com", "testserver"],
        ):
            publik = self.client.get(url, HTTP_HOST="tracker.dept-pmms.com").json()
            if publik["tersedia"]:
                self.assertEqual(publik["url_unduh"], "https://tracker.dept-pmms.com/unduh/")

    def test_api_cuaca_koridor_tonasa_sopir_web_cache_dan_fallback_gangguan(self):
        from unittest.mock import Mock, patch
        from django.core.cache import cache

        cache.clear()
        token = self.masuk_sopir("081234567891")

        # Tanpa token sopir wajib ditolak (401).
        tanpa_token = self.client.get(reverse("api_cuaca_sopir"))
        self.assertEqual(tanpa_token.status_code, 401)

        contoh_open_meteo = [
            {
                "current": {
                    "temperature_2m": 27.6,
                    "weather_code": 63,
                    "wind_speed_10m": 14.2,
                    "is_day": 1,
                },
                "hourly": {"precipitation_probability": [75] * 24},
            },
            {
                "current": {
                    "temperature_2m": 29.1,
                    "weather_code": 3,
                    "wind_speed_10m": 19.8,
                    "is_day": 1,
                },
                "hourly": {"precipitation_probability": [50] * 24},
            },
        ]
        def efek_http(url, *args, **kwargs):
            m = Mock()
            m.raise_for_status.return_value = None
            if "nominatim" in url:
                lat_q = float(kwargs.get("params", {}).get("lat", "0"))
                if abs(lat_q - (-4.42)) < 0.05:
                    m.json.return_value = {"address": {"county": "Barru"}}
                else:
                    m.json.return_value = {
                        "address": {
                            "village": "Biringkassi",
                            "county": "Pangkajene dan Kepulauan",
                        }
                    }
            else:
                m.json.return_value = contoh_open_meteo
            return m

        with patch("monitoring.cuaca.requests.get", side_effect=efek_http) as panggil_http:
            r1 = self.client.get(
                reverse("api_cuaca_sopir"), HTTP_AUTHORIZATION=f"Bearer {token}"
            )
            self.assertEqual(r1.status_code, 200)
            data = r1.json()
            self.assertTrue(data["tersedia"])
            self.assertEqual(data["tingkat"], "waspada")
            self.assertIn("clinker", data["pesan_k3"].lower())
            self.assertEqual(data["muat"]["suhu_c"], 28)
            self.assertEqual(data["muat"]["kondisi"], "Hujan sedang")
            self.assertEqual(data["bongkar"]["suhu_c"], 29)
            self.assertEqual(data["lokasi_anda"]["nama"], "Bungoro, Kab. Pangkep")
            self.assertNotIn("Jalur Hauling", data["lokasi_anda"]["nama"])
            self.assertEqual(panggil_http.call_count, 1)

            # Koordinat di Biringkassi menampilkan nama daerah + kabupaten asli (bukan 'Jalur Hauling').
            r_dermaga = self.client.get(
                reverse("api_cuaca_sopir"),
                {"lat": "-4.80", "lon": "119.51"},
                HTTP_AUTHORIZATION=f"Bearer {token}",
            ).json()
            self.assertEqual(r_dermaga["lokasi_anda"]["nama"], "Biringkassi, Kab. Pangkep")

            # Bila nama desa/kecamatan tidak terbaca, otomatis menampilkan nama Kabupaten.
            r_kab = self.client.get(
                reverse("api_cuaca_sopir"),
                {"lat": "-4.42", "lon": "119.62"},
                HTTP_AUTHORIZATION=f"Bearer {token}",
            ).json()
            self.assertEqual(r_kab["lokasi_anda"]["nama"], "Kab. Barru")
            self.assertNotIn("Jalur Hauling", r_kab["lokasi_anda"]["nama"])

            # Endpoint cuaca web memakai cache koridor yang sama tanpa memukul API eksternal ulang.
            jml_sebelum_web = panggil_http.call_count
            self.client.force_login(self.admin)
            r_web = self.client.get(reverse("monitoring:cuaca_operasional"))
            self.assertEqual(r_web.status_code, 200)
            self.assertEqual(r_web.json()["muat"]["suhu_c"], 28)
            self.assertEqual(panggil_http.call_count, jml_sebelum_web)

        # Jika cache segar habis dan jaringan eksternal timeout, tetap kembalikan cadangan + nama wilayah lokal dengan aman.
        cache.delete("cuaca_koridor_tonasa_v3")
        cache.delete("nama_daerah_cuaca_v1:-4.84:119.55")
        with patch("monitoring.cuaca.requests.get", side_effect=OSError("timeout")):
            r_cadangan = self.client.get(
                reverse("api_cuaca_sopir"),
                {"lat": "-4.84", "lon": "119.55"},
                HTTP_AUTHORIZATION=f"Bearer {token}",
            )
            self.assertEqual(r_cadangan.status_code, 200)
            isi_cadangan = r_cadangan.json()
            self.assertTrue(isi_cadangan["tersedia"])
            self.assertIn("Kab. Pangkep", isi_cadangan["lokasi_anda"]["nama"])
            self.assertNotIn("Jalur Hauling", isi_cadangan["lokasi_anda"]["nama"])

    def test_arah_dihitung_otomatis_saat_bearing_gpx_nol(self):
        token = self.masuk_sopir()
        mulai = self.kirim("api_mulai_shift_sopir", token, truk_id=self.truk1.pk)
        self.assertEqual(mulai.status_code, 201)
        kode_sesi = mulai.json()["session_id"]
        awal = timezone.now() - timedelta(minutes=2)

        # Kirim 2 titik bergerak ke arah Timur (longitude bertambah) dengan brg=0.0 seperti simulasi GPX.
        kirim_gpx = self.kirim(
            "api_kirim_titik_sopir",
            token,
            session_id=kode_sesi,
            truck_id=self.truk1.pk,
            points=[
                {
                    "seq": 1,
                    "t": awal.isoformat(),
                    "lat": -4.8100,
                    "lon": 119.5200,
                    "acc": 8.0,
                    "spd": 0.0,
                    "brg": 0.0,
                },
                {
                    "seq": 2,
                    "t": (awal + timedelta(seconds=5)).isoformat(),
                    "lat": -4.8100,
                    "lon": 119.5210,
                    "acc": 8.0,
                    "spd": 0.0,
                    "brg": 0.0,
                },
            ],
        )
        self.assertEqual(kirim_gpx.status_code, 200)
        self.client.force_login(self.admin)
        data = self.client.get(reverse("monitoring:monitoring_armada")).json()
        peta_truk = {u["nomor"]: u for u in data["truk"]}
        # Bergerak lurus ke Timur harus menghasilkan arah sekitar 90 derajat.
        self.assertAlmostEqual(peta_truk["DT-31"]["arah"], 90.0, delta=2.0)
