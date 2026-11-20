# Отчет проверок

## 01 — Каркас

- `python -m pip install -r backend/requirements-test.txt`: установка из PyPI прошла после разрешения сети, `python -m pip check` — конфликтов нет.
- Первый `pytest -q --disable-socket`: 1 прошел, 2 ошибки. Windows asyncio создает loopback socketpair. Повтор `python -m pytest -q --allow-hosts=127.0.0.1,::1`: 3 прошли; предупреждение Starlette о TestClient/httpx. Сетевой egress тестам не разрешен.
- `python -m alembic upgrade head --sql`: генерация SQL SQLite прошла; миграция SQLite и повторная загрузка seed проверены тестом.
- Docker CLI отсутствует. На Windows с запущенным Docker Desktop: `docker compose config --quiet`, `docker compose up -d --build --wait`, `docker compose ps`, `docker compose exec backend python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health/ready').read().decode())"`, `docker compose restart backend worker`, `curl.exe -f http://127.0.0.1:3000/api/news`. SHA и стартовый набор должны остаться прежними.

## 02 — Интерфейс

- `npm run typecheck`: первоначальная запись `.tsbuildinfo` была заблокирована. Отключено incremental для отдельной проверки; повтор прошел. `npm run lint`: первоначально 2 предупреждения устранены. `npm run build`: успешная сборка Next.js 16.4.6.
- `node frontend/node_modules/@playwright/test/cli.js test --config frontend/playwright.config.ts` с установленным Edge: 2 прошли, маршруты, фокус, данные API и отсутствие внешних запросов.

## 03–04 — Сбор и ИИ

- `python -m pytest -q --allow-hosts=127.0.0.1,::1`: 5 прошли после сборщика; 7 прошли после адаптеров и извлечения документов. Из 9 проверенных fixture-страниц создано 4 события, повтор — 0 новых версий; 2 независимых локальных подтверждения у одного события, статус охвата частичный. Проверены редирект на loopback, отмена в очереди, неподтвержденный ID, 402/429/307, закрытые данные и отклонение неверного PDF.
- Контракты сверены с публичной документацией DeepSeek: Chat Completions, `/v1/tools/search`, `/v1/tools/fetch`, `/responses`. Только mock, без ключа и реальной верификации.

## 05 — Поиск

- Загружен `Xenova/multilingual-e5-small` ревизии `ae61bf0193ce3851dc8a45147e459b04ed783d8a`. Прочитан ONNX, входы int64, выход 384; веса `f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193` совпадают с опубликованным SHA-256. PostgreSQL FTS и индекс HNSW не исполнены на СУБД в данной среде.
- 9 тестов прошли, включая реальную семантику CPU на двух русских текстах, отсутствие модели, фильтры и статистику без запроса.

## 06 — Экспорт

- Повтор `python -m pytest -q --allow-hosts=127.0.0.1,::1`: 11 прошли. HTML-only, добавление PPTX с оригинальным шаблоном, совпадение хэша/ID, XML/ZIP, гиперссылки, повторное открытие архива, пустой файл и autoescape. На этапе 08 установка PowerPoint найдена вне PATH, визуальная проверка выполнена ниже.

## 07 — Администрирование

- `python -m pytest -q --allow-hosts=127.0.0.1,::1`: 13 прошли на этапе 07; в финальный набор добавлены проверка прав на задачи копирования, точный origin, срок аренды задачи, бюджет, импорт и fake clock для пропущенного backup. Фальшивый ключ записывается зашифрованным, ответ возвращает маску, тест подключения и LIVE отклоняются. Для проверки восстановления использована отдельная временная SQLite и изолированное файловое хранилище.
- Хэш копии и каждого файла сверяются; копия перед восстановлением создается. Ключ шифрования, сессии и хэш пароля администратора не входят в новые копии. Логи очищаются по 90 дням; новости старше трех лет переводятся в архив без удаления. Файлы старых выпусков и копий автоматически не удаляются.

## 08 — Финальная проверка локального профиля Windows

- `python -m pytest -q --allow-hosts=127.0.0.1,::1`: **17 прошли**. Предупреждение Starlette о `TestClient` и `httpx`; сетевые сокеты допускают только loopback. `python -m pip check`: конфликтов нет.
- `npm run lint`, `npm run typecheck`, `npm run build`: прошли. Сборка при работающем standalone-процессе в Windows дала `EBUSY`; остановка тестового процесса и повторная сборка устранили блокировку.
- Playwright и установленный Edge, `PPR_TEST_URL=http://127.0.0.1:3002`, `PPR_TEST_ADMIN=1`: **4 прошли, 2 намеренно пропущены** (настольные сценарии записи не дублируются в мобильном профиле), финальный повтор 15,5 с. Все маршруты, обновление, поиск и mock-допоиск, архив и оба формата, изоляция резервных копий. Тесты навигации и выпуска не обнаружили внешних запросов; HTML отрисован на странице с перехватом всех запросов.
- `python scripts/smoke.py http://127.0.0.1:3002`: после перезапуска найден исходный снимок выпуска, проверены поиск, сбор и оба файла. Повторный учебный сбор 0,35 с, повторный выпуск из сохраненного снимка 0,29 с; пик рабочего набора Uvicorn с CPU-моделью 614 912 000 байт (~586 МиБ). Это замеры локального DEMO, без оценки Docker или LIVE.
- PowerPoint через COM открыл экспорт в режиме только чтения: 13 слайдов открылись и отрисовались в PNG, у обложки редактируемый текстовый объект. Изображения проверены визуально. SHA-256 предоставленного оригинала до/после — `9270EB254F7A2B2F41DEF0E414200DA52823D29F8EFB4A487D6691E8E502DF21`.
- `python -m alembic upgrade head --sql` с PostgreSQL URL: сгенерированы DDL расширения vector и индексов GIN/HNSW. SQL на PostgreSQL не выполнялся. `scripts/prepare-model.ps1`: обе контрольные суммы совпали, повторной загрузки не было; скрипты PowerShell синтаксически проверены.
- `scripts/build-offline.ps1`: остановился на `docker info`, команда `docker` отсутствует. Не проверены Docker build/config/health, интеграция Redis/PostgreSQL, Windows `backup.bat`/`restore.bat` на контейнерах, CI и автономный запуск после `docker load` на другом ПК. Точные команды: [OFFLINE.md](OFFLINE.md). ZIP с образами не создан.

