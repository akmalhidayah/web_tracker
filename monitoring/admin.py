from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group, Permission, User
from django.db.models import Count, Sum
from django.utils.formats import date_format, number_format
from django.utils.html import format_html
from django.utils.timezone import localtime
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters

from .akun_sopir import simpan_akun_dan_penugasan_sopir
from .forms import (
    AreaOperasiForm,
    EkspediturAdminForm,
    PengemudiForm,
    PenggunaTambahForm,
    PenggunaUbahForm,
    TrukAdminForm,
)
from .foto_profil import url_foto_pengemudi
from .models import (
    AksesVendor,
    AkunGoogleWeb,
    AreaOperasi,
    Ekspeditur,
    LaporanHarianEkspeditur,
    Pengemudi,
    SesiShift,
    Truk,
)
from .panel import (
    SEMUA,
    PanelAdminMixin,
    chip_ekspeditur,
    kartu,
    opsi_status,
    pil_status,
)


class KhususAdministrator:
    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


def tab_ekspeditur():
    """Semua, lalu satu tab per ekspeditur."""
    return [
        SEMUA,
        *(
            {
                "label": e.nama_singkat,
                "params": {"ekspeditur__id__exact": str(e.pk)},
                "saring": {"ekspeditur_id": e.pk},
            }
            for e in Ekspeditur.objects.order_by("nama_singkat")
        ),
    ]


admin.site.unregister(User)
admin.site.unregister(Group)


