# AI Eval: сервис оценки RAG и Knowledge Graph

> [!NOTE] Реализация перенесена на Go и микросервисы. Актуальная архитектура, запуск в Docker, проверка и план масштабирования: [architecture-go.md](architecture-go.md). Разделы 4 (структура), 7 (архитектура) и 9 (API) ниже описывают исходный Python-вариант; остальные разделы (цели, метрики, приемка, риски) действуют.

Статус: черновик для обсуждения. Все числовые пороги помечены как **предложение** и уточняются после первого базового прогона.

Исходный материал: `поймать_и_обезвредить_14_unit_тестов_для_rag_и_решения_через_knowledge_graphs.py` (Colab-выгрузка, 14 кейсов «naive RAG vs Knowledge Graph»).

---

## 1. Исходная точка (что уже есть)

| Факт из кода | Последствие для сервиса |
|---|---|
| 14 кейсов (кейсы 10 и 11 объединены в один блок), каждый со своим набором документов, запросом и графом | Нужен формальный набор кейсов с эталоном, а не набор ячеек ноутбука |
| Ни одного `assert`; проверка = `print` и чтение ответа LLM глазами | Главная проблема: «тест» не может упасть. Нужны машинные критерии приемки |
| Функции `get_graph_context`, `check_interaction_risk` и др. не реализованы участником и возвращают заглушку (`return ""`), после чего подставляется заготовленный ответ | Кейс может «пройти» без единой строки логики. Нужен **stub guard**: такой результат помечается и не засчитывается |
| Эталонные решения оформлены как markdown внутри строковых литералов и не выполняются | Эталон должен быть исполняемым и проверяемым, иначе он дрейфует от кода |
| Модель `qwen2.5:3b`, `temperature=0.0`, Ollama | Детерминизм не гарантирован между железом и версиями. Его надо измерять |
| Часть кейсов проверяет не ответ модели, а **наличие/отсутствие факта** в графе или контексте (отрицание, агрегация, темпоральность, порядок причин) | Часть метрик можно считать детерминированно, без LLM-судьи |
| Чистые функции графа (обход, пересечение соседей, set difference, centrality) детерминированы | Их можно покрыть обычными unit-тестами без LLM. Это самая дешевая и надежная часть приемки |

---

## 2. Польза сервиса

**Для команды разработки RAG**
- Регрессии ловятся автоматически: смена модели, эмбеддингов, `top_k`, промпта или схемы графа сразу дает сравнимый отчет вместо ручного чтения вывода.
- Ответ на вопрос «нужен ли граф знаний» дается цифрами по категориям ошибок (multi-hop, агрегация, темпоральность, отрицание), а не по впечатлению.

**Для продукта и приемки**
- Понятный критерий «готово»: набор кейсов, пороги и отчет, который можно показать заказчику.
- Аудируемость: для каждого результата видно вопрос, контекст, граф, ответ и причину провала.

**Для обучения и демо**
- 14 кейсов остаются эталонной демонстрацией, почему naive RAG ошибается, и теперь это воспроизводимо.

---

## 3. Цели и не-цели

### 3.1 Цели v1

| ID | Цель | Измеримый результат |
|---|---|---|
| G1 | Перевести 14 кейсов в формальный набор (suite) с эталоном | 14/14 кейсов с запросом, документами, обязательными и запрещенными фактами, эталонными триплетами |
| G2 | Запускать оценку одной командой и через API | Прогон всех кейсов для двух пайплайнов завершается без ручных действий |
| G3 | Сравнивать `naive_rag` и `kg_rag` по метрикам качества | Отчет с pass rate, uplift по категориям, retrieval-метриками |
| G4 | Исключить «ложно зеленые» результаты | Stub guard: 0 результатов `kg_rag`, построенных на заглушке |
| G5 | Дать gate для CI | Прогон возвращает pass/fail по заданным порогам |
| G6 | Делать прогон воспроизводимым | Два прогона с одинаковыми параметрами дают одинаковый pass/fail по большинству кейсов |

