"""Unraid client: query building from introspection and probing fallback."""

import asyncio
import json

import httpx

from app.collectors import unraid
from app.collectors.unraid import SchemaMap, UnraidClient


def _scalar(name: str, type_name: str = "String") -> dict:
    return {"name": name, "args": [], "type": {"kind": "SCALAR", "name": type_name}}


def _obj(name: str, type_name: str, as_list: bool = False) -> dict:
    t = {"kind": "OBJECT", "name": type_name}
    if as_list:
        t = {"kind": "NON_NULL", "name": None,
             "ofType": {"kind": "LIST", "name": None, "ofType": t}}
    return {"name": name, "args": [], "type": t}


SCHEMA_TYPES = [
    {"name": "Query", "kind": "OBJECT", "fields": [_obj("docker", "Docker")]},
    {"name": "Docker", "kind": "OBJECT",
     "fields": [_obj("containers", "DockerContainer", as_list=True)]},
    {"name": "DockerContainer", "kind": "OBJECT", "fields": [
        _scalar("id", "ID"), _scalar("names"), _scalar("image"), _scalar("state"),
        _scalar("status"), _scalar("labels", "JSON"), _scalar("networkSettings", "JSON"),
        _scalar("mounts", "JSON"), _scalar("hostConfig", "JSON"), _scalar("command"),
        _scalar("sizeRootFs", "BigInt"),
    ]},
]


def test_introspection_query_keeps_labels_and_network_settings():
    client = UnraidClient("http://tower.local/graphql", "key")
    query = client._build_query(SchemaMap(SCHEMA_TYPES, "Query"))
    selection = query.split("containers {", 1)[1]
    fields = set(selection.replace("}", " ").split())
    # Both are the only source for service edges (app/topology.py).
    assert {"labels", "networkSettings"} <= fields
    assert {"id", "names", "image", "state"} <= fields
    # The heavy fields stay blocked.
    assert not fields & {"mounts", "hostConfig", "command", "sizeRootFs"}
    asyncio.run(client.aclose())


def test_queries_never_touch_fields_that_wake_disks_or_exec_into_containers():
    # `metrics { temperature }` spins up sleeping disks before Unraid API
    # 4.37.6 (unraid/api#2017), the top-level `disks` query does so in later
    # versions too (unraid/api#2018). `array { disks }` only reads cached state.
    types = [
        {"name": "Query", "kind": "OBJECT", "fields": [
            _obj("docker", "Docker"), _obj("metrics", "Metrics"), _obj("array", "UnraidArray"),
            _obj("disks", "Disk", as_list=True)]},
        {"name": "Docker", "kind": "OBJECT",
         "fields": [_obj("containers", "DockerContainer", as_list=True)]},
        {"name": "DockerContainer", "kind": "OBJECT", "fields": [
            _scalar("id", "ID"), _scalar("names"), _scalar("sizeLog", "BigInt"),
            _obj("tailscaleStatus", "TailscaleStatus")]},
        {"name": "TailscaleStatus", "kind": "OBJECT", "fields": [_scalar("online")]},
        {"name": "Metrics", "kind": "OBJECT", "fields": [
            _obj("cpu", "Cpu"), _obj("memory", "Memory"), _obj("temperature", "Temperature")]},
        {"name": "Cpu", "kind": "OBJECT", "fields": [_scalar("percentTotal", "Float")]},
        {"name": "Memory", "kind": "OBJECT", "fields": [_scalar("percentTotal", "Float")]},
        {"name": "Temperature", "kind": "OBJECT", "fields": [_scalar("id", "ID")]},
        {"name": "UnraidArray", "kind": "OBJECT",
         "fields": [_scalar("state"), _obj("disks", "ArrayDisk", as_list=True)]},
        {"name": "ArrayDisk", "kind": "OBJECT", "fields": [_scalar("status")]},
        {"name": "Disk", "kind": "OBJECT", "fields": [_scalar("id", "ID")]},
    ]
    client = UnraidClient("http://tower.local/graphql", "key")
    built = client._build_query(SchemaMap(types, "Query"))
    asyncio.run(client.aclose())
    assert "cpu { percentTotal }" in built and "array { state disks { status } }" in built
    assert "sizeLog" not in built and "tailscaleStatus" not in built
    fallback = [v for variants in unraid.FALLBACK_BLOCKS.values() for v in variants]
    for query in (built, *fallback):
        assert "temperature" not in query
        assert "disks" not in query.replace("array { state disks {", "")