| Негативная проверка | Локальный результат |
|---|---|
| Future dates, недопустимый URL, редирект mock на loopback | 422 или отказ транспорта |
| 402/429/307, неизвестные evidence ID, закрытые данные | Отклонены mock-адаптером, реальной отправки не было |
| HTML со вставкой тега, ложный PDF, PPTX без формата, путь ZIP за пределы пакета | Escaping или отказ; встроенный лимит разжатого файла не измерялся на максимальном архиве |
| Нет сессии/CSRF, другой origin, запрос гостя к задаче копии, LIVE | Отклонены; браузер сохраняет доступ только администратору |
| 80% и 100% бюджета, повтор задачи, отмена, потеря аренды | Выданы статусы предупреждений; проверены идемпотентность и отказ устаревшему исполнителю |

Открытые проверки после разрешения этапа 09: разрешенные страницы и дата/факт, независимость второго подтверждения, расход/лимиты и ошибки реального провайдера, провайдер при запрете расходов, сверка с ручным эталоном и стабильность трех запусков. Учебный файл и результаты mock не используются как доказательство этих проверок.

### 08 — Контейнерный прогон в локальной виртуальной машине, 18.11.2026

- На Windows 10 Pro 19045 нет Docker Desktop и готовой среды WSL. Для проверки использована временная Alpine Linux x86-64 в QEMU с программной эмуляцией. Никакие компоненты Windows не устанавливались. Docker Engine 29.5.2, Compose 2.40.3. Доступ к машине и интерфейсу приложения — только через loopback.
- `docker compose config --quiet` и `docker compose -f compose.yaml -f compose.offline.yaml config --quiet` прошли. В итоговой автономной конфигурации все семь служб имеют `pull_policy: never`, ни одна не имеет `build`.
- `docker compose up -d --no-build --pull never --wait postgres redis`: оба контейнера healthy. PostgreSQL 16.16, расширение pgvector 0.8.7 доступно, Redis 7.4.12 ответил `PONG`, AOF включён.
- На Windows повторно прошли 17 pytest с сетью, ограниченной loopback, линт и проверка типов. На этапе загрузки скачивались публичные зависимости; вызовов ИИ, в том числе платных, не было.

### 08 — Подготовка нового прогона на Docker Desktop

- `Get-CimInstance Win32_OptionalFeature`: `Microsoft-Windows-Subsystem-Linux` и `VirtualMachinePlatform` отключены (оба `InstallState=2`). `wsl --version` не выводит версию, `wsl --status` вернул 50. Служба `LanmanServer` запущена, тип запуска автоматический. Обычный процесс Windows не имеет токена администратора.
- Официальные установщики Docker Desktop 4.99.0 и WSL 3.0.5 x64 скачаны в `.local/docker-desktop`. Опубликованные SHA-256 совпали, обе подписи Authenticode действительны. Запрошено подтверждение администратора для включения двух компонентов и установки WSL. Установка и перезагрузка не выполнялись.
- Список исходников для ZIP проверен на Windows: 84 файла, в том числе динамические маршруты Next.js. Локальные данные, кэши и оригиналы материалов не входят. Это не проверка содержимого готового ZIP: требуется повторная Linux-сборка Docker Desktop.
- После подтверждения прав администратора выполнены `dism.exe /Online /Enable-Feature /FeatureName:Microsoft-Windows-Subsystem-Linux /All /NoRestart` и та же команда для `VirtualMachinePlatform`; обе операции прошли. Установка подписанного MSI WSL 3.0.5 командой `msiexec /i … /qn /norestart` вернула 0. Общий код сценария 3010 означает обязательную перезагрузку. Перезагрузка и настройка Docker Desktop не запускались. На хосте обнаружен работающий процесс существующей VM, без подключения к ней и без изменения её состояния.

### 08 — Итоговая локальная приёмка на Docker Desktop, 18.11.2026

