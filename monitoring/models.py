from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

from .enkripsi import KolomRahasiaTerenkripsi


class Ekspeditur(models.Model):
    class Warna(models.TextChoices):
        BIRU = "#1754b1", "Biru"
        TOSKA = "#056c65", "Toska"
        UNGU = "#743aa5", "Ungu"
        JINGGA = "#96420d", "Jingga"
        MERAH_MUDA = "#9c3059", "Merah muda"
        ABU = "#475569", "Abu"

    class ModeGps(models.TextChoices):
        APLIKASI = "aplikasi", "Aplikasi Sopir (Tracker Go)"
        PERANGKAT = "perangkat", "Alat GPS Kendaraan (API Eksternal)"

    class MetodeAuthGps(models.TextChoices):
        TOKEN = "token", "API Token (Header Token / Bearer)"
        AKUN = "akun", "Akun Sub-User (Username & Password)"

    kode = models.SlugField(max_length=32, unique=True)
    nama = models.CharField(max_length=150, unique=True)
    nama_singkat = models.CharField(max_length=40)
    warna = models.CharField(max_length=7, choices=Warna.choices, default=Warna.ABU)
    aktif = models.BooleanField(default=True)

    sumber_gps = models.CharField(
        "Sumber GPS default",
        max_length=16,
        choices=ModeGps.choices,
        default=ModeGps.APLIKASI,
    )
    gps_api_aktif = models.BooleanField("Sinkronisasi otomatis GPS eksternal", default=False)
    gps_penyedia = models.CharField("Nama platform / penyedia GPS", max_length=60, blank=True)
    gps_mode_auth = models.CharField(
        "Metode autentikasi API",
        max_length=16,
        choices=MetodeAuthGps.choices,
        default=MetodeAuthGps.TOKEN,
    )
    gps_api_url = models.URLField(
        "URL Endpoint API Posisi",
        max_length=255,
        blank=True,
    )
    gps_api_token = KolomRahasiaTerenkripsi("API Token", max_length=1024, blank=True)
    gps_api_username = models.CharField("Username API / Sub-User", max_length=120, blank=True)
    gps_api_password = KolomRahasiaTerenkripsi("Password API / Sub-User", max_length=768, blank=True)
    gps_webhook_secret = KolomRahasiaTerenkripsi("Token Rahasia Webhook Push", max_length=512, blank=True)
    gps_sinkron_terakhir = models.DateTimeField(null=True, blank=True, editable=False)
    gps_status_terakhir = models.CharField(max_length=255, blank=True, editable=False)

    @property
    def kredensial_gps_lengkap(self) -> bool:
        if not self.gps_api_url.strip():
            return False
        if self.gps_mode_auth == self.MetodeAuthGps.AKUN:
            return bool(self.gps_api_username.strip() and self.gps_api_password)
        return bool(self.gps_api_token.strip())

    @property
    def label_penyedia_gps(self) -> str:
        penyedia = self.gps_penyedia.strip()
        return f"GPS Kendaraan ({penyedia})" if penyedia else "GPS Kendaraan"

    class Meta:
        verbose_name = "ekspeditur"
        verbose_name_plural = "ekspeditur"
        ordering = ["nama"]

    def __str__(self):
        return self.nama


class AksesVendor(models.Model):
    pengguna = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="akses_vendor"
    )
    ekspeditur = models.ForeignKey(Ekspeditur, on_delete=models.PROTECT)


class AkunGoogleWeb(models.Model):
    pengguna = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="akun_google"
    )
    sub = models.CharField(max_length=255, unique=True)


