# Архитектура AI Eval (Go, микросервисы)

> Документ описывает **текущую реализацию** в `backend/`. Продуктовые цели, метрики и приёмка —
> в [service-design.md](service-design.md). Где код и цели расходятся, см. раздел 11.
> Обновлено: 2026-10-17. Правило: изменение архитектуры сопровождается правкой этого файла в том же PR.

---

## 1. Назначение

Сервис сравнивает два конвейера ответов на вопросы по набору эталонных кейсов:

- **naive RAG** — векторный поиск (FAISS-подобный cosine по эмбеддингам) + LLM;
- **KG RAG** — граф знаний: 13 детерминированных операций над графом + LLM.

Каждый прогон фиксирует долю найденных обязательных фактов, нарушения запрещённых фактов и
итоговый pass/fail по кейсу. Результаты хранятся в PostgreSQL и доступны через REST API и веб-интерфейс.

## 2. Компоненты

| Служба | Бинарник | Порт | Публикуется | Роль | Состояние |
|---|---|---|---|---|---|
| `web` | `cmd/web` | 8080 | да | SPA из `STATIC_DIR` + reverse proxy `/v1/` и `/healthz` в `api` | stateless |
| `api` | `cmd/api` | 8080 (внутр.) | нет | REST API, auth, команды (tenants), миграции схемы, создание прогонов | Postgres |
| `suite` | `cmd/suite` | 8081 (внутр.) | нет | Читает `ai/suites/*/suite.yaml`, валидирует, отдаёт кейсы **вместе с эталонами** | stateless |
| `graph` | `cmd/graph` | 8082 (внутр.) | нет | 13 операций над графом (HTTP) | stateless |
| `runner` | `cmd/runner` | — | нет | Worker: забирает прогон из очереди, выполняет конвейеры, пишет результаты | Postgres |
| `postgres` | образ postgres:16 | 5432 | нет | Данные, очередь прогонов | том `pgdata` |
| `ollama` | образ ollama | 11434 | нет | LLM и эмбеддинги | том `ollama` |
| `model-init` | образ ollama | — | нет | Однократная загрузка моделей | — |

Публичная поверхность — только `web:8080`. Эталонные ответы (`required_facts`, `forbidden_facts`)
доступны только внутреннему `suite` и не отдаются через публичный API (`api` использует suite
для валидации, см. `internal/api/api.go`).

## 3. Потоки данных

**Создание прогона**

```
client → web → api: POST /v1/runs {suite_id, pipelines, repeats, seed, ...}
api: проверка членства в tenant → INSERT runs (status=queued)
```

**Выполнение**

```
runner: ClaimRun (UPDATE ... FOR UPDATE SKIP LOCKED) → status=running
runner → suite: GET /v1/suites/{id} (кейсы + эталон)
for case × pipeline × repeat:
    naive: embed(query), cosine по docs, top-k, LLM
    kg:    graph POST /v1/ops/{name} (несколько шагов), LLM
    metrics: fact recall, forbidden hits, passed
    INSERT case_results
runner → store: Finish (status=done, summary) или Fail (status=failed, error)
```

Очередь — таблица `runs` в Postgres (индекс: `schema.sql`). Lease/heartbeat отсутствуют: если runner
упал, прогон остаётся в `running` (см. раздел 10).

## 4. Структура репозитория

```
backend/    Go-сервисы: cmd/*, internal/*, go.mod; deploy/ (Dockerfile, docker-compose.yml, .env.example)
frontend/   SPA: index.html, app.js, app.css (читается web-службой с диска)
ai/         данные оценки: suites/kg_rag_14/suite.yaml, исходный Colab-ноутбук
arch_docs/  документация (GitBook): архитектура, продукт, процесс, безопасность, анализ
.github/    CI и шаблон PR
```

Пакеты `backend/internal/`:

| Пакет | Назначение |
|---|---|
| `api` | HTTP-обработчики, middleware авторизации, проверка доступа к tenant |
| `auth` | токены сессий (`RandomHex`, `Hash`), cookie, `ParseAdminEmails`, `IsAdmin` |
| `clients` | HTTP-клиенты к suite и graph |
| `config` | `Env`, `EnvInt`, `EnvDuration`, `Require` (обязательные секреты) |
| `graphops` | 13 операций над графом + betweenness centrality (Brandes) |
| `httpx` | JSON-ответы, RFC 7807 problem details, `Serve`, `MaybeHealthcheck` |
| `llm` | клиент Ollama: generate и embed |
| `metrics` | сопоставление фактов (word-boundary), pass-правило, агрегаты (nearest-rank) |
| `pipeline` | `naive_rag`, `kg_rag` |
| `runner` | цикл выполнения прогона, сводка, uplift |
| `store` | pgx, встроенная схема `schema.sql`, tenants, auth, импорт/экспорт |
| `suite` | загрузка и валидация YAML-наборов (`ExpectedCaseCount = 14`) |

