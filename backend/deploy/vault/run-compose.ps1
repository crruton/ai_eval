# Запуск docker compose с секретами из Vault. Файл .env не создаётся.
#
#   powershell -ExecutionPolicy Bypass -File backend/deploy/vault/run-compose.ps1 up -d --build
#   powershell -ExecutionPolicy Bypass -File backend/deploy/vault/run-compose.ps1 down
#
# Скрипт: распечатывает Vault при необходимости, входит через AppRole (роль aieval-dev, политика только
# на чтение kv/aieval/dev), читает секреты и передаёт их в окружение процесса compose.
# Значения не выводятся и не записываются на диск.

$ComposeArgs = @($args)
$Container = 'aieval-vault'
$KeysDir = Join-Path $env:USERPROFILE '.aieval\vault'


$ErrorActionPreference = 'Stop'
$Addr = 'http://127.0.0.1:8200'
$SecretPath = 'aieval/dev'

. (Join-Path $PSScriptRoot 'common.ps1')

if (-not $ComposeArgs -or $ComposeArgs.Count -eq 0) { throw 'Укажите аргументы compose, например: up -d --build' }

$InitFile = Join-Path $KeysDir 'init.json'
$AppRoleFile = Join-Path $KeysDir 'approle.json'
if (-not (Test-Path -LiteralPath $InitFile) -or -not (Test-Path -LiteralPath $AppRoleFile)) {
    throw 'Нет ключей Vault. Сначала запустите backend/deploy/vault/bootstrap.ps1'
}

$code = Get-VaultHealthCode -Addr $Addr
if ($code -eq '000') { throw 'Vault не запущен: docker compose -f backend/deploy/vault/docker-compose.yml up -d' }
$init = Get-Content -LiteralPath $InitFile -Raw -Encoding UTF8 | ConvertFrom-Json
Ensure-VaultUnsealed -Container $Container -Addr $Addr -Init $init

$appRole = Get-Content -LiteralPath $AppRoleFile -Raw -Encoding UTF8 | ConvertFrom-Json
$login = Invoke-RestMethod -Method Post -Uri "$Addr/v1/auth/approle/login" `
    -ContentType 'application/json' `
    -Body (@{ role_id = $appRole.role_id; secret_id = $appRole.secret_id } | ConvertTo-Json)
$token = $login.auth.client_token

$secret = Invoke-RestMethod -Method Get -Uri "$Addr/v1/kv/data/$SecretPath" -Headers @{ 'X-Vault-Token' = $token }
$data = $secret.data.data

$names = @('POSTGRES_PASSWORD', 'ADMIN_EMAIL', 'ADMIN_PASSWORD')
foreach ($n in $names) {
    if (-not $data.$n) { throw "В Vault нет ключа $n по пути $SecretPath" }
    Set-Item -Path "Env:$n" -Value ([string]$data.$n)
}

$deployDir = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $deployDir
try {
    & docker compose @ComposeArgs
    if ($LASTEXITCODE -ne 0) { throw "docker compose завершился с кодом $LASTEXITCODE" }
} finally {
    Pop-Location
    foreach ($n in $names) { Remove-Item -Path "Env:$n" -ErrorAction SilentlyContinue }
    $token = $null
}