class Truk(models.Model):
    class SumberGps(models.TextChoices):
        IKUTI = "ikuti", "Ikuti pengaturan ekspeditur"
        APLIKASI = "aplikasi", "Aplikasi Sopir (Tracker Go)"
        PERANGKAT = "perangkat", "Alat GPS Kendaraan (API Eksternal)"

    nomor = models.CharField("Nomor lambung", max_length=32, unique=True)
    ekspeditur = models.ForeignKey(Ekspeditur, on_delete=models.PROTECT)
    plat = models.CharField("Nomor polisi", max_length=24, blank=True)
    kapasitas = models.DecimalField(
        "Kapasitas (ton)",
        max_digits=6,
        decimal_places=2,
        blank=True,
        null=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    sumber_gps = models.CharField(
        "Sumber GPS",
        max_length=16,
        choices=SumberGps.choices,
        default=SumberGps.IKUTI,
    )
    id_gps_eksternal = models.CharField(
        "ID Alat / Nopol di Platform GPS",
        max_length=64,
        blank=True,
    )
    pengemudi_tetap = models.ForeignKey(
        "Pengemudi",
        verbose_name="Pengemudi utama (Unit GPS)",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="truk_gps_tetap",
    )
    aktif = models.BooleanField(default=True)

    @property
    def pakai_gps_perangkat(self) -> bool:
        if self.sumber_gps == self.SumberGps.PERANGKAT:
            return True
        if self.sumber_gps == self.SumberGps.APLIKASI:
            return False
        return self.ekspeditur.sumber_gps == Ekspeditur.ModeGps.PERANGKAT

    class Meta:
        verbose_name = "truk"
        verbose_name_plural = "truk"
        ordering = ["nomor"]
        constraints = [
            models.UniqueConstraint(models.functions.Lower("nomor"), name="nomor_truk_unik")
        ]

    def __str__(self):
        return self.nomor


class Pengemudi(models.Model):
    nama = models.CharField(max_length=120)
    ekspeditur = models.ForeignKey(Ekspeditur, on_delete=models.PROTECT)
    nomor_hp = models.CharField("Nomor HP", max_length=24, blank=True)
    email = models.EmailField(blank=True)
    foto_profil = models.BinaryField(blank=True, default=bytes, editable=False)
    aktif = models.BooleanField(default=True)

    class Meta:
        verbose_name = "pengemudi"
        verbose_name_plural = "pengemudi"
        ordering = ["nama"]

    def __str__(self):
        return self.nama


class AkunSopir(models.Model):
    pengemudi = models.OneToOneField(Pengemudi, on_delete=models.CASCADE, related_name="akun_sopir")
    nomor_hp = models.CharField(max_length=16, unique=True, null=True, blank=True)
    pin_hash = models.CharField(max_length=128)
    sub_google = models.CharField(max_length=255, unique=True, null=True, editable=False)
    percobaan_gagal = models.PositiveSmallIntegerField(default=0)
    terkunci_sampai = models.DateTimeField(null=True, blank=True)
    truk_terpilih = models.ForeignKey(Truk, on_delete=models.SET_NULL, null=True, blank=True)

    @property
    def is_authenticated(self):
        return True


class PersetujuanSopir(models.Model):
    akun = models.ForeignKey(AkunSopir, on_delete=models.CASCADE, related_name="persetujuan")
    versi = models.PositiveSmallIntegerField()
    disetujui_pada = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("akun", "versi"), name="persetujuan_sopir_per_versi"),
        ]


class SesiLoginSopir(models.Model):
    akun = models.OneToOneField(AkunSopir, on_delete=models.CASCADE, related_name="sesi_login")
    instalasi = models.UUIDField()
    token_hash = models.CharField(max_length=64, unique=True)
    kedaluwarsa = models.DateTimeField()


class PenugasanTruk(models.Model):
    pengemudi = models.ForeignKey(Pengemudi, on_delete=models.CASCADE, related_name="penugasan_truk")
    truk = models.ForeignKey(Truk, on_delete=models.CASCADE, related_name="penugasan")
    mulai = models.DateTimeField(auto_now_add=True)
    berakhir = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("pengemudi", "truk"), condition=models.Q(berakhir__isnull=True),
                name="penugasan_truk_aktif_unik",
            ),
        ]


class TahapPerjalanan(models.TextChoices):
    KOSONG = "kosong", "Kosong"
    MUAT = "muat", "Muat"
    BERMUATAN = "bermuatan", "Bermuatan"
    BONGKAR = "bongkar", "Bongkar"


class AreaOperasi(models.Model):
    class Jenis(models.TextChoices):
        MUAT = "muat", "Muat"
        BONGKAR = "bongkar", "Bongkar"
        POOL = "pool", "Pool"

    kode = models.SlugField(max_length=32, unique=True)
    nama = models.CharField(max_length=120)
    jenis = models.CharField(max_length=16, choices=Jenis.choices)
    lat_pin = models.FloatField("Lintang pin")
    lon_pin = models.FloatField("Bujur pin")
    poligon = models.JSONField("Poligon geofence", default=list)
    durasi_minimum_detik = models.PositiveIntegerField("Durasi diam minimum (detik)", default=4)
    versi = models.PositiveIntegerField(default=1)
    aktif = models.BooleanField(default=True)

    class Meta:
        verbose_name = "area operasi"
        verbose_name_plural = "area operasi"
        ordering = ["jenis", "nama"]

    def __str__(self):
        return f"{self.get_jenis_display()} · {self.nama}"


