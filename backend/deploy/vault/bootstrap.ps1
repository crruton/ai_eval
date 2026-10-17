# Первичная настройка локального Vault для AI Eval (запускать один раз, идемпотентно).
#
#   powershell -ExecutionPolicy Bypass -File backend/deploy/vault/bootstrap.ps1 -AdminEmail you@company.ru
#
# Что делает:
#   1. инициализирует Vault (1 ключ Shamir, порог 1 — только для локальной разработки) и распечатывает его;
#   2. включает KV v2 по пути kv/, создаёт секреты kv/aieval/dev (пароли генерируются один раз);
#   3. создаёт политику aieval-dev (только чтение своего пути) и роль AppRole aieval-dev;
#   4. сохраняет ключи и учётные данные ВНЕ репозитория: %USERPROFILE%\.aieval\vault\
#
# Пароли в выводе не печатаются. Прочитать администраторский пароль: см. backend/deploy/vault/README.md.

param(
    [Parameter(Mandatory = $true)] [string]$AdminEmail,
    [string]$Container = 'aieval-vault',
    [string]$KeysDir = (Join-Path $env:USERPROFILE '.aieval\vault')
)

$ErrorActionPreference = 'Stop'
$Addr = 'http://127.0.0.1:8200'
$SecretPath = 'kv/aieval/dev'
$Policy = 'aieval-dev'
$Role = 'aieval-dev'

. (Join-Path $PSScriptRoot 'common.ps1')

New-Item -ItemType Directory -Force -Path $KeysDir | Out-Null
$InitFile = Join-Path $KeysDir 'init.json'
$AppRoleFile = Join-Path $KeysDir 'approle.json'

$code = Get-VaultHealthCode -Addr $Addr
switch ($code) {
    '501' {
        if (Test-Path -LiteralPath $InitFile) { throw "Vault не инициализирован, но ${InitFile} уже есть. Проверьте том vault-data." }
        Write-Host 'Инициализация Vault...'
        $raw = Invoke-Vault -Container $Container -VArgs @('operator', 'init', '-key-shares=1', '-key-threshold=1', '-format=json')
        Set-Content -LiteralPath $InitFile -Value $raw -Encoding UTF8
        Write-Host "Ключи сохранены: $InitFile (не коммитить, хранить в безопасном месте)"
    }
    '200' { Write-Host 'Vault уже инициализирован и распечатан.' }
    '503' { Write-Host 'Vault запечатан, распечатываю...' }
    default { throw "Vault недоступен или в неожиданном состоянии: HTTP $code" }
}

if (-not (Test-Path -LiteralPath $InitFile)) { throw "Нет ${InitFile}: Vault инициализирован другим способом." }
$init = Get-Content -LiteralPath $InitFile -Raw -Encoding UTF8 | ConvertFrom-Json
Ensure-VaultUnsealed -Container $Container -Addr $Addr -Init $init
$root = $init.root_token

# KV v2
$mounts = (Invoke-Vault -Container $Container -Token $root -VArgs @('secrets', 'list', '-format=json')) | ConvertFrom-Json
if (-not ($mounts.PSObject.Properties.Name -contains 'kv/')) {
    Invoke-Vault -Container $Container -Token $root -VArgs @('secrets', 'enable', '-path=kv', '-version=2', 'kv') | Out-Null
    Write-Host 'Включён KV v2: kv/'
}

# Секреты: пароли генерируются один раз, ADMIN_EMAIL обновляется всегда
$exists = $true
try { Invoke-Vault -Container $Container -Token $root -VArgs @('kv', 'get', '-field=POSTGRES_PASSWORD', $SecretPath) | Out-Null } catch { $exists = $false }
if ($exists) {
    Invoke-Vault -Container $Container -Token $root -VArgs @('kv', 'patch', $SecretPath, "ADMIN_EMAIL=$AdminEmail") | Out-Null
    Write-Host "Секреты $SecretPath уже есть: обновлён ADMIN_EMAIL, пароли сохранены."
} else {
    $pg = New-RandomSecret 32
    $adm = New-RandomSecret 24
    Invoke-Vault -Container $Container -Token $root -VArgs @('kv', 'put', $SecretPath, "POSTGRES_PASSWORD=$pg", "ADMIN_EMAIL=$AdminEmail", "ADMIN_PASSWORD=$adm") | Out-Null
    Write-Host "Созданы секреты $SecretPath (пароли сгенерированы и записаны только в Vault)."
}

# Политика
$policyHcl = @"
path "kv/data/aieval/dev" {
  capabilities = ["read"]
}
path "kv/metadata/aieval/dev" {
  capabilities = ["read"]
}
"@
$policyHcl | & docker exec -i -e "VAULT_ADDR=$Addr" -e "VAULT_TOKEN=$root" $Container vault policy write $Policy - | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Не удалось записать политику' }

# AppRole
$auths = (Invoke-Vault -Container $Container -Token $root -VArgs @('auth', 'list', '-format=json')) | ConvertFrom-Json
if (-not ($auths.PSObject.Properties.Name -contains 'approle/')) {
    Invoke-Vault -Container $Container -Token $root -VArgs @('auth', 'enable', 'approle') | Out-Null
}
Invoke-Vault -Container $Container -Token $root -VArgs @('write', "auth/approle/role/$Role", "token_policies=$Policy", 'token_ttl=1h', 'token_max_ttl=4h', 'secret_id_ttl=0', 'token_num_uses=0') | Out-Null

if (-not (Test-Path -LiteralPath $AppRoleFile)) {
    $roleId = (Invoke-Vault -Container $Container -Token $root -VArgs @('read', '-field=role_id', "auth/approle/role/$Role/role-id")).Trim()
    $secretId = (Invoke-Vault -Container $Container -Token $root -VArgs @('write', '-f', '-field=secret_id', "auth/approle/role/$Role/secret-id")).Trim()
    @{ role_id = $roleId; secret_id = $secretId } | ConvertTo-Json | Set-Content -LiteralPath $AppRoleFile -Encoding UTF8
    Write-Host "AppRole учётные данные сохранены: $AppRoleFile"
} else {
    Write-Host "AppRole уже настроен: $AppRoleFile"
}

Write-Host 'Готово. Дальше: backend/deploy/vault/run-compose.ps1 up -d --build'
