"""Domaenenmodelle. Bewusst tolerant: die Unraid-API liefert je nach Version
unterschiedlich viele Felder, fehlende Werte bleiben None statt zu crashen."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class ContainerInfo(BaseModel):
    id: str
    name: str
    image: str = ""
    state: str = "unknown"          # running | exited | paused | ...
    status: str = ""                # Freitext der Docker-API ("Up 3 days")
    autostart: bool | None = None
    created: datetime | None = None
    cpu_percent: float | None = None
    mem_percent: float | None = None
    mem_bytes: int | None = None
    ports: list[str] = Field(default_factory=list)
    # Rohmaterial fuer die Topologie: Docker-Netzwerke und Compose-Labels.
    networks: list[str] = Field(default_factory=list)
    labels: dict[str, str] = Field(default_factory=dict)
    net_rx: int | None = None      # Bytes/s, von der Docker-Engine
    net_tx: int | None = None

    @property
    def running(self) -> bool:
        return self.state.lower() in ("running", "started")


class VmInfo(BaseModel):
    """Unraid-VM. Die API liefert hier deutlich weniger als bei Containern -
    im Wesentlichen Name und Zustand, keine Live-Metriken."""

    id: str
    name: str
    state: str = "unknown"
    template: str = ""

    @property
    def running(self) -> bool:
        return self.state.lower() in ("running", "started")


class HostInfo(BaseModel):
    name: str = "unraid"
    cpu_percent: float | None = None
    mem_percent: float | None = None
    mem_total_bytes: int | None = None
    uptime: datetime | None = None
    array_state: str | None = None
    disks_total: int | None = None
    disks_healthy: int | None = None


class UnraidSnapshot(BaseModel):
    """Ein Abzug der Unraid-API zu einem Zeitpunkt."""

    ts: datetime = Field(default_factory=datetime.now)
    host: HostInfo = Field(default_factory=HostInfo)
    containers: list[ContainerInfo] = Field(default_factory=list)
    vms: list[VmInfo] = Field(default_factory=list)
    ok: bool = True
    error: str | None = None
