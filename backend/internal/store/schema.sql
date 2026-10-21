CREATE TABLE IF NOT EXISTS runs (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    suite_id     TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('queued', 'running', 'done', 'failed')),
    owner_email  TEXT NOT NULL DEFAULT '',
    pipelines    TEXT[] NOT NULL,
    case_numbers INT[] NOT NULL DEFAULT '{}',
    model        TEXT NOT NULL,
    embed_model  TEXT NOT NULL,
    repeats      INT NOT NULL DEFAULT 1,
    seed         INT NOT NULL DEFAULT 42,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at   TIMESTAMPTZ,
    finished_at  TIMESTAMPTZ,
    summary      JSONB,
    error        TEXT
);

CREATE INDEX IF NOT EXISTS runs_queue ON runs (created_at) WHERE status = 'queued';
CREATE INDEX IF NOT EXISTS runs_owner ON runs (owner_email, created_at DESC);

CREATE TABLE IF NOT EXISTS case_results (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id          UUID NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    case_number     INT NOT NULL,
    pipeline        TEXT NOT NULL,
    repeat_idx      INT NOT NULL,
    answer          TEXT NOT NULL DEFAULT '',
    retrieved       JSONB,
    graph_result    JSONB,
    fact_recall     DOUBLE PRECISION NOT NULL,
    forbidden_hits  INT NOT NULL,
    passed          BOOLEAN NOT NULL,
    context_recall  DOUBLE PRECISION,
    latency_ms      BIGINT NOT NULL,
    error           TEXT
);

CREATE INDEX IF NOT EXISTS case_results_run ON case_results (run_id);

-- Аутентификация: вход по коду на почту, сессии в cookie.
CREATE TABLE IF NOT EXISTS users (
    email      TEXT PRIMARY KEY,
    role       TEXT NOT NULL CHECK (role IN ('admin', 'user')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Код входа: хранится только хеш, TTL короткий, код одноразовый (consumed_at).
CREATE TABLE IF NOT EXISTS login_codes (
    code_hash   TEXT PRIMARY KEY,
    email       TEXT NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS login_codes_email ON login_codes (email, expires_at DESC);

-- Сессия: cookie с токеном, в БД только хеш токена.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    email      TEXT NOT NULL REFERENCES users (email) ON DELETE CASCADE,
    role       TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS sessions_email ON sessions (email);

-- Изоляция: тенанты (команды) и членство с ролью внутри тенанта.
CREATE TABLE IF NOT EXISTS tenants (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name       TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Роль действует внутри тенанта: один человек может быть админом одной команды
-- и обычным участником другой.
CREATE TABLE IF NOT EXISTS tenant_members (
    tenant_id  UUID NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    email      TEXT NOT NULL,
    role       TEXT NOT NULL CHECK (role IN ('admin', 'user')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, email)
);

CREATE INDEX IF NOT EXISTS tenant_members_email ON tenant_members (email);

-- Прогон принадлежит тенанту; доступ читается через членство, а не через owner_email.
ALTER TABLE runs ADD COLUMN IF NOT EXISTS tenant_id UUID REFERENCES tenants (id);
CREATE INDEX IF NOT EXISTS runs_tenant ON runs (tenant_id, created_at DESC);

-- Вход по паролю: в БД только хеш.
ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash TEXT;

-- Белый список: кто вообще имеет право входить. Попадание сюда не даёт прав,
-- только возможность аутентификации; роль задаётся отдельно.
CREATE TABLE IF NOT EXISTS allowed_emails (
    email      TEXT PRIMARY KEY,
    added_by   TEXT NOT NULL DEFAULT '',
    note       TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Пользовательские наборы кейсов. Видны членам команды; id начинается с 'c-', чтобы не путать с встроенными.
-- body — нормализованный JSON набора (формат suite.Suite), его читает runner.
CREATE TABLE IF NOT EXISTS custom_suites (
    id          TEXT PRIMARY KEY,
    tenant_id   UUID NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    owner_email TEXT NOT NULL,
    name        TEXT NOT NULL,
    cases_count INT NOT NULL,
    kg_cases    INT NOT NULL DEFAULT 0,
    body        JSONB NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS custom_suites_tenant ON custom_suites (tenant_id, created_at DESC);