class SesiShift(models.Model):
    class CaraSelesai(models.TextChoices):
        MANUAL = "manual", "Manual"
        OTOMATIS = "otomatis", "Otomatis 16 jam"
        ADMIN = "admin", "Admin"

    kode = models.CharField(max_length=40, unique=True)
    pengemudi = models.ForeignKey(Pengemudi, on_delete=models.PROTECT, related_name="sesi_shift")
    truk = models.ForeignKey(Truk, on_delete=models.PROTECT, related_name="sesi_shift")
    ekspeditur = models.ForeignKey(Ekspeditur, on_delete=models.PROTECT, related_name="sesi_shift")
    instalasi = models.UUIDField()
    mulai = models.DateTimeField()
    selesai = models.DateTimeField(null=True, blank=True)
    cara_selesai = models.CharField(max_length=16, choices=CaraSelesai.choices, blank=True)
    tahap = models.CharField(
        max_length=16, choices=TahapPerjalanan.choices, default=TahapPerjalanan.KOSONG
    )
    ritase = models.PositiveIntegerField(default=0)
    perlu_dicek = models.BooleanField(default=False)
    ack_seq = models.IntegerField(default=-1)
    simulasi = models.BooleanField(default=False)
    waktu_titik_terakhir = models.DateTimeField(null=True, blank=True)
    state_mesin = models.JSONField(default=dict, blank=True)
    dibuat_pada = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "sesi shift"
        verbose_name_plural = "sesi shift"
        ordering = ["-mulai", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=("truk",), condition=models.Q(selesai__isnull=True),
                name="sesi_shift_truk_aktif_unik",
            ),
            models.UniqueConstraint(
                fields=("pengemudi",), condition=models.Q(selesai__isnull=True),
                name="sesi_shift_pengemudi_aktif_unik",
            ),
        ]

    def __str__(self):
        return f"{self.kode} ({self.truk.nomor})"


class TitikGps(models.Model):
    sesi = models.ForeignKey(SesiShift, on_delete=models.CASCADE, related_name="titik_gps")
    seq = models.PositiveIntegerField()
    waktu_gps = models.DateTimeField()
    waktu_terima = models.DateTimeField(auto_now_add=True)
    lat = models.FloatField()
    lon = models.FloatField()
    akurasi = models.FloatField()
    kecepatan = models.FloatField(default=0)
    arah = models.FloatField(default=0)
    baterai = models.PositiveSmallIntegerField(null=True, blank=True)
    sedang_dicas = models.BooleanField(null=True, blank=True)
    kontak_mesin = models.BooleanField(null=True, blank=True)
    kualitas_buruk = models.BooleanField(default=False)

    class Meta:
        ordering = ["waktu_gps", "seq"]
        constraints = [
            models.UniqueConstraint(fields=("sesi", "seq"), name="titik_gps_sesi_seq_unik"),
        ]
        indexes = [
            models.Index(fields=("sesi", "waktu_gps", "seq"), name="idx_titik_sesi_waktu"),
        ]


class KejadianPerangkat(models.Model):
    class Jenis(models.TextChoices):
        GPS_MATI = "gps_off", "GPS mati"
        GPS_HIDUP = "gps_on", "GPS aktif"
        IZIN_DICABUT = "permission_revoked", "Izin lokasi dicabut"
        BATERAI_RENDAH = "low_battery", "Baterai rendah"
        BOOT = "boot", "Perangkat menyala ulang"
        OPSI_PENGEMBANG = "dev_options_on", "Opsi pengembang aktif"
        LOKASI_PALSU = "mock_location", "Lokasi palsu (Fake GPS)"
        KENDALA_BAN_MESIN = "issue_mechanical", "Kendala ban / mesin"
        KENDALA_ANTREAN = "issue_queue", "Antrean muat / bongkar padat"
        KENDALA_JALAN = "issue_road", "Hambatan jalur / cuaca"
        ISTIRAHAT = "driver_rest", "Sopir istirahat"
        KENDALA_SELESAI = "issue_resolved", "Kendala selesai · lanjut jalan"
        P2H_LAYAK = "pre_trip_ok", "Pemeriksaan K3 (P2H) layak jalan"

    sesi = models.ForeignKey(SesiShift, on_delete=models.CASCADE, related_name="kejadian")
    waktu = models.DateTimeField()
    jenis = models.CharField(max_length=32, choices=Jenis.choices)
    dibuat_pada = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["waktu", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=("sesi", "jenis", "waktu"), name="kejadian_perangkat_unik"
            ),
        ]


