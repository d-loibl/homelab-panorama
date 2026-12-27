"""Echte Beziehungen zwischen Diensten aus Container-Metadaten ableiten.

Zwei Quellen, beide aus der Host-API lesbar:

1. `com.docker.compose.depends_on` - eine ausdrueckliche Abhaengigkeit. Das ist
   die harte Aussage: dieser Dienst braucht jenen. Verweist auf Compose-
   *Servicenamen*, nicht auf Containernamen, muss also erst aufgeloest werden.
2. Gemeinsame benutzerdefinierte Container-Netzwerke - wer sich ein Netz teilt,
   kann miteinander reden. Schwaecher als depends_on, aber echt.

`bridge`, `host` und `none` sind ausgenommen: dort landet per Default alles,
was kein eigenes Netz hat. Daraus 300 Kanten zu bauen waere Rauschen, keine
Information.

Was hier NICHT entsteht, ist Traffic-Volumen. Diese Kanten sagen, *dass* eine
Beziehung besteht, nicht wie viel gerade fliesst.
"""

from __future__ import annotations

import logging
from collections import defaultdict

from app.models import ContainerInfo

log = logging.getLogger(__name__)

DEFAULT_IGNORED_NETWORKS = {"bridge", "host", "none"}

L_PROJECT = "com.docker.compose.project"
L_SERVICE = "com.docker.compose.service"
L_DEPENDS = "com.docker.compose.depends_on"


class Link:
    """Eine abgeleitete Verbindung. `source` haengt von `target` ab."""

    __slots__ = ("reason", "source", "target", "weight")

    def __init__(self, source: str, target: str, weight: float, reason: str):
        self.source = source
        self.target = target
        self.weight = weight
        self.reason = reason


def derive_links(
    containers: list[ContainerInfo], ignore_networks: set[str] | None = None
) -> list[Link]:
    ignored = DEFAULT_IGNORED_NETWORKS | (ignore_networks or set())
    running = [c for c in containers if c.running]
    by_id = {c.id: c for c in running}

    # (Projekt, Servicename) -> Container-Id, um depends_on aufloesen zu koennen.
    by_service: dict[tuple[str, str], str] = {}
    for c in running:
        project = c.labels.get(L_PROJECT)
        service = c.labels.get(L_SERVICE)
        if project and service:
            by_service[(project, service)] = c.id

    links: dict[tuple[str, str], Link] = {}

    def add(src: str, dst: str, weight: float, reason: str) -> None:
        if src == dst or src not in by_id or dst not in by_id:
            return
        key = (src, dst)
        existing = links.get(key)
        # Die staerkere Begruendung gewinnt (depends_on schlaegt Netzwerk).
        if existing is None or weight > existing.weight:
            links[key] = Link(src, dst, weight, reason)

    # -- 1. Ausdrueckliche Abhaengigkeiten ----------------------------------
    for c in running:
        project = c.labels.get(L_PROJECT)
        raw = c.labels.get(L_DEPENDS)
        if not project or not raw:
            continue
        for entry in raw.split(","):
            service = entry.split(":", 1)[0].strip()
            if not service:
                continue
            target = by_service.get((project, service))
            if target:
                add(c.id, target, 0.5, "depends_on")
            else:
                # Kommt vor: einmalige Migrations-Container, die laengst weg sind.
                log.debug("depends_on '%s' in Projekt '%s' nicht aufloesbar", service, project)

    # -- 2. Gemeinsame benutzerdefinierte Netze -----------------------------
    members: dict[str, list[ContainerInfo]] = defaultdict(list)
    for c in running:
        for net in c.networks:
            if net not in ignored:
                members[net].append(c)

    for net, group in members.items():
        if len(group) < 2:
            continue
        hub = _pick_hub(net, group, links)
        for c in group:
            if c.id == hub:
                continue
            # Nur ergaenzen, was nicht schon ueber depends_on verbunden ist -
            # sonst haengen an einem Fuenfer-Netz zehn Kanten statt vier.
            if (c.id, hub) in links or (hub, c.id) in links:
                continue
            add(c.id, hub, 0.25, f"netz:{net}")

    return list(links.values())


def _pick_hub(net: str, group: list[ContainerInfo], links: dict) -> str:
    """Sternmittelpunkt eines Netzes: der Dienst, von dem die anderen abhaengen.

    Eine Vollvermaschung waere formal richtiger, aber unlesbar - fuenf Container
    ergaeben zehn Kanten. Der Stern zeigt dieselbe Zugehoerigkeit und laesst
    erkennen, wer die Anwendung ist und wer Datenbank.
    """
    outgoing: dict[str, int] = defaultdict(int)
    ids = {c.id for c in group}
    for (src, dst) in links:
        if src in ids and dst in ids:
            outgoing[src] += 1
    if outgoing:
        return max(outgoing, key=lambda k: outgoing[k])

    # Kein depends_on vorhanden: der Dienst, der wie das Projekt heisst.
    project = net.split("_")[0]
    for c in group:
        if c.labels.get(L_SERVICE, "").lower() == project.lower():
            return c.id
    for c in group:
        if project.lower() in c.name.lower():
            return c.id
    return group[0].id
