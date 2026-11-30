from django.db import migrations


POLIGON_LAMA = [
    [-4.785859771732958, 119.61837324707844],
    [-4.785859771732958, 119.62017615292157],
    [-4.784051028267043, 119.62017615292157],
    [-4.784051028267043, 119.61837324707844],
]
POLIGON_BARU = [
    [-4.786311957599436, 119.61837324707844],
    [-4.786311957599436, 119.62017615292157],
    *POLIGON_LAMA[2:],
]


def ubah_poligon_muat(apps, schema_editor, sebelum, sesudah, versi_lama, versi_baru):
    AreaOperasi = apps.get_model("monitoring", "AreaOperasi")
    AreaOperasi.objects.using(schema_editor.connection.alias).filter(
        kode="muat-crusher-2",
        jenis="muat",
        versi=versi_lama,
        poligon=sebelum,
    ).update(poligon=sesudah, versi=versi_baru)


def perluas_area_muat(apps, schema_editor):
    ubah_poligon_muat(apps, schema_editor, POLIGON_LAMA, POLIGON_BARU, 5, 8)


def kembalikan_area_muat(apps, schema_editor):
    ubah_poligon_muat(apps, schema_editor, POLIGON_BARU, POLIGON_LAMA, 8, 5)


class Migration(migrations.Migration):
    dependencies = [
        ("monitoring", "0011_sesuaikan_batas_dermaga_bongkar"),
    ]

    operations = [
        migrations.RunPython(perluas_area_muat, kembalikan_area_muat),
    ]
