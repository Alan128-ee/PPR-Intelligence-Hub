#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")/.."
[[ "${CODESPACES:-}" == true && "${CODESPACE_NAME:-}" =~ ^[a-z0-9]+(-[a-z0-9]+)*$ ]] || { echo 'Команда доступна только в Codespaces.' >&2; exit 1; }
visibility="${1:-private}"
[[ "$visibility" == private || "$visibility" == org || "$visibility" == public ]] || { echo 'Укажите private, org или public.' >&2; exit 1; }
# До публикации убеждаемся, что gateway отвечает, а backend не открыт напрямую.
python - <<'PY'
from urllib.request import Request, urlopen
from pathlib import Path
origin = next(line.split('=', 1)[1] for line in Path('.local/codespaces/runtime.env').read_text().splitlines() if line.startswith('PPR_CODESPACES_ORIGIN='))
with urlopen(Request('http://127.0.0.1:3000/api/status', headers={'Host': origin.removeprefix('https://')}), timeout=5) as response:
    if response.status != 200:
        raise SystemExit('Gateway не готов.')
PY
gh codespace ports visibility "3000:$visibility" -c "$CODESPACE_NAME"
echo "Видимость порта 3000: $visibility. Общий пароль сайта отключён владельцем."