@admin.register(User)
class PenggunaAdmin(KhususAdministrator, PanelAdminMixin, UserAdmin):
    panel_ikon = "akses"
    panel_judul = "User Panel"
    panel_tambah = "User"
    panel_deskripsi = "Akun yang dapat masuk ke dashboard ini beserta peran aksesnya."
    panel_cari = "Cari nama, username, atau email…"
    form = PenggunaUbahForm
    add_form = PenggunaTambahForm
    informasi = ("Informasi pribadi", {"fields": ("first_name", "last_name", "email")})
    akses = ("Peran & Akses Dashboard", {"fields": ("peran", "ekspeditur", "is_active")})
    fieldsets = (
        ("Akun & Keamanan", {"fields": ("username", "password")}),
        informasi,
        akses,
        ("Riwayat Akun", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (*UserAdmin.add_fieldsets, informasi, akses)
    list_display = ("nama_lengkap", "username", "email", "peran", "ekspeditur", "status", "bergabung")
    list_filter = ("is_superuser", "is_active")
    list_select_related = ("akses_vendor__ekspeditur",)

    @admin.display(description="Nama", ordering="first_name")
    def nama_lengkap(self, obj):
        return obj.get_full_name() or obj.username

    @admin.display(description="Peran")
    def peran(self, obj):
        if obj.is_superuser:
            kelas, teks = "pil-admin", "Admin"
        else:
            kelas, teks = "pil-staf", "Vendor"
        return format_html('<span class="pil {}">{}</span>', kelas, teks)

    @admin.display(description="Ekspeditur", ordering="akses_vendor__ekspeditur__nama")
    def ekspeditur(self, obj):
        akses = getattr(obj, "akses_vendor", None)
        if obj.is_superuser:
            return "—"
        return chip_ekspeditur(akses.ekspeditur) if akses else "Belum ditetapkan"

    def save_model(self, request, obj, form, change):
        email_lama = (
            User.objects.filter(pk=obj.pk).values_list("email", flat=True).first()
            if change
            else None
        )
        admin_akun = form.cleaned_data["peran"] == form.ADMIN
        obj.is_staff = obj.is_superuser = admin_akun
        super().save_model(request, obj, form, change)
        if (
            change
            and email_lama is not None
            and email_lama.strip().casefold() != (obj.email or "").strip().casefold()
        ):
            AkunGoogleWeb.objects.filter(pengguna=obj).delete()
        if admin_akun:
            AksesVendor.objects.filter(pengguna=obj).delete()
        else:
            AksesVendor.objects.update_or_create(
                pengguna=obj, defaults={"ekspeditur": form.cleaned_data["ekspeditur"]}
            )

    @admin.display(description="Status", ordering="is_active")
    def status(self, obj):
        return pil_status(obj.is_active)

    @admin.display(description="Bergabung", ordering="date_joined")
    def bergabung(self, obj):
        return date_format(localtime(obj.date_joined), "j M Y")

    def panel_kartu(self, request):
        pengguna = User.objects
        return [
            kartu("Total pengguna", pengguna.count(), "Akun yang terdaftar."),
            kartu("Admin", pengguna.filter(is_superuser=True).count(), "Akses penuh, termasuk User Panel."),
            kartu("Vendor", pengguna.filter(is_superuser=False).count(), "Akses dibatasi ke Ekspeditur akun."),
            kartu("Aktif", pengguna.filter(is_active=True).count(), "Akun dengan status aktif."),
        ]

    def panel_tab(self, request):
        return [
            SEMUA,
            {
                "label": "Admin",
                "params": {"is_superuser__exact": "1"},
                "saring": {"is_superuser": True},
            },
            {
                "label": "Vendor",
                "params": {"is_superuser__exact": "0"},
                "saring": {"is_superuser": False},
            },
        ]

    def panel_status(self, request):
        return opsi_status("is_active", "is_active__exact")


@admin.register(Group)
class GrupAdmin(KhususAdministrator, PanelAdminMixin, GroupAdmin):
    panel_ikon = "akses"
    panel_judul = "User Panel"
    panel_tambah = "Grup"
    panel_deskripsi = "Grup mengelompokkan izin supaya mudah diberikan ke banyak akun."
    panel_cari = "Cari nama grup…"
    fieldsets = (("Identitas & Hak Akses Grup", {"fields": ("name", "permissions")}),)
    list_display = ("name", "jumlah_izin", "jumlah_pengguna")

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(
                _izin=Count("permissions", distinct=True),
                _pengguna=Count("user", distinct=True),
            )
        )

    @admin.display(description="Izin", ordering="_izin")
    def jumlah_izin(self, obj):
        return obj._izin

    @admin.display(description="Pengguna", ordering="_pengguna")
    def jumlah_pengguna(self, obj):
        return obj._pengguna

    def panel_kartu(self, request):
        return [
            kartu("Total grup", Group.objects.count(), "Kelompok izin yang tersedia."),
            kartu("Izin tersedia", Permission.objects.count(), "Izin yang dapat diberikan ke grup."),
            kartu(
                "Pengguna dalam grup",
                User.objects.filter(groups__isnull=False).distinct().count(),
                "Akun yang tergabung di minimal satu grup.",
            ),
        ]


@admin.register(Ekspeditur)
@method_decorator(
    sensitive_post_parameters("token_api_baru", "password_api_baru", "token_webhook_baru"),
    name="changeform_view",
)
class EkspediturAdmin(KhususAdministrator, PanelAdminMixin, admin.ModelAdmin):
    panel_ikon = "vendor"
    panel_tambah = "Ekspeditur"
    panel_deskripsi = "Perusahaan pemilik armada, warna identitas, dan konfigurasi sumber pelacakan GPS."
    panel_cari = "Cari nama, kode, atau nama singkat…"
    form = EkspediturAdminForm
    fieldsets = (
        ("Identitas Ekspeditur", {"fields": ("nama", "nama_singkat", "kode", "warna", "aktif")}),
        (
            "Integrasi Alat GPS Kendaraan (API Eksternal)",
            {
                "fields": (
                    "sumber_gps",
                    "gps_penyedia",
                    "gps_mode_auth",
                    "gps_api_url",
                    "token_api_baru",
                    "gps_api_username",
                    "password_api_baru",
                    "token_webhook_baru",
                    "gps_api_aktif",
                ),
                "description": (
                    "Siapkan koneksi API GPS armada bila ekspeditur memakai perangkat GPS yang terpasang di kendaraan. "
                    "Token dan password tersimpan tersembunyi."
                ),
            },
        ),
    )
    list_display = ("nama", "kode", "nama_singkat", "sumber_gps_tampil", "warna_chip", "status")
    list_filter = ("aktif", "sumber_gps", "gps_api_aktif")
    search_fields = ("nama", "nama_singkat", "kode", "gps_penyedia")
    prepopulated_fields = {"kode": ("nama_singkat",)}

    @admin.display(description="Sumber GPS", ordering="sumber_gps")
    def sumber_gps_tampil(self, obj):
        if obj.sumber_gps == Ekspeditur.ModeGps.PERANGKAT or obj.gps_api_aktif:
            label = obj.label_penyedia_gps
            if obj.gps_api_aktif and obj.kredensial_gps_lengkap:
                return format_html('<span class="pil pil-admin">{} · Aktif</span>', label)
            return format_html('<span class="pil pil-staf">{}</span>', label)
        return "Tracker Go"

    @admin.display(description="Warna", ordering="warna")
    def warna_chip(self, obj):
        return format_html(
            '<span class="chip-warna"><i style="background:{}"></i>{}</span>',
            obj.warna,
            obj.get_warna_display(),
        )

    @admin.display(description="Status", ordering="aktif")
    def status(self, obj):
        return pil_status(obj.aktif)

    def panel_kartu(self, request):
        total = Ekspeditur.objects.count()
        aktif = Ekspeditur.objects.filter(aktif=True).count()
        return [
            kartu("Total ekspeditur", total, "Terdaftar di data master."),
            kartu("Aktif", aktif, "Ekspeditur yang sedang beroperasi."),
            kartu("Nonaktif", total - aktif, "Tidak sedang beroperasi."),
            kartu("Total truk", Truk.objects.count(), "Armada seluruh ekspeditur."),
        ]

    def panel_tab(self, request):
        return opsi_status()


@admin.register(Truk)
class TrukAdmin(KhususAdministrator, PanelAdminMixin, admin.ModelAdmin):
    panel_ikon = "truk"
    panel_tambah = "Truk"
    panel_deskripsi = "Nomor lambung, nomor polisi, kapasitas, serta pemetaan sumber GPS dan pengemudi unit."
    panel_cari = "Cari nomor lambung, plat, ID GPS, atau ekspeditur…"
    form = TrukAdminForm
    fieldsets = (
        ("Identitas Armada", {"fields": ("nomor", "ekspeditur", "plat", "kapasitas", "aktif")}),
        (
            "Sumber Pelacakan GPS & Pengemudi Unit",
            {
                "fields": ("sumber_gps", "id_gps_eksternal", "pengemudi_tetap"),
                "description": (
                    "Atur bila unit menggunakan alat GPS terpasang di kendaraan. "
                    "Bila ID Alat dikosongkan, pencocokan memakai Nomor Polisi atau Nomor Lambung."
                ),
            },
        ),
    )
    list_display = (
        "nomor",
        "ekspeditur_chip",
        "plat",
        "kapasitas_ton",
        "sumber_gps_tampil",
        "pengemudi_tetap_tampil",
        "status",
    )
    list_filter = ("ekspeditur", "sumber_gps", "aktif")
    search_fields = ("nomor", "plat", "id_gps_eksternal", "ekspeditur__nama", "pengemudi_tetap__nama")
    list_select_related = ("ekspeditur", "pengemudi_tetap")

    @admin.display(description="Ekspeditur", ordering="ekspeditur__nama")
    def ekspeditur_chip(self, obj):
        return chip_ekspeditur(obj.ekspeditur)

    @admin.display(description="Kapasitas", ordering="kapasitas")
    def kapasitas_ton(self, obj):
        if obj.kapasitas is None:
            return "—"
        return f"{teks_ton(obj.kapasitas)} ton"

    @admin.display(description="Sumber GPS", ordering="sumber_gps")
    def sumber_gps_tampil(self, obj):
        if obj.pakai_gps_perangkat:
            return format_html('<span class="pil pil-staf">{}</span>', obj.ekspeditur.label_penyedia_gps)
        return "Tracker Go"

    @admin.display(description="Pengemudi unit", ordering="pengemudi_tetap__nama")
    def pengemudi_tetap_tampil(self, obj):
        return obj.pengemudi_tetap.nama if obj.pengemudi_tetap_id and obj.pengemudi_tetap else "—"

    @admin.display(description="Status", ordering="aktif")
    def status(self, obj):
        return pil_status(obj.aktif)

    def panel_kartu(self, request):
        truk = Truk.objects
        total = truk.count()
        aktif = truk.filter(aktif=True).count()
        kapasitas = truk.filter(aktif=True).aggregate(jumlah=Sum("kapasitas"))["jumlah"] or 0
        return [
            kartu("Total truk", total, "Nomor lambung terdaftar."),
            kartu("Aktif", aktif, "Tampil di Monitoring."),
            kartu("Nonaktif", total - aktif, "Tidak tampil di Monitoring."),
            kartu("Kapasitas aktif", round(kapasitas), "Ton, jumlah truk aktif."),
        ]

    def panel_tab(self, request):
        return tab_ekspeditur()

    def panel_status(self, request):
        return opsi_status()


@admin.register(Pengemudi)
@method_decorator(sensitive_post_parameters("pin_baru"), name="changeform_view")
class PengemudiAdmin(KhususAdministrator, PanelAdminMixin, admin.ModelAdmin):
    panel_ikon = "orang"
    panel_tambah = "Pengemudi"
    panel_deskripsi = "Data pengemudi per ekspeditur untuk aplikasi Tracker Go maupun armada ber-GPS kendaraan."
    panel_cari = "Cari nama, nomor HP, atau ekspeditur…"
    form = PengemudiForm
    fieldsets = (
        (
            "Profil & Identitas Pengemudi",
            {"fields": ("foto_baru", "nama", "ekspeditur", "email", "aktif")},
        ),
        (
            "Akses Aplikasi Tracker Go",
            {
                "fields": ("nomor_hp", "pin_baru"),
                "description": "Opsional bila pengemudi hanya mengoperasikan armada dengan alat GPS terpasang di kendaraan.",
            },
        ),
        ("Penugasan Armada", {"fields": ("truk_ditugaskan",)}),
    )
    list_display = ("profil_pengemudi", "ekspeditur_chip", "nomor_hp_tampil", "login_mobile", "status")
    list_display_links = ("profil_pengemudi",)
    list_filter = ("ekspeditur", "aktif")
    search_fields = ("nama", "email", "nomor_hp", "ekspeditur__nama")
    list_select_related = ("ekspeditur", "akun_sopir")

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .prefetch_related("penugasan_truk__truk__ekspeditur", "truk_gps_tetap__ekspeditur")
        )

    @admin.display(description="Pengemudi", ordering="nama")
    def profil_pengemudi(self, obj):
        url_foto = url_foto_pengemudi(obj)
        inisial = (obj.nama[:1] or "?").upper()
        avatar = (
            format_html('<img src="{}" alt="" width="38" height="38" loading="lazy">', url_foto)
            if url_foto
            else format_html('<span class="pengemudi-inisial">{}</span>', inisial)
        )
        return format_html(
            '<span class="pengemudi-sel">'
            '<span class="pengemudi-avatar" aria-hidden="true">{}</span>'
            '<span class="pengemudi-nama">{}</span>'
            '</span>',
            avatar,
            obj.nama,
        )

    def save_model(self, request, obj, form, change):
        sebelumnya = Pengemudi.objects.select_for_update().get(pk=obj.pk) if change else None
        super().save_model(request, obj, form, change)
        simpan_akun_dan_penugasan_sopir(
            obj,
            pin_baru=form.cleaned_data["pin_baru"],
            truk_ids={truk.pk for truk in form.cleaned_data["truk_ditugaskan"]},
            ekspeditur_sebelumnya=sebelumnya.ekspeditur_id if sebelumnya else None,
            email_sebelumnya=sebelumnya.email if sebelumnya else None,
        )

    @admin.display(description="Ekspeditur", ordering="ekspeditur__nama")
    def ekspeditur_chip(self, obj):
        return chip_ekspeditur(obj.ekspeditur)

    @admin.display(description="Nomor HP", ordering="nomor_hp")
    def nomor_hp_tampil(self, obj):
        return obj.nomor_hp or "—"

    @admin.display(description="Pelacakan / Login")
    def login_mobile(self, obj):
        punya_akun_hp = getattr(obj, "akun_sopir", None) is not None or bool(obj.email)
        if punya_akun_hp:
            return pil_status(obj.aktif and obj.ekspeditur.aktif)
        pakai_unit_gps = (
            obj.ekspeditur.sumber_gps == Ekspeditur.ModeGps.PERANGKAT
            or any(
                p.berakhir is None and p.truk.aktif and p.truk.pakai_gps_perangkat
                for p in obj.penugasan_truk.all()
            )
            or any(t.aktif and t.pakai_gps_perangkat for t in obj.truk_gps_tetap.all())
        )
        if pakai_unit_gps:
            return format_html('<span class="pil pil-staf">{}</span>', obj.ekspeditur.label_penyedia_gps)
        return "Belum diaktifkan"

    @admin.display(description="Status", ordering="aktif")
    def status(self, obj):
        return pil_status(obj.aktif)

    def panel_kartu(self, request):
        pengemudi = Pengemudi.objects
        total = pengemudi.count()
        aktif = pengemudi.filter(aktif=True).count()
        return [
            kartu("Total pengemudi", total, "Terdaftar di data master."),
            kartu("Aktif", aktif, "Pengemudi yang sedang bertugas."),
            kartu("Nonaktif", total - aktif, "Tidak sedang bertugas."),
            kartu("Tanpa nomor HP", pengemudi.filter(nomor_hp="").count(), "Perlu dilengkapi."),
        ]

    def panel_tab(self, request):
        return tab_ekspeditur()

    def panel_status(self, request):
        return opsi_status()