## 5. Данные

Схема в `backend/internal/store/schema.sql`, применяется при каждом старте `api`.

| Таблица | Назначение | Замечания |
|---|---|---|
| `runs` | прогоны, статус, сводка, `seed` (DEFAULT 42) | `tenant_id` nullable: legacy-строки без команды |
| `case_results` | результаты по кейсу, конвейеру и повтору | нет UNIQUE на `(run_id, case_number, pipeline, repeat_idx)` |
| `users` | почта, роль, `password_hash` | |
| `sessions` | хеш токена, email, роль, срок жизни | |
| `tenants`, `tenant_members` | команды и членство (роль в команде) | |
| `allowed_emails` | белый список входа | |
| `login_codes` | **не используется** (остаток от варианта «вход по коду») | подлежит удалению |

**Миграции.** Один идемпотентный скрипт на каждом старте. Нет таблицы версий, нет advisory lock:
несколько реплик `api` могут гоняться. Откатов нет.

## 6. Аутентификация и авторизация

**Вход.** `POST /v1/auth/login {email, password}`. Почта должна быть в белом списке
(`allowed_emails`), пароль проверяется bcrypt. Выдаётся случайный токен (32 байта); в БД хранится
только SHA-256 от токена.

**Сессия.** Cookie `aieval_session`: HttpOnly, SameSite=Lax, `Secure` при `SECURE_COOKIE=true`.
Срок жизни 30 дней. Заголовок `X-API-Key` принимается как тот же токен (для скриптов).

**Middleware** (`internal/api/api.go`, `authMiddleware`): нет токена или сессии → 401;
найдена сессия → пользователь кладётся в контекст запроса. Защищены все маршруты `/v1/*`,
кроме `/v1/auth/login` и `/v1/auth/logout`.

**Роли.**
- Платформенный админ — почта из `ADMIN_EMAILS`. Видит все команды и runs, управляет белым списком и пользователями.
- Роль в команде (`tenant_members`): admin / user. `user` видит только runs своих команд.

**Изоляция команд.** `GET /v1/runs` возвращает только runs команд, в которых состоит пользователь
(платформенный админ — все). Фильтр `?tenant_id=` применяется только внутри членства.
Исправлено в `store.ListRuns`: ранее любой залогиненный пользователь мог читать чужие runs
(см. arch_docs/analysis).

## 7. Конфигурация и секреты

Все настройки — переменные окружения. Секреты **без значений по умолчанию**; в окружениях
dev/stage/prod они приходят из Vault (см. [security/secrets.md](security/secrets.md)).

| Переменная | Служба | Обязательна | Назначение |
|---|---|---|---|
| `DATABASE_URL` | api, runner | да | DSN Postgres (содержит пароль) |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | api | да (compose) | первый администратор; пароль сбрасывается при каждом старте |
| `ADMIN_EMAILS` | api | нет | платформенные админы через запятую |
| `POSTGRES_PASSWORD` | compose | да | пароль БД |
| `SUITE_URL`, `GRAPH_URL`, `OLLAMA_URL`, `API_URL` | все | нет | адреса служб |
| `LLM_MODEL` (qwen2.5:3b), `EMBED_MODEL` (all-minilm) | api, runner | нет | модели |
| `DEFAULT_SEED` (42) | api | нет | seed по умолчанию для прогонов |
| `SECURE_COOKIE` (false) | api | нет | `true` за HTTPS |
| `POLL_INTERVAL` (2s) | runner | нет | период опроса очереди |
| `SUITES_DIR` (/suites) | suite | нет | каталог наборов |
| `STATIC_DIR` (/static) | web | нет | каталог SPA |
| `LISTEN_ADDR` | все | нет | адрес прослушивания |

`config.Require` завершает процесс с понятной ошибкой, если обязательная переменная не задана.

## 8. Метрики и конвейеры

- **Сопоставление фактов**: поиск алиаса по границам слов (`metrics.MatchAlias`).
- **FactRecall** = найденные обязательные / все обязательные.
- **Forbidden hits** — число найденных запрещённых фактов.
- **Passed** = непустой ответ AND все обязательные найдены AND нет запрещённых. Порог фиксирован в коде (1.0).
- **Uplift** = pass-rate(kg_rag) − pass-rate(naive_rag).
- **Context recall** считается только для naive (`runner.go`).
- Агрегаты: nearest-rank percentiles.

