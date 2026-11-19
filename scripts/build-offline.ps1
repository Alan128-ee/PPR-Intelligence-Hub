$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
function Docker-Checked {
    docker @args
    if ($LASTEXITCODE) { throw "Docker завершился с кодом $LASTEXITCODE." }
}
Docker-Checked info --format '{{.OSType}}/{{.Architecture}}'
& "$PSScriptRoot/prepare-model.ps1"
$env:DOCKER_DEFAULT_PLATFORM = 'linux/amd64'
Docker-Checked compose -f compose.yaml -f compose.offline.yaml config --quiet
Docker-Checked compose pull postgres redis
Docker-Checked compose build backend frontend
$images = @(Docker-Checked compose config --images | Sort-Object -Unique)
foreach ($image in $images) {
    if ((Docker-Checked image inspect --format '{{.Os}}/{{.Architecture}}' $image) -ne 'linux/amd64') {
        throw "Образ $image не имеет архитектуру linux/amd64."
    }
}
$output = Join-Path (Get-Location) ('dist/ppr-demo-' + [guid]::NewGuid().ToString('N').Substring(0,8))
New-Item -ItemType Directory -Path $output | Out-Null
Docker-Checked image save --platform linux/amd64 --output (Join-Path $output 'images.tar') @images
if (Test-Path -LiteralPath '.venv/Scripts/python.exe') { $runner = '.venv/Scripts/python.exe' } else { $runner = 'python' }
& $runner scripts/package_offline.py $output
if ($LASTEXITCODE) { throw 'Архив автономной поставки не создан.' }
