"""Synthetisches Homelab fuer Entwicklung und Vorfuehrung ohne echte APIs.

Bildet ein typisches, frei erfundenes Homelab nach (gut 40 Container, 2 VMs),
damit die Szene ohne echte APIs die richtige Dichte hat. Erzeugt dieselben Modelle wie der
Unraid-Collector - der Rest der Pipeline weiss nicht, ob die Daten echt sind.

Wichtig: das hier ist reine Testdatenquelle. Im Live-Modus kommen Container und
VMs vollstaendig aus der Unraid-API, diese Liste wird dann nicht angefasst.
"""

from __future__ import annotations

import math
import random
import time
from datetime import datetime, timedelta

from app.collectors.fritzbox import FritzSnapshot, NetClient
from app.models import ContainerInfo, HostInfo, UnraidSnapshot, VmInfo

# (name, image, grundlast-cpu%, ram-mb, lastprofil)
# lastprofil: steady = ruhig, bursty = Spitzen, wave = langsame Welle
_FLEET = [
    ("adguard", "adguard/adguardhome:latest", 2.2, 220, "bursty"),
    ("nginx-proxy-manager", "jc21/nginx-proxy-manager:latest", 1.5, 190, "bursty"),
    ("portainer", "portainer/portainer-ce:latest", 0.9, 160, "steady"),
    ("homepage", "ghcr.io/gethomepage/homepage:latest", 0.6, 140, "steady"),
    ("n8n", "n8nio/n8n:latest", 2.4, 480, "bursty"),
    ("watchtower", "containrrr/watchtower:latest", 0.3, 40, "steady"),
    ("browserless", "ghcr.io/browserless/chromium:latest", 3.2, 620, "bursty"),
    ("flaresolverr", "flaresolverr/flaresolverr:latest", 1.1, 340, "bursty"),
    ("crowdsec", "crowdsecurity/crowdsec:latest", 0.9, 150, "steady"),
    ("vaultwarden", "vaultwarden/server:latest", 0.6, 120, "steady"),
    ("authelia", "authelia/authelia:latest", 0.5, 90, "steady"),
    ("grafana", "grafana/grafana:latest", 2.8, 300, "wave"),
    ("prometheus", "prom/prometheus:latest", 5.5, 780, "steady"),
    ("influxdb", "influxdb:2.7", 4.1, 640, "wave"),
    ("telegraf", "telegraf:latest", 1.6, 130, "steady"),
    ("loki", "grafana/loki:latest", 2.0, 420, "wave"),
    ("node-exporter", "prom/node-exporter:latest", 0.4, 45, "steady"),
    ("uptime-kuma", "louislam/uptime-kuma:latest", 0.8, 160, "steady"),
    ("open-webui", "ghcr.io/open-webui/open-webui:main", 2.0, 600, "wave"),
    ("paperless-ai", "clusterzx/paperless-ai:latest", 1.8, 420, "bursty"),
    ("tika", "apache/tika:latest", 1.4, 380, "bursty"),
    ("whisper", "onerahmet/openai-whisper-asr-webservice:latest", 3.0, 900, "bursty"),
    ("postgres", "postgres:16", 3.7, 850, "wave"),
    ("immich-postgres", "tensorchord/pgvecto-rs:pg16", 3.2, 780, "wave"),
    ("nextcloud-db", "mariadb:11", 2.4, 620, "wave"),
    ("redis", "redis:7-alpine", 1.1, 160, "steady"),
    ("paperless-redis", "redis:7-alpine", 0.7, 120, "steady"),
    ("immich-valkey", "valkey/valkey:8-alpine", 0.9, 140, "steady"),
    ("meilisearch", "getmeili/meilisearch:v1", 1.6, 380, "wave"),
    ("jellyfin", "jellyfin/jellyfin:latest", 12.0, 1900, "bursty"),
    ("immich", "ghcr.io/immich-app/immich-server:release", 7.2, 1500, "bursty"),
    ("sonarr", "linuxserver/sonarr:latest", 1.2, 320, "steady"),
    ("radarr", "linuxserver/radarr:latest", 1.2, 340, "steady"),
    ("prowlarr", "linuxserver/prowlarr:latest", 0.8, 200, "steady"),
    ("qbittorrent", "linuxserver/qbittorrent:latest", 2.6, 480, "bursty"),
    ("navidrome", "deluan/navidrome:latest", 0.5, 110, "steady"),
    ("nextcloud", "nextcloud:30-apache", 4.8, 980, "wave"),
    ("paperless-ngx", "ghcr.io/paperless-ngx/paperless-ngx:latest", 2.1, 640, "wave"),
    ("syncthing", "syncthing/syncthing:latest", 1.0, 180, "wave"),
    ("freshrss", "freshrss/freshrss:latest", 1.0, 210, "wave"),
    ("searxng", "searxng/searxng:latest", 1.4, 280, "bursty"),
    ("stirling-pdf", "frooodle/s-pdf:latest", 1.1, 400, "bursty"),
    ("changedetection", "ghcr.io/dgtlmoon/changedetection.io", 1.3, 300, "wave"),
    ("vikunja", "vikunja/vikunja:latest", 0.6, 150, "steady"),
    ("wallabag", "wallabag/wallabag:latest", 0.5, 180, "steady"),
]

