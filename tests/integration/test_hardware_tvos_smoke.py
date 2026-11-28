"""Optional live LAN mDNS smoke test for a real Apple TV on tvOS 27.x."""

from __future__ import annotations

import os

import pytest

from backend.controller import BackendUnavailableError, PyATVBackend


@pytest.mark.hardware
@pytest.mark.skipif(
    os.environ.get("APPLE_TV_LIVE") != "1",
    reason="Hardware smoke test skipped unless APPLE_TV_LIVE=1 is set",
)
@pytest.mark.asyncio
async def test_live_lan_mdns_scan_tvos() -> None:
    """Scan local network via pyatv for a real Apple TV (e.g., 2025 Apple TV on tvOS 27.x)."""
    timeout = float(os.environ.get("APPLE_TV_SCAN_TIMEOUT", "5.0"))
    backend = PyATVBackend()

    try:
        devices = await backend.scan(timeout=timeout)
    except BackendUnavailableError as exc:
        pytest.fail(f"APPLE_TV_LIVE=1 was set, but pyatv is unavailable: {exc}")

    assert len(devices) >= 1, (
        "No Apple TV devices discovered over LAN mDNS. "
        "Ensure Mac and Apple TV are on the same subnet."
    )

    target_name = os.environ.get("APPLE_TV_NAME")
    if target_name:
        assert any(target_name.lower() in d.name.lower() for d in devices), (
            f"Expected device matching '{target_name}', found {[d.name for d in devices]}"
        )

    for dev in devices:
        assert dev.id
        assert dev.name
        assert dev.address
        assert len(dev.protocols) >= 1
