"""Shared pytest fixtures for Apple TV Controller unit tests."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.controller import SimulatedAppleTVBackend
from backend.server import create_app


@pytest.fixture
def sim_backend() -> SimulatedAppleTVBackend:
    """Return a fresh SimulatedAppleTVBackend instance with default PIN '1234'."""
    return SimulatedAppleTVBackend(expected_pin="1234")


@pytest.fixture
async def connected_sim_backend(
    sim_backend: SimulatedAppleTVBackend,
) -> SimulatedAppleTVBackend:
    """Return a SimulatedAppleTVBackend paired and connected to Living Room Apple TV."""
    await sim_backend.start_pairing("sim-living-room-atv")
    await sim_backend.finish_pairing("sim-living-room-atv", "1234")
    await sim_backend.connect("sim-living-room-atv")
    return sim_backend


@pytest.fixture
def unit_app(sim_backend: SimulatedAppleTVBackend):
    """Return a FastAPI app wired to an isolated SimulatedAppleTVBackend."""
    return create_app(backend=sim_backend)


@pytest.fixture
def api_client(unit_app):
    """Return a synchronous FastAPI TestClient for REST and WebSocket unit tests."""
    with TestClient(unit_app) as client:
        yield client
