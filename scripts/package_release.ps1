param(
    [string]$OutputDirectory = "E:\大创项目\交付物"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$version = "v0.3.2"
$packageName = "MineSight-Predict-Backend-$version"
$stagingBase = Join-Path ([IO.Path]::GetTempPath()) ("minesight-release-" + [guid]::NewGuid().ToString("N"))
$stagingRoot = Join-Path $stagingBase $packageName
$outputDirectoryPath = [IO.Path]::GetFullPath($OutputDirectory)
$zipPath = Join-Path $outputDirectoryPath ($packageName + ".zip")
$hashPath = $zipPath + ".sha256"

$excludedDirectoryNames = @(
    ".git",
    ".venv",
    ".verify",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache"
)
$excludedFileNames = @(
    "server.pid",
    "server.stdout.log",
    "server.stderr.log"
)

function Get-RelativePath {
    param(
        [string]$Base,
        [string]$Path
    )
    return [IO.Path]::GetRelativePath($Base, $Path).Replace("\", "/")
}

New-Item -ItemType Directory -Path $stagingRoot -Force | Out-Null
Get-ChildItem -LiteralPath $root -Recurse -File -Force | ForEach-Object {
    $relative = Get-RelativePath -Base $root -Path $_.FullName
    $segments = $relative.Split("/")
    $hasExcludedDirectory = $false
    foreach ($segment in $segments[0..($segments.Length - 2)]) {
        if ($excludedDirectoryNames -contains $segment) {
            $hasExcludedDirectory = $true
            break
        }
    }
    if ($hasExcludedDirectory -or $excludedFileNames -contains $_.Name) {
        return
    }
    $destination = Join-Path $stagingRoot $relative
    New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
    Copy-Item -LiteralPath $_.FullName -Destination $destination
}

New-Item -ItemType Directory -Path $outputDirectoryPath -Force | Out-Null
if (Test-Path -LiteralPath $zipPath) {
    Remove-Item -LiteralPath $zipPath -Force
}
Compress-Archive -LiteralPath $stagingRoot -DestinationPath $zipPath -CompressionLevel Optimal
$hash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -LiteralPath $hashPath -Value "$hash  $($packageName).zip" -Encoding ASCII

$resolvedStaging = [IO.Path]::GetFullPath($stagingBase)
$resolvedTemp = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
if (-not $resolvedStaging.StartsWith($resolvedTemp, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to clean staging path outside the temporary directory: $resolvedStaging"
}
Remove-Item -LiteralPath $resolvedStaging -Recurse -Force

Write-Output "Package: $zipPath"
Write-Output "SHA256: $hash"
Write-Output "Hash file: $hashPath"