### 3.2 Не-цели v1
- Не production-RAG и не чат-бот для пользователей.
- Не автоматическое извлечение графа из произвольных документов (в v1 триплеты заданы в наборе, extraction-качество измеряется отдельно в v2).
- Не сравнение множества LLM на широком наборе (в v1 одна модель, параметр конфигурируемый).
- Не UI-редактор кейсов (в v1 кейсы — файлы в git).

---

## 4. Структура сервиса

```
ai_eval/
├── suites/                    # наборы кейсов в git (YAML), источник истины
│   └── kg_rag_14/
│       ├── suite.yaml         # метаданные набора и версия
│       └── cases/01_multi_hop.yaml ... 14_centrality.yaml
├── src/ai_eval/
│   ├── suite/                 # загрузка и валидация наборов (схема, эталон)
│   ├── pipelines/
│   │   ├── naive_rag.py       # FAISS + эмбеддинги, top_k
│   │   ├── kg_rag.py          # NetworkX, обходы графа, сбор контекста
│   │   └── graph_ops.py       # чистые функции графа (без LLM), покрываются unit-тестами
│   ├── llm/                   # тонкий клиент Ollama (HTTP), учет токенов и латентности
│   ├── evaluate/              # метрики, stub guard, судья (опционально)
│   ├── runner/                # оркестратор прогона, очередь задач
│   ├── api/                   # FastAPI: эндпоинты, схемы, ошибки
│   ├── store/                 # репозиторий результатов (SQLAlchemy)
│   └── report/                # Markdown/HTML-отчеты, сравнение прогонов
├── tests/
│   ├── unit/                  # graph_ops, метрики, парсинг suite
│   ├── contract/              # API-контракт
│   └── acceptance/            # приемочные прогоны на эталонном наборе
├── deploy/
│   ├── docker-compose.yml
│   └── Dockerfile
├── docs/service-design.md     # этот документ
└── pyproject.toml
```

**Почему так.** Кейсы живут в git, а не в ноутбуке, чтобы их можно было ревьюить и версионировать. Чистые функции графа отделены от LLM, чтобы их тесты не зависели от модели. Эталон и результаты хранятся отдельно, поэтому пересчитать метрики можно без повторного запуска LLM.

**Стек (предложение).** Python 3.11, FastAPI, Pydantic v2, SQLAlchemy + PostgreSQL (SQLite для локальной разработки), NetworkX, FAISS, sentence-transformers, pytest. Очередь задач: таблица `runs` в PostgreSQL с `FOR UPDATE SKIP LOCKED`. Redis не нужен, пока нет нагрузки. Вместо `langchain-ollama` достаточно тонкого HTTP-клиента: меньше зависимостей и проще фиксировать версии.

---

## 5. Метрики оценки качества

### 5.1 Определения

Для кейса $c$, пайплайна $p$, прогона $r$:

- **Fact Recall** $FR = \frac{|\{f \in R_c : f \text{ найден в ответу}\}|}{|R_c|}$, где $R_c$ — обязательные факты кейса. Совпадение нормализованное (регистр, пробелы, ё/е) по списку синонимов факта.
- **Forbidden Hit** $FH_c$ = число запрещенных фактов, утверждаемых в ответе. Ловит «слепоту к отрицанию» и ложные срабатывания (например, «есть риск» там, где его нет).
- **Case Pass** $P_c = [FR_c \ge \tau_c] \wedge [FH_c = 0] \wedge [\text{stub} = \text{false}]$. По умолчанию $\tau_c = 1.0$.
- **Context Recall** $CR = \frac{|\text{эталонных свидетельств в контексте}|}{|\text{эталонных свидетельств}|}$. Свидетельство — документ или триплет, который необходим для ответа.
- **Context Precision@k** $CP@k = \frac{|\text{релевантных в top-k}|}{k}$.
- **Determinism** $D = \frac{|\{c : \text{все } R \text{ повторов дали одинаковый нормализованный ответ}\}|}{|C|}$, $R=3$ по умолчанию.
- **Pass Rate** $PR_p = \frac{|\{c : P_c\}|}{|C|}$ по пайплайну.
- **Uplift по категории** $U_k = PR_{kg,k} - PR_{naive,k}$, где $k$ — категория кейса (multi-hop, агрегация, темпоральность, отрицание и т. д.).
- **Stub Rate** = доля результатов `kg_rag`, где функция графа вернула заглушку. Должна быть 0.
- **Латентность** p50/p95 на запрос, без учета холодного старта модели.
- **Токены** вход/выход на кейс (для оценки стоимости, даже при локальной модели).