- После разрешённой перезагрузки Windows (08:00:52 МСК) запущен WSL 2. Docker Desktop 4.99.0 установлен на пользователя (`install --user --backend=wsl-2 --quiet`, код 0), Engine 29.9.3 Linux x86-64 и Compose 5.7.0. Единственный зарегистрированный дистрибутив WSL — собственный `docker-desktop`. Существующая VM QEMU для этой проверки не использовалась.
- Первая сборка потеряла связь с Engine (`no route to host`, RPC EOF). Обычный перезапуск не помог; восстановились после остановки Docker Desktop и перезапуска WSL только после проверки, что иных дистрибутивов нет. Затем `docker compose config --quiet`, автономный `config --quiet`, `build --no-cache backend frontend`, `up -d --no-build --pull never --wait` и миграции с новых томов прошли. Публикация только `127.0.0.1:30308` в проекте приёмки.
- `scripts/check_compose.py`: PostgreSQL 16.16, pgvector 0.8.7, FTS и HNSW индексы, сохранённые векторы, Redis PONG с AOF, ответ Celery и режим DEMO. `scripts/smoke.py --require-semantic`: сбор 1,12 с, выпуск 0,32 с в первом прогоне; поиск исполнил текстовую и семантическую части.
- Повтор на Windows: 17 pytest с разрешённым только loopback, ESLint и проверка типов прошли. Docker frontend выполнил production build. Playwright против Compose: 4 прошли, 2 намеренно пропущены на мобильном профиле; 16,4 с. Проверены навигация, админ-сессия, реальный поток DEMO, отсутствие внешних запросов, архив и HTML/PPTX.
- Первый вызов `backup.bat` обнаружил отсутствие `Get-FileHash` в штатном процессе Windows PowerShell. После замены на потоковый SHA-256 через .NET повтор `backup.bat` и `restore.bat` прошёл на тестовых данных. Найдена защитная копия; после перезапуска backend/worker проверены неизменные ID снимка и SHA-256 обоих файлов. `docker stats --no-stream`: backend ~510 МиБ, worker ~104, frontend ~64, PostgreSQL ~81, Redis ~11, Beat ~39 (срез, не пик).
- `scripts/build-offline.ps1` выполнил `docker image save --platform linux/amd64` четырёх образов. Финальный ZIP после исправления скрипта резервного копирования: `dist/ppr-demo-final-ab47628a/ppr-demo-windows-linux-amd64.zip`, 529 283 447 байт; SHA-256 `0aae638787e5e2f6daa73c047f6717af8002cde873d374f27a08ef6f40df4341`. Все суммы из `SHA256SUMS.txt` совпали после распаковки.
- Автономная репетиция: отдельный временный Docker Engine внутри Docker Desktop, `--network none`, нет внешнего маршрута или адреса; Docker Hub недоступен. Хранилища образов и томов проверены до `docker load`: пусто. После загрузки четырёх образов из финального ZIP `compose up --no-build --pull never --wait` занял 31 с. Прошли сбор, семантический поиск, HTML/PPTX, backup/restore и перезапуск. Снимок и SHA-256 обоих файлов до и после совпали. Не отключалось интернет-соединение всей Windows; сеть отсутствовала у проверочного Engine. Другой физический ПК не проверялся.
- `offline-start.bat` из распакованного финального комплекта запустил на Windows чистый DEMO на `127.0.0.1:3000`. `/api/status`: `DEMO`, `paid_enabled=false`; `/api/admin/setup-status`: администратора нет. Платных вызовов не было, этап 09 не начат.
- На тестовом Compose-проекте при остановленном worker задача попала в `queued`, повтор с тем же ключом вернул тот же ID, отмена сохранилась после старта worker. Гостевой доступ к настройкам дал 401, изменение с сессией без CSRF — 403, включение расходов и тест подключения — 409, будущий период и недопустимый URL источника — 422. Предпросмотр и импорт JSON создали выключенного кандидата `pending`. Счётчики платных вызовов и расходов остались нулевыми.

### Временный удалённый доступ — локальная проверка

- `node scripts/tunnel.mjs check-local`: отдельный Compose на временных томах, только loopback. Из Edge с мобильным viewport проверены 401 без пароля для страниц и API, вход, обновление учебной ленты, поиск, скачивание HTML/PPTX и отказ 404 для админки. Запросов за пределы локального шлюза в браузере не было.
- `node --test scripts/tunnel-gateway.test.mjs`: через локальный HTTP проверен контракт заголовков HTTPS origin, защита паролем, запрет путей и мутаций, отсутствие передачи пароля и cookies, лимиты тела и числа запросов. Это имитация заголовков Cloudflare, а не проверка внешнего HTTPS.
- `stop-tunnel.bat` остановил отдельный Compose; повтор сообщил, что сеанса нет. Основной DEMO на порту 3000 продолжил отвечать с `paid_enabled=false`.
- Публичный cloudflared 2026.11.1 скачан и сверён по SHA-256; запускались только `--version` и `tunnel --help`. Внешняя ссылка не создавалась. Проверка с другого устройства ожидает разрешения.

### Временный удалённый доступ — проверка через Cloudflare

- После явного разрешения владельца запущен `start-tunnel.bat` с подтверждением `OPEN`. В отдельном Compose использованы чистые временные тома и готовые образы. Через внешний HTTPS с ПК проверены 401 для страницы и API без пароля, 200 для страницы, CSS и авторизованного поиска, 404 для административного API и 403 для запроса с другим origin. `/api/status` подтвердил `mode=DEMO` и `paid_enabled=false`. Ссылка и временные учётные данные переданы владельцу для проверки на телефоне; в файлы проекта не внесены.