def teks_ton(nilai):
    """Kapasitas dalam ton: 30,00 tampil 30, sedangkan 27,5 tetap 27,5."""
    utuh = nilai == nilai.to_integral_value()
    return number_format(nilai, decimal_pos=0 if utuh else 2)


@admin.register(AreaOperasi)
class AreaOperasiAdmin(KhususAdministrator, PanelAdminMixin, admin.ModelAdmin):
    panel_ikon = "peta"
    panel_judul = "Area Operasi"
    panel_tambah = "Area Operasi"
    panel_deskripsi = "Batas poligon muat/bongkar dan durasi diam minimum untuk perhitungan ritase."
    panel_cari = "Cari nama atau kode area…"
    form = AreaOperasiForm
    list_display = ("nama", "kode", "jenis", "durasi_diam", "versi", "status")
    list_filter = ("jenis", "aktif")
    search_fields = ("nama", "kode")
    fieldsets = (
        (
            "Identitas & Durasi Ritase",
            {
                "fields": ("nama", "kode", "jenis", "durasi_minimum_detik", "aktif"),
                "description": (
                    "Truk wajib berada di dalam poligon area dengan kecepatan pelan/diam "
                    "minimal sesuai durasi di bawah agar terhitung muat atau bongkar."
                ),
            },
        ),
        (
            "Koordinat & Poligon Geofence",
            {
                "fields": ("lat_pin", "lon_pin", "poligon", "versi"),
            },
        ),
    )

    @admin.display(description="Durasi diam minimum", ordering="durasi_minimum_detik")
    def durasi_diam(self, obj):
        detik = obj.durasi_minimum_detik
        if detik >= 60 and detik % 60 == 0:
            return f"{detik // 60} menit ({detik} dtk)"
        if detik >= 60:
            return f"{detik // 60} mnt {detik % 60} dtk ({detik} dtk)"
        return f"{detik} detik"

    @admin.display(description="Status", ordering="aktif")
    def status(self, obj):
        return pil_status(obj.aktif)

    def panel_kartu(self, request):
        qs = AreaOperasi.objects
        total = qs.count()
        muat = qs.filter(jenis=AreaOperasi.Jenis.MUAT, aktif=True).count()
        bongkar = qs.filter(jenis=AreaOperasi.Jenis.BONGKAR, aktif=True).count()
        aktif = qs.filter(aktif=True).count()
        return [
            kartu("Total area", total, "Terdaftar di data master."),
            kartu("Area muat", muat, "Titik pemuatan aktif."),
            kartu("Area bongkar", bongkar, "Titik pembongkaran aktif."),
            kartu("Aktif", aktif, "Digunakan menghitung ritase."),
        ]

    def save_model(self, request, obj, form, change):
        if change and "versi" not in form.changed_data and form.changed_data:
            obj.versi = (obj.versi or 1) + 1
        super().save_model(request, obj, form, change)

    def panel_tab(self, request):
        return opsi_status()