### 5.2 Таблица метрик и порогов

| Метрика | Что показывает | Порог (предложение) | Гейт CI |
|---|---|---|---|
| Stub Rate `kg_rag` | Честность прохождения | = 0 | Да, блокирующий |
| Suite completeness | Полнота эталона | 14/14 кейсов валидны | Да |
| Pass Rate `kg_rag` | Качество графового пайплайна | ≥ 0.85 (12 из 14) | Да |
| Uplift `kg_rag` − `naive_rag` | Ценность графа | ≥ +3 кейса; фиксируем фактический baseline при первом прогоне | Да (после калибровки) |
| Context Recall `kg_rag` | Полнота извлечения | ≥ 0.90 | Нет (отчет) |
| Context Precision@k `kg_rag` | Шум в контексте | ≥ 0.60 | Нет (отчет) |
| Forbidden Hit Rate | Ложные утверждения | = 0 на кейсах с отрицанием | Да |
| Determinism D | Воспроизводимость | ≥ 0.95 | Нет в v1, гейт в v1.1 |
| Latency p95 | Скорость | ≤ 5 с на T4, модель 3B | Нет (отчет) |
| Регрессия Pass Rate | Изменение к базовому прогону | не хуже базового более чем на 0 кейсов | Да |

Все пороги должны сохраняться в файле `ai/suites/<name>/gates.yaml` и версионироваться вместе с набором. Менять их можно только через PR с обоснованием. **Статус: не реализовано** — порог сейчас зашит в код (`backend/internal/metrics`), см. [architecture-go.md](architecture-go.md) раздел 11.

### 5.3 Что не измеряем автоматически в v1
- Качество формулировки ответа (стиль, полнота сверх эталона). Для этого потом понадобится LLM-судья с калибровкой на ручной разметке.
- Качество извлечения триплетов из текста. Это отдельный suite в v2.

---

## 6. Эталонный набор кейсов (схема)

Каждый кейс — YAML-файл:

```yaml
id: 01_multi_hop
number: 1
title: Multi-hop disconnection
category: multi_hop
query: "Какая валюта используется в городе, где родился руководитель Project Chimera?"
documents:
  - id: d1
    text: "Project Chimera — это секретная инициатива, которой руководит Dr. Elias Thorne."
  - id: d2
    text: "Dr. Elias Thorne — известный физик, родившийся и выросший в Valoria City."
  - id: d3
    text: "Valoria City — независимая экономическая зона, использующая валюту Valorian Credit."
  - id: d4
    text: "Project Chimera-Next — отдельный софтверный проект, управляемый Sarah Jenkins."
evidence:            # эталонные свидетельства для Context Recall
  documents: [d2, d3]
  triples:
    - ["Project Chimera", "led_by", "Dr. Elias Thorne"]
    - ["Dr. Elias Thorne", "born_in", "Valoria City"]
    - ["Valoria City", "uses_currency", "Valorian Credit"]
required_facts:
  - aliases: ["Valorian Credit"]
forbidden_facts:
  - aliases: ["Sarah Jenkins"]
    reason: "дистрактор: другой проект"
```

Обязательные требования к набору:
- у каждого кейса есть хотя бы один обязательный факт и хотя бы одно эталонное свидетельство;
- кейсы с отрицанием (кейс 7, 9) имеют явные `forbidden_facts`;
- набор валидируется схемой при загрузке, ошибка валидации блокирует прогон.