### Туннель до ручной остановки — 18.11.2026

- По новой явной команде владельца удалён таймер 60 минут в `scripts/tunnel.mjs`. Ожидание идёт до ручного сигнала остановки или завершения cloudflared; запуск после перезагрузки не настраивался.
- `node --check scripts/tunnel.mjs` и `node --test scripts/tunnel-gateway.test.mjs`: успешно, 1 тест защиты прошёл. Проверка непрерывной работы дольше часа не проводилась; отсутствие таймера подтверждено кодом.
- `stop-tunnel.bat` успешно очистил предыдущий временный проект; `start-tunnel.bat` с `OPEN` поднял новый отдельный Compose на чистых временных томах за ~33 секунды. Все сервисы healthy, миграции завершились. Новый процесс сообщил об отсутствии ограничения времени.
- Через новую внешнюю HTTPS-ссылку с ПК: API без пароля — 401, с паролем — 200, страница — 200, административный API — 404; статус `mode=DEMO`, `paid_enabled=false`. Локальный `http://127.0.0.1:3000/api/status` также вернул DEMO без расходов. Сеанс оставлен работать по поручению владельца. Проверка с телефона ожидает подтверждения владельца. Этап 09 не начат.

### Codespaces — DEMO-приёмка 19.11.2026

Проверялось на Windows Docker Desktop и внутри настоящего Linux Dev Container с отдельным Docker Engine. Переменные Codespaces имитировались явно; облачный Codespace, внешний домен GitHub и права команды в GitHub не проверялись.

Изменения: `.devcontainer/` (конфигурация, автозапуск, подготовка секретов, управление Compose, публикация порта и защищённый шлюз), `compose.codespaces.yaml`, `.gitattributes`, backend config/auth/exports, HTML-шаблон, настройки сборки frontend и Playwright, pytest fixtures/tests, подготовка модели Python, smoke, локальный TLS-прокси тестов, CI, список исходников будущего ZIP, README и инструкции. Миграция БД не нужна: origin и версия рендера хранятся в существующем JSON снимка.

| Проверка | Фактический результат |
|---|---|
| Pytest Windows | `python -m pytest -q --allow-hosts=127.0.0.1,::1`: 21 passed; один StarletteDeprecationWarning о тестовом HTTP-транспорте. |
| Pytest Linux | Та же команда внутри Dev Container с `/home/vscode/.cache/ppr-codespaces-tests/bin/python`: 21 passed за 6,13 с. Включены POSIX-права файлов секретов, сохранение при повторной подготовке, точный origin, Secure cookie, URL-экранирование пароля БД и оба формата с origin из снимка. |
| Шлюзы | `node --test .devcontainer/gateway.test.mjs scripts/tunnel-gateway.test.mjs`: 2 passed на Windows и Linux. Проверены auth всех путей, CSRF, ограничения запросов/тела, редиректы, сохранение админ-cookie и удаление GitHub cookies, Authorization и лишних заголовков перед backend. |
| Frontend | ESLint, TypeScript и Docker production build прошли. Сборка с `PPR_BUILD_CPUS=1`, зависимости используют кэш; параметр сборки перенесён ниже `npm ci`, чтобы не сбрасывать его кэш. |
| Браузер HTTPS + пароль | Playwright в Edge через `scripts/test-codespaces-tls.py`: 4 passed, 2 штатно пропущенных дублирующих мобильных сценария. Проверены все страницы, мобильная навигация, обновление/поиск/допоиск DEMO, архив, HTML/PPTX и админ-вход/выход с реальным backup/download. Финальный повтор после исправлений — 18,3 с. Это локальная имитация TLS-терминации и origin GitHub, не облачная проверка. |
| PostgreSQL/Redis | `scripts/check_compose.py` с двумя Compose-файлами: PostgreSQL 16.16, pgvector 0.8.7, индексы русского FTS/HNSW, сохранённые векторы, Redis PONG/AOF и Celery pong. Неверный пароль PostgreSQL по TCP отклонён. |
| Сбор/поиск/экспорт | `scripts/smoke.py http://127.0.0.1:30319 --origin https://ppr-test-local-3000.app.github.dev --team-password-file .local/codespaces/team-password.txt --require-semantic`: успешно, реальные FTS и локальная модель; HTML и PPTX скачаны через общий шлюз. Учебный охват partial не выдаётся за реальный. |
| Секреты и права | Удалён доступ trust в облачном профиле, пароль БД передаётся файлом. API без общего пароля — 401; админ-настройки без админ-сессии — 401; чужой origin и отсутствие CSRF — 403. Mock-ключ в provider DTO не раскрыт; импорт JSON дедуплицирован, источник выключен и pending. |
| Смена пароля | Реально пересоздан только тестовый gateway после смены хэша: прежний случайный пароль дал 401, новый — 200 и DEMO. Значения паролей в отчёт не внесены. |
| Расходы и сеть | LIVE и тест подключения — 409. `require_paid_access()` завершился PermissionError. Попытка TCP-соединения из backend с бесплатным публичным адресом 1.1.1.1:443 заблокирована сетью; к платным API соединения не выполнялись. `/api/admin/usage`: calls=0, cost_rub=0. |
| Локальный и offline профили | `docker compose --env-file .env.example -f compose.yaml config --quiet` и вариант с `compose.offline.yaml`: прошли. Основной локальный DEMO и ранее разрешённый туннель не перенастраивались. Старый автономный ZIP не пересобирался; allowlist будущей поставки дополнен новыми исходниками и проверен на существование файлов и исключение локальных секретов/материалов. |

