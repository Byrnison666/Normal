#!/usr/bin/env bash
set -euo pipefail

ENV_FILE="${1:-}"
TEXT="${2:-Service alert}"

if [[ -z "${ENV_FILE}" || ! -f "${ENV_FILE}" ]]; then
  exit 0
fi

BOT_TOKEN="$(awk -F= '$1=="BOT_TOKEN"{sub(/^[ \t]+/,"",$2); print $2}' "${ENV_FILE}" | tail -n 1)"
ADMIN_ID="$(awk -F= '$1=="ADMIN_ID"{sub(/^[ \t]+/,"",$2); print $2}' "${ENV_FILE}" | tail -n 1)"

if [[ -z "${BOT_TOKEN}" || -z "${ADMIN_ID}" ]]; then
  exit 0
fi

curl -sS -X POST "https://api.telegram.org/bot${BOT_TOKEN}/sendMessage" \
  -d "chat_id=${ADMIN_ID}" \
  --data-urlencode "text=${TEXT}" \
  | logger -t bot-alert || true