---

## 7. Архитектура

### 7.1 C1 — System Context

```mermaid
flowchart LR
    Dev["ML-инженер / QA"] -->|"запуск прогонов и просмотр отчетов"| Eval["Сервис AI Eval"]
    CI["CI-пайплайн"] -->|"запуск gate по порогам"| Eval
    Eval -->|"генерация ответов"| Ollama["Ollama (qwen2.5:3b)"]
    Eval -->|"эмбеддинги"| HF["Модели эмбеддингов (HF)"]
    Eval -->|"читает наборы кейсов"| Git["Git-репозиторий с suites"]
    Eval -->|"статус прогона (опционально)"| Chat["Чат команды"]
```

### 7.2 C2 — Containers

```mermaid
flowchart TB
    subgraph Clients
        CLI["CLI ai-eval"]
        CIJob["CI job"]
        Browser["Браузер: HTML-отчеты"]
    end

    subgraph AIEval["AI Eval"]
        API["API Service (FastAPI)"]
        Worker["Worker (runner)"]
        DB[("PostgreSQL: прогоны, результаты, метрики")]
        Files[("Артефакты: отчеты, графы JSON")]
    end

    Ollama["Ollama"]
    Suites[("Git: suites/")]

    CLI --> API
    CIJob --> CLI
    Browser --> API
    API --> DB
    API --> Files
    Worker --> DB
    Worker --> Files
    Worker --> Suites
    Worker --> Ollama
```

### 7.3 C3 — Components (Worker)

```mermaid
flowchart TB
    Queue["JobPoller: берет прогон из очереди"] --> Loader["SuiteLoader: читает и валидирует YAML"]
    Loader --> Orchestrator["RunOrchestrator: кейсы x пайплайны x повторы"]
    Orchestrator --> Naive["NaiveRagPipeline"]
    Orchestrator --> KG["KgRagPipeline"]
    Naive --> Index["VectorIndexBuilder (FAISS)"]
    KG --> GraphBuild["GraphBuilder: триплеты -> NetworkX"]
    KG --> GraphOps["GraphOps: обходы, соседи, centrality (чистые функции)"]
    Naive --> LLM["LlmClient (Ollama)"]
    KG --> LLM
    Orchestrator --> Eval["Evaluator"]
    Eval --> FactCheck["FactMatcher: FR, FH"]
    Eval --> RetrievalMetrics["RetrievalMetrics: CR, CP@k"]
    Eval --> StubGuard["StubGuard: заглушки графа"]
    Eval --> Det["DeterminismChecker: повторы"]
    Eval --> Store["RunRepository"]
    Store --> ReportBuilder["ReportBuilder: Markdown/HTML, сравнение прогонов"]
```

### 7.4 Sequence: запуск прогона через API

```mermaid
sequenceDiagram
    actor U as Пользователь / CI
    participant A as API
    participant D as PostgreSQL
    participant W as Worker
    participant S as SuiteLoader
    participant P as Пайплайны
    participant L as Ollama
    participant E as Evaluator

    U->>A: POST /api/v1/runs (suite, pipelines, repeats)
    A->>A: валидация запроса
    A->>D: INSERT run (status=queued)
    A-->>U: 202 Accepted {run_id}
    W->>D: SELECT queued FOR UPDATE SKIP LOCKED
    W->>S: load(suite) + validate
    S-->>W: cases
    loop каждый кейс и пайплайн
        loop repeats
            W->>P: run(case)
            P->>L: generate(prompt)
            L-->>P: answer, tokens
            P-->>W: answer, context, graph, stub_flag
            W->>D: INSERT case_result
        end
    end
    W->>E: aggregate(run)
    E->>D: INSERT metrics, gate_results
    W->>D: UPDATE run (status=done)
    U->>A: GET /api/v1/runs/{id}/report
    A-->>U: отчет и gate: pass/fail
```

### 7.5 Deploy

