"""Unraid GraphQL-Client.

Besonderheit: die Query wird zur Laufzeit aus dem tatsaechlichen Schema gebaut
(GraphQL-Introspection). Unraid benennt Felder zwischen Releases gerne um; so
faellt hoechstens ein einzelnes Feld weg statt die ganze Abfrage zu brechen.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any

import httpx

from app.models import ContainerInfo, HostInfo, UnraidSnapshot, VmInfo
from app.redact import log_error, public_error

log = logging.getLogger(__name__)

# Felder, die pro Poll unnoetig Bytes kosten und fuer die Szene nichts bringen.
# NICHT hier hinein: labels und networkSettings - sie sind die einzige Quelle
# fuer Dienstkanten (app/topology.py).
# sizeLog liest Dateigroessen, tailscaleStatus laeuft per `docker exec`.
CONTAINER_BLOCKLIST = {
    "mounts", "hostConfig", "command", "sizeRootFs", "sizeRw", "imageId",
    "sizeLog", "tailscaleStatus",
}

# Bis zu diesem Abstand werden Bloecke erneut geprueft, deren Probe an einem
# Netzwerkfehler scheiterte (Start: RETRY_MIN_SECONDS, dann verdoppelt).
RETRY_MIN_SECONDS = 15.0
RETRY_MAX_SECONDS = 300.0
# Aus `info` nur diese Zweige holen - der Rest (Displays, Devices, Versionen)
# ist statisch und interessiert Orbit nicht.
INFO_SUBFIELDS = {"cpu", "memory", "os", "system", "versions"}
# NICHT `temperature`: vor Unraid-API 4.37.6 weckt das bei jedem Poll alle
# schlafenden Festplatten (unraid/api#2017). Dasselbe gilt fuer die Abfrage
# `disks` auf oberster Ebene (#2018). `array { disks }` ist unkritisch, das
# kommt aus dem Zwischenspeicher von emhttpd.
METRICS_SUBFIELDS = {"cpu", "memory"}

# Fallback, wenn die Box keine Introspection erlaubt (Unraid 7.3 tut das nicht).
# Jeder Block wird einzeln geprueft, damit ein unbekanntes Feld nur diesen einen
# Block kostet und nicht die ganze Abfrage ungueltig macht. Pro Block mehrere
# Varianten - die erste, die durchgeht, gewinnt.
FALLBACK_BLOCKS: dict[str, list[str]] = {
    "docker": [
        # networkSettings und labels sind die einzige Quelle fuer echte
        # Beziehungen zwischen Diensten - ohne sie gibt es nur Sternkanten
        # zum Host. ports fuellt das Detailpanel.
        "docker { containers { id names image state status autoStart created "
        "networkSettings labels ports { privatePort publicPort type } } }",
        "docker { containers { id names image state status autoStart created "
        "networkSettings labels } }",
        "docker { containers { id names image state status autoStart created } }",
        "docker { containers { id names image state status } }",
    ],
    "vms": [
        "vms { domain { uuid name state } }",
        "vms { domain { name state } }",
    ],
    "array": [
        "array { state disks { name status temp } }",
        "array { state }",
    ],
    "info": [
        "info { os { hostname uptime } memory { total free used } }",
        # Unraid 7.3: info.memory gibt es nicht mehr (RAM kommt aus metrics),
        # uptime aber schon - ohne diese Variante fiel sie komplett weg.
        "info { os { hostname uptime } }",
        "info { os { hostname } }",
    ],
    "metrics": [
        "metrics { cpu { percentTotal } memory { total used free percentTotal } }",
        "metrics { cpu { percentTotal } }",
    ],
}

INTROSPECTION_QUERY = """
query Introspect {
  __schema {
    queryType { name }
    types {
      name
      kind
      fields(includeDeprecated: false) {
        name
        args { name type { kind } }
        type { kind name ofType { kind name ofType { kind name ofType { kind name } } } }
      }
    }
  }
}
"""


class GraphQLError(RuntimeError):
    """Der Server hat die Anfrage verstanden, aber die Query abgelehnt
    (unbekanntes Feld, Validierung, fehlende Berechtigung) - eine Aussage
    ueber das Schema, kein Verbindungsproblem."""


def _is_transient(exc: BaseException) -> bool:
    """Netzwerk-/Transportfehler, die beim naechsten Versuch weg sein koennen."""
    if isinstance(exc, httpx.TransportError):  # Timeout, Connection refused, DNS ...
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return code >= 500 or code in (408, 429)
    return False


def _unwrap(type_ref: dict[str, Any] | None) -> tuple[str | None, str | None]:
    """NON_NULL/LIST abschaelen -> (kind, name) des Basistyps."""
    while type_ref and type_ref.get("kind") in ("NON_NULL", "LIST"):
        type_ref = type_ref.get("ofType")
    if not type_ref:
        return None, None
    return type_ref.get("kind"), type_ref.get("name")


class SchemaMap:
    """Nachschlagewerk ueber das eingelesene Schema."""

    def __init__(self, types: list[dict[str, Any]], query_type: str):
        self.types = {t["name"]: t for t in types if t.get("name")}
        self.query_type = query_type

    def fields(self, type_name: str) -> dict[str, dict[str, Any]]:
        t = self.types.get(type_name) or {}
        return {f["name"]: f for f in (t.get("fields") or [])}

    def field_type(self, type_name: str, field_name: str) -> tuple[str | None, str | None]:
        f = self.fields(type_name).get(field_name)
        return _unwrap(f.get("type")) if f else (None, None)

    def build_selection(
        self,
        type_name: str,
        depth: int = 1,
        block: set[str] | None = None,
        only: set[str] | None = None,
        _seen: frozenset[str] = frozenset(),
    ) -> str:
        """Alle skalaren Felder eines Typs auswaehlen, Objekte bis `depth` tief.

        Felder mit Pflicht-Argumenten werden uebersprungen (die koennten wir
        ohne Kenntnis der Semantik nicht sinnvoll befuellen).
        """
        block = block or set()
        if type_name in _seen:
            return ""
        parts: list[str] = []
        for name, field in self.fields(type_name).items():
            if name in block or name.startswith("__"):
                continue
            if only is not None and name not in only:
                continue
            if any(a.get("type", {}).get("kind") == "NON_NULL" for a in field.get("args") or []):
                continue
            kind, sub_name = _unwrap(field.get("type"))
            if kind in ("SCALAR", "ENUM"):
                parts.append(name)
            elif kind in ("OBJECT", "INTERFACE") and depth > 0 and sub_name:
                inner = self.build_selection(
                    sub_name, depth - 1, block=block, _seen=_seen | {type_name}
                )
                if inner:
                    parts.append(f"{name} {{ {inner} }}")
        return " ".join(parts)


class UnraidClient:
    def __init__(self, url: str, api_key: str, verify_tls: bool = True, timeout: float = 10.0):
        self.url = url
        # Ein Zeilenumbruch vom Kopieren macht den Header ungueltig.
        api_key = api_key.strip()
        self.api_key = api_key
        self._client = httpx.AsyncClient(
            verify=verify_tls,
            timeout=timeout,
            headers={
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "Origin": url.rsplit("/graphql", 1)[0],
            },
        )
        self.schema: SchemaMap | None = None
        self._query: str | None = None
        self._container_path: tuple[str, str] | None = None  # (rootfeld, listenfeld)
        self._vm_path: tuple[str, str] | None = None
        # Fallback-Pfad: pro Block die Variante, die funktioniert.
        self._blocks: dict[str, str] = {}
        self._unsupported: set[str] = set()
        # Bloecke, deren Probe am Netz scheiterte -> spaeter erneut pruefen.
        self._pending: set[str] = set()
        self._retry_delay = RETRY_MIN_SECONDS
        self._retry_at = 0.0

    async def aclose(self) -> None:
        await self._client.aclose()

    async def execute(self, query: str, variables: dict | None = None) -> dict[str, Any]:
        resp = await self._client.post(
            self.url, json={"query": query, "variables": variables or {}}
        )
        if resp.status_code == 401:
            raise PermissionError(
                "Unraid antwortet 401 - API-Key fehlt, ist falsch oder hat zu wenig Rechte."
            )
        try:
            payload = resp.json()
        except ValueError:
            payload = None
        # Validierungsfehler kommen je nach Server mit 200 oder 400 - beides
        # ist eine Antwort zum Schema, kein Netzwerkproblem.
        if isinstance(payload, dict) and payload.get("errors") and resp.status_code < 500:
            msgs = "; ".join(str(e.get("message", "?")) for e in payload["errors"])
            # Teilergebnisse sind bei GraphQL normal - nur ohne data ist es fatal.
            if payload.get("data") is None:
                raise GraphQLError(f"GraphQL-Fehler: {msgs}")
            log.warning("GraphQL-Teilfehler: %s", msgs)
        resp.raise_for_status()
        if not isinstance(payload, dict):
            raise GraphQLError(f"Keine GraphQL-Antwort von {self.url}")
        return payload.get("data") or {}

    # -- Schema-Erkennung ----------------------------------------------------

    async def discover(self) -> SchemaMap | None:
        """Query aufbauen - bevorzugt aus dem echten Schema, sonst per Probe."""
        try:
            data = await self.execute(INTROSPECTION_QUERY)
            schema = data["__schema"]
            self.schema = SchemaMap(schema["types"], schema["queryType"]["name"])
            self._query = self._build_query(self.schema)
            log.info("Unraid-Schema gelesen (%d Typen)", len(self.schema.types))
            log.debug("Aufgebaute Query:\n%s", self._query)
            return self.schema
        except PermissionError:
            raise
        except Exception as exc:  # noqa: BLE001
            if _is_transient(exc):
                # Unraid (noch) nicht erreichbar - das sagt nichts ueber das
                # Schema. fetch() meldet den Fehler, der naechste Poll
                # versucht die Erkennung erneut.
                raise
            log.info("Introspection nicht moeglich (%s) - taste Felder einzeln ab "
                     "(bei Unraid 7.x normal, kein Fehler).", exc)
            await self._discover_by_probing()
            return None

    async def _probe_block(self, name: str) -> str | None:
        """Erste funktionierende Variante eines Blocks, None wenn keine passt.

        Netzwerkfehler werden durchgereicht - sie sagen nichts darueber, ob
        die Unraid-Version den Block kennt.
        """
        for variant in FALLBACK_BLOCKS[name]:
            try:
                await self.execute("query Probe { " + variant + " }")
            except PermissionError:
                raise
            except Exception as exc:  # noqa: BLE001
                if _is_transient(exc):
                    raise
                continue
            return variant
        return None

    async def _probe_into_state(self, name: str) -> None:
        """Einen Block pruefen und das Ergebnis in _blocks/_pending/_unsupported
        einsortieren."""
        try:
            variant = await self._probe_block(name)
        except PermissionError:
            raise
        except (httpx.ConnectError, httpx.ConnectTimeout):
            # Host gar nicht erreichbar -> die anderen Bloecke auch nicht.
            # Abbrechen statt jeden Block in denselben Timeout laufen zu lassen.
            raise
        except Exception as exc:  # noqa: BLE001 - nur transiente kommen hier an
            self._pending.add(name)
            log.warning("Unraid-Block '%s' nicht pruefbar (Netzwerkfehler: %s) - "
                        "neuer Versuch spaeter.", name, exc)
            return
        self._pending.discard(name)
        if variant is None:
            if name not in self._unsupported:
                log.warning("Unraid-Block '%s' wird nicht unterstuetzt.", name)
            self._unsupported.add(name)
            self._blocks.pop(name, None)
        else:
            self._unsupported.discard(name)
            self._blocks[name] = variant

    async def _discover_by_probing(self) -> None:
        """Jeden Block ausprobieren und die zusammensetzen, die gehen.

        Kostet beim Start ein paar Requests, dafuer laeuft der Poll danach mit
        genau den Feldern, die diese Unraid-Version kennt. Bloecke, deren Probe
        an einem Netzwerkfehler scheitert, gelten nicht als "nicht
        unterstuetzt", sondern werden mit Backoff erneut geprueft
        (siehe _retry_pending).
        """
        self._blocks = {}
        self._pending = set()
        for name in FALLBACK_BLOCKS:
            await self._probe_into_state(name)  # ConnectError -> naechster Poll

        if not self._blocks:
            if self._pending:
                # Alles am Netz gescheitert: _query bleibt None, der naechste
                # Poll startet die Erkennung komplett neu.
                raise ConnectionError(
                    "Unraid nicht erreichbar - Schema-Erkennung wird wiederholt.")
            raise RuntimeError("Kein einziger Unraid-Abfrageblock funktioniert.")
        self._retry_delay = RETRY_MIN_SECONDS
        self._retry_at = time.monotonic() + self._retry_delay
        self._assemble_fallback_query()

    async def _retry_pending(self) -> None:
        """Bloecke, deren Probe am Netz scheiterte, erneut pruefen."""
        try:
            for name in [n for n in FALLBACK_BLOCKS if n in self._pending]:
                await self._probe_into_state(name)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            log.warning("Unraid nicht erreichbar, Bloecke spaeter erneut pruefen: %s", exc)
        if self._pending:
            self._retry_delay = min(self._retry_delay * 2, RETRY_MAX_SECONDS)
        else:
            self._retry_delay = RETRY_MIN_SECONDS
        self._retry_at = time.monotonic() + self._retry_delay
        self._assemble_fallback_query()

    def _assemble_fallback_query(self) -> None:
        working = [self._blocks[n] for n in FALLBACK_BLOCKS if n in self._blocks]
        self._container_path = ("docker", "containers") if "docker" in self._blocks else None
        self._vm_path = ("vms", "domain") if "vms" in self._blocks else None
        self._query = "query OrbitState { " + " ".join(working) + " }"
        log.info("Unraid-Query aus %d Bloecken zusammengesetzt%s.", len(working),
                 f" (spaeter erneut: {', '.join(sorted(self._pending))})"
                 if self._pending else "")
        log.debug("Query:\n%s", self._query)

    def _find_list(
        self, schema: SchemaMap, roots: tuple[str, ...], lists: tuple[str, ...]
    ) -> tuple[str, str, str] | None:
        """Sucht z.B. `docker { containers { ... } }` -> (root, liste, typname).

        Unraid hat die Pfade zwischen Versionen mehrfach umbenannt, deshalb
        probieren wir mehrere Kandidaten statt einen fest zu verdrahten.
        """
        root_fields = schema.fields(schema.query_type)
        for root in roots:
            if root not in root_fields:
                continue
            kind, type_name = schema.field_type(schema.query_type, root)
            if kind in ("SCALAR", "ENUM") or not type_name:
                continue
            for list_field in lists:
                sub_kind, sub_type = schema.field_type(type_name, list_field)
                if sub_kind == "OBJECT" and sub_type:
                    return root, list_field, sub_type
        return None

    def _find_container_path(self, schema: SchemaMap) -> tuple[str, str, str] | None:
        return self._find_list(
            schema, ("docker", "dockers", "containers"), ("containers", "container", "list")
        )

    def _find_vm_path(self, schema: SchemaMap) -> tuple[str, str, str] | None:
        return self._find_list(
            schema, ("vms", "vm", "virtualMachines"), ("domain", "domains", "list")
        )

    def _build_query(self, schema: SchemaMap) -> str:
        blocks: list[str] = []

        path = self._find_container_path(schema)
        if path:
            root, list_field, ctype = path
            self._container_path = (root, list_field)
            sel = schema.build_selection(ctype, depth=1, block=CONTAINER_BLOCKLIST)
            blocks.append(f"{root} {{ {list_field} {{ {sel} }} }}")
        else:
            log.error("Kein Docker-Container-Feld im Unraid-Schema gefunden.")

        vm_path = self._find_vm_path(schema)
        if vm_path:
            root, list_field, vtype = vm_path
            self._vm_path = (root, list_field)
            sel = schema.build_selection(vtype, depth=0)
            blocks.append(f"{root} {{ {list_field} {{ {sel} }} }}")
        else:
            log.info("Keine VMs im Unraid-Schema gefunden - Abschnitt wird uebersprungen.")

        root_fields = schema.fields(schema.query_type)
        for root, depth, only in (
            ("metrics", 2, METRICS_SUBFIELDS),
            ("info", 2, INFO_SUBFIELDS),
            ("array", 1, None),
        ):
            if root not in root_fields:
                continue
            kind, type_name = schema.field_type(schema.query_type, root)
            if kind not in ("OBJECT", "INTERFACE") or not type_name:
                continue
            sel = schema.build_selection(type_name, depth=depth, only=only)
            if sel:
                blocks.append(f"{root} {{ {sel} }}")

        return "query OrbitState { " + " ".join(blocks) + " }"

    # -- Abruf ---------------------------------------------------------------

    async def fetch(self) -> UnraidSnapshot:
        try:
            if self._query is None:
                await self.discover()
            elif self._pending and time.monotonic() >= self._retry_at:
                await self._retry_pending()
            data = await self.execute(self._query or "")
            return self._to_snapshot(data)
        except Exception as exc:  # noqa: BLE001 - Collector darf nie sterben
            log.warning("Unraid-Abruf fehlgeschlagen: %s", log_error(exc))
            return UnraidSnapshot(ok=False, error=public_error(exc))

    def _to_snapshot(self, data: dict[str, Any]) -> UnraidSnapshot:
        raw_containers: list[dict] = []
        if self._container_path:
            root, list_field = self._container_path
            raw_containers = (data.get(root) or {}).get(list_field) or []
        raw_vms: list[dict] = []
        if self._vm_path:
            root, list_field = self._vm_path
            raw_vms = (data.get(root) or {}).get(list_field) or []
        return UnraidSnapshot(
            host=_map_host(data),
            containers=[_map_container(c) for c in raw_containers],
            vms=[_map_vm(v) for v in raw_vms],
        )


# -- Mapping roher API-Dicts auf unsere Modelle ------------------------------


def _pick(d: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        v = d.get(k)
        if v not in (None, "", []):
            return v
    return None


def _as_float(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _as_dt(v: Any) -> datetime | None:
    if v is None:
        return None
    try:
        if isinstance(v, (int, float)):  # Unix-Timestamp (s oder ms)
            return datetime.fromtimestamp(v / 1000 if v > 1e11 else v)
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (ValueError, OSError):
        return None


def _map_container(raw: dict[str, Any]) -> ContainerInfo:
    names = _pick(raw, "names", "name") or []
    if isinstance(names, str):
        names = [names]
    name = (names[0] if names else raw.get("id", "?")).lstrip("/")

    ports = []
    for p in raw.get("ports") or []:
        if isinstance(p, dict):
            pub, priv = p.get("publicPort"), p.get("privatePort")
            ports.append(f"{pub}->{priv}/{p.get('type', 'tcp')}" if pub else f"{priv}")
        else:
            ports.append(str(p))

    return ContainerInfo(
        id=str(raw.get("id") or name),
        name=name,
        image=str(_pick(raw, "image", "imageName") or ""),
        state=str(_pick(raw, "state", "status") or "unknown"),
        status=str(raw.get("status") or ""),
        autostart=raw.get("autoStart"),
        created=_as_dt(_pick(raw, "created", "createdAt")),
        cpu_percent=_as_float(_pick(raw, "cpuPercent", "cpuUsage", "cpu")),
        mem_percent=_as_float(_pick(raw, "memPercent", "memoryPercent", "memUsagePercent")),
        mem_bytes=_int_or_none(_pick(raw, "memoryUsage", "memUsage", "memoryBytes")),
        ports=ports,
        networks=sorted(((raw.get("networkSettings") or {}).get("Networks") or {}).keys()),
        labels=raw.get("labels") or {},
    )


def _map_vm(raw: dict[str, Any]) -> VmInfo:
    name = str(_pick(raw, "name", "id", "uuid") or "vm")
    return VmInfo(
        id=str(_pick(raw, "uuid", "id", "name") or name),
        name=name,
        state=str(_pick(raw, "state", "status") or "unknown"),
        template=str(raw.get("template") or ""),
    )


def _int_or_none(v: Any) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _deep_get(data: dict[str, Any], *path: str) -> Any:
    cur: Any = data
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _map_host(data: dict[str, Any]) -> HostInfo:
    metrics = data.get("metrics") or {}
    info = data.get("info") or {}
    array = data.get("array") or {}

    cpu = _as_float(
        _deep_get(metrics, "cpu", "percentTotal")
        or _deep_get(metrics, "cpu", "percent")
        or _deep_get(info, "cpu", "percent")
    )
    mem_pct = _as_float(
        _deep_get(metrics, "memory", "percentTotal")
        or _deep_get(metrics, "memory", "percent")
    )
    mem_total = _int_or_none(
        _deep_get(metrics, "memory", "total") or _deep_get(info, "memory", "total")
    )
    mem_used = _int_or_none(_deep_get(metrics, "memory", "used"))
    if mem_pct is None and mem_total and mem_used:
        mem_pct = round(mem_used / mem_total * 100, 1)

    disks = array.get("disks") or []
    return HostInfo(
        name=str(_deep_get(info, "os", "hostname") or "unraid"),
        cpu_percent=cpu,
        mem_percent=mem_pct,
        mem_total_bytes=mem_total,
        uptime=_as_dt(_deep_get(info, "os", "uptime")),
        array_state=array.get("state"),
        disks_total=len(disks) or None,
        disks_healthy=sum(1 for d in disks if str(d.get("status", "")).upper().startswith("DISK_OK"))
        or None,
    )