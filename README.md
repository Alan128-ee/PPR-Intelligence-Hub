# ППР Intelligence Hub

Информационно-аналитическая платформа для мониторинга публикаций, проверки источников, аналитики и подготовки дайджестов ППР. Интерфейс и отчёты — на русском языке.

## Запуск в GitHub Codespaces

1. Создайте Codespace из ветки `main` закрытого репозитория.
2. Дождитесь автоматического запуска Docker Compose.
3. Откройте опубликованный порт `3000` по выданной GitHub HTTPS-ссылке.

Codespaces запускает frontend, backend, worker, PostgreSQL и Redis. Подробная инструкция: [docs/CODESPACES.md](docs/CODESPACES.md).

Секреты не хранятся в репозитории. При необходимости LIVE-режима ключ `DEEPSEEK_API_KEY` подключается через GitHub Codespaces Secrets. Расписание платных обновлений по умолчанию выключено; каждый ручной LIVE-запуск требует подтверждения и ограничен серверным бюджетом.

## Локальный запуск

Требуется Docker Desktop с Linux-контейнерами:

```powershell
docker compose up -d --build --wait
```

Откройте `http://127.0.0.1:3000`. Остановка без удаления данных:

```powershell
docker compose stop
```

Для подготовки локальной модели семантического поиска до первого запуска выполните:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/prepare-model.ps1
```

Без модели остаётся доступен полнотекстовый поиск.

## Основные компоненты

- `frontend/` — Next.js, TypeScript и Tailwind;
- `backend/` — FastAPI, сбор, проверка, аналитика и экспорт;
- `ai_prompts/` — рабочие версионируемые промпты приложения;
- `knowledge/` и `templates/` — база знаний и шаблоны экспорта;
- `compose.yaml` — локальный запуск;
- `compose.codespaces.yaml` — настройки Codespaces;
- `.devcontainer/` — автоматический запуск Codespace;
- `tests/` — бесплатные тесты с fake provider и HTTP mock.

PostgreSQL, Redis и backend не публикуются напрямую. Frontend обращается к API через same-origin proxy. Данные сохраняются в Docker volumes; обычная остановка сервисов их не удаляет.

## Проверка

```powershell
python -m pytest -q --allow-hosts=127.0.0.1,::1
npm ci --prefix frontend --no-audit --no-fund
npm run lint --prefix frontend
npm run typecheck --prefix frontend
docker compose config --quiet
```

Тесты не должны обращаться к платному API. Дополнительные документы: [архитектура и дизайн](docs/DESIGN.md), [безопасность](docs/SECURITY_REVIEW.md), [протокол испытаний](docs/TEST_REPORT.md), [приёмка кейса](docs/CASE_ACCEPTANCE.md).