```mermaid
flowchart TB
    subgraph Host["Хост с GPU (T4 или аналог)"]
        subgraph Compose["docker-compose"]
            API["api: FastAPI"]
            WK["worker: runner"]
            PG[("postgres:16")]
            OL["ollama: GPU"]
        end
        VolFiles[("volume: artifacts")]
        VolModels[("volume: ollama models")]
    end
    Repo["Git: suites и код"] -->|"CI build image"| Registry["Container registry"]
    Registry --> API
    Registry --> WK
    API --> PG
    WK --> PG
    WK --> OL
    WK --> VolFiles
    API --> VolFiles
    OL --> VolModels
    CI["CI job"] -->|"HTTP: POST /runs, GET gate"| API
```

Примечания к deploy:
- В v1 один хост, один worker, один прогон одновременно. Это упрощает воспроизводимость (один и тот же GPU и версия модели).
- Версии модели Ollama, эмбеддингов, образа и commit набора пишутся в каждый прогон.
- Секреты (API-ключ сервиса, строка подключения к БД) передаются через переменные окружения, в git не попадают.

---

## 8. Модель данных (ER)

```mermaid
erDiagram
    SUITE ||--o{ CASE : contains
    SUITE ||--o{ RUN : evaluated_by
    CASE ||--o{ DOCUMENT : has
    CASE ||--o{ CASE_FACT : has
    CASE ||--o{ EVIDENCE : requires
    CASE ||--o{ CASE_RESULT : produces
    RUN ||--o{ CASE_RESULT : contains
    RUN ||--o{ AGGREGATE_METRIC : summarized_as
    RUN ||--o{ GATE_RESULT : checked_by
    GATE ||--o{ GATE_RESULT : evaluated_as

    SUITE {
        uuid id PK
        string name
        string version
        string git_commit
        datetime created_at
    }
    CASE {
        uuid id PK
        uuid suite_id FK
        int number
        string category
        string title
        string query
    }
    DOCUMENT {
        uuid id PK
        uuid case_id FK
        string ref_id
        text text
    }
    CASE_FACT {
        uuid id PK
        uuid case_id FK
        string kind
        json aliases
        string reason
    }
    EVIDENCE {
        uuid id PK
        uuid case_id FK
        string kind
        string ref
    }
    RUN {
        uuid id PK
        uuid suite_id FK
        string status
        string model_name
        string embedding_model
        float temperature
        int repeats
        string code_commit
        string created_by
        datetime started_at
        datetime finished_at
    }
    CASE_RESULT {
        uuid id PK
        uuid run_id FK
        uuid case_id FK
        string pipeline
        int repeat_idx
        text answer
        json retrieved_context
        json graph_edges
        bool stub_used
        float fact_recall
        int forbidden_hits
        bool passed
        float context_recall
        float context_precision
        int latency_ms
        int tokens_in
        int tokens_out
        string error
    }
    AGGREGATE_METRIC {
        uuid id PK
        uuid run_id FK
        string pipeline
        string category
        string name
        float value
    }
    GATE {
        uuid id PK
        uuid suite_id FK
        string metric
        string operator
        float threshold
    }
    GATE_RESULT {
        uuid id PK
        uuid run_id FK
        uuid gate_id FK
        float actual
        bool passed
    }
```

Ключевые решения:
- `CASE_RESULT` хранит полный ответ, контекст и граф. Это нужно для разбора провалов без повторного запуска.
- `stub_used` — отдельный булев флаг, а не скрытая деталь реализации. По нему фильтруются метрики.
- Метрики агрегатов не пересчитываются из сырых данных при каждом запросе: они сохраняются с прогоном. Так отчет прошлого прогона не меняется при изменении формул (версия формулы записывается в `RUN`, если формула меняется).

---

## 9. API (v1)

Базовый путь: `/api/v1`. Формат: JSON. Ошибки: RFC 7807 (`application/problem+json`). Аутентификация: заголовок `X-API-Key` (предложение для внутреннего использования).