При проверке обнаружена ошибка HTML: ссылки на учебные подтверждения были жёстко привязаны к `127.0.0.1:3000`. Исправлено: новый снимок сохраняет `public_origin` и `render_version=2`; HTML и PPTX используют один origin снимка. Старые архивные файлы не перезаписаны. Повторные unit, smoke и E2E прошли. Исправлена также смена read-only secret-файла на Windows; повторный тест прошёл.


Дополнительно проверена подготовка модели при `umask 077`: публичный каталог получает 0755, файлы 0644, чтобы backend UID 10001 мог читать модель, которую готовит пользователь Codespaces UID 1000. Уже доступные Windows bind mounts не требуют chmod от чужого владельца. Добавлен регрессионный тест; финальные Windows/Linux прогоны — 21 passed. Реальный отдельный контейнер UID 10001 без сети прочитал модель из Linux-каталога UID 1000 и вычислил вектор размерности 384. Предупреждение ONNX о недоступной GPU не мешало CPU-вычислению.

#### Настоящий Dev Container и повторное открытие

- Официальный CLI 0.90.0 прочитал конфигурацию; наличие образа `mcr.microsoft.com/devcontainers/python:3.3.3-3.13-bookworm` подтверждено manifest inspect. Feature Docker-in-Docker 4.1.3, Node и GitHub CLI установлены. Внутри: Python 3.13.18, Node 24.22.3, Moby 29.9.3, Compose 5.8.0. При первичной установке Microsoft-репозиторий не отдал пакет Compose; официальный feature успешно завершил fallback-установку. Это загрузка публичных зависимостей, не обращение к AI API.
- В `.local/codespaces-rehearsal` подготовлена отдельная копия только исходников, инструкций и публичной модели; оригиналы материалов и рабочие данные не переносились. Реальная команда: `node .local/npm/package/bin/npm-cli.js exec --yes --package @devcontainers/cli@0.90.0 -- devcontainer up --workspace-folder C:/project/PPR-Intelligence-Hub/.local/codespaces-rehearsal --remote-env CODESPACES=true --remote-env CODESPACE_NAME=ppr-test-rehearsal --remote-env GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN=app.github.dev`.
- `postStartCommand` самостоятельно собрал образы, применил миграции и поднял все компоненты; CLI вернул `outcome=success`. Проверены Linux-сценарии через `bash -n` и подготовка модели через Python. Отдельно загрузка модели в пустую `.local/codespaces/model-download` завершилась с верными SHA-256 обоих файлов.
- После smoke контейнер разработки остановлен и открыт той же командой CLI повторно. Снова автоматически выполнился `postStartCommand`, все службы готовы, статус DEMO/paid_enabled=false и запрет платного транспорта проверены кодом сценария. Повтор занял примерно 77 с с прогретыми образами; первый запуск зависит от сети и подготовки features, не является гарантией времени Codespaces.
- Повтор `smoke.py --require-semantic` и `check_compose.py` внутри Dev Container прошёл. До/после совпали ID снимка `12abdbb4-6f0e-4e30-afca-c6f1de63f64e`, snapshot SHA-256 `081c3fb9dde34d894ebe84ac8d00d71ed708177f991a60589cd600a3bc39b760`, HTML `2077e6a02cdd0bda8aece95176bf44b6ec68431bc715175859e80771ff750d77`, PPTX `1b549120e5a242c209a11f0b9347912d3c16e2d8ff7621a072e989f492ef17cd`.
- Отдельный полный restart Compose на Windows также сохранил ID и SHA-256 снимка и обоих файлов. Срез памяти прогретого тестового профиля: backend ~508 МиБ, worker ~125, frontend ~78, PostgreSQL ~37, Redis ~10, Beat ~50, gateway ~32 — суммарно ~839 МиБ. Это срез после smoke, не максимум. Лимиты памяти работающих служб — 3328 МиБ; мигратор дополнительно до 384 МиБ на старте. Машина GitHub 2 cores/8 GB реально не арендовалась.

Ограничения: не проверены фактическая выдача внешней ссылки GitHub, OAuth на private/org-порту, политика организации, доставка GitHub Secrets, расход квоты аккаунта и доступ коллеги/телефона через GitHub. Для этого нужно создать Codespace из закрытого репозитория по `docs/CODESPACES.md`. Push, публикация и облачные ресурсы не создавались. Изменения CI подготовлены и YAML проверен, workflow в GitHub не запускался. DeepSeek проверен только HTTP mock; этап 09 не начат.

После проверки отдельный Compose-профиль и тестовый Dev Container остановлены, тома сохранены. Локальный TLS-прокси закрыт. Основной DEMO на 127.0.0.1:3000 ответил `mode=DEMO`, `paid_enabled=false`; ранее разрешённый отдельный проект туннеля не останавливался.

### Дополнительная проверка безопасности размещения — 19.11.2026

