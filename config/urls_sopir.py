from django.urls import path

from monitoring.api_sopir import (
    CuacaRuteSopir,
    HubungkanGoogleSopir,
    InfoVersiAplikasiSopir,
    KeluarSopir,
    KonfigurasiGoogleSopir,
    MasukGoogleSopir,
    MasukSopir,
    MulaiShiftSopir,
    PilihTrukSopir,
    ProfilAkunSopir,
    PulihkanSesiSopir,
    SelesaiShiftSopir,
    SetujuSopir,
    TerimaTitikGps,
    TrukSopir,
    TukarTiketGoogleSopirPwa,
    UbahPinSopir,
)
from monitoring.views import terima_webhook_gps_eksternal


urlpatterns = [
    path("api/v1/driver/login/", MasukSopir.as_view(), name="api_masuk_sopir"),
    path("api/v1/driver/app-version/", InfoVersiAplikasiSopir.as_view(), name="api_versi_aplikasi_sopir"),
    path("api/v1/driver/weather/", CuacaRuteSopir.as_view(), name="api_cuaca_sopir"),
    path("api/v1/driver/google/config/", KonfigurasiGoogleSopir.as_view(), name="api_konfigurasi_google_sopir"),
    path("api/v1/driver/google/login/", MasukGoogleSopir.as_view(), name="api_masuk_google_sopir"),
    path("api/v1/driver/google/pwa-exchange/", TukarTiketGoogleSopirPwa.as_view(), name="api_tukar_tiket_google_pwa"),
    path("api/v1/driver/google/link/", HubungkanGoogleSopir.as_view(), name="api_hubungkan_google_sopir"),
    path("api/v1/driver/session/", PulihkanSesiSopir.as_view(), name="api_sesi_sopir"),
    path("api/v1/driver/profile/", ProfilAkunSopir.as_view(), name="api_profil_sopir"),
    path("api/v1/driver/change-pin/", UbahPinSopir.as_view(), name="api_ubah_pin_sopir"),
    path("api/v1/driver/consent/", SetujuSopir.as_view(), name="api_setuju_sopir"),
    path("api/v1/driver/logout/", KeluarSopir.as_view(), name="api_keluar_sopir"),
    path("api/v1/driver/trucks/", TrukSopir.as_view(), name="api_truk_sopir"),
    path("api/v1/driver/selected-truck/", PilihTrukSopir.as_view(), name="api_pilih_truk_sopir"),
    path("api/v1/driver/shifts/start/", MulaiShiftSopir.as_view(), name="api_mulai_shift_sopir"),
    path("api/v1/driver/shifts/stop/", SelesaiShiftSopir.as_view(), name="api_selesai_shift_sopir"),
    path("api/v1/tracks/", TerimaTitikGps.as_view(), name="api_kirim_titik_sopir"),
    path("api/v1/tracks", TerimaTitikGps.as_view(), name="api_kirim_titik_sopir_tanpa_garis"),
    path(
        "api/v1/integrations/gps/push/<slug:kode_ekspeditur>/",
        terima_webhook_gps_eksternal,
        name="api_webhook_gps_eksternal",
    ),
    path(
        "api/v1/integrations/gps/push/<slug:kode_ekspeditur>",
        terima_webhook_gps_eksternal,
        name="api_webhook_gps_eksternal_tanpa_garis",
    ),
]
