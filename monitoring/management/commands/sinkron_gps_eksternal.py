from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import signal
import tempfile
import threading
import time

try:
    import fcntl
except ImportError:  # pragma: no cover - fallback Windows
    fcntl = None

from django.core.management.base import BaseCommand
from django.db import close_old_connections, connection

from monitoring.integrasi_gps import sinkronkan_semua_gps_eksternal_aktif

KUNCI_ADVISORY_POSTGRES = 78451209
JALUR_BERKAS_KUNCI = Path(tempfile.gettempdir()) / "tracker_tonasa_gps_sync.lock"
_KUNCI_THREAD_PROSES = threading.Lock()


def _interval_bawaan_env() -> int:
    mentah = (
        os.environ.get("GPS_SYNC_INTERVAL_SECONDS")
        or os.environ.get("EXTERNAL_GPS_SYNC_SECONDS")
        or "25"
    ).strip()
    try:
        return max(5, int(mentah))
    except ValueError:
        return 25


@contextmanager
def pengunci_siklus_sinkron_gps():
    """Mencegah dua siklus sinkronisasi GPS berjalan tumpang-tindih (baik dalam satu proses maupun lintas container)."""
    if not _KUNCI_THREAD_PROSES.acquire(blocking=False):
        yield False
        return

    berkas_lock = None
    advisory_terkunci = False
    try:
        if fcntl is not None:
            try:
                berkas_lock = JALUR_BERKAS_KUNCI.open("a+", encoding="utf-8")
                fcntl.flock(berkas_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                if berkas_lock is not None:
                    berkas_lock.close()
                    berkas_lock = None
                yield False
                return

        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_try_advisory_lock(%s)", [KUNCI_ADVISORY_POSTGRES])
                baris = cursor.fetchone()
                advisory_terkunci = bool(baris and baris[0])
            if not advisory_terkunci:
                yield False
                return

        yield True
    finally:
        if advisory_terkunci and connection.vendor == "postgresql":
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(%s)", [KUNCI_ADVISORY_POSTGRES])
            except Exception:
                pass
        if berkas_lock is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(berkas_lock.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            berkas_lock.close()
        _KUNCI_THREAD_PROSES.release()


class Command(BaseCommand):
    help = "Menarik posisi GPS dari API penyedia GPS eksternal secara aman untuk seluruh ekspeditur aktif."

    def add_arguments(self, parser):
        parser.add_argument(
            "--loop",
            action="store_true",
            help="Jalankan terus-menerus secara periodik dengan penanganan sinyal SIGTERM/SIGINT.",
        )
        parser.add_argument(
            "--interval",
            type=int,
            default=None,
            help="Interval penarikan dalam detik saat --loop aktif (bawaan: GPS_SYNC_INTERVAL_SECONDS atau 25).",
        )
        parser.add_argument(
            "--maks-siklus",
            type=int,
            default=0,
            help="Batas jumlah siklus untuk pengujian otomatis saat --loop aktif (0 = tanpa batas).",
        )

    def _jalankan_satu_siklus(self, *, tulis_detail: bool) -> bool:
        close_old_connections()
        try:
            with pengunci_siklus_sinkron_gps() as boleh_jalan:
                if not boleh_jalan:
                    self.stdout.write(
                        "[GPS Eksternal] Siklus sebelumnya masih berjalan — lewati giliran ini agar tidak tumpang-tindih."
                    )
                    return False
                hasil = sinkronkan_semua_gps_eksternal_aktif()
                if tulis_detail:
                    for vendor, pesan in hasil:
                        self.stdout.write(f"[GPS Eksternal] {vendor}: {pesan}")
                return True
        finally:
            close_old_connections()

    def handle(self, *args, **options):
        interval_opsi = options.get("interval")
        interval = max(5, int(interval_opsi)) if interval_opsi is not None else _interval_bawaan_env()
        maks_siklus = max(0, int(options.get("maks_siklus") or 0))

        if not options["loop"]:
            self._jalankan_satu_siklus(tulis_detail=True)
            return

        berhenti = threading.Event()
        penangan_lama: list[tuple[int, object]] = []

        def _tangani_sinyal(signum, _frame):
            nama_sig = signal.Signals(signum).name if signum in signal.Signals._value2member_map_ else str(signum)
            self.stdout.write(f"[GPS Eksternal] Menerima sinyal {nama_sig}, menghentikan worker dengan bersih...")
            berhenti.set()

        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGTERM, signal.SIGINT):
                penangan_lama.append((sig, signal.getsignal(sig)))
                signal.signal(sig, _tangani_sinyal)

        self.stdout.write(f"[GPS Eksternal] Worker sinkronisasi otomatis aktif (interval {interval} detik).")
        siklus_ke = 0
        try:
            while not berhenti.is_set():
                mulai_ts = time.monotonic()
                try:
                    self._jalankan_satu_siklus(tulis_detail=False)
                except Exception as err:
                    self.stderr.write(f"[GPS Eksternal] Gangguan siklus sinkronisasi: {err}")

                siklus_ke += 1
                if maks_siklus and siklus_ke >= maks_siklus:
                    break

                terpakai = time.monotonic() - mulai_ts
                sisa_tunggu = max(1.0, float(interval) - terpakai)
                berhenti.wait(timeout=sisa_tunggu)
        finally:
            for sig, penangan in penangan_lama:
                signal.signal(sig, penangan)
            close_old_connections()
            self.stdout.write("[GPS Eksternal] Worker sinkronisasi berhenti dengan aman.")
