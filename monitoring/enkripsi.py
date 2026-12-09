from __future__ import annotations

from base64 import urlsafe_b64encode
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.db import models

AWALAN_TERENKRIPSI = "enc$v1$"


def _turunkan_kunci_fernet(bahan: str) -> bytes:
    digest = hashlib.sha256(f"tracker-tonasa-kolom-v1:{bahan}".encode("utf-8")).digest()
    return urlsafe_b64encode(digest)


def _bangun_multi_fernet() -> MultiFernet:
    daftar_kunci: list[Fernet] = []
    kunci_khusus = (
        getattr(settings, "FIELD_ENCRYPTION_KEY", "")
        or os.environ.get("FIELD_ENCRYPTION_KEY", "")
    ).strip()
    if kunci_khusus:
        try:
            daftar_kunci.append(Fernet(kunci_khusus.encode("ascii")))
        except (ValueError, TypeError):
            daftar_kunci.append(Fernet(_turunkan_kunci_fernet(kunci_khusus)))

    daftar_kunci.append(Fernet(_turunkan_kunci_fernet(settings.SECRET_KEY)))
    for cadangan in getattr(settings, "SECRET_KEY_FALLBACKS", ()) or ():
        if cadangan:
            daftar_kunci.append(Fernet(_turunkan_kunci_fernet(str(cadangan))))
    return MultiFernet(daftar_kunci)


def enkripsi_teks_rahasia(nilai: str | None) -> str:
    if not nilai:
        return ""
    teks = str(nilai)
    if teks.startswith(AWALAN_TERENKRIPSI):
        return teks
    token = _bangun_multi_fernet().encrypt(teks.encode("utf-8")).decode("ascii")
    return f"{AWALAN_TERENKRIPSI}{token}"


def dekripsi_teks_rahasia(nilai: str | None) -> str:
    if not nilai:
        return ""
    teks = str(nilai)
    if not teks.startswith(AWALAN_TERENKRIPSI):
        return teks
    token = teks[len(AWALAN_TERENKRIPSI) :]
    try:
        return _bangun_multi_fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""


class KolomRahasiaTerenkripsi(models.CharField):
    """Menyimpan teks rahasia dalam bentuk ciphertext Fernet (AES-128-CBC + HMAC-SHA256) di database."""

    def get_prep_value(self, value):
        nilai = super().get_prep_value(value)
        if not nilai:
            return ""
        return enkripsi_teks_rahasia(nilai)

    def from_db_value(self, value, expression, connection):
        if not value:
            return ""
        return dekripsi_teks_rahasia(value)

    def to_python(self, value):
        nilai = super().to_python(value)
        if not nilai:
            return ""
        return dekripsi_teks_rahasia(nilai)
