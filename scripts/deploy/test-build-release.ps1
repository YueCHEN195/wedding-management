# Packaging integration test with mock commands; no Docker/SSH/server changes.
$ErrorActionPreference = 'Stop'
$releaseRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../../releases'))
$existing = @(Get-ChildItem -LiteralPath $releaseRoot -Directory -ErrorAction SilentlyContinue | ForEach-Object FullName)
$global:mockReleaseCalls = New-Object 'System.Collections.Generic.List[string]'

function docker {
    $global:LASTEXITCODE = 0
    $global:mockReleaseCalls.Add('docker ' + ($args -join ' '))
    switch ($args[0]) {
        'info' { Write-Output 'linux' }
        'image' { Write-Output ('sha256:' + ('a' * 64)) }
        'save' { [IO.File]::WriteAllText($args[2], 'mock image archive') }
    }
}
function pnpm { $global:LASTEXITCODE = 0; $global:mockReleaseCalls.Add('pnpm ' + ($args -join ' ')) }
function node { $global:LASTEXITCODE = 0; Write-Output 'v24.22.1' }
function Start-Process { param($FilePath, $ArgumentList) }

function Assert-Release {
    param([string]$Folder, [bool]$ExpectReset)
    $manifest = Get-Content (Join-Path $Folder 'release.json') -Raw | ConvertFrom-Json
    $actualHash = (Get-FileHash (Join-Path $Folder 'image.tar')).Hash.ToLowerInvariant()
    if ($manifest.sha256 -ne $actualHash -or $manifest.platform -ne 'linux/amd64') { throw 'Invalid manifest.' }
    foreach ($file in @('update-server.py', 'deployment_support.py', 'SERVER-COMMAND.txt')) {
        if (-not (Test-Path (Join-Path $Folder $file))) { throw "Missing $file" }
    }
    $command = Get-Content (Join-Path $Folder 'SERVER-COMMAND.txt') -Raw
    if ($ExpectReset -and $command -notmatch '--reset-business-data') { throw 'Missing reset flag in reset command.' }
    if (-not $ExpectReset -and $command -match '--reset-business-data') { throw 'Default command must not reset data.' }
}

try {
    & (Join-Path $PSScriptRoot 'build-release.ps1')
    $default = @(Get-ChildItem -LiteralPath $releaseRoot -Directory | Where-Object FullName -NotIn $existing)
    if ($default.Count -ne 1) { throw 'Expected exactly one default release folder.' }
    Assert-Release -Folder $default[0].FullName -ExpectReset $false
    if (-not ($global:mockReleaseCalls -contains 'pnpm check')) { throw 'Project checks were skipped.' }
    if (-not ($global:mockReleaseCalls -match '^docker build --platform linux/amd64')) { throw 'Missing platform.' }
    if (-not ($global:mockReleaseCalls -match '--build-arg DEBIAN_MIRROR=https://deb.debian.org')) { throw 'Missing HTTPS Debian mirror.' }
    if (-not ($global:mockReleaseCalls -match '^docker run --rm --network none')) { throw 'Missing Linux smoke check.' }
    $smokeCall = @($global:mockReleaseCalls -match '^docker run --rm --network none')[0]
    if ($smokeCall -notmatch "process.env.JWT_SECRET = .*randomBytes\(32\).*; const \{ runMigrations \} = await import") { throw 'Missing disposable secret before production imports.' }
    if ($smokeCall -notmatch 'DB_PATH=/tmp/release-smoke.db' -or $smokeCall -match '--env-file|--volume|NODE_ENV=development') { throw 'Smoke check must retain isolated production validation.' }

    $afterDefault = @(Get-ChildItem -LiteralPath $releaseRoot -Directory | ForEach-Object FullName)
    & (Join-Path $PSScriptRoot 'build-release.ps1') -ResetBusinessData
    $reset = @(Get-ChildItem -LiteralPath $releaseRoot -Directory | Where-Object FullName -NotIn $afterDefault)
    if ($reset.Count -ne 1) { throw 'Expected exactly one reset release folder.' }
    Assert-Release -Folder $reset[0].FullName -ExpectReset $true
    Write-Output 'PASS: checks -> amd64 build -> Linux smoke -> archive -> checksum/manifest -> updater bundle -> optional reset command.'
} finally {
    # Only remove folders created by this test, verified beneath the release root and with mock contents.
    $generated = @(Get-ChildItem -LiteralPath $releaseRoot -Directory -ErrorAction SilentlyContinue | Where-Object FullName -NotIn $existing)
    foreach ($folder in $generated) {
        $resolved = [IO.Path]::GetFullPath($folder.FullName)
        $archive = Join-Path $resolved 'image.tar'
        if ($resolved.StartsWith($releaseRoot + [IO.Path]::DirectorySeparatorChar) -and (Test-Path -LiteralPath $archive) -and [IO.File]::ReadAllText($archive) -eq 'mock image archive') {
            Remove-Item -LiteralPath $resolved -Recurse -Force
        }
    }
}
