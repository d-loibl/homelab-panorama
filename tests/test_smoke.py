"""Smoke tests: the app boots in demo mode and serves a plausible scene."""

import os
import time

os.environ["PANORAMA_MODE"] = "demo"

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def _wait_for_nodes(client: TestClient, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = client.get("/api/state").json()
        if state.get("nodes"):
            return state
        time.sleep(0.2)
    raise AssertionError("scene never got any nodes")


def test_healthz_reports_demo_mode():
    with TestClient(app) as client:
        resp = client.get("/healthz")
        assert resp.status_code == 200
        assert resp.json()["mode"] == "demo"


def test_demo_scene_has_nodes_and_edges():
    with TestClient(app) as client:
        state = _wait_for_nodes(client)
        assert len(state["nodes"]) > 40
        assert state["edges"]


def test_index_is_served():
    with TestClient(app) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "<canvas" in resp.text or "three" in resp.text.lower()
