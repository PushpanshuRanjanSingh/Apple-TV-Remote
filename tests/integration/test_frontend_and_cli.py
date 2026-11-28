"""Integration tests for live Frontend asset serving/DOM/JS wiring and CLI (`atvctl.py`)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import httpx
import pytest

from backend.models import CommandName
from tests.integration.conftest import REPO_ROOT, LiveServer, get_python_executable


def _run_cli(
    base_url: str, *cli_args: str, use_env_url: bool = False
) -> subprocess.CompletedProcess[str]:
    """Execute cli/atvctl.py as a real subprocess against the live server."""
    python_exe = get_python_executable()
    cli_path = str(REPO_ROOT / "cli" / "atvctl.py")
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{REPO_ROOT}{os.pathsep}{existing_pp}" if existing_pp else str(REPO_ROOT)
    )
    cmd = [python_exe, cli_path]
    if use_env_url:
        env["ATV_SERVER_URL"] = base_url
    else:
        cmd.extend(["--url", base_url])
    cmd.extend(cli_args)

    return subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )


def test_frontend_live_assets_dom_and_api_contract(live_server: LiveServer) -> None:
    """Verify live server serves HTML/CSS/JS and all DOM controls & API endpoints align."""
    with httpx.Client(base_url=live_server.base_url, timeout=10.0) as client:
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert "text/html" in index_resp.headers.get("content-type", "")
        html = index_resp.text

        css_resp = client.get("/styles.css")
        assert css_resp.status_code == 200
        assert "text/css" in css_resp.headers.get("content-type", "")
        assert ".remote-card" in css_resp.text

        js_resp = client.get("/app.js")
        assert js_resp.status_code == 200
        assert "javascript" in js_resp.headers.get("content-type", "")
        js = js_resp.text

        openapi_resp = client.get("/openapi.json")
        assert openapi_resp.status_code == 200
        openapi_paths = set(openapi_resp.json()["paths"].keys())

    # Every document.getElementById("...") in app.js must exist in index.html
    referenced_ids = set(re.findall(r'getElementById\("([^"]+)"\)', js))
    assert len(referenced_ids) >= 25
    html_ids = set(re.findall(r'id="([^"]+)"', html))
    missing_ids = referenced_ids - html_ids
    assert not missing_ids, f"app.js references missing HTML element IDs: {missing_ids}"

    # Every data-cmd attribute in index.html must be a valid CommandName
    valid_commands = {c.value for c in CommandName}
    html_cmds = set(re.findall(r'data-cmd="([^"]+)"', html))
    assert html_cmds, "Expected data-cmd controls in index.html"
    assert html_cmds.issubset(valid_commands), (
        f"Invalid data-cmd values in HTML: {html_cmds - valid_commands}"
    )

    # Every keyMap command in app.js must be a valid CommandName
    keymap_block = re.search(r"const keyMap = \{([^}]+)\};", js, re.DOTALL)
    assert keymap_block is not None
    keymap_cmds = set(re.findall(r':\s*"([^"]+)"', keymap_block.group(1)))
    assert keymap_cmds.issubset(valid_commands)

    # Simulated toggle must be hidden from Web UI
    assert "mode-simulated" not in html
    assert "mode-pyatv" not in html

    # API endpoints wired in app.js must match live FastAPI routes
    expected_api_paths = {
        "/api/state",
        "/api/devices",
        "/api/apps",
        "/api/command",
        "/api/mute",
        "/api/text",
        "/api/apps/launch",
        "/api/devices/{device_id}/pair/start",
        "/api/devices/{device_id}/pair/finish",
        "/api/devices/{device_id}/connect",
        "/api/devices/{device_id}/disconnect",
    }
    assert expected_api_paths.issubset(openapi_paths)
    for static_call in (
        "/api/state",
        "/api/devices",
        "/api/apps",
        "/api/command",
        "/api/mute",
        "/api/text",
        "/api/apps/launch",
    ):
        assert static_call in js
    assert "/ws" in js
    assert "/pair/start" in js
    assert "/pair/finish" in js
    assert "/connect" in js
    assert "/disconnect" in js


def test_frontend_node_js_execution_against_live_server(
    live_server: LiveServer,
) -> None:
    """If Node.js is installed, syntax-check and execute fetched app.js against live server."""
    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("Node.js not available for headless JS check")

    with httpx.Client(base_url=live_server.base_url, timeout=10.0) as client:
        html = client.get("/").text
        js = client.get("/app.js").text

    html_ids = sorted(set(re.findall(r'id="([^"]+)"', html)))
    html_cmds = sorted(set(re.findall(r'data-cmd="([^"]+)"', html)))

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        app_js_file = tmp_path / "app.js"
        app_js_file.write_text(js, encoding="utf-8")

        syntax_proc = subprocess.run(
            [node_bin, "--check", str(app_js_file)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert syntax_proc.returncode == 0, syntax_proc.stderr

        harness_script = tmp_path / "harness.mjs"
        harness_script.write_text(
            f"""
