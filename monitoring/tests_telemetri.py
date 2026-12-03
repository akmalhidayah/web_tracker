from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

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
from .telemetri import pastikan_area_bawaan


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