- Шлюз принимает только маршруты приложения/API и статические ресурсы Next.js. Даже с паролем команды пути backend/config, .git, .env, Compose, хранилища, приватных материалов и source maps возвращают 404 до обращения к приложению. Production browser source maps явно выключены. Скомпилированный клиентский JavaScript по назначению доступен браузеру; Python backend и серверные файлы не публикуются.
- `node --test .devcontainer/gateway.test.mjs scripts/tunnel-gateway.test.mjs`: 2 passed, включая закрытые и кодированные пути.
- `scripts/audit_remote.py` на отдельном локальном Compose: 56 проверок прошли. Использовалась сессия приложения без сессии GitHub. Проверены 401 без пароля, 404 для файлов проекта, административные права/CSRF/Secure cookies, отказ LIVE и AI test, приватный учебный документ-canary и закрытое скачивание резервной копии. Режим DEMO, платные счётчики нулевые. Это локальный прогон; доступность через настоящий GitHub-домен ещё не подтверждена.
- `scripts/prepare_publish.py` формирует отдельную копию по разрешённому списку и проверяет признаки секретов, symlinks и двоичные документы. Локальные данные/ключи/кэши/оригиналы исключены. Контрольный manifest сохраняется только в .local/deployment.
- Репозиторий https://github.com/Alan128-ee/PPR-Intelligence-Hub создан закрытым, private=true подтверждено API. Автоматические Actions выключены для предотвращения расхода квоты. Загрузка и Codespace ожидают штатного расширения авторизации GitHub и проверки остатка бесплатной квоты.

### Облачная приёмка Codespaces

Репозиторий Alan128-ee/PPR-Intelligence-Hub создан private, исходники проверены allowlist/сканером секретов и загружены. Actions отключены. Перед созданием подтверждены GitHub Free и пустой usageItems Codespaces за ноябрь. Рабочая среда ppr-demo-team-wvrjj7v7px77hgxvv: basicLinux32gb, 2 CPU/8 GB, idle timeout 30 минут. Первая тестовая среда остановлена без удаления.
Реальный автозапуск поднял PostgreSQL/pgvector, Redis, backend, worker/Beat, frontend и gateway. Облачный smoke подтвердил семантический поиск и HTML/PPTX. Внешний HTTPS-аудит без сессии GitHub: 53 проверки прошли, включая закрытые файлы, роли администратора, приватный учебный документ и backup. Настольный и мобильный чистые браузеры прошли 9 разделов; настольный дополнительно обновление, поиск, выпуск и скачивание обоих форматов. При первом посещении GitHub показывает Continue; вход GitHub не нужен.
Исправлено штатное преобразование Origin прокси GitHub: локальный Origin принимается только с локальным Host, точным forwarded-host текущего Codespace и HTTPS; чужой Origin отклоняется. Backend получает канонический origin, CSRF и Secure/HttpOnly/SameSite cookies сохранены. Внешний тест учитывает несколько Set-Cookie и отклонение traversal самим GitHub статусом 400. Карты исходников выключены; серверные пути закрыты даже паролем команды.
Автоматический контроль запретил отдельную попытку негативного PATCH paid_enabled=true; она не выполнялась повторно. Вместо неё проверены выключенный режим и нулевые счётчики чтением; код платного транспорта безусловно блокирует реальные вызовы. Этап 09 не начат. Пароли и ключи в репозиторий/отчёт не внесены. Исходники backend по анонимному raw GitHub URL дали 404. Клиентский JavaScript по назначению доступен браузеру.

### Вход администратора: Codespaces и обычный Docker — 20.11.2026

- Исходное воспроизведение: GET /api/admin/me 401 (ожидаемо до входа), setup-status 200, POST login 403 text/plain от шлюза; интерфейс скрывал причину общей ошибкой. После перезапуска актуального шлюза POST login 200. Точная причина расхождения старого процесса не доказана.
- Ошибки шлюза теперь JSON detail.code/detail.message; регрессионный тест проверяет понятный ответ 403 для чужого Origin. Строгая проверка Host/Origin/forwarded-host/HTTPS сохранена; произвольные CORS-домены не разрешались. Прокси Next.js передаёт cookie/CSRF и Set-Cookie через единый /api.
- `node --test .devcontainer/gateway.test.mjs scripts/tunnel-gateway.test.mjs`: 2 passed. В том числе нормализация Codespaces Origin, отклонение чужого домена и HTTP, фильтрация cookies/закрытых файлов.
- `.venv/Scripts/python.exe -m pytest -q --allow-hosts=127.0.0.1,::1`: 21 passed, 1 предупреждение Starlette о deprecated httpx.
- Codespaces: установлен актуальный gateway.mjs, шлюз перезапущен; чистый Edge с общим паролем команды без авторизации GitHub выполнил вход, загрузку настроек, reload и logout (HTTP 200). Cookie ppr_admin: Secure=true, HttpOnly=true, SameSite=Strict, Path=/api/admin. Временная диагностика удалена. `python .local/deployment/remote_ops.py audit`: 53 проверки прошли; секреты/код/данные закрыты, DEMO и выключенные платные запросы подтверждены.
- Локальный Docker: отдельный проект ppr-login-local, обычный compose.yaml и override только с уже подготовленными образами; `up -d --no-build --pull never --wait --wait-timeout 180`, PPR_PORT=30320. Все службы healthy, мигратор exited 0. Учебный администратор создан только в новой базе. Edge выполнил вход/reload/logout; HttpOnly/Strict/Path сохранены, Secure=false для локального HTTP штатно.
- `PPR_TEST_ADMIN=1 PPR_TEST_URL=http://127.0.0.1:30320 node node_modules/@playwright/test/cli.js test --grep 'учебная админ-сессия'` из frontend с PPR_BROWSER=Edge: 1 passed, 1 mobile skipped согласно условию сценария. Проверены сохранение сессии после reload, закрытая резервная копия, запрет чужого доступа к административной задаче и выход.