import fs from "node:fs";
import vm from "node:vm";

const baseUrl = {json.dumps(live_server.base_url)};
const htmlIds = {json.dumps(html_ids)};
const htmlCmds = {json.dumps(html_cmds)};
const appCode = fs.readFileSync({json.dumps(str(app_js_file))}, "utf8");

function makeElement(id = null, cmd = null) {{
  const listeners = {{}};
  const classes = new Set(
    id === "pin-modal" ||
    id === "pin-error" ||
    id === "toast" ||
    id === "connected-controls" ||
    id === "controller-stage" ||
    id === "artwork-img" ||
    id === "more-popover" ||
    id === "apps-view" ||
    id === "text-history" ||
    id === "lan-hint"
      ? ["hidden"]
      : []
  );
  const attrs = {{}};
  const el = {{
    id,
    tagName: id && id.includes("input") ? "INPUT" : "DIV",
    value: "",
    checked: false,
    disabled: false,
    _textContent: "",
    _innerHTML: "",
    style: {{}},
    dataset: cmd ? {{ cmd }} : {{}},
    children: [],
    className: "",
    classList: {{
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      contains: (c) => classes.has(c),
      toggle: (c, force) => {{
        if (force === undefined) {{
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        }} else if (force) {{
          classes.add(c);
        }} else {{
          classes.delete(c);
        }}
      }},
    }},
    addEventListener: (type, fn) => {{
      listeners[type] = listeners[type] || [];
      listeners[type].push(fn);
    }},
    dispatchEvent: (ev) => {{
      for (const fn of listeners[ev.type] || []) fn(ev);
    }},
    appendChild: (child) => el.children.push(child),
    querySelector: (sel) => {{
      if (sel === ".label") {{
        if (!el._label) el._label = makeElement();
        return el._label;
      }}
      return makeElement();
    }},
    focus: () => {{}},
    setAttribute: (k, v) => {{ attrs[k] = String(v); }},
    getAttribute: (k) => (k in attrs ? attrs[k] : null),
    removeAttribute: (k) => {{ delete attrs[k]; }},
  }};
  Object.defineProperty(el, "textContent", {{
    get: () => el._textContent,
    set: (v) => {{
      el._textContent = v == null ? "" : String(v);
    }},
  }});
  Object.defineProperty(el, "innerHTML", {{
    get: () => el._innerHTML,
    set: (v) => {{
      el._innerHTML = String(v);
      if (v === "") el.children = [];
    }},
  }});
  return el;
}}

const byId = new Map(htmlIds.map((id) => [id, makeElement(id)]));
const cmdElements = htmlCmds.map((cmd) => makeElement(null, cmd));
const windowListeners = {{}};

const context = {{
  console,
  setTimeout,
  clearTimeout,
  setInterval: (fn, ms) => {{ const id = globalThis.setInterval(fn, ms); if (id.unref) id.unref(); return id; }},
  clearInterval,
  encodeURIComponent,
  JSON,
  Number,
  String,
  WebSocket: globalThis.WebSocket,
  fetch: (path, opts) => {{
    const url = path.startsWith("http") ? path : `${{baseUrl}}${{path}}`;
    return globalThis.fetch(url, opts);
  }},
  window: {{
    location: new URL(baseUrl),
    addEventListener: (t, fn) => {{
      windowListeners[t] = windowListeners[t] || [];
      windowListeners[t].push(fn);
    }},
  }},
  document: {{
    activeElement: null,
    getElementById: (id) => byId.get(id) || null,
    createElement: (tag) => makeElement(),
    querySelectorAll: (sel) => (sel === "[data-cmd]" ? cmdElements : []),
    querySelector: (sel) => {{
      const m = sel.match(/^\\[data-cmd="([^"]+)"\\]$/);
      if (m) return cmdElements.find((c) => c.dataset.cmd === m[1]) || null;
      return null;
    }},
  }},
}};

