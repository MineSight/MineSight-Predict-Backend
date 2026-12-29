param(
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location -LiteralPath $root

if ([string]::IsNullOrWhiteSpace($PythonExe)) {
    $PythonExe = Join-Path $root ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $PythonExe)) {
        $basePython = (Get-Command python -ErrorAction Stop).Source
        & $basePython -m venv (Join-Path $root ".venv")
        $requirements = Join-Path $root "requirements.lock.txt"
        if (-not (Test-Path -LiteralPath $requirements)) {
            $requirements = Join-Path $root "requirements.txt"
        }
        & $PythonExe -m pip install --disable-pip-version-check -r $requirements
    }
}

$env:PYTHONPATH = Join-Path $root "src"
$ruff = Join-Path (Split-Path -Parent $PythonExe) "ruff.exe"
if (Test-Path -LiteralPath $ruff) {
    & $ruff check (Join-Path $root "src") (Join-Path $root "tests")
    if ($LASTEXITCODE -ne 0) {
        throw "Static checks failed."
    }
}

Write-Output "Running automated API and database tests..."
& $PythonExe -m pytest -q
if ($LASTEXITCODE -ne 0) {
    throw "Automated tests failed."
}

$verifyDir = Join-Path $root ".verify"
New-Item -ItemType Directory -Path $verifyDir -Force | Out-Null
$migrationDb = Join-Path $verifyDir ("migration-" + [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() + ".db")
$env:DATABASE_URL = "sqlite:///" + ($migrationDb -replace "\\", "/")

Write-Output "Running migration upgrade and downgrade checks..."
& $PythonExe -m alembic -c (Join-Path $root "alembic.ini") upgrade head
if ($LASTEXITCODE -ne 0) {
    throw "Migration upgrade failed."
}
& $PythonExe -m alembic -c (Join-Path $root "alembic.ini") downgrade base
if ($LASTEXITCODE -ne 0) {
    throw "Migration downgrade failed."
}
& $PythonExe -m alembic -c (Join-Path $root "alembic.ini") upgrade head
if ($LASTEXITCODE -ne 0) {
    throw "Migration re-upgrade failed."
}

Write-Output ""
Write-Output "VERIFICATION PASSED"
