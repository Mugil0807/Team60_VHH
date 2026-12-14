# Windows preview using the private PostgreSQL runtime prepared in this checkout.
param([ValidateSet('baseline','nvidia')][string]$Backend='baseline')
$ErrorActionPreference='Stop'
Push-Location (Split-Path $PSScriptRoot)
try {
    $base=(Resolve-Path '.local').Path
    $ctl=Join-Path $base 'pg/package/native/bin/pg_ctl.exe'
    if (!(Test-Path -LiteralPath $ctl)) { throw 'Use the Docker Compose setup on a fresh clone.' }
    $dataDir=Join-Path $base 'db'
    & $ctl -D $dataDir status *> $null
    $ownsServer=($LASTEXITCODE -ne 0)
    if ($ownsServer) {
        & $ctl -D $dataDir -l (Join-Path $base 'server.log') -o '-p 55439 -h 127.0.0.1' start
        if ($LASTEXITCODE -ne 0) {throw 'Could not start the local database.'}
    }
    $env:DATABASE_URL=[IO.File]::ReadAllText((Join-Path $base 'dsn'))
    $env:AGENT_BACKEND=$Backend
    $env:GIT_SHA=git rev-parse HEAD
    if ($Backend -eq 'nvidia' -and !$env:NVIDIA_API_KEY) {
        $keyLine=Get-Content -LiteralPath '.env' | Where-Object { $_ -match '^NVIDIA_API_KEY=.+' } | Select-Object -First 1
        if (!$keyLine) {throw 'Set NVIDIA_API_KEY in .env or the environment.'}
        $env:NVIDIA_API_KEY=$keyLine.Substring(15).Trim()
    }
    & '.venv/Scripts/python.exe' -m scripts.seed
    if ($LASTEXITCODE -ne 0) {throw 'Database setup failed.'}
    & '.venv/Scripts/python.exe' -m uvicorn app.main:app --host 127.0.0.1 --port 8076
} finally {
    if ($ownsServer) {& $ctl -D $dataDir -m fast stop}
    Pop-Location
}