vm.runInNewContext(appCode, context);

// Wait for bootstrap (/api/state, /api/devices, and /ws) to settle
const deadline = Date.now() + 8000;
while (Date.now() < deadline) {{
  const wsLabel = byId.get("ws-status").querySelector(".label").textContent;
  const devChildren = byId.get("device-list").children.length;
  if (wsLabel === "Live Sync" && devChildren >= 1) break;
  await new Promise((r) => setTimeout(r, 50));
}}

const wsLabel = byId.get("ws-status").querySelector(".label").textContent;
const devChildren = byId.get("device-list").children.length;
const volText = byId.get("volume-value").textContent;
const pairingHiddenBefore = byId.get("pairing-panel").classList.contains("hidden");
const disconnectHiddenBefore = byId.get("connected-controls").classList.contains("hidden");

if (wsLabel !== "Live Sync") {{
  console.error("Expected Live Sync WS status, got:", wsLabel);
  process.exit(2);
}}
if (devChildren < 1) {{
  console.error("Expected rendered devices >= 1, got:", devChildren);
  process.exit(3);
}}
if (volText !== "50") {{
  console.error("Expected initial volume 50, got:", volText);
  process.exit(4);
}}
if (pairingHiddenBefore || !disconnectHiddenBefore) {{
  console.error("Expected pairing shown and disconnect hidden while disconnected");
  process.exit(5);
}}

// Pair and connect via API, then verify live WebSocket switches UI to Remote + Artwork + Disconnect button
await globalThis.fetch(`${{baseUrl}}/api/devices/sim-living-room-atv/pair/start`, {{
  method: "POST",
  headers: {{ "Content-Type": "application/json" }},
  body: "{{}}",
}});
await globalThis.fetch(`${{baseUrl}}/api/devices/sim-living-room-atv/pair/finish`, {{
  method: "POST",
  headers: {{ "Content-Type": "application/json" }},
  body: JSON.stringify({{ pin: "1234" }}),
}});
await globalThis.fetch(`${{baseUrl}}/api/devices/sim-living-room-atv/connect`, {{
  method: "POST",
}});

const connDeadline = Date.now() + 5000;
while (Date.now() < connDeadline) {{
  if (
    byId.get("pairing-panel").classList.contains("hidden") &&
    !byId.get("controller-stage").classList.contains("hidden") &&
    !byId.get("connected-controls").classList.contains("hidden")
  ) break;
  await new Promise((r) => setTimeout(r, 50));
}}

