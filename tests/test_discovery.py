"""Adress-Erkennung: Host-Header, Kandidaten, Probes und der auto-Modus."""

from __future__ import annotations

import asyncio
import socket

import httpx

from app import config
from app.discovery import hint_ip, host_candidates, probe_host, probe_router, router_candidate

# -- Hinweis aus dem Host-Header --------------------------------------------


def test_hint_ip_from_host_header_with_port():
    assert hint_ip("192.168.178.2:8801") == "192.168.178.2"


def test_hint_ip_resolves_local_hostname(monkeypatch):
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda host, *a, **kw: [(socket.AF_INET, None, None, None, ("192.168.1.10", 0))],
    )
    assert hint_ip("tower.lan") == "192.168.1.10"


def test_hint_ip_ignores_loopback_public_and_garbage():
    for value in (None, "", "localhost:8800", "127.0.0.1:8800", "8.8.8.8:8800",
                  "[::1]:8800", "2001:db8::1", "nonsense.invalid"):
        assert hint_ip(value) is None, value


# -- Kandidaten --------------------------------------------------------------


def test_host_candidates_order_prefers_unraid_ports():
    urls = [u for u, _ in host_candidates("192.168.178.2")]
    assert urls[0] == "http://192.168.178.2:5000/graphql"
    assert urls[1] == "https://192.168.178.2:5001/graphql"
    assert urls[2] == "https://192.168.178.2/graphql"
    assert urls[3] == "http://192.168.178.2/graphql"
    # 5000 laeuft bei Unraid im Klartext, HTTPS ist selbstsigniert.
    assert dict(host_candidates("192.168.178.2"))["http://192.168.178.2:5000/graphql"] is True
    assert dict(host_candidates("192.168.178.2"))["https://192.168.178.2:5001/graphql"] is False


def test_router_candidate_is_dot_one_in_same_subnet():
    assert router_candidate("192.168.178.2") == "http://192.168.178.1:49000"
    assert router_candidate("10.1.2.3") == "http://10.1.2.1:49000"


def test_router_candidate_never_guesses_when_host_is_dot_one():
    assert router_candidate("192.168.178.1") is None
    assert router_candidate("2001:db8::1") is None


# -- Probes ------------------------------------------------------------------


def _mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_probe_host_finds_unraid_on_port_5000():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.port == 5000:
            return httpx.Response(200, json={"errors": [{"message": "Invalid CSRF token"}]})
        raise httpx.ConnectError("nope", request=request)

    async def run():
        async with _mock_client(handler) as client:
            return await probe_host("192.168.178.2", client=client)

    assert asyncio.run(run()) == ("http://192.168.178.2:5000/graphql", True)


def test_probe_host_accepts_auth_error_as_graphql():
    # Ohne Key antwortet die API mit 401/403 - das ist trotzdem die API.
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.scheme == "https" and request.url.port == 5001:
            return httpx.Response(403, text="Forbidden")
        raise httpx.ConnectError("nope", request=request)

    async def run():
        async with _mock_client(handler) as client:
            return await probe_host("192.168.178.2", client=client)

    assert asyncio.run(run()) == ("https://192.168.178.2:5001/graphql", False)


def test_probe_host_rejects_html_landing_pages():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>nginx</html>",
                              headers={"content-type": "text/html"})

    async def run():
        async with _mock_client(handler) as client:
            return await probe_host("192.168.178.2", client=client)

    assert asyncio.run(run()) is None