| Метод | Путь | Назначение | Коды ответа |
|---|---|---|---|
| GET | `/suites` | список наборов кейсов | 200 |
| GET | `/suites/{suite_id}/cases` | кейсы набора без эталонных ответов | 200, 404 |
| POST | `/runs` | запустить прогон | 202, 400, 404, 409 (набор невалиден) |
| GET | `/runs` | список прогонов с фильтрами | 200 |
| GET | `/runs/{run_id}` | статус и сводка | 200, 404 |
| POST | `/runs/{run_id}/cancel` | отмена queued/running | 202, 409 |
| GET | `/runs/{run_id}/results` | результаты, фильтры `pipeline`, `case`, `passed` | 200, 404 |
| GET | `/runs/{run_id}/results/{result_id}` | полный результат: ответ, контекст, граф | 200, 404 |
| GET | `/runs/{run_id}/metrics` | агрегаты по пайплайнам и категориям | 200, 404 |
| GET | `/runs/{run_id}/gates` | результаты gate: pass/fail | 200, 404 |
| GET | `/runs/{run_id}/report` | отчет (`Accept: text/markdown` или `text/html`) | 200, 404 |
| GET | `/compare?base={id}&head={id}` | сравнение двух прогонов | 200, 404, 409 (разные наборы) |
| GET | `/health` | liveness/readiness | 200, 503 |

### 9.1 Пример: запуск прогона

Запрос:

```http
POST /api/v1/runs
X-API-Key: <секрет из переменной окружения>
Content-Type: application/json

{
  "suite_id": "kg_rag_14",
  "pipelines": ["naive_rag", "kg_rag"],
  "model": "qwen2.5:3b",
  "embedding_model": "sentence-transformers/all-MiniLM-L6-v2",
  "temperature": 0.0,
  "top_k": 2,
  "repeats": 3,
  "case_numbers": null
}
```

Ответ `202 Accepted`:

```json
{
  "run_id": "6f1c2a5e-0d3b-4c8e-9a1f-2b7d9e4c1a10",
  "status": "queued",
  "links": {
    "self": "/api/v1/runs/6f1c2a5e-0d3b-4c8e-9a1f-2b7d9e4c1a10"
  }
}
```

### 9.2 Пример: сводка прогона

```json
{
  "run_id": "6f1c2a5e-0d3b-4c8e-9a1f-2b7d9e4c1a10",
  "status": "done",
  "suite_id": "kg_rag_14",
  "summary": {
    "naive_rag": { "pass_rate": 0.43, "context_recall": 0.61 },
    "kg_rag": { "pass_rate": 0.86, "context_recall": 0.93, "stub_rate": 0.0 }
  },
  "uplift": 0.43,
  "determinism": 0.96,
  "gates_passed": true
}
```

Значения в примере иллюстративные, это не результаты прогона.

### 9.3 Пример: gate для CI

`GET /api/v1/runs/{run_id}/gates` возвращает список проверок с `actual`, `threshold` и `passed`. CI-джоба завершается с ненулевым кодом, если `gates_passed=false`.

---

## 10. Приемка

### 10.1 Уровни проверки

| Уровень | Что проверяем | Инструмент | Критерий прохождения |
|---|---|---|---|
| U1 | Чистые функции графа (`graph_ops`) на эталонных входах и граничных случаях | pytest | 100% тестов зеленые; все 14 функций покрыты |
| U2 | Метрики (FR, FH, CR, CP, D) на синтетических данных с известным ответом | pytest | совпадение с вручную посчитанными значениями |
| U3 | Валидация схемы набора: битые YAML, отсутствующие эталоны | pytest | ошибки ловятся с понятным сообщением |
| C1 | Контракт API по OpenAPI | pytest + schemathesis (опционально) | все эндпоинты соответствуют схеме, ошибки в RFC 7807 |
| A1 | Полный прогон на эталонном наборе, все пайплайны | приемочный тест | выполняется без ошибок, все 14 кейсов имеют результат |
| A2 | Stub guard | приемочный тест | Stub Rate `kg_rag` = 0 |
| A3 | Пороги качества | gate | см. раздел 5.2 |
| A4 | Воспроизводимость | два прогона с одинаковыми параметрами | совпадение pass/fail не менее чем на 13 из 14 кейсов |
| A5 | Производительность | замер p95 | ≤ 5 с на кейс (предложение) |
| D1 | Документация | ревью | README с запуском, описание набора, формул метрик и порогов |

