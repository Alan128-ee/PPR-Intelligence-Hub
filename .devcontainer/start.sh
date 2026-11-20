#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")/.."
umask 077
mkdir -p .local/codespaces
exec 9>.local/codespaces/start.lock
flock -w 600 9 || { echo 'Другой запуск ещё не завершён.' >&2; exit 1; }
trap 'echo "Запуск DEMO не завершён. Проверьте: bash .devcontainer/compose.sh ps; bash .devcontainer/compose.sh logs --tail 40" >&2' ERR
ready=0
for ((attempt=0; attempt<60; attempt++)); do
  if docker info >/dev/null 2>&1; then ready=1; break; fi
  sleep 2
done
[[ "$ready" == 1 ]] || { echo 'Docker Engine не готов.' >&2; exit 1; }
python .devcontainer/prepare.py
python scripts/prepare-model.py
# Образы собираются последовательно, 1 CPU для Next.js. Повторный запуск использует кэш.
bash .devcontainer/compose.sh --parallel 1 build backend frontend
bash .devcontainer/compose.sh --profile manual-live up -d --no-build --wait --wait-timeout 240
# Перечитать код шлюза и секрет доступа: Compose не отслеживает их содержимое.
bash .devcontainer/compose.sh up -d --no-build --no-deps --force-recreate --wait --wait-timeout 90 gateway
bash .devcontainer/compose.sh exec -T backend python - <<'PY'
import json
from urllib.request import urlopen
from backend.ai import require_paid_access
with urlopen('http://127.0.0.1:8000/api/status', timeout=5) as response:
    state = json.load(response)
assert state['mode'] in ('DEMO','LIVE')
# Ручной платный сбор разрешается только сохранённой настройкой владельца; старт его не запускает.
try:
    require_paid_access()
except PermissionError:
    print('DEMO готов. Платный транспорт заблокирован.')
else:
    raise SystemExit('Платный транспорт должен оставаться заблокированным.')
PY
echo 'Откройте порт 3000 во вкладке Ports. Логин: team.'
echo 'Пароль: python .devcontainer/prepare.py --show-password (или секрет PPR_TEAM_PASSWORD).'
echo 'Порт остаётся private. Инструкция команды: docs/CODESPACES.md.'