class RitasePerjalanan(models.Model):
    sesi = models.ForeignKey(SesiShift, on_delete=models.CASCADE, related_name="daftar_ritase")
    truk = models.ForeignKey(Truk, on_delete=models.PROTECT, related_name="daftar_ritase")
    urutan = models.PositiveIntegerField()
    masuk_muat = models.DateTimeField()
    keluar_muat = models.DateTimeField()
    masuk_bongkar = models.DateTimeField()
    keluar_bongkar = models.DateTimeField()
    ton_estimasi = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    data_tidak_lengkap = models.BooleanField(default=False)

    class Meta:
        ordering = ["urutan"]
        constraints = [
            models.UniqueConstraint(fields=("sesi", "urutan"), name="ritase_per_sesi_unik"),
        ]
        indexes = [models.Index(fields=("keluar_bongkar",), name="idx_ritase_keluar_bongkar")]


class StatusTerakhirTruk(models.Model):
    truk = models.OneToOneField(Truk, on_delete=models.CASCADE, related_name="status_terakhir")
    sesi = models.ForeignKey(
        SesiShift, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    pengemudi = models.ForeignKey(
        Pengemudi, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    arah = models.FloatField(default=0)
    kecepatan = models.FloatField(default=0)
    akurasi = models.FloatField(null=True, blank=True)
    waktu_gps = models.DateTimeField(null=True, blank=True)
    waktu_terima = models.DateTimeField(auto_now=True)
    tahap = models.CharField(
        max_length=16, choices=TahapPerjalanan.choices, default=TahapPerjalanan.KOSONG
    )
    ritase_sesi = models.PositiveIntegerField(default=0)
    baterai = models.PositiveSmallIntegerField(null=True, blank=True)
    sedang_dicas = models.BooleanField(null=True, blank=True)


class LaporanHarianEkspeditur(models.Model):
    ekspeditur = models.ForeignKey(
        Ekspeditur, on_delete=models.PROTECT, related_name="laporan_harian"
    )
    tanggal = models.DateField("Tanggal laporan (WITA)")
    ready = models.PositiveIntegerField("Armada ready (unit)")
    operasi = models.PositiveIntegerField("Realisasi armada operasi (unit)")
    ritase = models.PositiveIntegerField("Realisasi ritase manual (ret)")
    volume = models.PositiveIntegerField("Realisasi pengiriman (ton)")
    target_volume = models.PositiveIntegerField("Target pengiriman (ton)")
    target_operasi = models.PositiveIntegerField("Target armada operasi (unit)")
    target_ritase = models.PositiveIntegerField("Target ritase (ret)")
    diinput_oleh = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    dibuat_pada = models.DateTimeField(auto_now_add=True)
    diperbarui_pada = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "laporan harian ekspeditur"
        verbose_name_plural = "laporan harian ekspeditur"
        ordering = ["-tanggal", "ekspeditur__nama"]
        constraints = [
            models.UniqueConstraint(
                fields=("ekspeditur", "tanggal"),
                name="laporan_harian_ekspeditur_tanggal_unik",
            ),
            models.CheckConstraint(
                condition=models.Q(operasi__lte=models.F("ready")),
                name="laporan_harian_operasi_maks_ready",
            ),
        ]

    def __str__(self):
        return f"{self.ekspeditur.nama_singkat} · {self.tanggal.isoformat()}"


class KonfigurasiAksesWebDarurat(models.Model):
    aktif = models.BooleanField("Akses web darurat (/go/) aktif", default=False)
    token_akses = KolomRahasiaTerenkripsi(
        "Token akses web darurat",
        max_length=512,
        blank=True,
    )
    diperbarui_oleh = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    diperbarui_pada = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "konfigurasi akses web darurat"
        verbose_name_plural = "konfigurasi akses web darurat"

    def __str__(self):
        status = "ON" if self.aktif else "OFF"
        return f"Akses Web Darurat (/go/) · {status}"
