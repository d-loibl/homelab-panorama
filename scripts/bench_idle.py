#!/usr/bin/env python3
"""Measure what Panorama costs with and without a connected browser.

    uv run python scripts/bench_idle.py                    # this checkout
    uv run python scripts/bench_idle.py --root ../other    # another checkout

Runs the real app (PANORAMA_MODE=live) against local mock servers for the host
API, the container engine, the router and two external nodes - no real host is contacted. The
mocks live in their own process, so the CPU time is the app's alone. Reported
per phase: CPU time of the app process (/proc, Linux only), upstream requests
per source and WebSocket messages.

The numbers compare two checkouts on the same machine. They are not a forecast
for a real server.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLOCK_TICKS = os.sysconf("SC_CLK_TCK")

# --- Mock servers -------------------------------------------------------------


def _containers(n: int) -> list[dict]:
    """n containers in compose projects of four, with realistically long labels."""
    out = []
    for i in range(n):
        project = f"stack{i // 4}"
        labels = {f"org.opencontainers.image.label{k}": "x" * 60 for k in range(10)}
        labels |= {
            "com.docker.compose.project": project,
            "com.docker.compose.service": f"svc{i}",
            "com.docker.compose.depends_on": "" if i % 4 == 0 else f"svc{i - i % 4}:started:true",
        }
        out.append({
            "id": f"{i:064x}", "names": [f"/{project}-svc{i}"], "image": f"example/svc{i}:latest",
            "state": "RUNNING", "status": "Up 3 days", "autoStart": True, "created": 1_760_000_000,
            "networkSettings": {"Networks": {f"{project}_default": {"IPAddress": "172.20.0.2"}}},
            "labels": labels, "ports": [{"privatePort": 80, "publicPort": 8000 + i, "type": "tcp"}],
        })
    return out


def _hosts_xml(n: int) -> bytes:
    item = ("<Item><Index>{i}</Index><IPAddress>192.0.2.{i}</IPAddress>"
            "<MACAddress>02:00:00:00:00:{i:02X}</MACAddress><Active>{a}</Active>"
            "<HostName>device-{i}</HostName><InterfaceType>802.11</InterfaceType>"
            "<X_AVM-DE_Port>0</X_AVM-DE_Port><X_AVM-DE_Speed>866</X_AVM-DE_Speed></Item>")
    items = "".join(item.format(i=i, a=int(i % 4 == 0)) for i in range(n))
    return f"<List>{items}</List>".encode()


def mock_app(n_containers: int):
    counts: Counter[str] = Counter()
    containers = _containers(n_containers)
    host_data = json.dumps({"data": {
        "docker": {"containers": containers},
        "vms": {"domain": [{"uuid": "vm1", "name": "vm1", "state": "RUNNING"}]},
        "array": {"state": "STARTED", "disks": [{"name": f"disk{i}", "status": "DISK_OK"}
                                                for i in range(4)]},
        "info": {"os": {"hostname": "bench", "uptime": "2026-01-01T00:00:00Z"}},
        "metrics": {"cpu": {"percentTotal": 12.5},
                    "memory": {"total": 1 << 35, "used": 1 << 34, "percentTotal": 50}},
    }}).encode()
    container_list = json.dumps([{"Id": c["id"], "Names": c["names"], "Labels": c["labels"]}
                              for c in containers]).encode()
    hosts = _hosts_xml(100)

    def stats() -> bytes:
        now = time.monotonic_ns()
        return json.dumps({
            "cpu_stats": {"cpu_usage": {"total_usage": now // 50}, "system_cpu_usage": now * 6,
                          "online_cpus": 6},
            "memory_stats": {"usage": 200_000_000, "limit": 1 << 35,
                             "stats": {f"counter_{k}": k * 1000 for k in range(40)}},
            "networks": {"eth0": {"rx_bytes": now // 10_000, "tx_bytes": now // 20_000}},
            "blkio_stats": {"io_service_bytes_recursive": [
                {"major": 8, "minor": k, "op": "read", "value": k} for k in range(12)]},
        }).encode()

    def soap(body: str) -> bytes:
        action = body.split("<u:", 1)[1].split(" ", 1)[0]
        fields = {
            "GetAddonInfos": "<NewByteSendRate>20000</NewByteSendRate>"
                             "<NewByteReceiveRate>300000</NewByteReceiveRate>",
            "GetCommonLinkProperties": "<NewLayer1UpstreamMaxBitRate>150000000"
                                       "</NewLayer1UpstreamMaxBitRate>"
                                       "<NewPhysicalLinkStatus>Up</NewPhysicalLinkStatus>",
            "GetStatusInfo": "<NewConnectionStatus>Connected</NewConnectionStatus>",
            "X_AVM-DE_GetHostListPath": "<NewX_AVM-DE_HostListPath>/hosts.xml"
                                        "</NewX_AVM-DE_HostListPath>",
        }.get(action, "")
        return f'<e xmlns:u="u"><u:r>{fields}</u:r></e>'.encode()

    async def app(scope, receive, send):
        if scope["type"] != "http":
            return
        body = b""
        while True:
            msg = await receive()
            body += msg.get("body", b"")
            if not msg.get("more_body"):
                break
        path, status, headers, out = scope["path"], 200, [], b"{}"
        authed = any(k == b"authorization" for k, _ in scope["headers"])
        if path == "/_counts":
            out = json.dumps(counts).encode()
        elif path == "/graphql":
            counts["host"] += 1
            if b"__schema" in body:  # introspection disabled on some releases
                status, out = 400, b'{"errors":[{"message":"introspection is not allowed"}]}'
            else:
                out = host_data
        elif path == "/containers/json":
            counts["container_list"] += 1
            out = container_list
        elif path.endswith("/stats"):
            counts["container_stats"] += 1
            out = stats()
        elif path == "/hosts.xml" or path == "/upnp/control/hosts":
            counts["router_devices"] += 1
            if authed:
                out = hosts if path == "/hosts.xml" else soap(body.decode())
            else:
                status = 401
                headers = [(b"www-authenticate", b'Digest realm="r", nonce="n", qop="auth"')]
        elif path.startswith("/igdupnp/"):
            counts["router_wan"] += 1
            out = soap(body.decode())
        elif path.startswith("/external/"):
            counts["external"] += 1
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-length", str(len(out)).encode()), *headers]})
        await send({"type": "http.response.body", "body": out})

    return app


# --- Measurement --------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.load(r)


def _wait_up(url: str) -> None:
    for _ in range(100):
        try:
            _get(url)
            return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError(f"{url} did not come up")


def _cpu_seconds(pid: int) -> float:
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / CLOCK_TICKS


async def _phase(pid: int, mock: str, seconds: float, received: list[int] | None = None) -> dict:
    counts, cpu, msgs = _get(f"{mock}/_counts"), _cpu_seconds(pid), len(received or [])
    await asyncio.sleep(seconds)
    used = _cpu_seconds(pid) - cpu
    after = _get(f"{mock}/_counts")
    requests = {k: after[k] - counts.get(k, 0) for k in sorted(after)}
    result = {"cpu_seconds": round(used, 2), "cpu_percent": round(used / seconds * 100, 2),
              "requests_total": sum(requests.values()), "requests": requests}
    if received is not None:
        result |= {"ws_messages": len(received) - msgs, "ws_bytes": sum(received[msgs:])}
    return result


async def _measure(pid: int, mock: str, port: int, seconds: float, warmup: float) -> dict:
    from websockets.asyncio.client import connect

    await asyncio.sleep(warmup)
    result = {"seconds": seconds, "no_client": await _phase(pid, mock, seconds)}
    received: list[int] = []
    async with connect(f"ws://127.0.0.1:{port}/ws", max_size=None) as ws:

        async def drain() -> None:
            async for message in ws:
                received.append(len(message))

        reader = asyncio.create_task(drain())
        await asyncio.sleep(warmup)
        result["one_client"] = await _phase(pid, mock, seconds, received)
        reader.cancel()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", type=Path, default=ROOT, help="checkout to measure")
    parser.add_argument("--seconds", type=float, default=120, help="length of each phase")
    parser.add_argument("--warmup", type=float, default=10)
    parser.add_argument("--containers", type=int, default=47)
    parser.add_argument("--mock-port", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.mock_port:
        import uvicorn

        uvicorn.run(mock_app(args.containers), port=args.mock_port, log_level="error",
                    access_log=False, timeout_keep_alive=75)  # like nginx, not uvicorn's 5 s
        return

    mock_port, port = _free_port(), _free_port()
    mock = f"http://127.0.0.1:{mock_port}"
    with tempfile.TemporaryDirectory() as tmp:
        nodes = Path(tmp) / "external-nodes.yaml"
        nodes.write_text(json.dumps({"external_nodes": [
            {"name": f"box{i}", "healthcheck_url": f"{mock}/external/{i}"} for i in range(2)]}))
        env = os.environ | {
            "PANORAMA_MODE": "live", "PANORAMA_HOST": "127.0.0.1", "PANORAMA_PORT": str(port),
            "HOST_URL": f"{mock}/graphql", "HOST_API_KEY": "bench",
            "DOCKER_STATS_ENABLED": "true", "DOCKER_HOST": f"tcp://127.0.0.1:{mock_port}",
            "ROUTER_ENABLED": "true", "ROUTER_URL": mock, "ROUTER_PASSWORD": "bench",
            "CONFIG_FILE": str(args.root.resolve() / "config.yaml"),
            "EXTERNAL_NODES_FILE": str(nodes), "LOG_LEVEL": "WARNING",
        }
        procs = [subprocess.Popen([sys.executable, __file__, "--mock-port", str(mock_port),
                                   "--containers", str(args.containers)])]
        try:
            _wait_up(f"{mock}/_counts")
            procs.append(subprocess.Popen([sys.executable, "-m", "app"], cwd=args.root, env=env))
            _wait_up(f"http://127.0.0.1:{port}/healthz")
            result = asyncio.run(_measure(procs[1].pid, mock, port, args.seconds, args.warmup))
        finally:
            for proc in reversed(procs):
                proc.terminate()
                proc.wait(timeout=15)
    print(json.dumps({"root": str(args.root.resolve()), **result}, indent=2))


if __name__ == "__main__":
    main()
