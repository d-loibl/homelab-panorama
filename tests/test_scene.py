"""The detail panel's 'Verbindungen' count must match the drawn service edges."""

import asyncio
import os

os.environ["ORBIT_MODE"] = "demo"

from app.collectors.demo import DemoCollector, demo_traffic  # noqa: E402
from app.models import ContainerInfo, HostInfo, UnraidSnapshot  # noqa: E402
from app.scene import build_scene  # noqa: E402
from app.topology import Link  # noqa: E402


def _neighbours(state, node_id: str) -> set[str]:
    out = set()
    for e in state.edges:
        if e.kind in ("link", "traffic"):
            if e.source == node_id:
                out.add(e.target)
            elif e.target == node_id:
                out.add(e.source)
    return out


def test_demo_nodes_count_traffic_edges_as_connections():
    snapshot = asyncio.run(DemoCollector().fetch())
    state = build_scene(snapshot, (), demo_traffic(snapshot), "demo")
    with_edges = [n for n in state.nodes if _neighbours(state, n.id)]
    assert with_edges, "demo should draw service edges"
    for n in state.nodes:
        assert n.links == len(_neighbours(state, n.id)), n.label
    assert any(n.links > 1 for n in state.nodes)


def test_link_and_traffic_between_same_pair_count_once():
    snapshot = UnraidSnapshot(
        host=HostInfo(name="tower"),
        containers=[
            ContainerInfo(id="a", name="app", state="running"),
            ContainerInfo(id="b", name="db", state="running"),
            ContainerInfo(id="c", name="idle", state="running"),
        ],
    )
    state = build_scene(
        snapshot, (), {("a", "b"): 0.5}, "live",
        links=[Link("a", "b", 1.0, "network x")],
    )
    by_id = {n.id: n for n in state.nodes}
    assert by_id["a"].links == 1
    assert by_id["b"].links == 1
    assert by_id["c"].links == 0   # only the star edge to the host
