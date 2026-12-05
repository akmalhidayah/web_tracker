from django.db import migrations


def ubah_durasi_bongkar_ke_10_detik(apps, schema_editor):
    AreaOperasi = apps.get_model("monitoring", "AreaOperasi")
    AreaOperasi.objects.using(schema_editor.connection.alias).filter(
        kode="bongkar-biringkassi",
        jenis="bongkar",
        durasi_minimum_detik=4,
    ).update(durasi_minimum_detik=10, versi=8)


def kembalikan_durasi_bongkar_ke_4_detik(apps, schema_editor):
    AreaOperasi = apps.get_model("monitoring", "AreaOperasi")
    AreaOperasi.objects.using(schema_editor.connection.alias).filter(
        kode="bongkar-biringkassi",
        jenis="bongkar",
        durasi_minimum_detik=10,
        versi=8,
    ).update(durasi_minimum_detik=4, versi=7)


class Migration(migrations.Migration):
    dependencies = [
        ("monitoring", "0018_alter_kejadianperangkat_jenis"),
    ]

    operations = [
        migrations.RunPython(
            ubah_durasi_bongkar_ke_10_detik,
            kembalikan_durasi_bongkar_ke_4_detik,
        ),
    ]
