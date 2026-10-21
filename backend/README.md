# backend

Go-сервисы AI Eval. Модуль `aieval`, Go 1.26.

| Папка | Служба |
|---|---|
| `cmd/api` | REST API, авторизация, команды, создание прогонов |
| `cmd/web` | раздача `frontend/` и прокси `/v1/` в api |
| `cmd/suite` | наборы кейсов с эталонами (внутренняя служба) |
| `cmd/graph` | 13 операций над графом (внутренняя служба) |
| `cmd/runner` | worker: выполняет прогоны из очереди Postgres |
| `internal/` | общие пакеты, см. [arch_docs/architecture-go.md](../arch_docs/architecture-go.md), раздел 4 |
| `deploy/` | `Dockerfile` (один на все службы), `docker-compose.yml`, `.env.example` |

## Команды

```bash
go vet ./...
go test ./...
go build ./...
```

Сборка образа и запуск — из `deploy/` (см. корневой README). Контекст сборки — корень репозитория,
поэтому `frontend/` попадает в образ.

## Правила

- Секреты только из окружения (`config.Require`), без значений по умолчанию.
- Новая переменная окружения — в `deploy/.env.example` и в `arch_docs/architecture-go.md`, раздел 7.
- Новые пакеты с логикой — с тестами; сейчас не покрыты `api`, `store`, `runner`, `pipeline`, `llm` (см. раздел 9 архитектуры).
