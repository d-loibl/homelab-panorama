"""Per-Container-CPU/RAM direkt von der Container-Engine.

Warum ueberhaupt: die GraphQL-API des Hosts liefert **keine** Live-Metriken pro
Container. Der Container-Typ der API kennt nur id, names, image, state, status,
ports, labels, networkSettings, hostConfig, mounts, created, autoStart,
sizeRootFs und command - geprueft gegen aktuelle Releases. Ohne diese Quelle
blieben alle Knoten gleich hell.

Kniff bei der CPU-Berechnung: die Engine rechnet den Prozentwert aus der Differenz
zweier Messungen. `stats?stream=false` laesst die Engine dafuer intern eine
Sekunde warten - bei 49 Containern waere das unnoetig teuer. Deshalb holen wir
mit `one-shot=true` nur den Momentanwert und bilden die Differenz selbst
zwischen zwei Polls. Der erste Durchlauf liefert daher noch keine CPU-Werte.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx
from pydantic import BaseModel

from app.redact import log_error, public_error

log = logging.getLogger(__name__)


class ContainerStats(BaseModel):
    cpu_percent: float | None = None
    mem_bytes: int | None = None
    mem_percent: float | None = None
    net_rx: int | None = None      # Bytes/s, ueber alle Interfaces
    net_tx: int | None = None


class ContainerStatsCollector:
    def __init__(
        self,
        host: str = "unix:///var/run/docker.sock",
        timeout: float = 15.0,
        concurrency: int = 4,  # 8 kostet messbar mehr CPU, ohne schneller zu sein
    ):
        self.host = host
        if host.startswith("unix://"):
            transport = httpx.AsyncHTTPTransport(uds=host[len("unix://"):])
            self._client = httpx.AsyncClient(
                transport=transport, base_url="http://engine", timeout=timeout
            )
        else:
            base = host.replace("tcp://", "http://")
            self._client = httpx.AsyncClient(base_url=base.rstrip("/"), timeout=timeout)
        self._sem = asyncio.Semaphore(concurrency)
        # id -> (cpu_total, system_total) der letzten Messung
        self._prev: dict[str, tuple[int, int]] = {}
        # id -> (rx_bytes, tx_bytes, monotonic) fuer die Durchsatzrechnung
        self._prev_net: dict[str, tuple[int, int, float]] = {}
        self.available = False
        self.error: str | None = None

    async def aclose(self) -> None:
        await self._client.aclose()

    async def ping(self) -> bool:
        try:
            resp = await self._client.get("/version")
            resp.raise_for_status()
            v = resp.json()
            log.info(
                "Container-Engine erreichbar (API %s, %s/%s)",
                v.get("ApiVersion"), v.get("Os"), v.get("Arch"),
            )
            self.available = True
            self.error = None
        except Exception as exc:  # noqa: BLE001
            self.available = False
            self.error = public_error(exc)
            log.warning("Container-Socket nicht erreichbar (%s): %s", self.host, log_error(exc))
        return self.available

    async def stats(self) -> dict[str, ContainerStats]:
        """Metriken je Containername. Leeres Dict, wenn die Engine wegfaellt."""
        try:
            resp = await self._client.get("/containers/json")
            resp.raise_for_status()
            containers = resp.json()
        except Exception as exc:  # noqa: BLE001
            # Nur der Wechsel ist eine Warnung, sonst fuellt jeder Poll das Log.
            log.log(logging.WARNING if self.available else logging.DEBUG,
                    "Container-Liste nicht lesbar: %s", log_error(exc))
            self.available = False
            self.error = public_error(exc)
            return {}

        self.available = True
        results = await asyncio.gather(
            *(self._one(c) for c in containers), return_exceptions=True
        )
        out: dict[str, ContainerStats] = {}
        for item in results:
            if isinstance(item, tuple):
                name, stats = item
                out[name] = stats
        # Container, die verschwunden sind, nicht ewig mitschleppen.
        alive = {c["Id"] for c in containers}
        self._prev = {k: v for k, v in self._prev.items() if k in alive}
        self._prev_net = {k: v for k, v in self._prev_net.items() if k in alive}
        return out

    async def _one(self, container: dict[str, Any]) -> tuple[str, ContainerStats] | None:
        cid = container["Id"]
        names = container.get("Names") or []
        name = (names[0] if names else cid[:12]).lstrip("/")
        async with self._sem:
            resp = await self._client.get(
                f"/containers/{cid}/stats", params={"stream": "false", "one-shot": "true"}
            )
            resp.raise_for_status()
            raw = resp.json()
        return name, self._to_stats(cid, raw)

    def _to_stats(self, cid: str, raw: dict[str, Any]) -> ContainerStats:
        cpu = raw.get("cpu_stats") or {}
        usage = (cpu.get("cpu_usage") or {}).get("total_usage")
        system = cpu.get("system_cpu_usage")
        cores = cpu.get("online_cpus") or len((cpu.get("cpu_usage") or {}).get("percpu_usage") or [])

        cpu_percent: float | None = None
        if usage is not None and system is not None:
            prev = self._prev.get(cid)
            self._prev[cid] = (usage, system)
            if prev:
                d_cpu = usage - prev[0]
                d_sys = system - prev[1]
                if d_sys > 0 and d_cpu >= 0:
                    cpu_percent = round(d_cpu / d_sys * (cores or 1) * 100, 2)

        mem = raw.get("memory_stats") or {}
        used = mem.get("usage")
        if used is not None:
            # Die Engine zieht den Page-Cache ab, sonst sieht jeder Container
            # nach deutlich mehr Verbrauch aus, als er wirklich haelt.
            inactive = (mem.get("stats") or {}).get("inactive_file", 0)
            used = max(0, used - inactive)
        limit = mem.get("limit") or 0

        # Netzdurchsatz: die Engine liefert Gesamtzaehler, wir bilden die Rate
        # selbst - genau wie bei der CPU.
        rx = tx = None
        nets = raw.get("networks") or {}
        if nets:
            total_rx = sum(int(n.get("rx_bytes", 0)) for n in nets.values())
            total_tx = sum(int(n.get("tx_bytes", 0)) for n in nets.values())
            now = time.monotonic()
            prev_net = self._prev_net.get(cid)
            self._prev_net[cid] = (total_rx, total_tx, now)
            if prev_net:
                dt = now - prev_net[2]
                if dt > 0.5:
                    rx = max(0, int((total_rx - prev_net[0]) / dt))
                    tx = max(0, int((total_tx - prev_net[1]) / dt))

        return ContainerStats(
            cpu_percent=cpu_percent,
            mem_bytes=used,
            mem_percent=round(used / limit * 100, 2) if used and limit else None,
            net_rx=rx,
            net_tx=tx,
        )