if (
  !byId.get("pairing-panel").classList.contains("hidden") ||
  byId.get("controller-stage").classList.contains("hidden") ||
  byId.get("connected-controls").classList.contains("hidden")
) {{
  console.error("Expected pairing hidden and remote+disconnect shown after connect");
  process.exit(6);
}}
const artSrc = byId.get("artwork-img").getAttribute("src");
if (!artSrc || !artSrc.includes("/api/artwork")) {{
  console.error("Expected artwork-img src to point to /api/artwork, got:", artSrc);
  process.exit(7);
}}
console.log(JSON.stringify({{ wsLabel, devChildren, volText, artSrc }}));
process.exit(0);
""",
            encoding="utf-8",
        )

        run_proc = subprocess.run(
            [node_bin, str(harness_script)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert run_proc.returncode == 0, (
            f"Node JS harness failed (rc={run_proc.returncode})\n"
            f"STDOUT: {run_proc.stdout}\nSTDERR: {run_proc.stderr}"
        )
        summary = json.loads(run_proc.stdout.strip())
        assert summary["wsLabel"] == "Live Sync"
        assert summary["devChildren"] >= 2


def test_cli_full_workflow_against_live_server(live_server: LiveServer) -> None:
    """Run cli/atvctl.py subprocesses end-to-end against the live HTTP server."""
    url = live_server.base_url

    # 1. status (disconnected)
    res = _run_cli(url, "status")
    assert res.returncode == 0, res.stderr
    status_0 = json.loads(res.stdout)
    assert status_0["mode"] == "simulated"
    assert status_0["connected"] is False

    # 2. scan (also verify ATV_SERVER_URL env var support)
    res = _run_cli(url, "scan", "--timeout", "1.0", use_env_url=True)
    assert res.returncode == 0, res.stderr
    devices = json.loads(res.stdout)
    assert any(d["id"] == "sim-living-room-atv" for d in devices)

    # 3. pair with wrong PIN -> exit code 1
    bad_pair = _run_cli(url, "pair", "sim-living-room-atv", "--pin", "9999")
    assert bad_pair.returncode != 0
    assert "Error:" in bad_pair.stderr

    # 4. pair with valid PIN 1234 -> exit code 0
    good_pair = _run_cli(url, "pair", "sim-living-room-atv", "--pin", "1234")
    assert good_pair.returncode == 0, good_pair.stderr
    # stdout has a status message line followed by JSON device object
    pair_json_start = good_pair.stdout.index("{")
    paired_dev = json.loads(good_pair.stdout[pair_json_start:])
    assert paired_dev["id"] == "sim-living-room-atv"
    assert paired_dev["paired"] is True

    # 5. connect
    conn = _run_cli(url, "connect", "sim-living-room-atv")
    assert conn.returncode == 0, conn.stderr
    conn_state = json.loads(conn.stdout)
    assert conn_state["connected"] is True
    assert conn_state["power_state"] == "on"

    # 6. cmd (navigation, volume, playback)
    cmd_down = _run_cli(url, "cmd", "down")
    assert cmd_down.returncode == 0, cmd_down.stderr
    assert json.loads(cmd_down.stdout)["focus_index"] == 1

    cmd_vol = _run_cli(url, "cmd", "volume_up")
    assert cmd_vol.returncode == 0, cmd_vol.stderr
    assert json.loads(cmd_vol.stdout)["volume"] == 55

    cmd_pause = _run_cli(url, "cmd", "pause", "--action", "single_tap")
    assert cmd_pause.returncode == 0, cmd_pause.stderr
    assert json.loads(cmd_pause.stdout)["now_playing"]["playback_state"] == "paused"

    # 7. type
    typed = _run_cli(url, "type", "Severance Season 2")
    assert typed.returncode == 0, typed.stderr
    assert "Severance Season 2" in json.loads(typed.stdout)["text_history"]

    # 8. apps
    apps = _run_cli(url, "apps")
    assert apps.returncode == 0, apps.stderr
    app_list = json.loads(apps.stdout)
    assert len(app_list) >= 6
    assert any(a["id"] == "com.netflix.Netflix" for a in app_list)

    # 9. launch
    launched = _run_cli(url, "launch", "com.netflix.Netflix")
    assert launched.returncode == 0, launched.stderr
    launched_state = json.loads(launched.stdout)
    assert launched_state["active_app"]["id"] == "com.netflix.Netflix"
    assert launched_state["now_playing"]["app_name"] == "Netflix"

    # 10. status (connected with cumulative state)
    status_1 = _run_cli(url, "status")
    assert status_1.returncode == 0, status_1.stderr
    st = json.loads(status_1.stdout)
    assert st["connected"] is True
    assert st["volume"] == 55
    assert st["active_app"]["id"] == "com.netflix.Netflix"
    assert "Severance Season 2" in st["text_history"]

    # 11. disconnect
    disc = _run_cli(url, "disconnect")
    assert disc.returncode == 0, disc.stderr
    assert json.loads(disc.stdout)["connected"] is False

    # 12. guarded cmd after disconnect -> non-zero exit
    err_cmd = _run_cli(url, "cmd", "play")
    assert err_cmd.returncode != 0
    assert "Error:" in err_cmd.stderr