@admin.register(SesiShift)
class SesiShiftAdmin(KhususAdministrator, PanelAdminMixin, admin.ModelAdmin):
    panel_ikon = "truk"
    panel_judul = "Sesi Shift"
    panel_deskripsi = "Riwayat sesi pelacakan sopir, nomor lambung, status perjalanan, dan ritase."
    panel_cari = "Cari kode sesi, nomor lambung, atau pengemudi…"
    list_display = ("kode", "truk", "pengemudi", "ekspeditur_chip", "mulai", "selesai", "tahap", "ritase", "perlu_dicek")
    list_filter = ("ekspeditur", "tahap", "perlu_dicek")
    search_fields = ("kode", "truk__nomor", "pengemudi__nama")
    list_select_related = ("truk", "pengemudi", "ekspeditur")
    readonly_fields = ("kode", "instalasi", "ack_seq", "dibuat_pada")

    def has_add_permission(self, request):
        return False

    @admin.display(description="Ekspeditur", ordering="ekspeditur__nama")
    def ekspeditur_chip(self, obj):
        return chip_ekspeditur(obj.ekspeditur)

    def panel_tab(self, request):
        return tab_ekspeditur()


@admin.register(LaporanHarianEkspeditur)
class LaporanHarianEkspediturAdmin(KhususAdministrator, PanelAdminMixin, admin.ModelAdmin):
    panel_ikon = "laporan"
    panel_judul = "Laporan Harian Vendor"
    panel_tambah = "Laporan Harian"
    panel_deskripsi = "Laporan produksi harian yang diinput manual oleh tiap Ekspeditur menurut tanggal WITA."
    panel_cari = "Cari nama atau kode ekspeditur…"
    list_display = (
        "tanggal_wita",
        "ekspeditur_chip",
        "ready",
        "operasi",
        "ritase",
        "volume",
        "pembuat",
        "diperbarui",
    )
    list_filter = ("ekspeditur", "tanggal")
    search_fields = ("ekspeditur__nama", "ekspeditur__nama_singkat", "ekspeditur__kode")
    list_select_related = ("ekspeditur", "diinput_oleh")
    readonly_fields = ("dibuat_pada", "diperbarui_pada")

    @admin.display(description="Tanggal (WITA)", ordering="tanggal")
    def tanggal_wita(self, obj):
        return date_format(obj.tanggal, "j M Y")

    @admin.display(description="Ekspeditur", ordering="ekspeditur__nama")
    def ekspeditur_chip(self, obj):
        return chip_ekspeditur(obj.ekspeditur)

    @admin.display(description="Diinput oleh")
    def pembuat(self, obj):
        if obj.diinput_oleh is None:
            return "—"
        return obj.diinput_oleh.get_full_name() or obj.diinput_oleh.username

    @admin.display(description="Diperbarui", ordering="diperbarui_pada")
    def diperbarui(self, obj):
        return date_format(localtime(obj.diperbarui_pada), "j M Y H:i")

    def save_model(self, request, obj, form, change):
        if obj.diinput_oleh_id is None:
            obj.diinput_oleh = request.user
        super().save_model(request, obj, form, change)

    def panel_tab(self, request):
        return tab_ekspeditur()
