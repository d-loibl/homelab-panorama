"""Router client: the device list is fetched less often than the throughput."""

import asyncio

import httpx

from app.collectors import router as router_module
from app.collectors.router import RouterClient

HOSTS = ("<List><Item><IPAddress>192.0.2.7</IPAddress><MACAddress>02:00:00:00:00:07</MACAddress>"
         "<Active>1</Active><HostName>phone</HostName></Item></List>")


class FakeRouter:
    def __init__(self):
        self.wan = self.devices = 0
        self.devices_down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/hosts.xml":
            self.devices += 1
            return httpx.Response(503) if self.devices_down else httpx.Response(200, text=HOSTS)
        if request.url.path == "/upnp/control/hosts":
            return httpx.Response(
                200, text="<r><NewX_AVM-DE_HostListPath>/hosts.xml</NewX_AVM-DE_HostListPath></r>")
        self.wan += b"GetAddonInfos" in request.content
        return httpx.Response(200, text="<r><NewByteSendRate>5</NewByteSendRate></r>")


def test_device_list_follows_its_own_interval(monkeypatch):
    router = FakeRouter()
    clock = [1000.0]
    monkeypatch.setattr(router_module.time, "monotonic", lambda: clock[0])

    async def run():
        client = RouterClient("http://router.lan", password="x", clients_seconds=60)
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(router))
        for _ in range(12):  # one minute at 5 s
            snap = await client.fetch()
            assert snap.clients_available and [c.name for c in snap.clients] == ["phone"]
            clock[0] += 5
        assert (router.wan, router.devices) == (12, 1)

        # A failed refresh shows no outdated devices and is retried right away.
        router.devices_down = True
        snap = await client.fetch()
        assert snap.ok and not snap.clients_available and snap.clients == []
        router.devices_down = False
        assert (await client.fetch()).clients_available
        assert router.devices == 3
        await client.aclose()

    asyncio.run(run())
