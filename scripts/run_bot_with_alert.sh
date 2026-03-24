#!/usr/bin/env bash
set -euo pipefail

BOT_NAME="${1:-}"
WORKDIR="${2:-}"
ENV_FILE="${3:-}"
PYTHON_BIN="${4:-}"

if [[ -z "${BOT_NAME}" || -z "${WORKDIR}" || -z "${ENV_FILE}" || -z "${PYTHON_BIN}" ]]; then
  echo "Usage: run_bot_with_alert.sh <bot_name> <workdir> <env_file> <python_bin>" >&2
  exit 2
fi

cd "${WORKDIR}"
set +e
"${PYTHON_BIN}" -m bot
exit_code=$?
set -e

# Ignore clean stop and SIGTERM/SIGINT restarts initiated by systemd/admin.
if [[ ${exit_code} -ne 0 && ${exit_code} -ne 130 && ${exit_code} -ne 143 ]]; then
  /root/scripts/notify_telegram.sh "${ENV_FILE}" "❌ ${BOT_NAME} crashed (exit=${exit_code}) on $(hostname)."
fi

exit "${exit_code}"
