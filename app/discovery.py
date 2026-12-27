"""Erkennt Host-API und Router ohne Konfiguration.

Der Browser, der die WebUI oeffnet, hat die Adresse des Servers schon in der
URL (die Community-Applications-WebUI verlinkt `http://[IP]:PORT`). Der
`Host`-Header dieses ersten Aufrufs liefert deshalb die LAN-IP des
Unraid-Servers - ohne Scan und ohne Konfiguration. Dort werden die
GraphQL-Endpunkte der Reihe nach probiert (Unraid 7 hoert auf 5000/5001,
aeltere Versionen auf 80/443).

Der Router ist im Heimnetz fast immer die `.1` im selben /24 wie der Server.
Auch das wird geprueft (TR-064-Deskriptor auf Port 49000) statt geraten: sagt
der Router nicht zu, bleibt er einfach aus.
"""

from __future__ import annotations

import ipaddress
import logging
import socket

import httpx

from app.security import split_host

log = logging.getLogger(__name__)

PROBE_TIMEOUT_SECONDS = 3.0
# Kleine, harmlose Abfrage: ohne API-Key antwortet die Host-API mit 401/403,
# mit Key mit 200 - beides beweist, dass an der URL eine GraphQL-API steht.
PROBE_QUERY = {"query": "{info{os{hostname}}}"}
TR64_PORT = 49000
# (Schema, Port) in der Reihenfolge, in der sie probiert werden. None = Default-Port.
HOST_TARGETS: tuple[tuple[str, int | None], ...] = (
    ("http", 5000),
    ("https", 5001),
    ("https", None),
    ("http", None),
)


def hint_ip(host_header: str | None) -> str | None:
    """`Host`-Header -> private IPv4-Adresse des Servers, sonst None.

    Hostnamen werden aufgeloest (die Antwort des Browsers auf dieselbe Frage -
    der Server hat den Namen ja selbst beantwortet). Loopback und oeffentliche
    Adressen sind unbrauchbar: dahinter steht nicht der Homelab-Server.
    """
    if not host_header:
        return None
    host, _ = split_host(host_header)
    if not host:
        return None
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None, socket.AF_INET)
        except OSError:
            return None
        if not infos:
            return None
        ip = ipaddress.ip_address(infos[0][4][0])
    if ip.version != 4 or ip.is_loopback or ip.is_unspecified or not ip.is_private:
        return None
    return str(ip)


def host_candidates(ip: str) -> list[tuple[str, bool]]:
    """(URL, TLS-Zertifikat pruefen) fuer diesen Host, in Probe-Reihenfolge."""
    out: list[tuple[str, bool]] = []
    for scheme, port in HOST_TARGETS:
        netloc = f"{ip}:{port}" if port else ip
        # Unraid laeuft ab Werk mit selbstsigniertem Zertifikat auf 5001.
        out.append((f"{scheme}://{netloc}/graphql", scheme != "https"))
    return out


def router_candidate(ip: str) -> str | None:
    """Erster Host im selben /24 - dort steht im Heimnetz der Router."""
    try:
        net = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if net.version != 4 or net.is_loopback or net.is_unspecified:
        return None
    first = ipaddress.IPv4Address((int(net) & 0xFFFFFF00) | 1)
    if first == net:
        return None  # der Server ist selbst die .1 - dann lieber nichts raten
    return f"http://{first}:{TR64_PORT}"


async def probe_host(
    ip: str, timeout: float = PROBE_TIMEOUT_SECONDS, client: httpx.AsyncClient | None = None
) -> tuple[str, bool] | None:
    """Ersten erreichbaren GraphQL-Endpunkt des Hosts liefern."""
    owns = client is None
    if client is None:
        # verify=False: Selbstsigniertes Zertifikat darf die Erkennung nicht stoppen.
        client = httpx.AsyncClient(timeout=timeout, verify=False)
    try:
        for url, verify_tls in host_candidates(ip):
            try:
                resp = await client.post(
                    url, json=PROBE_QUERY, headers={"Content-Type": "application/json"}
                )
            except httpx.HTTPError:
                continue
            if resp.status_code in (401, 403):
                return url, verify_tls
            if resp.status_code == 200 and "json" in resp.headers.get("content-type", ""):
                return url, verify_tls
        return None
    finally:
        if owns:
            await client.aclose()


async def probe_router(
    ip: str, timeout: float = PROBE_TIMEOUT_SECONDS, client: httpx.AsyncClient | None = None
) -> str | None:
    """TR-064-Endpunkt raten und pruefen; None heisst: kein Router erkannt."""
    candidate = router_candidate(ip)
    if candidate is None:
        return None
    owns = client is None
    if client is None:
        client = httpx.AsyncClient(timeout=timeout)
    try:
        resp = await client.get(f"{candidate}/tr64desc.xml")
        if resp.status_code == 200 and "<root" in resp.text:
            return candidate
        return None
    except httpx.HTTPError:
        return None
    finally:
        if owns:
            await client.aclose()