def test_probe_router_requires_tr064_descriptor():
    def ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<?xml version='1.0'?>\n<root xmlns='urn:dslforum-org:device-1-0'>")

    async def html(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>login</html>")

    async def run(handler):
        async with _mock_client(handler) as client:
            return await probe_router("192.168.178.2", client=client)

    assert asyncio.run(run(ok)) == "http://192.168.178.1:49000"
    assert asyncio.run(run(html)) is None


# -- Konfiguration: auto-Modus und Auto-Erkennung ---------------------------


def _settings(monkeypatch, **env):
    for key, value in env.items():
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    config.get_settings.cache_clear()
    cfg = config.get_settings()
    config.get_settings.cache_clear()
    return cfg


def test_auto_mode_without_key_is_demo(monkeypatch):
    s = _settings(monkeypatch, PANORAMA_MODE=None, HOST_API_KEY=None)
    assert s.auto_mode and s.demo and s.mode == "demo"


def test_auto_mode_with_key_is_live(monkeypatch):
    s = _settings(monkeypatch, PANORAMA_MODE="auto", HOST_API_KEY="  1234  ")
    assert not s.demo and s.mode == "live"


def test_explicit_demo_stays_demo_even_with_key(monkeypatch):
    s = _settings(monkeypatch, PANORAMA_MODE="demo", HOST_API_KEY="1234")
    assert s.demo and not s.auto_mode


def test_empty_urls_mean_auto_detection(monkeypatch):
    s = _settings(monkeypatch, HOST_URL="", ROUTER_URL="", ROUTER_ENABLED="true")
    assert s.detect_host and s.detect_router
    s = _settings(monkeypatch, HOST_URL="auto", ROUTER_URL="auto", ROUTER_ENABLED="true")
    assert s.detect_host and s.detect_router


def test_explicit_urls_disable_detection(monkeypatch):
    s = _settings(monkeypatch, HOST_URL="http://192.168.1.10:5000/graphql",
                  ROUTER_URL="http://192.168.1.1:49000")
    assert not s.detect_host and not s.detect_router


def test_disabled_router_is_never_probed(monkeypatch):
    s = _settings(monkeypatch, ROUTER_URL="", ROUTER_ENABLED="false")
    assert not s.detect_router


def test_defaults_are_one_click_ready():
    # Testreihenfolge-unabhaengig: Felder explizit setzen statt Env zu erben.
    s = config.Settings(_env_file=None, panorama_mode="auto", host_url="",
                        router_url="", host_api_key="", router_enabled=True)
    assert s.mode == "demo"          # ohne Key: Demo statt Fehler
    assert s.auto_mode
    assert s.detect_host and s.detect_router


# -- Hub: Erkennung verdrahtet ----------------------------------------------


def test_hub_switches_to_detected_host(monkeypatch):
    from app import hub as hub_module

    seen = {"routers": []}

    async def fake_probe_host(ip, **kw):
        seen["host_ip"] = ip
        return "http://192.168.178.2:5000/graphql", True

    async def fake_probe_router(ip, **kw):
        seen["routers"].append(ip)
        return "http://192.168.178.1:49000"

    monkeypatch.setenv("PANORAMA_MODE", "live")
    monkeypatch.setenv("HOST_URL", "")
    monkeypatch.setenv("ROUTER_URL", "")
    monkeypatch.setenv("HOST_API_KEY", "key")
    monkeypatch.setenv("DOCKER_STATS_ENABLED", "false")
    config.get_settings.cache_clear()
    config.get_config.cache_clear()
    config.get_external_nodes.cache_clear()
    monkeypatch.setattr(hub_module, "probe_host", fake_probe_host)
    monkeypatch.setattr(hub_module, "probe_router", fake_probe_router)
    try:
        h = hub_module.PanoramaHub()
        assert h.collector is None and h.host_url is None
        assert h.router_client is None

        async def run():
            await h._detect("192.168.178.2")

        asyncio.run(run())
        assert seen["host_ip"] == "192.168.178.2"
        assert h.host_url == "http://192.168.178.2:5000/graphql"
        assert h.collector is not None and h.collector.url == h.host_url
        assert h.router_client is not None
        assert seen["routers"] == ["192.168.178.2"]
    finally:
        config.get_settings.cache_clear()
        config.get_config.cache_clear()
        config.get_external_nodes.cache_clear()

