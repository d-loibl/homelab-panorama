"""Was Clients ohne Anmeldung sehen duerfen.

Fehlertexte von Bibliotheken koennen Zugangsdaten enthalten (h11 zitiert z.B.
einen ungueltigen Header samt API-Key), Healthcheck-URLs ebenso. Nach aussen
geht deshalb nur eine feste Fehlerkategorie bzw. die URL ohne alles, was ein
Geheimnis tragen kann. Details stehen im Log.
"""

from __future__ import annotations

from urllib.parse import urlsplit

import httpx

from app.config import get_settings
from app.i18n import t


def public_error(exc: BaseException) -> str:
    """Feste Fehlerkategorie - uebernimmt nie Text aus der Exception."""
    lang = get_settings().panorama_language
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code not in (401, 403):
            return f"HTTP {code}"
        return t(lang, "error.auth")
    if isinstance(exc, PermissionError):
        return t(lang, "error.auth")
    if isinstance(exc, (httpx.LocalProtocolError, httpx.UnsupportedProtocol, httpx.InvalidURL)):
        return t(lang, "error.config")
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return t(lang, "error.timeout")
    if isinstance(exc, (httpx.TransportError, OSError)):
        return t(lang, "error.network")
    return t(lang, "error.response")


def log_error(exc: BaseException) -> str:
    """Fehlertext fuers Log. LocalProtocolError zitiert Header-Werte."""
    if isinstance(exc, httpx.LocalProtocolError):
        return "ungueltiger Header (Wert ausgeblendet) - Zugangsdaten auf Zeilenumbrueche pruefen"
    return str(exc) or type(exc).__name__


def public_url(url: object) -> str:
    """Nur Schema, Host und Port. Auch der Pfad kann ein Token sein (Webhooks)."""
    try:
        parts = urlsplit(str(url or "").strip())
        host, port = parts.hostname, parts.port
    except ValueError:
        return ""
    # Ein "@" hinter dem Host heisst: Passwort mit unkodiertem / ? oder # -
    # dann ist der vermeintliche Host in Wahrheit der Benutzername.
    if "@" in parts.path + parts.query + parts.fragment:
        return ""
    if parts.scheme not in ("http", "https") or not host:
        return ""
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme}://{host}" + (f":{port}" if port is not None else "")
