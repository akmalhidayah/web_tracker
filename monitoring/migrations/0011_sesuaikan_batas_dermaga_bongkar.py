from django.db import migrations


POLIGON_LAMA = [
    [-4.818159976095058, 119.47986650896644],
    [-4.818159976095058, 119.48347249426993],
    [-4.817436478708692, 119.48347249426993],
    [-4.817436478708692, 119.47986650896644],
]
POLIGON_DERMAGA = [
    [-4.8179988, 119.4814282],
    [-4.8180807, 119.4815300],
    [-4.8177703, 119.4852440],
    [-4.8174011, 119.4854002],
    [-4.8176876, 119.4814185],
]


def ubah_poligon(apps, schema_editor, sebelum, sesudah, versi_lama, versi_baru):
    AreaOperasi = apps.get_model("monitoring", "AreaOperasi")
    AreaOperasi.objects.using(schema_editor.connection.alias).filter(
        kode="bongkar-biringkassi",
        jenis="bongkar",
        versi=versi_lama,
        poligon=sebelum,
    ).update(poligon=sesudah, versi=versi_baru)


def ikuti_tepi_dermaga(apps, schema_editor):
    ubah_poligon(apps, schema_editor, POLIGON_LAMA, POLIGON_DERMAGA, 6, 7)


def kembalikan_batas_lama(apps, schema_editor):
    ubah_poligon(apps, schema_editor, POLIGON_DERMAGA, POLIGON_LAMA, 7, 6)


class Migration(migrations.Migration):
    dependencies = [
        ("monitoring", "0010_pindahkan_area_bongkar_biringkassi"),
    ]

    operations = [
        migrations.RunPython(ikuti_tepi_dermaga, kembalikan_batas_lama),
    ]