Ограничения: тест с личного телефона пользователя не выполнялся; браузерный прогон использовал новый контекст на этом ПК и настоящий внешний GitHub HTTPS. LIVE и этап 09 не выполнялись.

### Безопасность ключей перед подключением DeepSeek — 20.11.2026

Итоговый подробный отчёт: [SECURITY_REVIEW.md](SECURITY_REVIEW.md). Реальные ключи не использовались, платных обращений не было, режим DEMO, этап 09 не начат.

- Добавлены атомарное создание ключа Fernet, Linux-права 0700/0600, отказ при потере ключа с уже зашифрованной БД, отказ без перезаписи повреждённого ключа. API использует разрешённый список полей провайдера. Новые backup не содержат даже ciphertext ключей; восстановление не импортирует чужие ключи и сохраняет действующий ключ только для того же endpoint. Миграции не требуются.
- `.venv/Scripts/python.exe -m pytest -q --allow-hosts=127.0.0.1,::1`: 29 passed, одно прежнее предупреждение Starlette. Новые тесты: конкуренция 16 обращений к ключу, восстановление/потеря/повреждение, Fernet tampering, шифрование и backup, API/validation/log masking, CSRF и права, срок сессии и ограничение попыток, stdin-only импорт, запрет реального HTTP-транспорта. Существующий тест restore дополнен проверкой сохранности текущего ключа.
- `node --test .devcontainer/gateway.test.mjs scripts/tunnel-gateway.test.mjs`: 2 passed. TypeScript и ESLint из frontend прошли. Docker production build backend/frontend прошёл на Windows и Linux Codespaces.
- В отдельном локальном проекте ppr-key-security на порту 30320 выполнены миграции и healthchecks. `python .local/deployment/key_security_ops.py local-audit`: 22 проверки через реальный frontend API и PostgreSQL. Canary сохранялся только как шифротекст, расшифровывался сервером, отсутствовал в ответах, validation errors, backup и обоих потоках логов. После проверки исходные настройки провайдера восстановлены, учебный ключ удалён.
- `python .local/deployment/key_security_ops.py local-persistence`: учебный ключ сохранился после настоящего restart backend, расшифровка подтвердилась, ключ удалён. `PPR_TEST_ADMIN=1 PPR_TEST_URL=http://127.0.0.1:30320 node node_modules/@playwright/test/cli.js test --grep 'учебная админ-сессия'`: 1 passed, 1 mobile skipped по условию теста; дополнительно проверены очистка password-поля, отсутствие ключа в localStorage/sessionStorage/API и удаление учебного ключа через UI.
- `scripts/check_runtime_security.py ppr-key-security --context desktop-linux` и для ppr-demo-local: только loopback-порты, внутренние сети backend/worker/Beat/PostgreSQL/Redis, нет сокета Docker и ключей в environment контейнеров, frontend без тома данных, непривилегированные frontend/backend, журналы и 14 runtime static-файлов без canary. Права credential.key и каталога проверены 0600/0700 в учебном проекте.
- Облако: `python .local/deployment/key_security_ops.py cloud-audit` — те же 22 проверки; `cloud-persistence` — явный импорт fixture из environment Codespaces и сохранность после restart backend; `cloud-runtime` — реальные сети/порты/права/окружение/логи и 14 static-файлов проверены. При переносе обнаружен созданный аудитом регистрозависимый дубликат admin.tsx; удалён только этот дубликат, итоговая Linux production build успешна.
- Проверен сам сервис GitHub Secrets: предварительно подтверждено отсутствие PPR_DEEPSEEK_API_KEY; вымышленное значение отправлено штатным gh secret set через stdin, --app codespaces --user --repos Alan128-ee/PPR-Intelligence-Hub. API подтвердил единственный разрешённый репозиторий. Выполнены stop/start существующего Codespace; GitHub доставил точное вымышленное значение в login shell. `python .devcontainer/import-secret.py --confirm` явно передал его через stdin backend, шифрование и обратное сравнение подтвердились внутри backend. Затем созданный секрет удалён из БД и GitHub; существующие секреты не читались/не изменялись. LIVE не активировался.
- GitHub API: private=true, единственный collaborator Alan128-ee/admin, Actions disabled. Начальный скан 156 blob истории Git и 14 локальных static-файлов не нашёл известных форматов ключей или текущих паролей размещения. Это проверка заданных шаблонов, не доказательство отсутствия любого секрета неизвестного формата.
- Исправления применены также к действующему ppr-demo-local на 127.0.0.1:3000 через проверенные образы и compose.yaml/compose.offline.yaml без pull. Идентификаторы томов backend до/после совпали, status DEMO/paid_enabled=false. Временный ppr-key-security после завершения остановлен без удаления томов. Существующая Linux VM, отдельный Cloudflare-стенд и старый автономный ZIP не изменялись.

