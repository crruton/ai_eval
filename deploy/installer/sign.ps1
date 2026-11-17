# Подпись файлов Windows (Authenticode). Режим выбирается по переменным окружения:
#
#   SIGN_PFX_BASE64 + SIGN_PFX_PASSWORD     сертификат в файле .pfx (base64), подпись signtool
#   AZURE_KEY_VAULT_URL + AZURE_CLIENT_ID + AZURE_CLIENT_SECRET + AZURE_TENANT_ID + AZURE_CERT_NAME
#                                           сертификат с ключом в Azure Key Vault (HSM), подпись AzureSignTool —
#                                           так требуют выдавать ключи подписи кода с 2023 года
#   SIGN_SELF_TEST=1                        самоподписанный сертификат: проверка самого шага подписи в CI,
#                                           такие файлы не публикуются
#
# Без этих переменных скрипт ничего не делает и сообщает об этом.
#   pwsh deploy/installer/sign.ps1 dist/aieval.exe dist/aieval-setup.exe
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Files)
$ErrorActionPreference = "Stop"
$Timestamp = if ($env:SIGN_TIMESTAMP_URL) { $env:SIGN_TIMESTAMP_URL } else { "http://timestamp.digicert.com" }

function Find-SignTool {
  $tool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | Select-Object -First 1
  if (-not $tool) { throw "signtool.exe не найден: нужен Windows SDK" }
  return $tool.FullName
}

$mode = if ($env:SIGN_PFX_BASE64) { "pfx" } elseif ($env:AZURE_KEY_VAULT_URL) { "azure" } elseif ($env:SIGN_SELF_TEST -eq "1") { "self" } else { "" }
if (-not $mode) {
  Write-Host "Подпись пропущена: сертификат не настроен (см. docs/05-production.md, раздел «Подпись и установщик»)."
  exit 0
}
$signtool = Find-SignTool

if ($mode -eq "pfx") {
  $pfx = Join-Path $env:RUNNER_TEMP "codesign.pfx"
  [IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String($env:SIGN_PFX_BASE64))
  try {
    foreach ($f in $Files) {
      & $signtool sign /f $pfx /p $env:SIGN_PFX_PASSWORD /fd sha256 /tr $Timestamp /td sha256 /d "AI Eval" $f
      if ($LASTEXITCODE) { throw "signtool не подписал $f" }
    }
  } finally { Remove-Item $pfx -Force }
}
elseif ($mode -eq "azure") {
  dotnet tool install --global AzureSignTool | Out-Null
  foreach ($f in $Files) {
    azuresigntool sign -kvu $env:AZURE_KEY_VAULT_URL -kvi $env:AZURE_CLIENT_ID -kvs $env:AZURE_CLIENT_SECRET `
      -kvt $env:AZURE_TENANT_ID -kvc $env:AZURE_CERT_NAME -tr $Timestamp -td sha256 -fd sha256 -d "AI Eval" $f
    if ($LASTEXITCODE) { throw "AzureSignTool не подписал $f" }
  }
}
else {
  # Самоподписанный сертификат, которому доверяет только этот раннер: проверяем, что шаг подписи работает
  $cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject "CN=AI Eval signing self-test" -CertStoreLocation Cert:\CurrentUser\My
  $store = New-Object System.Security.Cryptography.X509Certificates.X509Store("Root", "LocalMachine")
  $store.Open("ReadWrite"); $store.Add($cert); $store.Close()
  foreach ($f in $Files) {
    & $signtool sign /sha1 $cert.Thumbprint /s My /fd sha256 /d "AI Eval" $f
    if ($LASTEXITCODE) { throw "signtool не подписал $f" }
  }
}

foreach ($f in $Files) {
  & $signtool verify /pa $f
  if ($LASTEXITCODE) { throw "подпись $f не проверяется" }
  $sig = Get-AuthenticodeSignature $f
  Write-Host "$f подписан: $($sig.SignerCertificate.Subject) ($($sig.Status))"
}
