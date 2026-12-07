from django.contrib.auth.views import LogoutView
from django.shortcuts import redirect
from django.urls import path, re_path

from .views_google import (
    MasukTracker,
    aplikasi_sopir_pwa,
    callback_google,
    mulai_google,
    mulai_google_sopir,
    unduh_apk,
)
from .views import (
    GantiSandi,
    buat_laporan,
    cuaca_operasional,
    detail_sesi_armada,
    ekspor_laporan,
    ekspor_laporan_armada,
    form_master_vendor,
    foto_pengemudi,
    integrasi_gps_master,
    jejak_truk_aktif,
    laporan,
    laporan_armada,
    master_vendor,
    monitoring,
    monitoring_armada,
    monitoring_armada_stream,
    pemberitahuan,
    profil,
)


app_name = "monitoring"
urlpatterns = [
    path("masuk/", MasukTracker.as_view(), name="masuk"),
    path("unduh/", unduh_apk, name="unduh_apk"),
    path("go", lambda _req: redirect("/go/", permanent=True)),
    re_path(r"^go/(?P<berkas>.*)$", aplikasi_sopir_pwa, name="aplikasi_sopir_pwa"),
    path("auth/google/masuk/", mulai_google, name="masuk_google"),
    path("auth/google/sopir/", mulai_google_sopir, name="masuk_google_sopir"),
    path("auth/google/hubungkan/", mulai_google, {"hubungkan": True}, name="hubungkan_google"),
    path("auth/google/callback/", callback_google, name="callback_google"),
    path("keluar/", LogoutView.as_view(), name="keluar"),
    path("", monitoring, name="monitoring"),
    path("monitoring/armada/", monitoring_armada, name="monitoring_armada"),
    path("monitoring/armada/jejak/<str:nomor>/", jejak_truk_aktif, name="jejak_truk_aktif"),
    path("monitoring/armada/stream/", monitoring_armada_stream, name="monitoring_armada_stream"),
    path("monitoring/cuaca/", cuaca_operasional, name="cuaca_operasional"),
    path("pengemudi/<int:pk>/foto/", foto_pengemudi, name="foto_pengemudi"),
    path("pemberitahuan/", pemberitahuan, name="pemberitahuan"),
    path("laporan/", laporan, name="laporan"),
    path("laporan/ekspor/", ekspor_laporan, name="ekspor_laporan"),
    path("laporan/armada/", laporan_armada, name="laporan_armada"),
    path("laporan/armada/ekspor/", ekspor_laporan_armada, name="ekspor_laporan_armada"),
    path("laporan/armada/sesi/<str:kode>/", detail_sesi_armada, name="detail_sesi_armada"),
    path("laporan/buat/", buat_laporan, name="buat_laporan"),
    path("data-master/pengemudi/", master_vendor, {"jenis": "pengemudi"}, name="master_pengemudi"),
    path("data-master/pengemudi/tambah/", form_master_vendor, {"jenis": "pengemudi"}, name="master_pengemudi_tambah"),
    path("data-master/pengemudi/<int:pk>/ubah/", form_master_vendor, {"jenis": "pengemudi"}, name="master_pengemudi_ubah"),
    path("data-master/nomor-lambung/", master_vendor, {"jenis": "nomor_lambung"}, name="master_nomor_lambung"),
    path("data-master/nomor-lambung/tambah/", form_master_vendor, {"jenis": "nomor_lambung"}, name="master_nomor_lambung_tambah"),
    path("data-master/nomor-lambung/<int:pk>/ubah/", form_master_vendor, {"jenis": "nomor_lambung"}, name="master_nomor_lambung_ubah"),
    path("data-master/integrasi-gps/", integrasi_gps_master, name="master_integrasi_gps"),
    path("profil/", profil, name="profil"),
    path("profil/ganti-sandi/", GantiSandi.as_view(), name="ganti_sandi"),
]