Границы: владелец Docker/Codespace и участник, способный исполнять код в среде, имеют доступ к серверному ключу и БД. Это не защита от полного захвата хоста/backend. Реальная интеграция DeepSeek и права будущего LIVE-пайплайна отдельно проверяются только после разрешения этапа 09. Реальный ключ, даже сохранённый сейчас, не включает платные вызовы.

После теста настоящей доставки GitHub Secrets повторены внешний HTTPS-аудит (53 проверки прошли без сессии GitHub) и чистый Edge: login, reload с сохранённой сессией, logout — HTTP 200. Кодовые/конфигурационные пути и административные API по-прежнему закрыты.

### Этап 09 — фактическая ограниченная LIVE-проверка, 20.11.2026

Подробный отчёт, токены/тарифы, три источника и ограничения: [STAGE09_REPORT.md](STAGE09_REPORT.md). Журнал без секретов: docs/evidence/stage09-usage.json. Реальных запросов 7 (4 Flash, 1 Pro, Search, Fetch), токенов 1179, верхняя оценка $0.002232. API баланса показал 0.00 USD изменения при точности два знака; это не подтверждение нулевой стоимости. После seal платных запросов не выполнялось.

Команды/результаты:

- `.venv/Scripts/python.exe -m pytest -q --allow-hosts=127.0.0.1,::1`: 36 passed, одно предупреждение Starlette. `node --test .devcontainer/gateway.test.mjs scripts/tunnel-gateway.test.mjs`: 2 passed. TypeScript и ESLint прошли; финальные Docker production build прошли на Windows и Codespaces.
- Локальный `check-live-ui.mjs`: 3 записи, фильтрация в архиве без внешнего поиска, 2 HTML+PPTX, reload, logout, GET без сессии 401, POST запуска LIVE 405. Облачный прогон того же сценария прошёл после полного stop/start Codespace без сессии GitHub. Временные браузерные скрипты и пароли не входят в Git.
- Playwright на отдельном ppr-stage09-local: административная проверка 1 passed/1 mobile skipped; навигация и основной workflow 3 passed/1 mobile skipped. Вместе 4 passed, 2 skipped. Учебный ключ не оставлен в провайдере после теста; реальный ключ в Windows не использовался.
- `python scripts/smoke.py http://127.0.0.1:3000 --require-semantic` и облачный `remote_ops.py smoke`: прошли. Запуски DEMO news/refresh partial (ограниченный fixture), digest ready, семантический поиск и HTML/PPTX успешны. `python scripts/check_compose.py --env-file .env.example -p ppr-demo-local -f compose.yaml -f compose.offline.yaml`: PostgreSQL 16.16, pgvector 0.8.7, русский FTS, сохранённые векторы, Redis PONG/AOF и Celery OK. Облачный профиль прошёл ту же проверку. Случайный запуск check_compose.py --help был ошибкой команды (скрипт передаёт аргументы Compose), повтор с правильными аргументами прошёл.
- `stage09_ops.py audit-real-key`: настоящий ключ сравнивался только внутри backend с содержимым БД/ответами API/логами/runtime static/Git history/экспортами, утечки не обнаружены; 0600/0700, sealed budget и schedule off подтверждены. `key_security_ops.py cloud-runtime`: только loopback и внутренние сети, 15 runtime static-файлов, нет ключа в environment контейнеров и нет /data у frontend/gateway. `remote_ops.py audit`: 53 внешние проверки прошли.
- `checkpoint`, `restart-compose`, `verify-persistence`: ключ, 7 записей расходов, закрытие бюджета, оба снимка и schedule off сохранились. Затем штатные stop/start того же Codespace, его автозапуск и повтор verify-persistence также прошли. GET /user/balance после рестарта вернул успешную авторизацию; только этот бесплатный запрос, без нового запроса модели. Проверка после DEMO smoke также подтвердила неизменность журнала.
- `upgrade_stage09_local.py`: обновлены ppr-demo-local (3000) и тестовый стенд (30320), идентификаторы постоянных томов до/после совпали; только публичные результаты перенесены с cloud. API-ключ не копировался. Временный стенд после тестов останавливается без удаления томов.

Исправлен конкретный 403 входа Codespaces: диагностирован Origin=https://localhost:3000, Host=localhost:3000, точный внешний forwarded-host, forwarded-proto=https. Учитываются HTTP и HTTPS варианты локального Origin при прежних строгих проверках; диагностика удалена. Повторный вход и экспорт успешны. При сетевой ошибке первичный тестовый клиент вывел cookie в диагностике инструмента; сессии отозваны, диагностический вывод исправлен. Это не утечка ключа DeepSeek и не запись ключа в журналы приложения.

PPTX проверен структурно и по границам фигур/ссылкам/ID снимка; визуальная проверка в PowerPoint не подтверждена из-за тайм-аутов захвата окна. Недостающие ручные метрики/видео/сопоставимые прогоны и неиспытанный встроенный web tool перечислены в STAGE09_REPORT.md. Полной готовности этапа 09 не заявляем; этап 10 не начат.
