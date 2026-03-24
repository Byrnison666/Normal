#!/usr/bin/env bash
set -euo pipefail

check_one() {
  local service="$1"
  local env_file="$2"

  if systemctl is-active --quiet "${service}"; then
    return 0
  fi

  local host
  host="$(hostname)"
  /root/scripts/notify_telegram.sh "${env_file}" "⚠️ ${service} is down on ${host}. Restarting..."
  systemctl restart "${service}" || true
  sleep 2
  if systemctl is-active --quiet "${service}"; then
    /root/scripts/notify_telegram.sh "${env_file}" "✅ ${service} restarted successfully on ${host}."
  else
    /root/scripts/notify_telegram.sh "${env_file}" "❌ ${service} failed to restart on ${host}. Check journalctl -u ${service}."
  fi
}

check_one "bot1.service" "/root/Bot1/.env"
check_one "bot2.service" "/root/Bot2/.env"
