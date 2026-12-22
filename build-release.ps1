param([string]$Python = '')

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$payload = Join-Path $root 'release\payload'
$build = Join-Path $root '.build-release'
$dist = Join-Path $build 'dist'
$work = Join-Path $build 'work'
$spec = Join-Path $build 'spec'

if (-not $Python) {
    $repoPython = Join-Path $root '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $repoPython)) {
        throw 'Create .venv and install requirements-build.txt first, or pass -Python with the path to Python containing PyInstaller. See README.md.'
    }
    $Python = $repoPython
}
try {
    & $Python -m PyInstaller --version | Out-Null
} catch {
    throw 'PyInstaller is unavailable. Install requirements-build.txt or pass -Python with a Python that has PyInstaller installed.'
}
if ($LASTEXITCODE -ne 0) {
    throw 'PyInstaller is unavailable. Install requirements-build.txt or pass -Python with a Python that has PyInstaller installed.'
}

# The manifest names the commit, so the build must come from committed files only.
$dirty = & git -C $root status --porcelain
if ($LASTEXITCODE -ne 0) { throw 'git status failed; build from a Git checkout.' }
if ($dirty) { throw "Commit or stash these changes before building:`n$($dirty -join "`n")" }
$commit = & git -C $root rev-parse HEAD
if ($LASTEXITCODE -ne 0) { throw 'Could not read the current commit.' }

New-Item -ItemType Directory -Force -Path $payload,$work,$spec | Out-Null
$distFull = [IO.Path]::GetFullPath($dist)
$expectedPrefix = [IO.Path]::GetFullPath($build).TrimEnd('\') + '\'
if (-not $distFull.StartsWith($expectedPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Refusing to clean an unexpected build output path.'
}
if (Test-Path -LiteralPath $dist) { Remove-Item -LiteralPath $dist -Recurse -Force }
New-Item -ItemType Directory -Force -Path $dist | Out-Null

function Build-App([string]$Name, [string]$Icon, [string]$Mode, [switch]$OneDir) {
    $pyinstallerArgs = @('-m','PyInstaller','--noconfirm','--clean','--name',$Name,
        '--icon',(Join-Path $root "assets\$Icon"), '--distpath',$dist,
        '--workpath',(Join-Path $work ($Name -replace '[^A-Za-z0-9]','_')),
        '--specpath',$spec,'--paths',$root)
    if ($OneDir) { $pyinstallerArgs += @('--onedir','--contents-directory','quota-logger-internal') }
    else { $pyinstallerArgs += '--onefile' }
    if ($Mode -eq 'console') { $pyinstallerArgs += '--console' } else { $pyinstallerArgs += '--noconsole' }
    $pyinstallerArgs += (Join-Path $root 'quota_logger_app.py')
    & $Python @pyinstallerArgs
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed for $Name." }
}

Build-App 'Quota Logger Config' 'quota-config.ico' 'console'
Build-App 'Quota Logger History' 'quota-history.ico' 'console'
Build-App 'quota-logger' 'quota-logger.ico' 'windowless' -OneDir

foreach ($name in @('Quota Logger Config.exe','Quota Logger History.exe')) {
    $built = Join-Path $dist $name
    if (-not (Test-Path -LiteralPath $built)) { throw "Expected build output missing: $built" }
    Copy-Item -LiteralPath $built -Destination $payload -Force
}
$collectorDir = Join-Path $dist 'quota-logger'
$collectorExe = Join-Path $collectorDir 'quota-logger.exe'
$runtimeDir = Join-Path $collectorDir 'quota-logger-internal'
if (-not (Test-Path -LiteralPath $collectorExe) -or -not (Test-Path -LiteralPath $runtimeDir)) {
    throw 'The collector executable or its runtime directory is missing.'
}
Copy-Item -LiteralPath $collectorExe -Destination $payload -Force
$payloadRuntime = Join-Path $payload 'quota-logger-internal'
if (Test-Path -LiteralPath $payloadRuntime) {
    Remove-Item -LiteralPath $payloadRuntime -Recurse -Force
}
Copy-Item -LiteralPath $runtimeDir -Destination $payloadRuntime -Recurse -Force
$manifestPath = Join-Path $payload 'build-manifest.json'
if (Test-Path -LiteralPath $manifestPath) { Remove-Item -LiteralPath $manifestPath -Force }
$prefix = [IO.Path]::GetFullPath($payload).TrimEnd('\') + '\'
$files = @(Get-ChildItem -LiteralPath $payload -Recurse -File | Sort-Object FullName | ForEach-Object {
    [ordered]@{
        path = $_.FullName.Substring($prefix.Length)
        sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash
    }
})
$manifest = [ordered]@{
    commit = $commit
    builtUtc = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    files = $files
}
$manifest | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $manifestPath -Encoding utf8
Write-Host "Release payload built in $payload from commit $commit"
