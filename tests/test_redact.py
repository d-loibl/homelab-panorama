"""No credentials in anything an unauthenticated client can read."""

import asyncio
import logging

import httpx
import pytest

from app import main
from app.collectors.dockerstats import DockerStatsCollector
from app.collectors.fritzbox import FritzBoxClient
from app.collectors.unraid import UnraidClient
from app.models import UnraidSnapshot
from app.redact import public_error, public_url
from app.scene import build_scene

KEY = "dummy-key-123"


async def _serve_empty_json(reader, writer):
    await reader.read(4096)
    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
    await writer.drain()
    writer.close()


def _fetch_with_key(key: str) -> UnraidSnapshot:
    """Real transport: h11 validates headers, a mock transport would not."""
    async def run():
        server = await asyncio.start_server(_serve_empty_json, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        client = UnraidClient(f"http://127.0.0.1:{port}/graphql", key)
        try:
            return await client.fetch()
        finally:
            await client.aclose()
            server.close()

    return asyncio.run(run())


@pytest.mark.parametrize("key", [f"{KEY}\n", f" {KEY}", f"{KEY}\r\n", f"{KEY} "])
def test_api_key_is_trimmed(key):
    client = UnraidClient("http://tower.local/graphql", key)
    assert client._client.headers["x-api-key"] == KEY
    asyncio.run(client.aclose())


def test_invalid_api_key_never_reaches_clients_or_log(caplog):
    caplog.set_level(logging.DEBUG)
    snap = _fetch_with_key(f"{KEY}\nrest")  # not fixable by trimming
    assert not snap.ok and snap.error
    state = build_scene(snap, [], {}, "live").model_dump_json()
    assert KEY not in snap.error and KEY not in state and KEY not in caplog.text


def test_docker_and_router_errors_hide_details():
    def fail(request):
        raise httpx.ConnectError(f"failed {KEY}")

    async def run():
        docker = DockerStatsCollector("tcp://docker-proxy:2375")
        docker._client = httpx.AsyncClient(
            transport=httpx.MockTransport(fail), base_url="http://docker")
        router = FritzBoxClient("http://router.lan")
        router._client = httpx.AsyncClient(transport=httpx.MockTransport(fail))
        await docker.ping()
        errors = [docker.error]
        await docker.stats()
        errors += [docker.error, (await router.fetch()).error]
        await docker.aclose()
        await router.aclose()
        return errors

    for error in asyncio.run(run()):
        assert error and KEY not in error


def test_failed_health_check_is_logged_once_without_the_url(monkeypatch, caplog):
    hub = main.hub
    monkeypatch.setattr(hub, "demo", False)
    node = {"name": "box", "healthcheck_url": f"http://user:{KEY}@box.lan/?token={KEY}"}

    def fail(request):
        raise httpx.ConnectError(f"{request.url}")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as http:
            monkeypatch.setattr(hub, "_http", http)
            for _ in range(3):
                await hub._check_external(node)

    asyncio.run(run())
    assert node["_online"] is False and KEY not in node["_state"]
    assert caplog.text.count("Healthcheck 'box' (http://box.lan)") == 1
    assert KEY not in caplog.text


def test_public_error_keeps_the_useful_category():
    def status(code):
        request = httpx.Request("GET", f"http://x/?token={KEY}")
        return httpx.HTTPStatusError(KEY, request=request, response=httpx.Response(code))

    assert public_error(status(503)) == "HTTP 503"
    assert public_error(status(401)) == public_error(PermissionError(KEY))
    kinds = [PermissionError(KEY), httpx.ReadTimeout(KEY), httpx.ConnectError(KEY),
             httpx.LocalProtocolError(KEY), ValueError(KEY)]
    texts = [public_error(exc) for exc in kinds]
    assert len(set(texts)) == len(kinds) and not any(KEY in text for text in texts)


@pytest.mark.parametrize(("url", "shown"), [
    ("http://gpu-box.local:11434/api/tags", "http://gpu-box.local:11434"),
    ("https://user:secret@box.lan/health?token=secret#secret", "https://box.lan"),
    ("https://hooks.example/secret", "https://hooks.example"),
    ("http://[fd00::1]:8080/", "http://[fd00::1]:8080"),
    ("http://user:12/secret@box.lan/", ""),
    ("http://secret:pass/word@box.lan/", ""),
    ("box.lan:80/secret", ""),
    ("http://[broken", ""),
    ("", ""),
    (None, ""),
])
def test_public_url_drops_everything_that_can_carry_a_secret(url, shown):
    assert public_url(url) == shown
    external = [{"name": "box", "healthcheck_url": url}]
    state = build_scene(UnraidSnapshot(ok=True), external, {}, "live")
    node = next(n for n in state.nodes if n.kind == "external")
    assert node.status == shown and "secret" not in state.model_dump_json()


def test_requested_urls_are_not_logged():
    assert main.app
    assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)


@pytest.mark.parametrize("path", ["@evil.example/x", ".evil.example/x", "http://evil.example/x"])
def test_router_cannot_redirect_the_device_list(path):
    hosts = []

    def router(request):
        hosts.append(request.url.host)
        return httpx.Response(200, text=(
            f"<r><NewX_AVM-DE_HostListPath>{path}</NewX_AVM-DE_HostListPath></r>"))

    async def run():
        client = FritzBoxClient("http://router.lan", password="x")
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(router))
        snap = await client.fetch()
        await client.aclose()
        return snap

    snap = asyncio.run(run())
    assert snap.ok and not snap.clients_available
    assert set(hosts) == {"router.lan"}
