#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
VENV_PYTEST="${REPO_ROOT}/.venv/bin/pytest"

if [[ ! -x "${VENV_PYTEST}" ]]; then
  echo "Error: pytest not found at ${VENV_PYTEST}. Create .venv and install dev dependencies first." >&2
  exit 1
fi

cd "${REPO_ROOT}"

UNIT_RC=0
INT_RC=0
UNIT_SUMMARY="not run"
INT_SUMMARY="not run"

extract_summary() {
  local log_file="$1"
  local line
  line="$(grep -E '[0-9]+ (passed|failed|skipped|error|errors)' "${log_file}" | tail -n 1 || true)"
  if [[ -z "${line}" ]]; then
    echo "no summary line"
  else
    echo "${line}"
  fi
}

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

UNIT_LOG="${TMP_DIR}/unit.log"
INT_LOG="${TMP_DIR}/integration.log"

echo "=== Running Unit Tests (tests/unit) ==="
if [[ -d "${REPO_ROOT}/tests/unit" ]]; then
  "${VENV_PYTEST}" tests/unit -v 2>&1 | tee "${UNIT_LOG}"
  UNIT_RC=${PIPESTATUS[0]}
  UNIT_SUMMARY="$(extract_summary "${UNIT_LOG}")"
else
  echo "Warning: tests/unit directory does not exist." >&2
  UNIT_RC=1
  UNIT_SUMMARY="missing tests/unit"
fi

echo ""
echo "=== Running Integration Tests (tests/integration) ==="
if [[ -d "${REPO_ROOT}/tests/integration" ]]; then
  "${VENV_PYTEST}" tests/integration -v 2>&1 | tee "${INT_LOG}"
  INT_RC=${PIPESTATUS[0]}
  INT_SUMMARY="$(extract_summary "${INT_LOG}")"
else
  echo "Warning: tests/integration directory does not exist." >&2
  INT_RC=1
  INT_SUMMARY="missing tests/integration"
fi

echo ""
echo "================ Test Summary ================"
echo "Unit Tests        (rc=${UNIT_RC}): ${UNIT_SUMMARY}"
echo "Integration Tests (rc=${INT_RC}): ${INT_SUMMARY}"
echo "=============================================="

if [[ ${UNIT_RC} -ne 0 || ${INT_RC} -ne 0 ]]; then
  exit 1
fi

exit 0
