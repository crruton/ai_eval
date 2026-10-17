# Общие функции для bootstrap.ps1 и run-compose.ps1. Подключаются через dot-source.

function Get-VaultHealthCode {
    param([string]$Addr)
    $code = & curl.exe -s -o NUL -w '%{http_code}' "$Addr/v1/sys/health"
    if (-not $code) { return '000' }
    return $code.Trim()
}

function Invoke-Vault {
    param(
        [string]$Container,
        [string[]]$VArgs,
        [string]$Token = ''
    )
    $dockerArgs = @('exec', '-e', 'VAULT_ADDR=http://127.0.0.1:8200')
    if ($Token) { $dockerArgs += @('-e', "VAULT_TOKEN=$Token") }
    $out = & docker @dockerArgs $Container vault @VArgs 2>&1
    if ($LASTEXITCODE -ne 0) {
        # Не печатаем аргументы: там могут быть секреты.
        throw "vault $($VArgs[0]) завершился с ошибкой: $(($out | Out-String).Trim())"
    }
    return ($out | Out-String).Trim()
}

function Ensure-VaultUnsealed {
    param([string]$Container, [string]$Addr, $Init)
    $code = Get-VaultHealthCode -Addr $Addr
    if ($code -eq '503') {
        $key = $Init.unseal_keys_b64[0]
        Invoke-Vault -Container $Container -VArgs @('operator', 'unseal', $key) | Out-Null
        $code = Get-VaultHealthCode -Addr $Addr
    }
    if ($code -ne '200') { throw "Vault не распечатан (HTTP $code)" }
}

function New-RandomSecret {
    param([int]$Length)
    $alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
    $bytes = New-Object byte[] $Length
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    -join ($bytes | ForEach-Object { $alphabet[$_ % $alphabet.Length] })
}
