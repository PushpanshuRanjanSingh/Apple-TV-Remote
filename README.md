# Apple TV Controller (macOS & tvOS 27.x)

A full-stack Apple TV remote control system built for Intel macOS (15.7.9) targeting Apple TV devices on tvOS 27.x. Includes a FastAPI + WebSocket backend, a macOS-inspired dark glassmorphic Web Remote UI, a Python CLI (`atvctl`), a real `pyatv` hardware adapter, and a deterministic `SimulatedAppleTVBackend` for offline testing.

## Project Structure

- `backend/models.py` — Pydantic v2 schemas and `CommandName` enum
- `backend/controller.py` — Abstract `AppleTVBackend`, `PyATVBackend` (mDNS scan, Companion/AirPlay SRP PIN pairing, credential persistence, keepalive reconnect), and `SimulatedAppleTVBackend`
- `backend/server.py` — FastAPI server (`create_app(backend=None)`), WebSocket `/ws` live state hub, and static frontend serving
- `frontend/` — `index.html`, `styles.css`, `app.js` glassmorphic Web Remote UI with Mac keyboard shortcuts
- `cli/atvctl.py` — CLI client (`scan`, `pair`, `connect`, `disconnect`, `cmd`, `type`, `apps`, `launch`, `status`)

## Setup

Create and activate the virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Real Hardware Support (`pyatv`)

`pyatv>=0.18.0` is included in `requirements.txt` and verified on Python 3.15.2 (building `cryptography` and `zeroconf` wheels if needed). `PyATVBackend` also imports `pyatv` lazily at runtime so environments without `pyatv` installed receive a clear `BackendUnavailableError` (HTTP `503`) while `SimulatedAppleTVBackend`, the Web UI, CLI, and test suite continue to operate normally.

## Running the Server

To listen on **both localhost and your same Wi-Fi/LAN network** (port `8765`):

```bash
./scripts/start_server.sh
```

Or run Uvicorn directly:

```bash
.venv/bin/uvicorn backend.server:app --host 0.0.0.0 --port 8765
```

Then open [http://127.0.0.1:8765](http://127.0.0.1:8765) on your Mac, or `http://<your-mac-ip>:8765` from another device on the same network.

### Run

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
ATV_BACKEND_MODE=pyatv .venv/bin/uvicorn backend.server:app --host 0.0.0.0 --port 8765
```

Environment variables:
- `ATV_HOST`: bind address (default: `0.0.0.0`)
- `ATV_PORT`: port number (default: `8765`)
- `ATV_BACKEND_MODE`: `simulated` (default) or `pyatv`
- `ATV_CREDENTIALS_PATH`: custom JSON path for saved hardware pairing credentials (default: `~/.apple_tv_controller/credentials.json`)
- `ATV_REMOTE_NAME`: display name shown on Apple TV during pairing (default: `Pushpanshu's Server`)
- `ATV_SERVER_URL`: default server URL for `cli/atvctl.py` (default: `http://127.0.0.1:8765`)

## Simulator Defaults

- Primary device: `Living Room Apple TV` (`id`: `sim-living-room-atv`, tvOS `27.2`)
- Secondary device: `Bedroom Apple TV` (`id`: `sim-bedroom-atv`, tvOS `27.2`)
- Pairing PIN: `1234`
- Preinstalled apps: `Apple TV+`, `YouTube`, `Netflix`, `Prime Video`, `Spotify`, `Settings`

## CLI (`atvctl`) Usage

Against a running server:

```bash
.venv/bin/python cli/atvctl.py scan
.venv/bin/python cli/atvctl.py pair sim-living-room-atv --pin 1234
.venv/bin/python cli/atvctl.py connect sim-living-room-atv
.venv/bin/python cli/atvctl.py cmd volume_up
.venv/bin/python cli/atvctl.py type "Severance"
.venv/bin/python cli/atvctl.py apps
.venv/bin/python cli/atvctl.py launch com.spotify.client
.venv/bin/python cli/atvctl.py status
```

Direct backend execution (`--backend simulated` or `--backend pyatv`):

```bash
.venv/bin/python cli/atvctl.py --backend simulated scan
```

## Mac Keyboard Shortcuts (Web UI)

- `Arrow Keys`: D-Pad navigation (`up`, `down`, `left`, `right`)
- `Enter`: Select
- `Escape`: Menu / Back
- `Space`: Play / Pause
- `H`: Home
- `+` / `-`: Volume Up / Down

## REST & WebSocket API

- `GET /api/health` — Server health, active mode, connection status, and `pyatv_available`
- `POST /api/mode` — Switch between `{"mode": "simulated"}` and `{"mode": "pyatv"}`
- `GET /api/devices` — Discover Apple TVs (`?timeout=3.0`)
- `POST /api/devices/{device_id}/pair/start` — Begin PIN pairing
- `POST /api/devices/{device_id}/pair/finish` — Finish PIN pairing (`{"pin": "1234"}`)
- `POST /api/devices/{device_id}/connect` — Connect to a paired device
- `POST /api/devices/{device_id}/disconnect` — Disconnect from active device
- `GET /api/state` — Fetch current `ControllerState`
- `GET /api/artwork` — Serve current Now Playing cover artwork (`image/svg+xml` in Simulator, native image bytes in `pyatv`)
- `POST /api/command` — Execute `CommandRequest` (`{"command": "up", "action": "single_tap"}`)
- `POST /api/text` — Send `TextInputRequest` (`{"text": "...", "clear_existing": false}`)
- `GET /api/apps` — List installed apps
- `POST /api/apps/launch` — Launch app (`{"app_id": "..."}`)
- `WS /ws` — Streams `ControllerState` JSON snapshots on connect and every state change
