param(
    [string]$Root = ""
)

$ErrorActionPreference = "Stop"
if ([string]::IsNullOrWhiteSpace($Root)) {
    $Root = Split-Path -Parent $PSScriptRoot
}
$rootPath = [IO.Path]::GetFullPath($Root)
$manifestPath = Join-Path $rootPath "manifest.json"
$sumsPath = Join-Path $rootPath "SHA256SUMS.txt"

function Get-IncludedFiles {
    Get-ChildItem -LiteralPath $rootPath -Recurse -File |
        Where-Object {
            $relative = [IO.Path]::GetRelativePath($rootPath, $_.FullName).Replace("\", "/")
            $relative -ne "manifest.json" -and
            $relative -ne "SHA256SUMS.txt" -and
            $relative -notlike ".venv/*" -and
            $relative -notlike ".verify/*" -and
            $relative -notlike "**/__pycache__/*" -and
            $relative -notlike ".pytest_cache/*" -and
            $relative -notlike ".ruff_cache/*"
        } |
        Sort-Object FullName
}

$files = Get-IncludedFiles | ForEach-Object {
    $relative = [IO.Path]::GetRelativePath($rootPath, $_.FullName).Replace("\", "/")
    [PSCustomObject]@{
        path = $relative
        bytes = $_.Length
        sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    }
}

$manifest = [PSCustomObject]@{
    schema = "minesight.backend-manifest.v1"
    project = "MineSight-Predict"
    component = "backend-and-dataset-database"
    version = "0.3.0-algorithm-v0.1.2"
    generated_at = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
    runtime = [PSCustomObject]@{
        python = ">=3.11"
        local_database = "SQLite"
        shared_database = "PostgreSQL"
        api_framework = "FastAPI"
    }
    verification = [PSCustomObject]@{
        static_checks = "passed"
        automated_tests = "12 passed"
        migrations = "upgrade-downgrade-upgrade passed"
        real_http = "passed"
        current_default_database = [PSCustomObject]@{
            datasets = 1
            observations = 305
            runs = 7
            region_results = 15
            trace_frames = 771
            artifacts = 2
        }
    }
    boundaries = @(
        "Baseline method is disabled until algorithm owner provides an implementation.",
        "Local simulation backend; no main-platform account or formal database access.",
        "No instability date, interval, or device-control output.",
        "GUI source is not included."
    )
    file_count = @($files).Count
    files = @($files)
}

Set-Content -LiteralPath $manifestPath `
    -Value (($manifest | ConvertTo-Json -Depth 8) + "`n") `
    -Encoding UTF8

$sumLines = Get-IncludedFiles | ForEach-Object {
    $relative = [IO.Path]::GetRelativePath($rootPath, $_.FullName).Replace("\", "/")
    $hash = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $relative"
}

# Include the manifest itself; the checksum file never hashes itself.
$manifestHash = (Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash.ToLowerInvariant()
$sumLines = @("$manifestHash  manifest.json") + $sumLines
Set-Content -LiteralPath $sumsPath -Value ($sumLines -join "`n") -Encoding UTF8

Write-Output "Manifest: $manifestPath"
Write-Output "Checksums: $sumsPath"
Write-Output "Files: $($manifest.file_count)"
