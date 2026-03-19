#!/usr/bin/env bash
set -euo pipefail
cd /root
TOKEN_FILE="/root/.github_pat"
if [[ ! -f "$TOKEN_FILE" ]]; then
  echo "Нет файла $TOKEN_FILE — создай его и вставь токен одной строкой."
  exit 1
fi
TOKEN=$(head -1 "$TOKEN_FILE" | tr -d '\r\n')
if [[ -z "$TOKEN" ]] || [[ "$TOKEN" == PASTE_YOUR_TOKEN_HERE ]]; then
  echo "В $TOKEN_FILE должен быть реальный токен (одна строка, без пробелов в конце)."
  exit 1
fi
AUTH_REMOTE="https://Byrnison666:${TOKEN}@github.com/Byrnison666/Normal.git"

echo "Тянем main с GitHub и объединяем с локальной веткой..."
git pull "$AUTH_REMOTE" main --allow-unrelated-histories --no-rebase --no-edit

echo "Отправляем на GitHub..."
git push "$AUTH_REMOTE" main:main

echo "Готово. Удали токен: rm -f $TOKEN_FILE"
