from django.contrib import admin
from django.db import connection
from django.http import JsonResponse
from django.urls import include, path, reverse_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from monitoring.views_google import alihkan_login_admin

admin.site.site_header = "Administrasi Tracker Tonasa"
admin.site.site_title = "Tracker Tonasa"
admin.site.index_title = "Data master dan pengguna"
admin.site.site_url = reverse_lazy("monitoring:monitoring")
admin.site.enable_nav_sidebar = False


@never_cache
@require_GET
def healthz(_request):
    connection.ensure_connection()
    return JsonResponse({"status": "ok"})


urlpatterns = [
    path("healthz/", healthz, name="healthz"),
    path("", include("config.urls_sopir")),
    path("admin/login/", alihkan_login_admin, name="admin_login_satu_pintu"),
    path("admin/", admin.site.urls),
    path("", include("monitoring.urls")),
]
