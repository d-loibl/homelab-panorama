"""Host allowlist (DNS rebinding) and WebSocket Origin check (CSWSH)."""

import os

os.environ["PANORAMA_MODE"] = "demo"

import pytest  # noqa: E402
from fastapi import FastAPI, WebSocket  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from app.main import app  # noqa: E402
from app.security import HostGuard, HostGuardMiddleware, split_host  # noqa: E402

# --- HostGuard unit tests ----------------------------------------------------


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1", "127.0.0.1:8800", "localhost:8800", "10.0.0.5:8800",
        "[::1]:8800", "::1", "[fd00::5]", "tower", "tower:8800",
        "tower.local", "panorama.lan:8800", "panorama.home.arpa", "app.localhost",
        "panorama.internal",
    ],
)
def test_default_hosts_allowed(host):
    assert HostGuard().host_allowed(host)


@pytest.mark.parametrize(
    "host",
    ["evil.example", "evil.example:8800", "panorama.example.com", "router.box",
     "tower.local.evil.example", "localhost.evil.example", ""],
)
def test_foreign_hosts_rejected(host):
    assert not HostGuard().host_allowed(host)


def test_explicit_and_wildcard_hosts():
    guard = HostGuard("panorama.example.com, *.lab.example")
    assert guard.host_allowed("panorama.example.com:443")
    assert guard.host_allowed("PANORAMA.example.com")
    assert guard.host_allowed("a.lab.example")
    assert not guard.host_allowed("lab.example.evil.example")
    assert not guard.host_allowed("other.example.com")
    # Defaults stay active next to explicit entries.
    assert guard.host_allowed("10.0.0.5:8800")


def test_star_disables_checks():
    guard = HostGuard("*")
    assert guard.host_allowed("evil.example")
    assert guard.origin_allowed("https://evil.example", "10.0.0.5:8800")


def test_split_host():
    assert split_host("Example.com:8800") == ("example.com", 8800)
    assert split_host("[::1]:80") == ("::1", 80)
    assert split_host("fd00::1") == ("fd00::1", None)
    assert split_host("tower.local.") == ("tower.local", None)


@pytest.mark.parametrize(
    ("origin", "host"),
    [
        (None, "10.0.0.5:8800"),                          # non-browser client
        ("http://10.0.0.5:8800", "10.0.0.5:8800"),
        ("http://tower.local:8800", "tower.local:8800"),
        ("https://panorama.example.com", "panorama.example.com"),  # TLS at the proxy
        ("http://panorama.example.com", "panorama.example.com"),
        ("http://[::1]:8800", "[::1]:8800"),
    ],
)
def test_same_origin_allowed(origin, host):
    assert HostGuard().origin_allowed(origin, host)


@pytest.mark.parametrize(
    ("origin", "host"),
    [
        ("https://evil.example", "10.0.0.5:8800"),
        ("http://203.0.113.7", "10.0.0.5:8800"),          # foreign IP origin
        ("http://10.0.0.5:9000", "10.0.0.5:8800"),        # other port = other origin
        ("http://10.0.0.5:8080", "10.0.0.5"),
        ("null", "10.0.0.5:8800"),
        ("file://", "10.0.0.5:8800"),
    ],
)
def test_cross_origin_rejected(origin, host):
    assert not HostGuard().origin_allowed(origin, host)


def test_explicit_origin_for_rewriting_proxy():
    # A proxy that rewrites Host to the upstream name still works if the
    # public name is allowed explicitly.
    guard = HostGuard("panorama.example.com")
    assert guard.origin_allowed("https://panorama.example.com", "homelab-panorama:8800")
    assert not HostGuard().origin_allowed("https://panorama.example.com", "homelab-panorama:8800")


# --- End-to-end through the real app ----------------------------------------


def test_api_state_allows_ip_and_local_hosts():
    with TestClient(app) as client:
        for host in ("127.0.0.1:8800", "10.0.0.5:8800", "tower.local", "localhost"):
            resp = client.get("/api/state", headers={"host": host})
            assert resp.status_code == 200, host


def test_api_state_rejects_foreign_host():
    with TestClient(app) as client:
        resp = client.get("/api/state", headers={"host": "evil.example"})
        assert resp.status_code == 400
        assert client.get("/healthz", headers={"host": "evil.example:8800"}).status_code == 400
        assert client.get("/", headers={"host": "evil.example"}).status_code == 400


def test_websocket_same_origin_and_no_origin_accepted():
    with TestClient(app) as client:
        with client.websocket_connect(
            "/ws", headers={"host": "10.0.0.5:8800", "origin": "http://10.0.0.5:8800"}
        ) as ws:
            assert '"nodes"' in ws.receive_text()
        with client.websocket_connect("/ws") as ws:   # no Origin: curl/websocat
            assert '"nodes"' in ws.receive_text()


def test_websocket_foreign_origin_rejected():
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect(
                "/ws", headers={"host": "10.0.0.5:8800", "origin": "https://evil.example"}
            ):
                pass
        assert exc.value.code == 1008


def test_websocket_foreign_host_rejected():
    # DNS rebinding: Origin and Host agree, but the name is not ours.
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(
                "/ws", headers={"host": "evil.example", "origin": "http://evil.example"}
            ):
                pass


def test_middleware_with_explicit_allowlist():
    mini = FastAPI()

    @mini.get("/ping")
    async def ping():
        return {"ok": True}

    @mini.websocket("/ws")
    async def ws_route(ws: WebSocket):
        await ws.accept()
        await ws.send_text("hi")
        await ws.close()

    mini.add_middleware(HostGuardMiddleware, guard=HostGuard("panorama.example.com"))
    client = TestClient(mini)
    assert client.get("/ping", headers={"host": "panorama.example.com"}).status_code == 200
    assert client.get("/ping", headers={"host": "evil.example"}).status_code == 400
    with client.websocket_connect(
        "/ws", headers={"host": "panorama.example.com", "origin": "https://panorama.example.com"}
    ) as ws:
        assert ws.receive_text() == "hi"
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws", headers={"host": "panorama.example.com", "origin": "https://evil.example"}
        ):
            pass
