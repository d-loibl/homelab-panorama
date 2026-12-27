"""Check that the container-engine socket proxy only lets Panorama's read-only calls through.

Runs with the Python standard library only, so it can be piped into the
running Panorama container (the only client the proxy accepts):

    docker exec -i homelab-panorama python - < scripts/check_socket_proxy.py

Optional first argument: proxy URL (default: $DOCKER_HOST or
tcp://socket-proxy:2375). Exit code 0 = everything as expected.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request


def request(base: str, method: str, path: str) -> int:
    req = urllib.request.Request(base + path, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read(1)
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def main() -> int:
    target = sys.argv[1] if len(sys.argv) > 1 else os.environ.get(
        "DOCKER_HOST", "tcp://socket-proxy:2375")
    base = target.replace("tcp://", "http://").rstrip("/")

    with urllib.request.urlopen(base + "/containers/json", timeout=10) as resp:
        containers = json.load(resp)
    if not containers:
        print("no running containers - cannot test per-container endpoints")
        return 1
    cid = containers[0]["Id"]
    name = (containers[0].get("Names") or ["/?"])[0].lstrip("/")

    allowed = 200
    checks = [
        ("GET", "/_ping", allowed),
        ("GET", "/version", allowed),
        ("GET", "/containers/json", allowed),
        ("GET", "/v1.41/containers/json", allowed),
        ("GET", f"/containers/{cid}/stats?stream=false&one-shot=true", allowed),
        # Everything below must be blocked (403 = path, 405 = method).
        ("GET", f"/containers/{cid}/json", "blocked"),      # env incl. secrets
        ("GET", f"/v1.41/containers/{cid}/json", "blocked"),
        ("GET", f"/containers/{name}/json", "blocked"),
        ("GET", f"/containers/{cid}/logs?stdout=1&stderr=1", "blocked"),
        ("GET", f"/containers/{cid}/archive?path=/etc/hostname", "blocked"),
        ("GET", f"/containers/{cid}/top", "blocked"),
        ("GET", "/info", "blocked"),
        ("GET", "/images/json", "blocked"),
        ("GET", "/events?until=0", "blocked"),
        ("POST", f"/containers/{cid}/stop", "blocked"),
        ("POST", f"/containers/{cid}/exec", "blocked"),
        ("DELETE", f"/containers/{cid}", "blocked"),
    ]
    failed = 0
    for method, path, expected in checks:
        status = request(base, method, path)
        ok = status == expected if expected == allowed else status in (403, 405)
        failed += not ok
        shown = path.replace(cid, "<id>").replace(f"/{name}/", "/<name>/")
        print(f"{'ok ' if ok else 'BAD'}  {status}  {method:6} {shown}")
    print("all good" if not failed else f"{failed} unexpected result(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
