# AI Eval

Сервис оценки RAG и Knowledge Graph: прогоняет эталонные вопросы через два конвейера —
**naive RAG** и **KG RAG** — и считает автоматические метрики (покрытие обязательных фактов,
запрещённые факты, pass/fail, uplift). Результаты хранятся и доступны через REST API и веб-интерфейс.

Ключевой вопрос: нужен ли граф знаний поверх RAG? На наборе из 14 кейсов «naive RAG против KG RAG»
проверяем это воспроизводимо, без ручной оценки ответов LLM.

> Статус: ранняя версия. Набор из 14 кейсов слишком мал для статистических выводов; сопоставление
> фактов — по подстрокам, не через LLM-судью. Подробности и расхождения с целями — в
> [arch_docs/architecture-go.md](arch_docs/architecture-go.md), раздел 11.

## Быстрый старт (локально, Docker)

Требуется Docker Desktop.

Секреты хранятся в Vault (локальный Vault в Docker). Файл `.env` не нужен.

```powershell
docker compose -f backend/deploy/vault/docker-compose.yml up -d        # Vault
powershell -ExecutionPolicy Bypass -File backend/deploy/vault/bootstrap.ps1 -AdminEmail <почта>   # один раз
powershell -ExecutionPolicy Bypass -File backend/deploy/vault/run-compose.ps1 up -d --build      # стек
```

Открыть `http://localhost:8080`. Пароль администратора: команда в [backend/deploy/vault/README.md](backend/deploy/vault/README.md).
Первый запуск качает модели Ollama (около 2 ГБ) отдельным сервисом `model-init`.

Масштабирование worker: `run-compose.ps1 up -d --scale runner=3`.

Без Vault (только для отладки) можно передать переменные окружения напрямую: `POSTGRES_PASSWORD`,
`ADMIN_EMAIL`, `ADMIN_PASSWORD` и `docker compose -f backend/deploy/docker-compose.yml up`. Compose не имеет
значений по умолчанию и откажется стартовать без них. Правила: [arch_docs/security/secrets.md](arch_docs/security/secrets.md).

## Структура репозитория

```
backend/    Go-сервисы: api, web, suite, graph, runner; deploy/ (Dockerfile, compose)
frontend/   веб-интерфейс (HTML/JS/CSS), раздаётся службой web
ai/         наборы кейсов (suites/kg_rag_14) и исходный Colab-ноутбук
arch_docs/  документация (GitBook): архитектура, продукт, безопасность, процесс, анализ
.github/    CI (ci.yml) и шаблон PR
```

Каждая папка верхнего уровня содержит свой `README.md` с командами и правилами.

## Документация

| Тема | Где |
|---|---|
| Архитектура и состояние реализации | [arch_docs/architecture-go.md](arch_docs/architecture-go.md) |
| Продуктовые цели, метрики, приёмка | [arch_docs/service-design.md](arch_docs/service-design.md) |
| Секреты и Vault | [arch_docs/security/secrets.md](arch_docs/security/secrets.md) |
| Регламент git, MR и CI | [arch_docs/process/git-regulation.md](arch_docs/process/git-regulation.md) |
| Анализ: ценность фич, техдолг, дрейф | [arch_docs/analysis/README.md](arch_docs/analysis/README.md) |

Оглавление для GitBook: [arch_docs/SUMMARY.md](arch_docs/SUMMARY.md).

## Разработка

Ветки: `main` (продуктивная), `dev` (интеграционная), `feature/*`, `fix/*`, `docs/*`.
Прямой push в `main` и `dev` не используется: только Pull Request, зелёный CI и одно ревью.
Полный регламент — [arch_docs/process/git-regulation.md](arch_docs/process/git-regulation.md).

Проверки локально:

```bash
cd backend
gofmt -l .
go vet ./...
go test ./...
```

## Лицензия

Apache-2.0, см. [LICENSE](LICENSE).
