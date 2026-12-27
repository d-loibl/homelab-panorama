"""Idle mode: hardly any polling without clients, fresh data on connect.

The tests run on a virtual clock: waiting costs no real time and the order of
events is deterministic, so intervals can be checked exactly.
"""

import asyncio
import json
import os

os.environ["PANORAMA_MODE"] = "demo"

import httpx  # noqa: E402
import pytest  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from app import hub as hub_module  # noqa: E402
from app import main  # noqa: E402
from app.collectors.containerstats import ContainerStats  # noqa: E402
from app.collectors.router import RouterSnapshot  # noqa: E402
from app.hub import PanoramaHub  # noqa: E402
from app.models import ContainerInfo, HostInfo, HostSnapshot  # noqa: E402


class VirtualClockLoop(asyncio.SelectorEventLoop):
    """Jumps straight to the next timer instead of sleeping."""

    now = 0.0

    def time(self) -> float:
        return self.now

    def _run_once(self) -> None:
        if not self._ready and self._scheduled:
            self.now = max(self.now, self._scheduled[0]._when)
        super()._run_once()


def run(coro):
    with asyncio.Runner(loop_factory=VirtualClockLoop) as runner:
        return runner.run(asyncio.wait_for(coro, timeout=100_000))


def now() -> float:
    return asyncio.get_running_loop().time()


class Source:
    """Fake collector: records when it was called, can be slow or broken."""

    available = True
    error = None

    def __init__(self, make):
        self.make = make
        self.calls: list[float] = []
        self.delay = 0.0
        self.fail = False
        self.closed = False

    async def fetch(self):
        self.calls.append(now())
        await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("collector broken")
        return self.make(len(self.calls))

    stats = fetch

    async def ping(self) -> bool:
        return True

    async def aclose(self) -> None:
        self.closed = True

    def since(self, start: float) -> list[float]:
        return [t for t in self.calls if t >= start]


class FakeSocket:
    """Records (time, state) per message."""

    def __init__(self):
        self.messages: list[tuple[float, dict]] = []
        self.gone = False

    async def accept(self) -> None:
        pass

    async def send_text(self, text: str) -> None:
        if self.gone:
            raise WebSocketDisconnect(1006)
        self.messages.append((now(), json.loads(text)))

    async def receive_text(self) -> str:
        await asyncio.sleep(1)
        if self.gone:
            raise WebSocketDisconnect(1006)
        return "ping"


def _host_snapshot(n: int) -> HostSnapshot:
    # The host name carries the poll number: shows how old a state is.
    return HostSnapshot(
        host=HostInfo(name=f"poll-{n}"),
        containers=[ContainerInfo(id="c1", name="web", state="running")],
    )


def _host(state: dict) -> str:
    return state["host"]["name"]


@pytest.fixture
def make_hub(monkeypatch):
    def make(**poll) -> PanoramaHub:
        monkeypatch.setattr(hub_module, "poll_interval", lambda key, default: poll.get(key, default))
        hub = PanoramaHub()
        hub.demo = False
        hub.collector = Source(_host_snapshot)
        hub.stats_collector = Source(lambda n: {"web": ContainerStats(cpu_percent=float(n))})
        hub.router_client = Source(lambda n: RouterSnapshot(connected=True))
        hub.external = [{"name": "box", "healthcheck_url": "http://box.lan/"}]
        hub.external_calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            hub.external_calls.append(now())
            return httpx.Response(200)

        hub._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return hub

    return make


def _all_calls(hub: PanoramaHub) -> dict[str, list[float]]:
    return {"host": hub.collector.calls, "containers": hub.stats_collector.calls,
            "router": hub.router_client.calls, "external": hub.external_calls}


# --- Without clients ----------------------------------------------------------


def test_without_clients_sources_are_polled_rarely(make_hub):
    async def scenario():
        hub = make_hub()
        await hub.start()
        await asyncio.sleep(3600)
        await hub.stop()
        for name, calls in _all_calls(hub).items():
            # Default: once a minute (plus a few calls right after the start).
            assert 55 <= len(calls) <= 65, name

    run(scenario())


def test_idle_seconds_zero_pauses_completely(make_hub):
    async def scenario():
        hub = make_hub(idle_seconds=0)
        await hub.start()
        await asyncio.sleep(3600)
        for name, calls in _all_calls(hub).items():
            assert calls and max(calls) <= 15, name  # only the start-up round
        ws = FakeSocket()
        await hub.register(ws)
        assert ws.messages[0][0] == 3600
        assert hub.collector.calls[-1] == 3600
        await hub.stop()

    run(scenario())


def test_idle_never_polls_faster_than_the_normal_interval(make_hub):
    async def scenario():
        hub = make_hub(idle_seconds=10, external_seconds=120)
        await hub.start()
        await asyncio.sleep(1200)
        await hub.stop()
        assert len(hub.external_calls) <= 11

    run(scenario())