# Ein paar Dienste liegen absichtlich still - gestoppte Container sollen in der
# Szene erkennbar sein, nicht einfach fehlen.
_STOPPED = {"wallabag", "whisper"}

_VMS = [("HomeAssistant", "started"), ("Windows11", "stopped")]

_HOST_MEM_TOTAL = 32 * 1024**3   # 32 GiB
_HOST_CORES = 8
_START = time.time()


def _load(profile: str, base: float, phase: float, t: float) -> float:
    """Erzeugt eine plausible Lastkurve statt reinem Rauschen."""
    if profile == "steady":
        return base * (1 + 0.25 * math.sin(t / 11 + phase)) + random.gauss(0, base * 0.08)
    if profile == "wave":
        slow = math.sin(t / 37 + phase)
        return base * (1 + 0.9 * slow) + random.gauss(0, base * 0.12)
    # bursty: meist ruhig, gelegentlich deutliche Spitze
    burst = max(0.0, math.sin(t / 23 + phase) ** 9) * base * 6
    return base * (0.6 + 0.4 * math.sin(t / 13 + phase)) + burst + random.gauss(0, base * 0.15)


class DemoCollector:
    """Gleiche Schnittstelle wie UnraidClient.fetch()."""

    def __init__(self) -> None:
        self._phase = {name: random.uniform(0, math.tau) for name, *_ in _FLEET}
        self._boot = datetime.now() - timedelta(days=35, hours=8, minutes=39)

    async def aclose(self) -> None:  # Symmetrie zum echten Client
        return None

    async def fetch(self) -> UnraidSnapshot:
        t = time.time() - _START
        containers: list[ContainerInfo] = []
        cpu_sum = 0.0
        mem_sum = 0

        for idx, (name, image, base_cpu, mem_mb, profile) in enumerate(_FLEET):
            if name in _STOPPED:
                containers.append(
                    ContainerInfo(
                        id=f"demo{idx:02d}", name=name, image=image, state="exited",
                        status="Exited (0) 2 days ago", autostart=False,
                        created=self._boot + timedelta(minutes=idx * 7),
                    )
                )
                continue

            cpu = max(0.0, _load(profile, base_cpu, self._phase[name], t))
            mem = int(mem_mb * 1024**2 * (1 + 0.15 * math.sin(t / 41 + self._phase[name])))
            cpu_sum += cpu
            mem_sum += mem
            containers.append(
                ContainerInfo(
                    id=f"demo{idx:02d}",
                    name=name,
                    image=image,
                    state="running",
                    status="Up 35 days",
                    autostart=True,
                    created=self._boot + timedelta(minutes=idx * 7),
                    cpu_percent=round(cpu, 2),
                    mem_percent=round(mem / _HOST_MEM_TOTAL * 100, 2),
                    mem_bytes=mem,
                    ports=[f"{8000 + idx}->{8000 + idx}/tcp"],
                )
            )

        vms = [
            VmInfo(id=f"vm-{name.lower()}", name=name, state=state, template="Linux")
            for name, state in _VMS
        ]

        host = HostInfo(
            name="orbit-demo",
            cpu_percent=round(min(99.0, cpu_sum / _HOST_CORES + 6 + 3 * math.sin(t / 29)), 1),
            mem_percent=round(mem_sum / _HOST_MEM_TOTAL * 100 + 22, 1),
            mem_total_bytes=_HOST_MEM_TOTAL,
            uptime=self._boot,
            array_state="STARTED",
            disks_total=4,
            disks_healthy=4,
        )
        return UnraidSnapshot(host=host, containers=containers, vms=vms)


