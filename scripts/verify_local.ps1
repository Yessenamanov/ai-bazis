$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $root
try {
    $workflowDir = Join-Path $root '.github\workflows'
    if (Test-Path -LiteralPath $workflowDir) {
        $files = @(Get-ChildItem -LiteralPath $workflowDir -Force -File -Recurse)
        if ($files.Count -gt 0) { throw 'GitHub Actions workflow files are forbidden.' }
    }
    $python = Join-Path $root '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Local venv not found: $python" }
    $tempDir = Join-Path $root '.tmp'
    New-Item -ItemType Directory -Path $tempDir -Force | Out-Null
    $oldTemp = $env:TEMP
    $oldTmp = $env:TMP
    try {
        $env:TEMP = $tempDir
        $env:TMP = $tempDir
        & $python -m compileall -q src
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $python -m pytest -q
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $python -m pip check
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        Write-Host 'LOCAL VERIFY: PASS'
    } finally {
        $env:TEMP = $oldTemp
        $env:TMP = $oldTmp
    }
} finally {
    Pop-Location
}
