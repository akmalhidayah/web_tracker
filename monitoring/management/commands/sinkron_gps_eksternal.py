import time

from django.core.management.base import BaseCommand

from monitoring.integrasi_gps import sinkronkan_semua_gps_eksternal_aktif


class Command(BaseCommand):
    help = "Menarik posisi GPS dari API penyedia GPS eksternal untuk seluruh ekspeditur aktif."

    def add_arguments(self, parser):
        parser.add_argument(
            "--loop",
            action="store_true",
            help="Jalankan terus-menerus di latar belakang sesuai interval.",
        )
        parser.add_argument(
            "--interval",
            type=int,
            default=15,
            help="Interval penarikan dalam detik saat --loop aktif (bawaan: 15).",
        )

    def handle(self, *args, **options):
        interval = max(5, int(options["interval"]))
        if not options["loop"]:
            hasil = sinkronkan_semua_gps_eksternal_aktif()
            for vendor, pesan in hasil:
                self.stdout.write(f"[GPS Eksternal] {vendor}: {pesan}")
            return

        self.stdout.write(f"[GPS Eksternal] Worker sinkronisasi otomatis aktif (interval {interval} detik).")
        while True:
            try:
                sinkronkan_semua_gps_eksternal_aktif()
            except Exception as err:
                self.stderr.write(f"[GPS Eksternal] Gangguan siklus sinkronisasi: {err}")
            time.sleep(interval)
