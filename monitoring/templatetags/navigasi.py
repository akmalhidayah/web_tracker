from django import template
from django.contrib import admin
from django.urls import reverse

from ..akun import ekspeditur_akun
from ..akses_web_darurat import ambil_konfigurasi_web_darurat, url_akses_web_darurat
from ..foto_profil import url_foto_pengemudi
from ..pemberitahuan import ambil_pemberitahuan


register = template.Library()
register.simple_tag(ekspeditur_akun)
register.filter("foto_pengemudi_url", url_foto_pengemudi)


@register.simple_tag(takes_context=True)
def daftar_pemberitahuan(context):
    request = context.get("request")
    if request is None:
        return []
    return ambil_pemberitahuan(request.user)


@register.simple_tag(takes_context=True)
def status_web_darurat(context):
    request = context.get("request")
    if request is None:
        return None
    pengguna = getattr(request, "user", None)
    if not getattr(pengguna, "is_authenticated", False) or not getattr(pengguna, "is_superuser", False):
        return None
    konf = ambil_konfigurasi_web_darurat()
    aktif = bool(konf.aktif and konf.token_akses)
    return {
        "aktif": aktif,
        "url_token": url_akses_web_darurat(request, konf.token_akses) if aktif else "",
    }


@register.simple_tag(takes_context=True)
def menu_master(context, ekspeditur_vendor=None):
    request = context["request"]
    if ekspeditur_vendor is not None:
        links = []
        for label, nama_url, icon in (
            ("Pengemudi", "monitoring:master_pengemudi", "orang"),
            ("Nomor Lambung", "monitoring:master_nomor_lambung", "truk"),
        ):
            url = reverse(nama_url)
            links.append({"label": label, "url": url, "icon": icon, "current": request.path.startswith(url)})
        return links
    if not request.user.is_superuser or not admin.site.has_permission(request):
        return []

    apps = context.get("available_apps")
    if apps is None:
        apps = admin.site.get_app_list(request)
    models = {
        (app["app_label"], model["object_name"]): model
        for app in apps
        for model in app["models"]
    }
    entries = (
        ("monitoring", "Ekspeditur", "Ekspeditur", "vendor"),
        ("monitoring", "Truk", "Truk", "truk"),
        ("monitoring", "Pengemudi", "Pengemudi", "orang"),
        ("monitoring", "AreaOperasi", "Area Operasi", "peta"),
        ("auth", "User", "User Panel", "akses"),
    )
    match = request.resolver_match
    admin_route = (match.url_name or "") if match and match.namespace == "admin" else ""
    links = []
    url_integrasi = reverse("monitoring:master_integrasi_gps")
    for app_label, model_name, label, icon in entries:
        model = models.get((app_label, model_name), {})
        destination = model.get("admin_url") or model.get("add_url")
        if destination:
            prefix = f"{app_label}_{model_name.lower()}_"
            current = admin_route.startswith(prefix) or (
                model_name == "User" and admin_route.startswith("auth_group_")
            )
            links.append({"label": label, "url": destination, "current": current, "icon": icon})
        if model_name == "Pengemudi":
            links.append({
                "label": "Integrasi GPS",
                "url": url_integrasi,
                "current": request.path.startswith(url_integrasi),
                "icon": "rute",
            })
    return links


IKON_MODEL = {
    "ekspeditur": "vendor",
    "truk": "truk",
    "pengemudi": "orang",
    "areaoperasi": "peta",
    "user": "akses",
    "group": "akses",
}


@register.simple_tag
def panel_ikon(opts):
    """Nama ikon di partials/ikon.html untuk model ``opts``."""
    return IKON_MODEL.get(opts.model_name, "master")
