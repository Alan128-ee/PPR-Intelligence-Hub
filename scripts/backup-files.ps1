param([string]$RestoreFile)
$ErrorActionPreference = 'Stop'
function Check-Result { if ($LASTEXITCODE) { throw "Docker: код $LASTEXITCODE." } }
function Get-Sha256([string]$LiteralPath) {
    $stream = [IO.File]::OpenRead($LiteralPath)
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace('-', '').ToLowerInvariant() }
    finally { $algorithm.Dispose(); $stream.Dispose() }
}
if ($RestoreFile) {
    $file = Get-Item -LiteralPath $RestoreFile
    if ($file.PSIsContainer -or $file.Length -gt 500000000) { throw 'Укажите архив размером до 500 МБ.' }
    if ((Read-Host 'Восстановление заменит данные DEMO. Введите RESTORE для подтверждения') -cne 'RESTORE') { exit 2 }
    $containerFile = '/data/.ppr-restore-' + [guid]::NewGuid()
    docker compose cp $file.FullName "backend:$containerFile"
    Check-Result
    try {
        $id = docker compose exec -T backend python -m backend.backup_cli --restore-file $containerFile
        Check-Result
        Write-Output "Резервная копия до восстановления: $id"
    } finally {
        docker compose exec -T backend python -c 'import sys; from pathlib import Path; Path(sys.argv[1]).unlink(missing_ok=True)' $containerFile
    }
} else {
    $id = docker compose exec -T backend python -m backend.backup_cli
    Check-Result
    if ($id -cnotmatch '^[0-9a-f]{64}$') { throw 'Некорректный идентификатор копии.' }
    New-Item -ItemType Directory -Force -Path backups | Out-Null
    $path = Join-Path (Get-Location) "backups/$id.zip"
    if (!(Test-Path -LiteralPath $path)) {
        docker compose cp "backend:/data/backups/$id.zip" $path
        Check-Result
    }
    if ((Get-Sha256 $path) -ne $id) { throw 'Контрольная сумма выгруженной копии не совпала.' }
    Write-Output $path
}