# Plausible Dienst-zu-Dienst-Beziehungen, simuliert, damit die Partikel etwas
# zu tun haben. Im Live-Betrieb kommen Dienstkanten aus gemeinsamen
# Docker-Netzen (app/topology.py); echte Gewichte aus DNS-Logs (AdGuard Home)
# stehen auf der Roadmap.
_LINKS = [
    ("nginx-proxy-manager", "jellyfin", 0.9),
    ("nginx-proxy-manager", "nextcloud", 0.7),
    ("nginx-proxy-manager", "immich", 0.65),
    ("nginx-proxy-manager", "open-webui", 0.6),
    ("nginx-proxy-manager", "grafana", 0.4),
    ("nginx-proxy-manager", "vaultwarden", 0.3),
    ("nginx-proxy-manager", "paperless-ngx", 0.3),
    ("nginx-proxy-manager", "searxng", 0.45),
    ("nginx-proxy-manager", "freshrss", 0.25),
    ("nginx-proxy-manager", "stirling-pdf", 0.2),
    ("nginx-proxy-manager", "vikunja", 0.2),
    ("nginx-proxy-manager", "authelia", 0.5),
    ("adguard", "unraid", 0.85),
    ("crowdsec", "nginx-proxy-manager", 0.45),
    ("open-webui", "ext:GPU Workstation", 0.95),
    ("paperless-ai", "ext:GPU Workstation", 0.55),
    ("paperless-ai", "paperless-ngx", 0.5),
    ("paperless-ngx", "tika", 0.45),
    ("paperless-ngx", "paperless-redis", 0.5),
    ("open-webui", "whisper", 0.3),
    ("grafana", "prometheus", 0.7),
    ("grafana", "influxdb", 0.5),
    ("grafana", "loki", 0.45),
    ("telegraf", "influxdb", 0.6),
    ("prometheus", "node-exporter", 0.35),
    ("prometheus", "unraid", 0.4),
    ("uptime-kuma", "nginx-proxy-manager", 0.3),
    ("immich", "immich-postgres", 0.7),
    ("immich", "immich-valkey", 0.5),
    ("immich", "unraid", 0.6),
    ("nextcloud", "nextcloud-db", 0.6),
    ("nextcloud", "redis", 0.4),
    ("nextcloud", "unraid", 0.5),
    ("vikunja", "postgres", 0.35),
    ("changedetection", "browserless", 0.55),
    ("searxng", "flaresolverr", 0.4),
    ("n8n", "postgres", 0.4),
    ("n8n", "searxng", 0.25),
    ("freshrss", "meilisearch", 0.3),
    ("sonarr", "prowlarr", 0.4),
    ("radarr", "prowlarr", 0.4),
    ("sonarr", "qbittorrent", 0.5),
    ("radarr", "qbittorrent", 0.5),
    ("jellyfin", "unraid", 0.9),
    ("navidrome", "unraid", 0.3),
    ("syncthing", "unraid", 0.45),
    ("vm-homeassistant", "influxdb", 0.45),
    ("vm-homeassistant", "adguard", 0.3),
    ("vm-homeassistant", "unraid", 0.4),
]


def demo_traffic(snapshot: UnraidSnapshot) -> dict[tuple[str, str], float]:
    """Kantengewichte 0..1, schwankend - erzeugt sichtbare Bewegung."""
    by_name = {c.name: c for c in snapshot.containers}
    running = {c.name for c in snapshot.containers if c.running}
    vm_ids = {v.id for v in snapshot.vms if v.running}
    t = time.time() - _START

    def resolve(key: str) -> str | None:
        if key == "unraid" or key.startswith("ext:"):
            return key          # Host bzw. externer Knoten
        if key.startswith("vm-"):
            return key if key in vm_ids else None
        c = by_name.get(key)
        return c.id if c and c.name in running else None

    out: dict[tuple[str, str], float] = {}
    for i, (a, b, base) in enumerate(_LINKS):
        src, dst = resolve(a), resolve(b)
        if not src or not dst:
            continue
        wobble = 0.55 + 0.45 * math.sin(t / (9 + i % 7) + i)
        out[(src, dst)] = max(0.02, min(1.0, base * wobble))
    return out


_DEMO_CLIENTS = [
    ("laptop", "192.168.1.20", "802.11"),
    ("phone", "192.168.1.21", "802.11"),
    ("tv", "192.168.1.30", "Ethernet"),
    ("printer", "192.168.1.40", "802.11"),
    ("smart-plug", "192.168.1.50", "802.11"),
    ("orbit-demo", "192.168.1.10", "Ethernet"),   # wird zum Host gemappt
]


def demo_fritz() -> FritzSnapshot:
    """Nachbildung einer 300/150-Mbit-Glasfaserleitung mit realistischem
    Alltagsdurchsatz - meist ein paar hundert KB/s, gelegentlich ein Schwall."""
    t = time.time() - _START
    burst = max(0.0, math.sin(t / 31) ** 7) * 9_000_000
    return FritzSnapshot(
        connected=True,
        link_up=True,
        access_type="Fiber",
        uptime_seconds=int(49 * 3600 + t),
        rate_down=int(180_000 + 120_000 * abs(math.sin(t / 17)) + burst),
        rate_up=int(14_000 + 22_000 * abs(math.sin(t / 23)) + burst * 0.08),
        max_down=300_000_000,
        max_up=150_000_000,
        total_received=61_000_000_000 + int(t * 250_000),
        total_sent=9_500_000_000 + int(t * 30_000),
        clients=[NetClient(name=n, ip=ip, mac=f"00:11:22:33:44:{i:02x}", interface=iface,
                           active=True)
                 for i, (n, ip, iface) in enumerate(_DEMO_CLIENTS)],
        clients_available=True,
    )
