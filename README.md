# ППР Intelligence Hub

Локальный прототип для сотрудников ППР. Ход разработки и ограничения — в `docs/STATUS.md`. Исходная инструкция задания сохранена в `CODEX_START.md`.

Для GitHub Codespaces подготовлены автозапуск Docker Compose, единая HTTPS-ссылка и пароль на весь сайт. Инструкция для команды и условия бесплатной квоты — [docs/CODESPACES.md](docs/CODESPACES.md). Начальный режим — DEMO, платные API заблокированы.

С Docker Desktop (Linux-контейнеры/WSL2) запустите `start.bat` и откройте `http://127.0.0.1:3000`. `stop.bat` останавливает контейнеры с сохранением данных. Для разработки без Docker: Python 3.13 и Node.js 24; из корня `python -m venv .venv`, `.venv\Scripts\python -m pip install -r backend\requirements-test.txt`, `.venv\Scripts\python -m backend.bootstrap`, `.venv\Scripts\python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000`. В отдельном терминале из `frontend` выполните `npm ci` и `npm run dev`. API-ключ не требуется.

Если на текущем ПК доступен только Node, для локальной проверки npm подготовлен в `.local/npm/`: из корня можно выполнить `node .local/npm/package/bin/npm-cli.js --prefix frontend run dev`. Папка `.local/` — локальная, в репозиторий и образы не входит.

## Настройка и резервные копии

Для временного удалённого показа учебной базы используйте `start-tunnel.bat` и `stop-tunnel.bat`. Запуск требует подтверждения; [инструкция по Quick Tunnel](docs/TUNNEL.md).

- Для поиска по смыслу выполните `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/prepare-model.ps1` до старта. Без модели доступен поиск по тексту.
- Первого администратора создайте через `docker compose exec backend python -m backend.admin_auth` или `.venv\Scripts\python -m backend.admin_auth` в SQLite-профиле, затем откройте «Администрирование». Пароль вводится в терминале без отображения. Гостевые функции доступны сразу.
- `backup.bat` сохраняет копию на ПК; `restore.bat ПУТЬ_К_ZIP` запрашивает подтверждение. Инструкция и проверка автономной поставки — [docs/OFFLINE.md](docs/OFFLINE.md).
- Новые источники добавляются через форму или импорт CSV/JSON; до проверки внешние записи остаются `pending`. Настройка Figma: [docs/DESIGN.md](docs/DESIGN.md). Не добавляйте оригиналы и данные в Git.
- Проверьте локальный запуск: `.venv\Scripts\python -m pytest -q --allow-hosts=127.0.0.1,::1` и `.venv\Scripts\python scripts/smoke.py`. Проверки не требуют ключей.

## Содержание
- `MASTER_PROMPT.md` — утвержденная спецификация, архитектура, контракты, UX, правила ИИ, приемка. Это основной источник требований.
- `AGENTS.md` — короткие постоянные инструкции разработчику Codex. Должен лежать в корне репозитория.
- `prompts/01–08` — последовательные задания без платных API.
- `prompts/09-live-verification.md` — отдельная финальная проверка реальной интеграции.
- `prompts/10-figma-sources.md` — инструкция интеграции будущих материалов (можно применить после готовности макета/списка, не блокирует разработку).

Локальный DEMO проверен на Windows с SQLite и Docker Desktop; протоколы приёмки — в `docs/TEST_REPORT.md`. Адаптеры ИИ проверяются только на имитациях. Реальная точность, полнота, работа ключа и стоимость еще не подтверждены. [Переносимый промпт](docs/CASE_PROMPT.md) и [паспорт кейса](docs/CASE_ACCEPTANCE.md) подготовлены для отдельного запуска.
