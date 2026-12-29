param(
    [int]$Port = 0
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location -LiteralPath $root

function Find-Python {
    $command = Get-Command python -ErrorAction SilentlyContinue
    if ($null -ne $command) {
        return $command.Source
    }
    $command = Get-Command py -ErrorAction SilentlyContinue
    if ($null -ne $command) {
        return $command.Source
    }
    throw "Python 3.11 or newer was not found."
}

$venvPython = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $venvPython)) {
    $python = Find-Python
    & $python -m venv (Join-Path $root ".venv")
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create the virtual environment."
    }
}

$requirements = Join-Path $root "requirements.lock.txt"
if (-not (Test-Path -LiteralPath $requirements)) {
    $requirements = Join-Path $root "requirements.txt"
}

Write-Host "Installing locked dependencies..."
& $venvPython -m pip install --disable-pip-version-check -r $requirements
if ($LASTEXITCODE -ne 0) {
    throw "Dependency installation failed."
}

$env:PYTHONPATH = Join-Path $root "src"
if ($Port -gt 0) {
    $env:APP_PORT = [string]$Port
}

Write-Host "Applying database migrations..."
& $venvPython -m alembic -c (Join-Path $root "alembic.ini") upgrade head
if ($LASTEXITCODE -ne 0) {
    throw "Database migration failed."
}

Write-Host "Starting MineSight-Predict backend..."
& $venvPython (Join-Path $root "scripts\serve.py")
exit $LASTEXITCODE