def test_health_check_does_not_end_idle_mode(make_hub, monkeypatch):
    async def scenario():
        hub = make_hub(idle_seconds=0)
        monkeypatch.setattr(main, "hub", hub)
        await hub.start()
        await asyncio.sleep(100)
        before = len(hub.collector.calls)
        for _ in range(20):
            body = json.loads((await main.healthz()).body)
            assert body["status"] == "ok" and body["clients"] == 0
            await asyncio.sleep(30)
        assert len(hub.collector.calls) == before
        await hub.stop()

    run(scenario())


# --- Connecting ---------------------------------------------------------------


def test_first_client_refreshes_every_source_at_once(make_hub):
    async def scenario():
        hub = make_hub()
        await hub.start()
        await asyncio.sleep(1000.5)
        ws = FakeSocket()
        await hub.register(ws)
        await asyncio.sleep(0.1)
        for name, calls in _all_calls(hub).items():
            assert calls[-1] == 1000.5, name
        # The first image already carries the fresh poll.
        sent_at, state = ws.messages[0]
        assert sent_at == 1000.5
        assert _host(state) == f"poll-{len(hub.collector.calls)}"
        assert state["source_ok"]
        await hub.stop()

    run(scenario())


def test_no_old_state_is_sent_while_the_refresh_is_running(make_hub):
    async def scenario():
        hub = make_hub(broadcast_seconds=0.1)
        await hub.start()
        await asyncio.sleep(1000)
        hub.collector.delay = 2.0
        polls = len(hub.collector.calls)
        ws = FakeSocket()
        await hub.register(ws)
        sent_at, state = ws.messages[0]
        assert sent_at == pytest.approx(1002, abs=0.01)
        assert _host(state) == f"poll-{polls + 1}"
        await hub.stop()

    run(scenario())


def test_connect_during_an_idle_poll_fetches_again(make_hub):
    async def scenario():
        hub = make_hub(idle_seconds=100)
        await hub.start()
        await asyncio.sleep(50)
        hub.collector.delay = 1.0
        while hub.collector.calls[-1] < 50:  # an idle poll is now in flight
            await asyncio.sleep(0.25)
        in_flight = len(hub.collector.calls)
        ws = FakeSocket()
        await hub.register(ws)
        assert _host(ws.messages[0][1]) == f"poll-{in_flight + 1}"
        await hub.stop()

    run(scenario())


def test_container_cpu_is_sampled_twice_after_a_pause(make_hub):
    # Container CPU is a difference between two polls. The first one after a pause
    # averages over the whole pause, so the second follows after a second.
    async def scenario():
        hub = make_hub()
        await hub.start()
        await asyncio.sleep(1000.5)
        await hub.register(FakeSocket())
        await asyncio.sleep(12)
        assert hub.stats_collector.since(1000.5) == [1000.5, 1001.5, 1006.5, 1011.5]
        await hub.stop()

    run(scenario())


def test_api_state_is_fresh_after_a_pause(make_hub, monkeypatch):
    async def scenario():
        hub = make_hub()
        monkeypatch.setattr(main, "hub", hub)
        await hub.start()
        await asyncio.sleep(1000.5)
        state = json.loads((await main.api_state()).body)
        assert hub.collector.calls[-1] == 1000.5
        assert _host(state) == f"poll-{len(hub.collector.calls)}"
        await hub.stop()

    run(scenario())


# --- Slow and broken sources --------------------------------------------------


def test_slow_source_delays_the_first_image_only_briefly_and_is_flagged(make_hub):
    async def scenario():
        hub = make_hub()
        await hub.start()
        await asyncio.sleep(1000)
        hub.collector.delay = 8.0
        ws = FakeSocket()
        await hub.register(ws)
        sent_at, state = ws.messages[0]
        assert sent_at == 1000 + hub_module.REFRESH_TIMEOUT_SECONDS
        assert not state["source_ok"]  # old data must not look live
        assert "Host" in state["source_error"]
        await asyncio.sleep(8)
        assert ws.messages[-1][1]["source_ok"]
        assert ws.messages[-1][1]["source_error"] is None
        await hub.stop()

    run(scenario())


def test_broken_source_is_flagged_and_recovers(make_hub):
    async def scenario():
        hub = make_hub()
        await hub.start()
        await asyncio.sleep(1000)
        hub.stats_collector.fail = True
        ws = FakeSocket()
        await hub.register(ws)
        assert "Container" in ws.messages[0][1]["source_error"]
        hub.stats_collector.fail = False
        await asyncio.sleep(10)
        assert ws.messages[-1][1]["source_ok"]
        await hub.stop()

    run(scenario())


def test_source_that_was_down_before_does_not_delay_the_first_image(make_hub):
    async def scenario():
        hub = make_hub()
        hub.router_client.make = lambda n: RouterSnapshot(ok=False, error="no router")
        await hub.start()
        await asyncio.sleep(1000)
        hub.router_client.delay = 6.0  # runs into its timeout
        ws = FakeSocket()
        await hub.register(ws)
        assert ws.messages[0][0] == 1000
        assert ws.messages[0][1]["source_ok"]
        await hub.stop()

    run(scenario())


