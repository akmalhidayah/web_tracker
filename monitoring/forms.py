from base64 import b64encode
import json

from django import forms
from django.contrib.admin.widgets import FilteredSelectMultiple
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AdminUserCreationForm, AuthenticationForm, UserChangeForm
from django.db.models import Q
from django.utils import timezone

from .akun import ekspeditur_akun
from .akun_sopir import nomor_hp_login, truk_untuk_sopir
from .foto_profil import BATAS_FOTO_PROFIL, PESAN_FOTO_PROFIL, normalisasi_foto_profil
from .integrasi_gps import KesalahanIntegrasiGps, validasi_url_gps_eksternal
from .models import AkunSopir, Ekspeditur, Pengemudi, Truk


class AksesPenggunaForm(forms.Form):
    ADMIN = "admin"
    VENDOR = "vendor"
    peran = forms.ChoiceField(choices=((ADMIN, "Admin"), (VENDOR, "Vendor")))
    ekspeditur = forms.ModelChoiceField(
        queryset=Ekspeditur.objects.all(),
        label="Ekspeditur",
        required=False,
        help_text="Wajib untuk Vendor. Akses vendor mengikuti status aktif Ekspeditur.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.setdefault("peran", self.ADMIN if self.instance.is_superuser else self.VENDOR)
        akses = getattr(self.instance, "akses_vendor", None)
        if akses:
            self.initial.setdefault("ekspeditur", akses.ekspeditur_id)

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip()
        if email and get_user_model().objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Alamat email ini sudah digunakan akun dashboard lain.")
        return email

    def clean(self):
        data = super().clean()
        if data.get("peran") == self.VENDOR and not data.get("ekspeditur") and "ekspeditur" not in self.errors:
            self.add_error("ekspeditur", "Pilih Ekspeditur untuk akun Vendor.")
        return data


class PenggunaTambahForm(AksesPenggunaForm, AdminUserCreationForm):
    pass


class PenggunaUbahForm(AksesPenggunaForm, UserChangeForm):
    pass


class PilihanNomorLambung(forms.ModelMultipleChoiceField):
    def label_from_instance(self, truk):
        sumber = " · GPS Kendaraan" if truk.pakai_gps_perangkat else ""
        return f"{truk.nomor} · {truk.ekspeditur.nama_singkat}{sumber}"


class InputFotoProfil(forms.FileInput):
    template_name = "monitoring/partials/input_foto_profil.html"
    foto = b""

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        if self.foto:
            context["foto_base64"] = b64encode(self.foto).decode("ascii")
        return context


class PengemudiForm(forms.ModelForm):
    foto_baru = forms.FileField(
        label="Foto profil",
        required=False,
        widget=InputFotoProfil(attrs={"accept": "image/jpeg,image/png,image/webp"}),
        help_text="JPEG, PNG, atau WebP, maksimal 1 MB.",
    )
    pin_baru = forms.RegexField(
        r"\A[0-9]{6}\Z", label="PIN baru", required=False, min_length=6, max_length=6,
        widget=forms.PasswordInput(attrs={"inputmode": "numeric", "autocomplete": "new-password"}),
        error_messages={"invalid": "PIN harus tepat enam digit angka."},
        help_text=(
            "6 digit angka untuk mengaktifkan atau mereset login aplikasi Tracker Go. "
            "Kosongkan bila pengemudi hanya mengoperasikan unit ber-GPS kendaraan."
        ),
    )
    truk_ditugaskan = PilihanNomorLambung(
        queryset=Truk.objects.filter(aktif=True, ekspeditur__aktif=True).select_related("ekspeditur"),
        required=False, label="Truk yang ditugaskan",
        widget=FilteredSelectMultiple("nomor lambung", is_stacked=False),
        help_text="Pilih nomor lambung yang ditugaskan ke pengemudi ini (baik untuk aplikasi HP maupun unit GPS kendaraan).",
    )

    class Meta:
        model = Pengemudi
        fields = ("foto_baru", "nama", "email", "ekspeditur", "nomor_hp", "aktif")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["nomor_hp"].help_text = (
            "Wajib bila memakai login PIN aplikasi HP. Opsional untuk pengemudi unit ber-GPS kendaraan."
        )
        if self.instance.pk:
            self.fields["foto_baru"].widget.foto = self.instance.foto_profil
            self.initial.setdefault("truk_ditugaskan", truk_untuk_sopir(self.instance).values_list("pk", flat=True))

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip()
        if email and Pengemudi.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Alamat email ini sudah digunakan pengemudi lain.")
        return email

    def clean_foto_baru(self):
        foto = self.cleaned_data["foto_baru"]
        if foto is None:
            return None
        if foto.size > BATAS_FOTO_PROFIL:
            raise forms.ValidationError(PESAN_FOTO_PROFIL)
        try:
            return normalisasi_foto_profil(foto.read())
        except ValueError as error:
            raise forms.ValidationError(str(error)) from error

    def save(self, commit=True):
        foto = self.cleaned_data.get("foto_baru")
        if foto is not None:
            self.instance.foto_profil = foto
        return super().save(commit=commit)

    def clean(self):
        data = super().clean()
        ekspeditur = data.get("ekspeditur")
        if ekspeditur and any(truk.ekspeditur_id != ekspeditur.pk for truk in data.get("truk_ditugaskan", ())):
            self.add_error("truk_ditugaskan", "Pilih truk dari Ekspeditur pengemudi ini.")

        if (data.get("pin_baru") or getattr(self.instance, "akun_sopir", None)) and "nomor_hp" in data:
            try:
                nomor = nomor_hp_login(data["nomor_hp"])
            except ValueError as error:
                self.add_error("nomor_hp", str(error))
            else:
                if AkunSopir.objects.filter(nomor_hp=nomor).exclude(pengemudi_id=self.instance.pk).exists():
                    self.add_error("nomor_hp", "Nomor HP ini sudah dipakai akun sopir lain.")
                else:
                    data["nomor_hp"] = nomor
        return data


class PilihanNomorLambungVendor(forms.ModelMultipleChoiceField):
    def label_from_instance(self, truk):
        label = truk.nomor if truk.aktif else f"{truk.nomor} (Nonaktif)"
        if truk.pakai_gps_perangkat:
            label = f"{label} · GPS Kendaraan"
        return label


class PengemudiVendorForm(PengemudiForm):
    truk_ditugaskan = PilihanNomorLambungVendor(
        queryset=Truk.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label="Nomor lambung yang ditugaskan",
        help_text="Pilih nomor lambung yang dioperasikan pengemudi ini (aplikasi Tracker Go maupun unit ber-GPS kendaraan).",
    )

    class Meta(PengemudiForm.Meta):
        fields = ("foto_baru", "nama", "email", "nomor_hp", "pin_baru", "aktif", "truk_ditugaskan")
        widgets = {"nomor_hp": forms.TextInput(attrs={"inputmode": "tel", "autocomplete": "tel"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        truk = Truk.objects.filter(ekspeditur_id=self.instance.ekspeditur_id).select_related("ekspeditur")
        if self.instance.pk:
            penugasan = self.instance.penugasan_truk.filter(berakhir__isnull=True).values("truk_id")
            self.initial["truk_ditugaskan"] = truk.filter(pk__in=penugasan).values_list("pk", flat=True)
            truk = truk.filter(Q(aktif=True) | Q(pk__in=penugasan))
        else:
            truk = truk.filter(aktif=True)
        self.fields["truk_ditugaskan"].queryset = truk


class TrukAdminForm(forms.ModelForm):
    class Meta:
        model = Truk
        fields = (
            "nomor",
            "ekspeditur",
            "plat",
            "kapasitas",
            "sumber_gps",
            "id_gps_eksternal",
            "pengemudi_tetap",
            "aktif",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["sumber_gps"].required = False
        peta_mode = {
            str(pk): mode
            for pk, mode in Ekspeditur.objects.values_list("pk", "sumber_gps")
        }
        self.fields["sumber_gps"].widget.attrs["data-peta-mode-ekspeditur"] = json.dumps(peta_mode)
        if self.instance.ekspeditur_id:
            self.fields["sumber_gps"].widget.attrs["data-mode-ekspeditur"] = peta_mode.get(
                str(self.instance.ekspeditur_id),
                Ekspeditur.ModeGps.APLIKASI,
            )
        self.fields["id_gps_eksternal"].help_text = (
            "Opsional. Kosongkan bila unit di platform GPS terdaftar dengan Nomor Polisi atau Nomor Lambung yang sama."
        )
        self.fields["pengemudi_tetap"].help_text = (
            "Opsional. Pengemudi yang tercatat otomatis saat alat GPS kendaraan mulai bergerak."
        )
        self.fields["pengemudi_tetap"].empty_label = "— Otomatis / dari penugasan pengemudi —"
        qs_sopir = Pengemudi.objects.select_related("ekspeditur").order_by("ekspeditur__nama_singkat", "nama")
        eksp_id = self.instance.ekspeditur_id
        if self.is_bound:
            mentah = self.data.get(self.add_prefix("ekspeditur"))
            if mentah and str(mentah).isdigit():
                eksp_id = int(mentah)
        if eksp_id:
            saring = Q(aktif=True, ekspeditur_id=eksp_id)
            if self.instance.pengemudi_tetap_id:
                saring |= Q(pk=self.instance.pengemudi_tetap_id)
            self.fields["pengemudi_tetap"].queryset = qs_sopir.filter(saring)
        else:
            self.fields["pengemudi_tetap"].queryset = qs_sopir.filter(aktif=True)

    def clean_sumber_gps(self):
        return self.cleaned_data.get("sumber_gps") or Truk.SumberGps.IKUTI

    def clean(self):
        data = super().clean()
        ekspeditur = data.get("ekspeditur") or (self.instance.ekspeditur if self.instance.ekspeditur_id else None)
        pengemudi_tetap = data.get("pengemudi_tetap")
        if ekspeditur and pengemudi_tetap and pengemudi_tetap.ekspeditur_id != ekspeditur.pk:
            self.add_error("pengemudi_tetap", "Pilih pengemudi dari Ekspeditur yang sama dengan truk ini.")
        return data


class TrukVendorForm(TrukAdminForm):
    class Meta(TrukAdminForm.Meta):
        fields = (
            "nomor",
            "plat",
            "kapasitas",
            "sumber_gps",
            "id_gps_eksternal",
            "pengemudi_tetap",
            "aktif",
        )

    def clean_nomor(self):
        nomor = self.cleaned_data["nomor"]
        if Truk.objects.filter(nomor__iexact=nomor).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Nomor lambung ini sudah terdaftar.")
        return nomor


class IntegrasiGpsForm(forms.ModelForm):
    token_api_baru = forms.CharField(
        label="API Token",
        required=False,
        max_length=512,
        strip=True,
        widget=forms.PasswordInput(
            render_value=False,
            attrs={"autocomplete": "new-password", "placeholder": "Masukkan API Token dari penyedia GPS"},
        ),
    )
    password_api_baru = forms.CharField(
        label="Password API / Sub-User",
        required=False,
        max_length=255,
        strip=False,
        widget=forms.PasswordInput(
            render_value=False,
            attrs={"autocomplete": "new-password", "placeholder": "Isi bila memakai metode Akun Sub-User"},
        ),
    )
    token_webhook_baru = forms.CharField(
        label="Token Rahasia Webhook Push",
        required=False,
        max_length=128,
        strip=True,
        widget=forms.PasswordInput(
            render_value=False,
            attrs={"autocomplete": "new-password", "placeholder": "Opsional — untuk mode Push Webhook"},
        ),
    )

    class Meta:
        model = Ekspeditur
        fields = (
            "sumber_gps",
            "gps_penyedia",
            "gps_mode_auth",
            "gps_api_url",
            "token_api_baru",
            "gps_api_username",
            "password_api_baru",
            "token_webhook_baru",
            "gps_api_aktif",
        )
        widgets = {
            "gps_penyedia": forms.TextInput(attrs={"placeholder": "Contoh: EasyGo, McEasy, Cartrack"}),
            "gps_api_url": forms.URLInput(attrs={"placeholder": "https://.../api/.../LastPosition"}),
            "gps_api_username": forms.TextInput(attrs={"autocomplete": "off", "placeholder": "Opsional (khusus mode Sub-User)"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._gps_lama = None
        if self.instance and self.instance.pk:
            self._gps_lama = {
                "gps_penyedia": self.instance.gps_penyedia,
                "gps_mode_auth": self.instance.gps_mode_auth,
                "gps_api_url": self.instance.gps_api_url,
                "gps_api_username": self.instance.gps_api_username,
            }
        self.fields["sumber_gps"].help_text = (
            "Sumber pelacakan utama untuk armada ekspeditur ini (masih bisa diatur berbeda per truk bila armada campuran)."
        )
        self.fields["gps_penyedia"].help_text = "Opsional. Nama layanan GPS armada yang dipakai vendor."
        self.fields["gps_api_url"].help_text = (
            "Alamat HTTPS endpoint posisi kendaraan terkini (REST JSON) dari platform GPS vendor."
        )
        self.fields["gps_api_aktif"].help_text = (
            "Aktifkan setelah URL Endpoint dan Token API diisi agar posisi unit ditarik otomatis setiap 15 detik."
        )
        inst = self.instance
        self.fields["token_api_baru"].help_text = (
            "Token API sudah tersimpan aman. Kosongkan bila tidak ingin mengganti token."
            if inst and inst.pk and inst.gps_api_token
            else "Tempelkan API Token resmi dari platform GPS kendaraan. Disimpan tersembunyi."
        )
        self.fields["password_api_baru"].help_text = (
            "Password Sub-User sudah tersimpan. Kosongkan bila tidak ingin mengganti."
            if inst and inst.pk and inst.gps_api_password
            else "Hanya diperlukan bila memilih metode Akun Sub-User (Username & Password)."
        )
        self.fields["token_webhook_baru"].help_text = (
            "Token Webhook sudah tersimpan. Kosongkan bila tidak ingin mengganti."
            if inst and inst.pk and inst.gps_webhook_secret
            else "Opsional. Isi bila server GPS vendor mendorong (push) data langsung ke URL Webhook."
        )

    def clean_gps_api_url(self):
        sumber = self.data.get(self.add_prefix("sumber_gps")) if self.is_bound else None
        if sumber == Ekspeditur.ModeGps.APLIKASI:
            return self._gps_lama["gps_api_url"] if self._gps_lama else ""
        url = (self.cleaned_data.get("gps_api_url") or "").strip()
        if not url:
            return ""
        try:
            return validasi_url_gps_eksternal(url)
        except KesalahanIntegrasiGps as err:
            raise forms.ValidationError(str(err)) from err

    def clean(self):
        data = super().clean()
        sumber = data.get("sumber_gps") or Ekspeditur.ModeGps.APLIKASI
        if sumber == Ekspeditur.ModeGps.APLIKASI:
            data["gps_api_aktif"] = False
            return data

        aktif = bool(data.get("gps_api_aktif"))
        mode_auth = data.get("gps_mode_auth") or Ekspeditur.MetodeAuthGps.TOKEN
        url = (data.get("gps_api_url") or "").strip()
        token_ada = bool(data.get("token_api_baru") or (self.instance.pk and self.instance.gps_api_token))
        user_ada = bool((data.get("gps_api_username") or "").strip())
        pass_ada = bool(data.get("password_api_baru") or (self.instance.pk and self.instance.gps_api_password))

        if aktif:
            if not url and "gps_api_url" not in self.errors:
                self.add_error("gps_api_url", "Isi URL Endpoint API Posisi sebelum mengaktifkan sinkronisasi otomatis.")
            if mode_auth == Ekspeditur.MetodeAuthGps.AKUN:
                if not user_ada:
                    self.add_error("gps_api_username", "Isi Username API / Sub-User untuk metode autentikasi ini.")
                if not pass_ada:
                    self.add_error("password_api_baru", "Isi Password API / Sub-User sebelum mengaktifkan sinkronisasi.")
            elif not token_ada:
                self.add_error("token_api_baru", "Masukkan API Token terlebih dahulu sebelum mengaktifkan sinkronisasi otomatis.")
        return data

    def save(self, commit=True):
        ekspeditur = super().save(commit=False)
        if ekspeditur.sumber_gps == Ekspeditur.ModeGps.APLIKASI:
            ekspeditur.gps_api_aktif = False
            if self._gps_lama:
                for kolom, nilai in self._gps_lama.items():
                    setattr(ekspeditur, kolom, nilai)
        else:
            if self.cleaned_data.get("token_api_baru"):
                ekspeditur.gps_api_token = self.cleaned_data["token_api_baru"].strip()
            if self.cleaned_data.get("password_api_baru"):
                ekspeditur.gps_api_password = self.cleaned_data["password_api_baru"]
            if self.cleaned_data.get("token_webhook_baru"):
                ekspeditur.gps_webhook_secret = self.cleaned_data["token_webhook_baru"].strip()
        if commit:
            ekspeditur.save()
        return ekspeditur


class EkspediturAdminForm(IntegrasiGpsForm):
    class Meta(IntegrasiGpsForm.Meta):
        fields = (
            "nama",
            "nama_singkat",
            "kode",
            "warna",
            "aktif",
            *IntegrasiGpsForm.Meta.fields,
        )


class MasukForm(AuthenticationForm):
    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "Periksa kembali nama pengguna dan kata sandi Anda.",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        username = self.fields["username"].widget.attrs
        username.pop("autofocus", None)
        username.update({"autocapitalize": "none", "spellcheck": "false"})

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not user.is_superuser and ekspeditur_akun(user) is None:
            raise forms.ValidationError("Akun ini memerlukan Ekspeditur aktif. Hubungi admin.")


class BuatLaporanForm(forms.Form):
    tanggal = forms.DateField(
        label="Tanggal laporan (WITA)",
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    ready = forms.IntegerField(label="Armada ready (unit)", min_value=0)
    volume = forms.IntegerField(label="Realisasi pengiriman (ton)", min_value=0)
    operasi = forms.IntegerField(label="Realisasi armada operasi (unit)", min_value=0)
    ritase = forms.IntegerField(label="Realisasi ritase (ret)", min_value=0)
    target_volume = forms.IntegerField(label="Target pengiriman (ton)", min_value=0)
    target_operasi = forms.IntegerField(label="Target armada operasi (unit)", min_value=0)
    target_ritase = forms.IntegerField(label="Target ritase (ret)", min_value=0)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.hari_ini = timezone.localdate()
        self.fields["tanggal"].widget.attrs["max"] = self.hari_ini.isoformat()

    def clean_tanggal(self):
        tanggal = self.cleaned_data["tanggal"]
        if tanggal > self.hari_ini:
            raise forms.ValidationError("Tanggal laporan tidak boleh melewati hari ini (WITA).")
        return tanggal

    def clean(self):
        data = super().clean()
        if "operasi" in data and "ready" in data and data["operasi"] > data["ready"]:
            self.add_error("operasi", "Armada operasi maksimal sebanyak armada ready.")
        return data


class ProfilForm(forms.ModelForm):
    class Meta:
        model = get_user_model()
        fields = ("first_name", "last_name", "email")
        labels = {
            "first_name": "Nama depan",
            "last_name": "Nama belakang",
            "email": "Alamat email",
        }
        widgets = {
            "first_name": forms.TextInput(attrs={"autocomplete": "given-name"}),
            "last_name": forms.TextInput(attrs={"autocomplete": "family-name"}),
            "email": forms.EmailInput(attrs={"autocomplete": "email"}),
        }
