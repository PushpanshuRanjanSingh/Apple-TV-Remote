"""Shared fixtures and pytest configuration for integration tests."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterator

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"


def pytest_configure(config: pytest.Config) -> None:
    """Register custom markers used in integration tests."""
    config.addinivalue_line(
        "markers",
        "hardware: live LAN mDNS smoke test against a physical Apple TV (requires APPLE_TV_LIVE=1)",
    )


def find_free_port() -> int:
    """Reserve and return an available localhost TCP port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        return int(sock.getsockname()[1])


def get_python_executable() -> str:
    """Prefer the project's .venv interpreter when present."""
    if VENV_PYTHON.exists():
        return str(VENV_PYTHON)
    return sys.executable


def wait_for_server_health(base_url: str, timeout: float = 15.0) -> dict:
    """Poll /api/health until the server responds 200 OK or raise RuntimeError."""
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(f"{base_url}/api/health", timeout=1.0)
            if resp.status_code == 200:
                return resp.json()
        except Exception as exc:
            last_error = exc
        time.sleep(0.1)
    raise RuntimeError(
        f"Server at {base_url} did not become healthy within {timeout}s (last error: {last_error})"
    )


class LiveServer:
    """Handle to a running Uvicorn server subprocess."""

    def __init__(self, port: int, process: subprocess.Popen[str]) -> None:
        self.port = port
        self.process = process
        self.base_url = f"http://127.0.0.1:{port}"
        self.ws_url = f"ws://127.0.0.1:{port}/ws"


@pytest.fixture()
def live_server() -> Iterator[LiveServer]:
    """Launch a fresh FastAPI + Uvicorn server in Simulated mode on a free port."""
    port = find_free_port()
    python_exe = get_python_executable()
    env = os.environ.copy()
    env["ATV_BACKEND_MODE"] = "simulated"
    env["PYTHONUNBUFFERED"] = "1"
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{REPO_ROOT}{os.pathsep}{existing_pp}" if existing_pp else str(REPO_ROOT)
    )

    proc = subprocess.Popen(
        [
            python_exe,
            "-m",
            "uvicorn",
            "backend.server:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    server = LiveServer(port=port, process=proc)
    try:
        health = wait_for_server_health(server.base_url, timeout=15.0)
        assert health["status"] == "ok"
        assert health["mode"] == "simulated"
        yield server
    except Exception:
        stdout, stderr = ("", "")
        if proc.poll() is not None:
            stdout, stderr = proc.communicate(timeout=2)
        pytest.fail(
            f"Failed to start live server on port {port}.\nSTDOUT:\n{stdout}\nSTDERR:\n{stderr}"
        )
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()