### 10.2 Этапы приемки

1. **Подготовка набора.** Перенос 14 кейсов в YAML, разметка эталонов. Критерий: набор проходит валидацию; эталоны проверил второй человек.
2. **Разработка и U-тесты.** Критерий: U1–U3 и C1 зеленые в CI.
3. **Базовый прогон и калибровка.** Прогон `naive_rag` и `kg_rag`, фиксация baseline. Пороги 5.2 уточняются один раз, после чего фиксируются. Решение о пороге записывается в PR.
4. **Приемочный прогон.** Запуск A1–A5 на чистом окружении, по документу в `arch_docs/`. Результаты прикладываются к релизу.
5. **Пилот в CI.** Две недели в режиме «не блокирует», затем переход на блокирующий gate.

### 10.3 Критерии приемки (чек-лист)

- [ ] 14/14 кейсов в наборе, валидация проходит, эталоны проверены
- [ ] U1–U3, C1 проходят в CI
- [ ] A1: полный прогон без ошибок
- [ ] A2: Stub Rate `kg_rag` = 0
- [ ] A3: Pass Rate `kg_rag` ≥ 0.85 и Uplift ≥ +3 (после калибровки; значения зафиксированы в `gates.yaml`)
- [ ] Forbidden Hit = 0 на кейсах с отрицанием
- [ ] A4: воспроизводимость ≥ 13/14
- [ ] A5: p95 в пределах порога
- [ ] D1: документация в репозитории
- [ ] Владелец продукта и технический лидер подписали приемку

### 10.4 Дефекты

- **Блокирующий:** Stub Rate > 0, падение API-контракта, пропущенный кейс, неверный расчет метрики.
- **Major:** пороги не достигнуты, нестабильность прогона выше допуска.
- **Minor:** формулировки отчета, латентность выше цели, но в пределах допуска.

---

## 11. Риски

| Риск | Вероятность | Митигация |
|---|---|---|
| Эталоны субъективны (например, «ожидаемый» ответ на кейс 7) | Средняя | Двойная проверка эталонов, явные `forbidden_facts`, запись обоснования |
| `qwen2.5:3b` нестабилен на другом железе | Средняя | Фиксация версии модели и хоста, метрика D, повторы |
| Пороги подогнаны под результат | Средняя | Пороги фиксируются до приемочного прогона, изменения только через PR |
| Заглушки тихо маскируют отсутствие реализации | Высокая (уже видно в исходнике) | Stub guard, блокирующий гейт |
| Метрика совпадения фактов по подстроке дает ложные срабатывания | Средняя | Нормализация, список синонимов, выборочная ручная проверка |

---

## 12. Открытые вопросы

1. Сервис внутренний (одна команда) или будет использоваться несколькими проектами? От этого зависят мультиарендность и авторизация.
2. Допустим ли внешний LLM-API (стоимость, приватность данных), или только локальная Ollama?
3. Триплеты в v1 задаются вручную (как сейчас в коде) или должны извлекаться LLM? Во втором случае нужен отдельный набор на качество извлечения.
4. Кто владелец продукта и кто подписывает приемку?

---

## 13. Следующие шаги

1. Согласовать этот документ и ответы на вопросы из раздела 12.
2. Перенести 14 кейсов в `ai/suites/kg_rag_14/` и провалидировать схему.
3. Реализовать `graph_ops` с U1-тестами (быстрее всего даст первую проверяемую ценность).
4. Сделать базовый прогон `naive_rag` и `kg_rag` и зафиксировать пороги.