Промпты конвейеров на русском языке (`pipeline.go`).

## 9. Тесты

| Пакет | Что покрыто |
|---|---|
| `internal/auth` | NewCode, Hash, IsAdmin, ParseAdminEmails, TokenFromRequest, TTL |
| `internal/suite` | реальный набор валидируется; битый набор отвергается |
| `internal/graphops` | 13 тестов по группам операций |
| `internal/metrics` | границы слов, pass-правило, context recall, агрегаты |

**Не покрыто:** `api`, `store`, `runner`, `pipeline`, `llm`, `clients`, `httpx`, `config`, `cmd/*`.
CI настроен, см. `.github/workflows/ci.yml`.

## 10. Известные ограничения и техдолг

Полный реестр с приоритетами: [analysis/](analysis/). Ключевое:

1. **Нет lease/heartbeat у прогонов.** Упавший runner оставляет прогон в `running`. При SIGTERM прогон помечается failed, без повтора.
2. **Нет таймаута на прогон**, повторов при сбоях нет. Таймауты только у клиентов (Ollama 5 мин, suite/graph 30 с).
3. **`SeedAdmin` сбрасывает пароль админа при каждом старте** — пароль, установленный через UI, перезаписывается.
4. **Миграции без версий и блокировки** — гонка при нескольких репликах `api`.
5. **Ошибки наружу**: часть 500-ответов возвращает `err.Error()`.
6. **Нет rate limit и lockout на login**; ответ «разрешён, но без пароля» раскрывает членство в белом списке.
7. **Нет наблюдаемости**: только JSON-логи `slog`; нет access-логов, метрик, трейсинга, request-id.
8. **Health check** строит `http://127.0.0.1` + адрес — ломается при `LISTEN_ADDR=host:port`.
9. **Дубли**: два клиента JSON-HTTP, две функции upsert пользователей, `Result`/`TransferRes`.
10. **Регистр почты**: `IsAdmin` без учёта регистра, а сравнение в БД точное.
11. **Образы без закрепления digest**; `ollama:latest` не закреплён.
12. **Race в `RemoveMember`**: проверка последнего админа без блокировки строк.

## 11. Расхождения с service-design.md

| Тема | Цель (service-design) | Код |
|---|---|---|
| Вход | — | парольный; вход по коду и SMTP не реализованы |
| API-база | `/api/v1`, `X-API-Key` статический ключ | `/v1`, токен сессии |
| Маршруты | `cancel`, `/compare`, `/metrics`, `/gates`, `/report`, `/health` | не реализованы; есть `/healthz` |
| Метрики | context recall для всех конвейеров, precision@k, determinism, stub rate, tokens | только naive context recall |
| Пороги | `gates.yaml` версионируется | порог зашит в код, файла нет |
| Layout наборов | `suites/<name>/cases/*.yaml` | один `suite.yaml` |
| Параметры прогона | `temperature`, `top_k` | в `CreateRunRequest` отсутствуют |

## 12. Запуск локально

```powershell
docker compose -f backend/deploy/vault/docker-compose.yml up -d
powershell -ExecutionPolicy Bypass -File backend/deploy/vault/bootstrap.ps1 -AdminEmail <почта>   # один раз
powershell -ExecutionPolicy Bypass -File backend/deploy/vault/run-compose.ps1 up -d --build
powershell -ExecutionPolicy Bypass -File backend/deploy/vault/run-compose.ps1 up -d --scale runner=3
```

Секреты (`POSTGRES_PASSWORD`, `ADMIN_EMAIL`, `ADMIN_PASSWORD`) читаются из Vault скриптом `run-compose.ps1`.
Первый запуск скачивает модели Ollama (около 2 ГБ): `docker compose -f backend/deploy/docker-compose.yml logs -f model-init`.
Вход: `http://localhost:8080`, почта и пароль из Vault (`kv/aieval/dev`). Подробности: [backend/deploy/vault/README.md](../backend/deploy/vault/README.md).

Разработка без Docker:

```bash
cd backend
go vet ./...
go test ./...
```

Для `web` локально (api запущен на 8080): `STATIC_DIR=../frontend LISTEN_ADDR=:8090 API_URL=http://localhost:8080 go run ./cmd/web`, затем открыть `http://localhost:8090`.
