"""Host- und Origin-Pruefung gegen DNS-Rebinding und Cross-Site-WebSocket-Hijacking.

Panorama hat keine Anmeldung. Ohne diese Pruefung koennte jede Webseite, die
jemand im LAN oeffnet, den Scene State mitlesen (Container, Geraetenamen,
IPs, MACs):

* **Cross-Site WebSocket Hijacking** - Browser wenden auf WebSockets keine
  Same-Origin-Policy an. Eine fremde Seite darf `ws://<panorama>/ws` oeffnen und
  bekommt jede Nachricht. Abhilfe: der `Origin`-Header einer WebSocket-Anfrage
  muss zum `Host` passen (oder explizit erlaubt sein).
* **DNS-Rebinding** - eine fremde Domain (`evil.example`) loest erst auf den
  Angreifer und dann auf die LAN-IP von Panorama auf. Fuer den Browser ist das
  dann *dieselbe* Origin, also helfen weder CORS noch die Origin-Pruefung.
  Der Browser schickt aber `Host: evil.example` mit - deshalb muss der
  Host-Header auf einer Allowlist stehen.

Standard-Allowlist (ohne `PANORAMA_ALLOWED_HOSTS`), bewusst so gewaehlt, dass
Panorama ohne Konfiguration per IP, lokalem Hostnamen und vom Container-Healthcheck
erreichbar bleibt:

* IP-Literale (IPv4/IPv6). Rebinding braucht einen *Hostnamen*, den der
  Angreifer kontrolliert - eine IP im Host-Header kann er nicht umbiegen.
* `localhost` und `*.localhost`.
* Einteilige Namen ohne Punkt (`tower`, `homelab-panorama`) sowie `*.local`
  (mDNS), `*.lan`, `*.home.arpa` und `*.internal`. Diese Namen sind im
  oeffentlichen DNS nicht registrierbar, ein Angreifer kann sie also nicht
  auf seine eigene IP zeigen lassen.

Alles andere - insbesondere eigene Domains hinter einem Reverse Proxy und
`router.box`-Namen (`.box` ist eine echte, oeffentliche TLD) - muss explizit in
`PANORAMA_ALLOWED_HOSTS` stehen. `X-Forwarded-Host` wird absichtlich ignoriert:
ohne vorgeschalteten Proxy kann jeder Client ihn frei setzen. Gaengige Proxys
(Nginx Proxy Manager, Traefik, Caddy) reichen den urspruenglichen `Host` ohnehin
durch.
"""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Iterable
from fnmatch import fnmatchcase
from urllib.parse import urlsplit

from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

log = logging.getLogger(__name__)

# Suffixe, die im oeffentlichen DNS nicht vergeben werden koennen.
_PRIVATE_SUFFIXES = (".localhost", ".local", ".lan", ".home.arpa", ".internal")


def parse_allowed_hosts(raw: str | Iterable[str] | None) -> list[str]:
    """`"a.example, *.b.example"` -> `["a.example", "*.b.example"]` (lowercase)."""
    if raw is None:
        return []
    items = raw.split(",") if isinstance(raw, str) else list(raw)
    return [i.strip().lower().rstrip(".") for i in items if i and i.strip()]


def split_host(value: str) -> tuple[str, int | None]:
    """`"Example.com:8800"` -> `("example.com", 8800)`, `"[::1]:80"` -> `("::1", 80)`."""
    value = value.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return value, None
        host, rest = value[1:end], value[end + 1:]
        port = rest[1:] if rest.startswith(":") else ""
    elif value.count(":") == 1:
        host, port = value.split(":", 1)
    else:  # kein Port - oder ein nacktes IPv6-Literal
        host, port = value, ""
    try:
        return host.rstrip("."), int(port) if port else None
    except ValueError:
        return host.rstrip("."), None


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _is_default_safe(host: str) -> bool:
    if not host:
        return False
    if _is_ip(host) or host == "localhost":
        return True
    if "." not in host:  # einteiliger Name, z.B. "tower"
        return True
    return host.endswith(_PRIVATE_SUFFIXES)


def _matches(host: str, patterns: Iterable[str]) -> bool:
    return any(fnmatchcase(host, p) for p in patterns)


class HostGuard:
    """Entscheidet ueber Host- und Origin-Header. Frei von ASGI, damit testbar."""

    def __init__(self, allowed: str | Iterable[str] | None = None):
        patterns = parse_allowed_hosts(allowed)
        self.disabled = "*" in patterns
        self.patterns = [p for p in patterns if p != "*"]

    def host_allowed(self, host_header: str | None) -> bool:
        if self.disabled or host_header is None:
            # Ohne Host-Header kein Browser (HTTP/1.1-Browser senden ihn immer).
            return True
        host, _ = split_host(host_header)
        return _is_default_safe(host) or _matches(host, self.patterns)

    def origin_allowed(self, origin: str | None, host_header: str | None) -> bool:
        """Darf eine Seite mit dieser Origin den WebSocket oeffnen?

        Kein Origin-Header -> kein Browser (curl, websocat, Skripte) -> erlaubt.
        Sonst muss die Origin same-origin zum Host sein oder ihr Hostname
        explizit in `PANORAMA_ALLOWED_HOSTS` stehen. Die Standard-Allowlist gilt
        hier bewusst *nicht*: eine Seite von `http://203.0.113.7` ist eine
        IP-Origin, aber trotzdem fremd.
        """
        if self.disabled or origin is None:
            return True
        parts = urlsplit(origin.strip().lower())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return False  # u.a. "null" (sandboxed iframes, file://)
        o_host = parts.hostname.rstrip(".")
        try:
            o_port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            return False
        if _matches(o_host, self.patterns):
            return True
        if host_header is None:
            return False
        h_host, h_port = split_host(host_header)
        if o_host != h_host:
            return False
        # Ohne Port im Host-Header lief der Browser ueber den Standardport
        # (z.B. TLS am Reverse Proxy) - dann passt nur eine Origin ohne
        # Sonderport.
        return o_port == h_port if h_port is not None else o_port in (80, 443)


class HostGuardMiddleware:
    """ASGI-Middleware: blockt fremde Hosts (HTTP + WebSocket) und fremde
    Origins beim WebSocket-Handshake."""

    def __init__(self, app: ASGIApp, guard: HostGuard):
        self.app = app
        self.guard = guard

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        host = headers.get("host")
        reason = None
        if not self.guard.host_allowed(host):
            reason = f"host {host!r} not allowed"
        elif scope["type"] == "websocket" and not self.guard.origin_allowed(
            headers.get("origin"), host
        ):
            reason = f"origin {headers.get('origin')!r} not allowed for host {host!r}"

        if reason is None:
            await self.app(scope, receive, send)
            return

        log.warning("Anfrage abgelehnt (%s %s): %s - ggf. PANORAMA_ALLOWED_HOSTS setzen.",
                    scope["type"], scope.get("path"), reason)
        if scope["type"] == "websocket":
            # Close vor dem Accept -> der Server antwortet mit HTTP 403.
            await receive()  # websocket.connect
            await send({"type": "websocket.close", "code": 1008})
            return
        response = PlainTextResponse(
            "Host not allowed. Add it to PANORAMA_ALLOWED_HOSTS.", status_code=400
        )
        await response(scope, receive, send)
