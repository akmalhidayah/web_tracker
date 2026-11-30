from functools import partial
from logging import getLogger
from urllib.parse import urlsplit

import requests
from django.conf import settings
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport.requests import Request
from google.oauth2 import id_token


logger = getLogger(__name__)


class GoogleTidakTersedia(Exception):
    pass


class KredensialGoogleDitolak(Exception):
    pass


class IdentitasGoogleTidakValid(Exception):
    pass


def google_web_tersedia():
    if not all((settings.GOOGLE_CLIENT_ID, settings.GOOGLE_CLIENT_SECRET, settings.GOOGLE_REDIRECT_URI)):
        return False
    try:
        uri = urlsplit(settings.GOOGLE_REDIRECT_URI)
    except ValueError:
        return False
    if not uri.hostname or uri.username or uri.password or uri.fragment:
        return False
    return uri.scheme == "https" or (
        settings.DEBUG and uri.scheme == "http" and uri.hostname in ("localhost", "127.0.0.1")
    )


def tukar_kode_google(kode, verifier):
    try:
        respons = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": kode,
                "code_verifier": verifier,
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "redirect_uri": settings.GOOGLE_REDIRECT_URI,
                "grant_type": "authorization_code",
            },
            timeout=5,
            allow_redirects=False,
        )
    except requests.RequestException as error:
        logger.warning("Penukaran kode Google gagal terhubung (%s)", type(error).__name__)
        raise GoogleTidakTersedia from error

    try:
        data = respons.json()
    except ValueError:
        data = None
    if respons.status_code != 200:
        kode_error = data.get("error") if isinstance(data, dict) else None
        if kode_error in ("invalid_client", "unauthorized_client", "deleted_client") or respons.status_code == 401:
            logger.warning("Google menolak kredensial OAuth web (HTTP %s)", respons.status_code)
            raise KredensialGoogleDitolak
        if respons.status_code == 400:
            logger.warning("Google menolak penukaran kode OAuth web (HTTP 400)")
            raise IdentitasGoogleTidakValid
        logger.warning("Penukaran kode Google gagal (HTTP %s)", respons.status_code)
        raise GoogleTidakTersedia

    token = data.get("id_token") if isinstance(data, dict) else None
    if not isinstance(token, str) or not token:
        logger.warning("Respons penukaran kode Google tidak berisi token identitas")
        raise GoogleTidakTersedia
    return token


def verifikasi_identitas_google(token):
    if not settings.GOOGLE_CLIENT_ID:
        raise GoogleTidakTersedia
    try:
        with requests.Session() as sesi:
            klaim = id_token.verify_oauth2_token(
                token, partial(Request(session=sesi), timeout=5), settings.GOOGLE_CLIENT_ID
            )
    except TransportError as error:
        logger.warning("Pengambilan sertifikat Google gagal (%s)", type(error).__name__)
        raise GoogleTidakTersedia from error
    except (ValueError, GoogleAuthError) as error:
        raise IdentitasGoogleTidakValid from error
    sub = klaim.get("sub")
    if not isinstance(sub, str) or not 0 < len(sub) <= 255 or klaim.get("email_verified") is not True:
        raise IdentitasGoogleTidakValid
    return klaim