def test_external_node_is_unknown_until_checked_again(make_hub):
    async def scenario():
        hub = make_hub()
        await hub.start()
        await asyncio.sleep(1000)

        async def hang(request):
            await asyncio.sleep(4)
            raise httpx.ConnectTimeout("box is off")

        hub._http = httpx.AsyncClient(transport=httpx.MockTransport(hang))
        ws = FakeSocket()
        await hub.register(ws)
        sent_at, state = ws.messages[0]
        box = next(n for n in state["nodes"] if n["kind"] == "external")
        assert sent_at == 1000  # a box that is off does not hold up the scene
        assert (box["online"], box["state"]) == (False, "unknown")
        await hub.stop()

    run(scenario())


# --- Disconnecting, several clients -------------------------------------------


def test_polling_continues_during_the_linger_time_then_slows_down(make_hub):
    async def scenario():
        hub = make_hub()
        await hub.start()
        await asyncio.sleep(1000)
        ws = FakeSocket()
        await hub.register(ws)
        await asyncio.sleep(10)
        hub.unregister(ws)
        await asyncio.sleep(300)
        await hub.stop()
        assert len([t for t in hub.collector.calls if 1010 < t <= 1040]) == 10  # every 3 s
        assert len([t for t in hub.collector.calls if 1045 < t <= 1310]) <= 5  # every 60 s

    run(scenario())


def test_reload_within_the_linger_time_triggers_no_extra_poll(make_hub):
    async def scenario():
        hub = make_hub()
        await hub.start()
        await asyncio.sleep(1000)
        for _ in range(5):  # quick reloads, 1.5 s in total - below the 3 s interval
            ws = FakeSocket()
            await hub.register(ws)
            assert len(ws.messages) == 1
            await asyncio.sleep(0.2)
            hub.unregister(ws)
            await asyncio.sleep(0.1)
        assert hub.collector.since(1000) == [1000]
        await hub.stop()

    run(scenario())


def test_polling_stays_fast_until_the_last_client_leaves(make_hub):
    async def scenario():
        hub = make_hub()
        await hub.start()
        await asyncio.sleep(1000)
        first, second = FakeSocket(), FakeSocket()
        await hub.register(first)
        await hub.register(second)
        hub.unregister(first)
        await asyncio.sleep(300)
        assert len(hub.collector.since(1000)) >= 100
        assert len(second.messages) >= 149
        hub.unregister(second)
        hub.unregister(second)  # broadcast() and the endpoint may both do this
        await asyncio.sleep(40)
        slow_from = now()
        await asyncio.sleep(300)
        assert len(hub.collector.since(slow_from)) <= 5
        await hub.stop()

    run(scenario())


def test_simultaneous_clients_share_one_refresh(make_hub):
    async def scenario():
        hub = make_hub(linger_seconds=0)
        await hub.start()
        await asyncio.sleep(1000)
        hub.collector.delay = 1.0
        polls = len(hub.collector.calls)
        sockets = [FakeSocket() for _ in range(5)]
        await asyncio.gather(*(hub.register(ws) for ws in sockets), hub.ensure_fresh())
        assert len(hub.collector.calls) == polls + 1
        for ws in sockets:
            assert _host(ws.messages[0][1]) == f"poll-{polls + 1}"
        await hub.stop()

    run(scenario())


def test_client_that_vanishes_before_the_first_image_is_forgotten(make_hub, monkeypatch):
    async def scenario():
        hub = make_hub()
        monkeypatch.setattr(main, "hub", hub)
        await hub.start()
        await asyncio.sleep(1000)
        hub.collector.delay = 1.0
        ws = FakeSocket()
        endpoint = asyncio.create_task(main.ws_endpoint(ws))
        await asyncio.sleep(0.5)
        assert len(hub.clients) == 1
        ws.gone = True
        await endpoint
        assert not hub.clients  # otherwise it would keep the polling awake
        await hub.stop()

    run(scenario())


# --- Shutdown -----------------------------------------------------------------


def test_shutdown_is_clean_while_paused(make_hub):
    async def scenario():
        hub = make_hub(idle_seconds=0)
        await hub.start()
        await asyncio.sleep(1000)
        await hub.stop()
        assert now() == 1000
        assert all(task.done() for task in hub._tasks)
        assert hub.collector.closed and hub.stats_collector.closed and hub.router_client.closed

    run(scenario())


def test_shutdown_releases_a_client_waiting_for_a_slow_source(make_hub):
    async def scenario():
        hub = make_hub()
        await hub.start()
        await asyncio.sleep(1000)
        hub.collector.delay = 9.0
        waiting = asyncio.create_task(hub.register(FakeSocket()))
        await asyncio.sleep(0.5)
        await hub.stop()
        await waiting
        assert now() == 1000.5
        assert asyncio.all_tasks() == {asyncio.current_task()}

    run(scenario())


def test_hub_can_be_restarted_on_another_event_loop(make_hub):
    hub = make_hub()

    async def scenario():
        await hub.start()
        ws = FakeSocket()
        await hub.register(ws)
        assert ws.messages[0][1]["source_ok"]
        hub.unregister(ws)
        await asyncio.sleep(100)
        await hub.stop()

    run(scenario())
    hub._http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    run(scenario())
