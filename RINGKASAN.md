# Ringkasan proyek Tracker Clinker Tonasa

Pembaruan status dilakukan pada **26 November 2026 (WITA)**. Peta file ada di [CODE_MAP.md](CODE_MAP.md). Panduan kerja ada di [AGENTS.md](AGENTS.md).

Tracker Clinker Tonasa mempunyai dua aplikasi yang kini **sudah terhubung penuh mulai dari autentikasi, penugasan armada, modul GPS latar native Android (Kotlin + antrean SQLite), pengiriman telemetri batch, perhitungan ritase server, pemantauan peta per peran (Admin & Vendor), hingga penyimpanan laporan harian Vendor permanen di database**.

| Area | Sudah ada | Batas saat ini |
| --- | --- | --- |
| Login dashboard & peran | Login/logout Django, profil, ganti kata sandi, User Panel untuk Admin, dan akun Vendor yang terikat ke satu Ekspeditur aktif. | Dashboard masih dijalankan secara lokal di SQLite. |
| Data Master & penugasan | Ekspeditur, warna ikon, truk, pengemudi, akun sopir (PIN ter-hash + proteksi brute-force), riwayat penugasan nomor lambung, dan `AreaOperasi` disimpan di SQLite. | Batas poligon muat/bongkar pada `AreaOperasi` masih memakai kotak ilustrasi di sekitar pin demo; perlu validasi geofence lapangan. |
| Sesi shift & telemetri API | `POST /api/v1/driver/shifts/start/`, `POST /api/v1/tracks/`, dan `POST /api/v1/driver/shifts/stop/` mencatat `SesiShift`, `TitikGps` idempoten `(sesi, seq)`, `KejadianPerangkat`, `RitasePerjalanan`, `StatusTerakhirTruk`, serta penutupan otomatis 16 jam. Paket berurutan diproses secara inkremental (`state_mesin` & `waktu_titik_terakhir`) tanpa membaca ulang seluruh histori titik atau menghapus ulang `RitasePerjalanan`; interval produksi selaras **30 dtk bergerak / 120 dtk diam / 30 dtk upload**. | Pemrosesan ritase masih sinkron di proses Django (belum dipisah ke Celery/Redis & PostgreSQL/PostGIS untuk skala puluhan truk serentak). |
| Monitoring web | Peta React + Leaflet melakukan *polling* tiap **30 detik** ke `GET /monitoring/armada/` dalam mode operasional murni sesuai cakupan akun, menampilkan posisi nyata dari `StatusTerakhirTruk`, nama pengemudi, ritase sesi, baterai, dan status terlambat (`> 10 menit`). Shift simulasi ditolak/diisolasi dari peta operasional. | Truk yang belum pernah mengirim GPS tampil berstatus **Belum ada posisi**. |
| Laporan web | **Buat Laporan** menyimpan input harian Vendor secara permanen di `LaporanHarianEkspeditur` per tanggal WITA, langsung tampil pada grafik & tabel **Lihat Laporan** milik Vendor maupun Admin, serta menampilkan kolom pembanding **Ritase sistem (GPS)** secara terpisah. **Laporan Armada** terbuka otomatis pada **hari ini dalam WITA** dan hanya memuat `SesiShift` operasional yang selesai. | Jika belum pernah ada laporan harian Vendor tersimpan di database, grafik & tabel `Lihat Laporan` masih menampilkan contoh 13–17 November 2026 sebagai pratinjau awal. Sumber tonase masih input manual / estimasi kapasitas truk, belum jembatan timbang. |
| Aplikasi supir | Login nomor HP + PIN (`FlutterSecureStorage`), persetujuan ber-versi, pemeriksaan izin Android asli (`PengelolaIzinPerangkat`), serta pelacakan latar native Kotlin (`LayananPelacakan` ForegroundService bertipe `location`, isolasi SQLite v2 per `(pengemudi_id, api_origin)`, token terenkripsi `AndroidKeyStore`, *retry* otomatis saat koneksi kembali via `NetworkCallback` termasuk penutupan shift saat *offline*, dan pemulihan `BOOT_COMPLETED`). Di iOS dan Web non-demo, login & penugasan tetap aktif sedangkan pelacakan simulasi dikunci ke `--dart-define=AUTH_DEMO=true`. | Pengujian GPS pada HP fisik dengan layar terkunci, koneksi putus-sambung, dan pergantian akun di lapangan masih perlu dijalankan manual. |
| Distribusi | Aset ikon tersedia untuk dashboard, Flutter web, dan launcher Android. Build bundel React tersedia di `monitoring/static/monitoring/app/`. | APK release masih memakai signing debug. Belum ada klaim rilis produksi atau pelacakan latar Android sungguhan. |

## Keputusan yang perlu dijaga

- **Bedakan angka simulasi dan data aktual.** Titik yang dikirim `ApiTrackingService` saat ini berasal dari generator rute simulasi untuk menguji pipa *end-to-end*, dan tonase masih berupa estimasi (`ritase × kapasitas truk`), bukan hasil jembatan timbang.
- **Jaga arti waktu.** Tanggal laporan dan monitoring menggunakan zona waktu **WITA (`Asia/Makassar`)**. Semua urutan perjalanan dan ritase dihitung berdasarkan `waktu_gps`, bukan waktu terima server.
- **Pisahkan posisi, status, dan keterlambatan.** Posisi terakhir hanya diperbarui bila `waktu_gps` lebih baru (`S-06`), sampel akurasi buruk (`> 30 m`) ditandai dan diabaikan dari transisi poligon tanpa membatalkan siklus muatan, dan keterlambatan `> 10 menit` ditampilkan sebagai status abu-abu terpisah.

## Urutan pengerjaan berikutnya

1. **Tahap 4 — Infrastruktur produksi, alarm otomatis, & validasi lapangan.** Migrasi server ke VPS Docker dengan PostgreSQL/PostGIS, Nginx HTTPS, Celery/Redis atau penjadwal untuk alarm otomatis (`> 10 menit` tanpa kiriman saat shift aktif), penyedia tile resmi, signing keystore rilis Android, serta uji jalan pada 2–3 truk untuk kalibrasi poligon dan durasi muat/bongkar.

## Pemeriksaan dan repositori

- `manage.py check` lulus tanpa peringatan, `makemigrations --check --dry-run` bersih, migrasi `0001` sampai `0009` sudah tercatat, dan seluruh pengujian otomatis Django (`manage.py test monitoring`) lulus.
- Bundel React Monitoring (`monitoring/static/monitoring/app/monitoring.js` & `monitoring.css`) telah dibangun ulang dari `frontend/src/monitoring.jsx`.
- Kode tersedia di [repo dashboard](https://github.com/akmalhidayah/web_tracker) dan [repo aplikasi supir](https://github.com/akmalhidayah/mobileapp-tracker).
