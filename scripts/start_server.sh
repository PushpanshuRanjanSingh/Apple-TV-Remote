#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
HOST="${ATV_HOST:-0.0.0.0}"
PORT="${ATV_PORT:-8765}"
INTERNAL_PORT="${ATV_INTERNAL_PORT:-8766}"
MODE="${ATV_BACKEND_MODE:-pyatv}"
NODE_BIN="$(command -v node || echo /usr/local/bin/node)"

cd "${REPO_ROOT}"

LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "")"
echo "Starting Apple TV Remote server (mode=${MODE}) on ${HOST}:${PORT}"
echo "  Local URL: http://127.0.0.1:${PORT}"
if [[ -n "${LAN_IP}" ]]; then
  echo "  Network URL: http://${LAN_IP}:${PORT}"
fi

if [[ -x "${NODE_BIN}" && "${HOST}" != "127.0.0.1" ]]; then
  # On macOS 15+, Python.app may be restricted from accepting non-loopback LAN
  # connections by Local Network Privacy; Node exposes 0.0.0.0:PORT cleanly.
  env ATV_HOST="${HOST}" ATV_PORT="${PORT}" ATV_BACKEND_MODE="${MODE}" \
    "${REPO_ROOT}/.venv/bin/uvicorn" backend.server:app --host 127.0.0.1 --port "${INTERNAL_PORT}" &
  UVICORN_PID=$!

  cleanup() {
    kill "${UVICORN_PID}" 2>/dev/null || true
    wait "${UVICORN_PID}" 2>/dev/null || true
  }
  trap cleanup EXIT INT TERM

  ATV_HOST="${HOST}" ATV_PORT="${PORT}" ATV_INTERNAL_HOST="127.0.0.1" ATV_INTERNAL_PORT="${INTERNAL_PORT}" \
    "${NODE_BIN}" "${REPO_ROOT}/scripts/lan_proxy.mjs"
else
  exec env ATV_HOST="${HOST}" ATV_PORT="${PORT}" ATV_BACKEND_MODE="${MODE}" \
    "${REPO_ROOT}/.venv/bin/uvicorn" backend.server:app --host "${HOST}" --port "${PORT}"
fi
