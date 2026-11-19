# Сборка и проверка автономного DEMO в Windows

На ПК сборки нужны Docker Desktop в режиме Linux-контейнеров (Docker API 1.48+), Docker Compose с поддержкой `!reset`, PowerShell и Python 3.11+. Подготовка модели и образов с чистого кеша требует загрузки публичных зависимостей. Платный API не нужен. Из корня запустите:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/build-offline.ps1
```

В `dist/ppr-demo-…/` получатся `ppr-demo-windows-linux-amd64.zip` и отдельный файл с SHA-256. Внутри — четыре образа, исходный код, конфигурация, временный шаблон, учебные данные, модель, сценарии запуска/остановки/резервного копирования и список контрольных сумм. Оригиналы, база и секреты рабочего ПК не входят. Разрешенный брендовый PPTX можно загрузить после установки через администратора.

На Windows x64 с установленным Docker Desktop сравните `Get-FileHash -Algorithm SHA256 .\ppr-demo-windows-linux-amd64.zip` с файлом `.zip.sha256`. Распакуйте и перейдите в папку комплекта. Проверьте все файлы из `SHA256SUMS.txt`:

```powershell
Get-Content SHA256SUMS.txt | ForEach-Object {
    $expected, $path = $_ -split '  ', 2
    if ((Get-FileHash -LiteralPath $path -Algorithm SHA256 -ErrorAction Stop).Hash -ine $expected) { throw "SHA-256: $path" }
}
```

Отключите интернет, затем выполните:

```powershell
docker load --input images.tar
.\offline-start.bat
curl.exe --fail http://127.0.0.1:3000/api/status
```

Если установлен Python, выполните интеграционную проверку сразу после запуска:

```powershell
python scripts/smoke.py --require-semantic
python scripts/check_compose.py -f compose.yaml -f compose.offline.yaml
```

После остановки и запуска повторите команду smoke и сравните ID снимка и SHA-256 обоих форматов.

В ответе должны быть `mode: DEMO` и `paid_enabled: false`. В браузере откройте `http://127.0.0.1:3000`, обновите учебные новости, выполните поиск «стоимость топлива», сформируйте HTML/PPTX за 10–16.11.2026, скачайте оба файла. Откройте HTML без сети; PPTX — в PowerPoint, отредактируйте заголовок в копии. Снимите `docker compose ps`, `docker stats --no-stream` и замерьте время операций. Остановите с `stop.bat`, повторите автономный запуск и проверьте тот же выпуск в архиве.

На отдельном тестовом комплекте запустите `backup.bat`, затем `restore.bat backups\<sha256>.zip`; введите `RESTORE` только для отдельного DEMO. Убедитесь, что восстановлен нужный выпуск, а перед заменой создана отдельная копия. Перезапуск не должен менять содержимое прежнего выпуска. Не передавайте резервные копии третьим лицам; они могут содержать конфиденциальные рабочие данные. Ключ шифрования переносится отдельно от копий и дистрибутива.
