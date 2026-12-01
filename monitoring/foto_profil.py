from hashlib import sha1
from io import BytesIO

from django.urls import reverse
from PIL import Image, ImageOps


BATAS_FOTO_PROFIL = 1024 * 1024
FORMAT_FOTO_PROFIL = ("JPEG", "PNG", "WEBP")
PESAN_FOTO_PROFIL = "Pilih foto JPEG, PNG, atau WebP yang berukuran maksimal 1 MB."


def url_foto_pengemudi(pengemudi):
    if pengemudi is None or not pengemudi.foto_profil:
        return None
    versi = sha1(bytes(pengemudi.foto_profil)).hexdigest()[:10]
    return f'{reverse("monitoring:foto_pengemudi", args=(pengemudi.pk,))}?v={versi}'


def normalisasi_foto_profil(mentah):
    if len(mentah) > BATAS_FOTO_PROFIL:
        raise ValueError(PESAN_FOTO_PROFIL)
    try:
        with Image.open(BytesIO(mentah), formats=FORMAT_FOTO_PROFIL) as foto:
            if foto.width * foto.height > 16_000_000:
                raise ValueError("Resolusi foto terlalu besar.")
            hasil = ImageOps.exif_transpose(foto)
            hasil.thumbnail((256, 256))
            keluaran = BytesIO()
            hasil.convert("RGB").save(keluaran, format="JPEG", quality=82)
            return keluaran.getvalue()
    except (OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError(PESAN_FOTO_PROFIL) from error
