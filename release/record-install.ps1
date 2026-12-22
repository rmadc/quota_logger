# Checks the installed files against the build manifest, then records the install.
param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][string]$Target,
    [Parameter(Mandatory)][string]$Log
)

$ErrorActionPreference = 'Stop'
$manifestPath = Join-Path $Source 'build-manifest.json'
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json

$bad = @(foreach ($file in $manifest.files) {
    $installed = Join-Path $Target $file.path
    if (-not (Test-Path -LiteralPath $installed -PathType Leaf)) { "missing: $($file.path)" }
    elseif ((Get-FileHash -LiteralPath $installed -Algorithm SHA256).Hash -ne $file.sha256) { "differs: $($file.path)" }
})
if ($bad.Count) {
    $bad | Select-Object -First 10 | ForEach-Object { Write-Host "  $_" }
    throw "$($bad.Count) installed file(s) do not match the build manifest."
}

Copy-Item -LiteralPath $manifestPath -Destination (Join-Path $Target 'build-manifest.json') -Force
$line = '{0} commit={1} built={2} files={3}' -f (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'),
    $manifest.commit, $manifest.builtUtc, @($manifest.files).Count
Add-Content -LiteralPath $Log -Value $line
Write-Host "  Verified $(@($manifest.files).Count) files from commit $($manifest.commit)."