# --- probing fallback ---------------------------------------------------------


class FakeUnraid:
    """Mock GraphQL server: introspection is disabled (like Unraid 7.3)."""

    def __init__(self):
        self.docker_down = 1          # first n docker probes fail with a timeout
        self.unknown = {"temp"}       # fields this "version" does not know
        self.calls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        query = json.loads(request.content)["query"]
        self.calls.append(query)
        if "__schema" in query:
            return httpx.Response(400, json={"errors": [
                {"message": "GraphQL introspection is not allowed"}]})
        if any(f" {f} " in f" {query} " for f in self.unknown):
            return httpx.Response(400, json={"errors": [
                {"message": "Cannot query field", "extensions": {
                    "code": "GRAPHQL_VALIDATION_FAILED"}}]})
        if "docker" in query and query.startswith("query Probe") and self.docker_down:
            self.docker_down -= 1
            raise httpx.ReadTimeout("timed out", request=request)
        data = {}
        if "docker" in query:
            data["docker"] = {"containers": [{"id": "c1", "names": ["/web"], "state": "RUNNING"}]}
        if "info" in query:
            data["info"] = {"os": {"hostname": "tower"}}
        return httpx.Response(200, json={"data": data})


def _client(server: FakeUnraid) -> UnraidClient:
    client = UnraidClient("http://tower.local/graphql", "key")
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(server))
    return client


def test_network_error_during_probe_is_retried(caplog, monkeypatch):
    server = FakeUnraid()
    client = _client(server)
    clock = [1000.0]
    monkeypatch.setattr(unraid.time, "monotonic", lambda: clock[0])

    async def run():
        first = await client.fetch()
        assert first.ok
        assert first.containers == []                 # docker probe timed out ...
        assert client._pending == {"docker"}         # ... so it is pending,
        assert "docker" not in client._unsupported    # not "unsupported"
        assert "array" in client._blocks and "disks" not in client._blocks["array"]
        assert "array" not in client._unsupported   # simpler variant worked

        # Before the backoff expires nothing is re-probed.
        probes = sum(q.startswith("query Probe") for q in server.calls)
        await client.fetch()
        assert sum(q.startswith("query Probe") for q in server.calls) == probes

        clock[0] += unraid.RETRY_MIN_SECONDS + 1
        second = await client.fetch()
        assert [c.name for c in second.containers] == ["web"]
        assert client._pending == set()
        await client.aclose()

    asyncio.run(run())
    messages = [r.getMessage() for r in caplog.records]
    assert not any("'docker' wird nicht unterstuetzt" in m for m in messages)
    assert any("'docker' nicht pruefbar" in m for m in messages)


def test_schema_errors_mark_block_unsupported_once(caplog):
    server = FakeUnraid()
    server.docker_down = 0
    server.unknown = {"vms", "temp"}
    client = _client(server)

    async def run():
        snap = await client.fetch()
        assert snap.ok and [c.name for c in snap.containers] == ["web"]
        assert client._unsupported == {"vms"}
        assert client._pending == set()
        await client.aclose()

    asyncio.run(run())
    warnings = [r.getMessage() for r in caplog.records if "nicht unterstuetzt" in r.getMessage()]
    assert warnings == ["Unraid-Block 'vms' wird nicht unterstuetzt."]


def test_unreachable_host_retries_full_discovery():
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        raise httpx.ConnectError("connection refused", request=request)

    client = UnraidClient("http://tower.local/graphql", "key")
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def run():
        snap = await client.fetch()
        assert not snap.ok
        assert client._query is None          # discovery runs again next poll
        assert client._unsupported == set()   # nothing written off
        await client.aclose()

    asyncio.run(run())
    assert attempts["n"] == 1                 # introspection only, no probe storm