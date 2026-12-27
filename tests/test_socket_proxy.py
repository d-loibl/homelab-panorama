"""The socket-proxy allowlist in the compose files must match exactly what
the container stats collector calls - nothing more."""

import asyncio
import re
from pathlib import Path

import httpx
import pytest
import yaml

from app.collectors.containerstats import ContainerStatsCollector

ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILES = [ROOT / "docker-compose.live.yml", ROOT / "deploy" / "stack.yml"]
CID = "0123456789abcdef" * 4


def _proxy(path: Path) -> dict:
    return yaml.safe_load(path.read_text())["services"]["socket-proxy"]


def _allow_get(path: Path) -> re.Pattern:
    cmd = _proxy(path)["command"]
    rules = [c.split("=", 1)[1] for c in cmd if c.startswith("-allowGET=")]
    assert len(rules) == 1
    # socket-proxy anchors every rule with ^...$ itself.
    return re.compile("^" + rules[0] + "$")


@pytest.mark.parametrize("compose", COMPOSE_FILES, ids=lambda p: p.name)
def test_proxy_is_hardened(compose):
    proxy = _proxy(compose)
    cmd = proxy["command"]
    assert proxy["image"].startswith("wollomatic/socket-proxy:")
    assert "@sha256:" in proxy["image"]
    assert "-allowfrom=homelab-panorama" in cmd
    assert not [c for c in cmd if c.startswith(("-allowPOST", "-allowPUT", "-allowDELETE",
                                                "-allowHEAD", "-allowPATCH"))]
    assert proxy["read_only"] is True
    assert proxy["cap_drop"] == ["ALL"]
    assert "/var/run/docker.sock:/var/run/docker.sock:ro" in proxy["volumes"]
    assert "ports" not in proxy
    networks = yaml.safe_load(compose.read_text())["networks"]
    assert networks["socket-proxy"]["internal"] is True


@pytest.mark.parametrize("compose", COMPOSE_FILES, ids=lambda p: p.name)
@pytest.mark.parametrize(
    "path",
    ["/_ping", "/version", "/containers/json", "/v1.47/containers/json",
     f"/containers/{CID}/stats", f"/v1.43/containers/{CID}/stats"],
)
def test_allowed_paths(compose, path):
    assert _allow_get(compose).match(path)


@pytest.mark.parametrize("compose", COMPOSE_FILES, ids=lambda p: p.name)
@pytest.mark.parametrize(
    "path",
    [f"/containers/{CID}/json", f"/v1.47/containers/{CID}/json", f"/containers/{CID}/logs",
     f"/containers/{CID}/archive", f"/containers/{CID}/top", "/containers/panorama/json",
     "/containers/../stats", "/info", "/images/json", "/events", "/version/x",
     "/containers/json/x", f"/containers/{CID}/stats/x", "/v1.47/_ping/x"],
)
def test_blocked_paths(compose, path):
    assert not _allow_get(compose).match(path)


def test_collector_only_uses_allowed_endpoints():
    pattern = _allow_get(COMPOSE_FILES[0])
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if not pattern.match(request.url.path) or request.method != "GET":
            return httpx.Response(403, text="forbidden")
        if request.url.path == "/version":
            return httpx.Response(200, json={"ApiVersion": "1.47"})
        if request.url.path == "/containers/json":
            return httpx.Response(200, json=[{"Id": CID, "Names": ["/web"]}])
        return httpx.Response(200, json={
            "cpu_stats": {"cpu_usage": {"total_usage": 10}, "system_cpu_usage": 100,
                          "online_cpus": 2},
            "memory_stats": {"usage": 1000, "limit": 4000},
        })

    async def run():
        collector = ContainerStatsCollector("tcp://socket-proxy:2375")
        collector._client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="http://socket-proxy:2375")
        assert await collector.ping()
        stats = await collector.stats()
        await collector.aclose()
        return stats

    stats = asyncio.run(run())
    assert stats["web"].mem_bytes == 1000
    assert seen and all(m == "GET" and pattern.match(p) for m, p in seen)
