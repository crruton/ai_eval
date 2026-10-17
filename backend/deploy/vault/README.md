# Локальный Vault

Vault в Docker для локальной разработки. Секреты сервисов (пароль PostgreSQL, почта и пароль администратора)
лежат в KV v2 по пути `kv/aieval/dev`. Сервисы не читают Vault напрямую: `run-compose.ps1` входит через AppRole,
читает секреты и передаёт их в окружение процесса `docker compose`. Файл `.env` не создаётся.

> Только для локальной разработки. TLS выключен, Vault слушает `127.0.0.1:8200`, ключ распечатывания
> хранится на диске пользователя. Для dev/stage/prod Vault разворачивает платформа (см. [arch_docs/security/secrets.md](../../../arch_docs/security/secrets.md)).

## Состав

| Файл | Назначение |
|---|---|
| `docker-compose.yml` | сервис Vault (образ `hashicorp/vault:1.18`), том `vault-data` |
| `vault.hcl` | конфигурация сервера: файловое хранилище, один TCP-листенер без TLS |
| `bootstrap.ps1` | однократная настройка: init, unseal, KV v2, секреты, политика, AppRole |
| `run-compose.ps1` | запуск `docker compose` с секретами из Vault |
| `common.ps1` | общие функции для двух скриптов |

Ключи и учётные данные хранятся **вне репозитория**: `%USERPROFILE%\.aieval\vault\`
(`init.json` — ключ распечатывания и root-токен, `approle.json` — role_id и secret_id). Не копировать в git.

## Первый запуск

```powershell
docker compose -f backend/deploy/vault/docker-compose.yml up -d
powershell -ExecutionPolicy Bypass -File backend/deploy/vault/bootstrap.ps1 -AdminEmail <почта администратора>
powershell -ExecutionPolicy Bypass -File backend/deploy/vault/run-compose.ps1 up -d --build
```

`bootstrap.ps1` идемпотентен: повторный запуск не меняет существующие пароли.
Почта администратора обновляется при каждом запуске.

## Повседневная работа

```powershell
# запуск стека (распечатывает Vault, если он запечатан после перезапуска)
powershell -ExecutionPolicy Bypass -File backend/deploy/vault/run-compose.ps1 up -d
# остановка
powershell -ExecutionPolicy Bypass -File backend/deploy/vault/run-compose.ps1 down
```

Прочитать администраторский пароль (он нужен для входа в веб-интерфейс), без записи в файл:

```powershell
$init = Get-Content "$env:USERPROFILE\.aieval\vault\init.json" -Raw | ConvertFrom-Json
docker exec -e VAULT_ADDR=http://127.0.0.1:8200 -e "VAULT_TOKEN=$($init.root_token)" aieval-vault vault kv get -field=ADMIN_PASSWORD kv/aieval/dev
```

Смена пароля администратора: `vault kv patch kv/aieval/dev ADMIN_PASSWORD=...` тем же способом, затем
`run-compose.ps1 up -d api`. Важно: `api` при каждом старте сбрасывает пароль администратора из окружения
(TD-04 в `arch_docs/analysis/`), поэтому смена пароля через UI до перезапуска не сохранится.

Смена пароля PostgreSQL: записать новое значение в Vault, затем
`ALTER USER aieval PASSWORD '...'` в контейнере `deploy-postgres-1` (том уже инициализирован, переменная
`POSTGRES_PASSWORD` на существующий том не действует).

## Что проверено

- Vault запущен, инициализирован, распечатан; KV v2 включён; секреты созданы (версия 1).
- AppRole `aieval-dev` с политикой только на чтение `kv/aieval/dev`.
- `run-compose.ps1` поднимает `postgres`, `suite`, `api`, `web`; службы healthy.
- Вход через `web` (`POST /v1/auth/login`) паролем из Vault: 200; `/v1/auth/me` — роль admin;
  `/v1/runs` без сессии — 401.

## Ограничения

- Один ключ распечатывания (порог 1): удобно локально, для прода нужен auto-unseal.
- `init.json` с root-токеном лежит на диске пользователя без шифрования.
- Secret_id AppRole не истекает (`secret_id_ttl=0`), токены живут 1 час.
- Значения передаются в `vault kv put` аргументами команды, на время выполнения видны в списке процессов контейнера.
- Vault не в общей сети с `docker compose` проекта: доступ через `127.0.0.1:8200` с хоста.
