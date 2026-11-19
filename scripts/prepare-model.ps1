$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$directory = Join-Path $root '.local/model'
$revision = 'ae61bf0193ce3851dc8a45147e459b04ed783d8a'
$base = "https://huggingface.co/Xenova/multilingual-e5-small/resolve/$revision"
$assets = @(
    @{ Name = 'model.onnx'; Path = 'onnx/model_quantized.onnx'; Hash = 'f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193' },
    @{ Name = 'tokenizer.json'; Path = 'tokenizer.json'; Hash = '0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39' }
)
New-Item -ItemType Directory -Force -Path $directory | Out-Null
foreach ($asset in $assets) {
    $target = Join-Path $directory $asset.Name
    if (Test-Path -LiteralPath $target) {
        if ((Get-FileHash -LiteralPath $target).Hash.ToLowerInvariant() -ne $asset.Hash) {
            throw "Контрольная сумма $target не совпадает. Проверьте существующий файл."
        }
        continue
    }
    $partial = Join-Path $directory ('.download-' + [guid]::NewGuid())
    try {
        Invoke-WebRequest -UseBasicParsing -Uri "$base/$($asset.Path)" -OutFile $partial
        if ((Get-FileHash -LiteralPath $partial).Hash.ToLowerInvariant() -ne $asset.Hash) { throw 'Неверная контрольная сумма модели.' }
        Move-Item -LiteralPath $partial -Destination $target
    } finally {
        if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial }
    }
}
Write-Output 'SHA-256 модели и токенизатора проверены.'
