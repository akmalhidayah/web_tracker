from django.db import migrations


PUSAT_LAMA = (-4.818083399198741, 119.49784845111566)
PUSAT_BARU = (-4.817798227401875, 119.48166950161819)

POLIGON_LAMA = [
    [-4.818987770931699, 119.4969469544116],
    [-4.818987770931699, 119.49874994781972],
    [-4.817179027465784, 119.49874994781972],
    [-4.817179027465784, 119.4969469544116],
]
POLIGON_BARU = [
    [-4.818159976095058, 119.47986650896644],
    [-4.818159976095058, 119.48347249426993],
    [-4.817436478708692, 119.48347249426993],
    [-4.817436478708692, 119.47986650896644],
]


def area_bongkar(apps, schema_editor, pusat, versi):
    AreaOperasi = apps.get_model("monitoring", "AreaOperasi")
    return AreaOperasi.objects.using(schema_editor.connection.alias).filter(
        kode="bongkar-biringkassi",
        jenis="bongkar",
        lat_pin=pusat[0],
        lon_pin=pusat[1],
        versi=versi,
    )


def pindahkan_area_bongkar(apps, schema_editor):
    area_bongkar(apps, schema_editor, PUSAT_LAMA, versi=5).update(
        lat_pin=PUSAT_BARU[0],
        lon_pin=PUSAT_BARU[1],
        poligon=POLIGON_BARU,
        versi=6,
    )


def kembalikan_area_bongkar(apps, schema_editor):
    area_bongkar(apps, schema_editor, PUSAT_BARU, versi=6).update(
        lat_pin=PUSAT_LAMA[0],
        lon_pin=PUSAT_LAMA[1],
        poligon=POLIGON_LAMA,
        versi=5,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("monitoring", "0009_checkpoint_telemetri_dan_isolasi_simulasi"),
    ]

    operations = [
        migrations.RunPython(pindahkan_area_bongkar, kembalikan_area_bongkar),
    ]
