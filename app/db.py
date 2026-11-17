"""Хранилище: SQLite (по умолчанию) или PostgreSQL (`DATABASE_URL`). Схема создаётся и обновляется при старте.

Код сервиса пишет запросы с параметрами `?` на общем подмножестве SQL, которое понимают обе СУБД;
адаптер PostgreSQL переводит `?` в `%s`. Специфичное для одной СУБД (PRAGMA, typeof, VACUUM) — только здесь и в admin.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
import zlib
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY, email TEXT UNIQUE, password_hash TEXT,
  is_guest INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS api_keys (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, key_hash TEXT NOT NULL UNIQUE, prefix TEXT NOT NULL,
  created_at REAL NOT NULL, last_used_at REAL);
CREATE TABLE IF NOT EXISTS custom_packs (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  pack_id TEXT NOT NULL, source TEXT NOT NULL, created_at REAL NOT NULL,
  UNIQUE(user_id, pack_id));
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, pack_id TEXT NOT NULL, settings TEXT NOT NULL DEFAULT '{}',
  overlay TEXT NOT NULL DEFAULT '{}', overlay_text TEXT NOT NULL DEFAULT '{}',
  created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS targets (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL, kind TEXT NOT NULL, config TEXT NOT NULL DEFAULT '{}',
  created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL, target_id TEXT, target_name TEXT NOT NULL, target_kind TEXT NOT NULL,
  status TEXT NOT NULL, error TEXT, total INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0,
  suite TEXT NOT NULL, summary TEXT, share_token TEXT UNIQUE,
  created_at REAL NOT NULL, started_at REAL, finished_at REAL);
CREATE INDEX IF NOT EXISTS runs_by_project ON runs(project_id, created_at);
CREATE INDEX IF NOT EXISTS runs_by_status ON runs(status, created_at);
CREATE TABLE IF NOT EXISTS results (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, case_id TEXT NOT NULL,
  category TEXT NOT NULL, hops INTEGER NOT NULL, question TEXT NOT NULL,
  answer TEXT, contexts TEXT, latency_ms REAL, error TEXT, score TEXT NOT NULL,
  passed INTEGER NOT NULL, PRIMARY KEY (run_id, case_id));
"""


# Миграции применяются по порядку и один раз; номер версии хранится в PRAGMA user_version (SQLite)
# или в таблице schema_version (PostgreSQL). Новая миграция — новый элемент в конце списка; существующие
# не редактируются. Начиная с шестой, миграция — словарь {"sqlite": "...", "postgres": "..."}, если SQL различается,
# или строка, если он одинаков для обеих СУБД.
MIGRATIONS = [
    """
    ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE users ADD COLUMN last_seen_at REAL;
    CREATE TABLE IF NOT EXISTS email_tokens (
      token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      purpose TEXT NOT NULL, expires_at REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS extractions (
      id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      name TEXT NOT NULL, status TEXT NOT NULL, params TEXT NOT NULL DEFAULT '{}', secret TEXT,
      input TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
      result TEXT, stats TEXT, error TEXT, created_at REAL NOT NULL, finished_at REAL);
    CREATE INDEX IF NOT EXISTS extractions_by_status ON extractions(status, created_at);
    CREATE INDEX IF NOT EXISTS sessions_by_expiry ON sessions(expires_at);
    """,
    # Повторы прогона: у результата появляется номер попытки, он входит в первичный ключ.
    """
    CREATE TABLE results_v2 (
      run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, case_id TEXT NOT NULL, repeat INTEGER NOT NULL DEFAULT 0,
      category TEXT NOT NULL, hops INTEGER NOT NULL, question TEXT NOT NULL,
      answer TEXT, contexts TEXT, latency_ms REAL, error TEXT, score TEXT NOT NULL,
      passed INTEGER NOT NULL, PRIMARY KEY (run_id, case_id, repeat));
    INSERT INTO results_v2 (run_id, case_id, repeat, category, hops, question, answer, contexts, latency_ms, error, score, passed)
      SELECT run_id, case_id, 0, category, hops, question, answer, contexts, latency_ms, error, score, passed FROM results;
    DROP TABLE results;
    ALTER TABLE results_v2 RENAME TO results;
    ALTER TABLE runs ADD COLUMN options TEXT NOT NULL DEFAULT '{}';
    ALTER TABLE runs ADD COLUMN secret TEXT;
    """,
    # Команды: проект можно открыть участникам команды с ролью admin, editor или viewer.
    """
    CREATE TABLE IF NOT EXISTS teams (id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS team_members (
      team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
      user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      role TEXT NOT NULL, created_at REAL NOT NULL, PRIMARY KEY (team_id, user_id));
    ALTER TABLE projects ADD COLUMN team_id TEXT;
    CREATE INDEX IF NOT EXISTS projects_by_team ON projects(team_id);
    """,
    # Приглашения в команду для тех, кто ещё не зарегистрирован: срабатывают при регистрации с этой почтой.
    """
    CREATE TABLE IF NOT EXISTS team_invites (
      team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE, email TEXT NOT NULL,
      role TEXT NOT NULL, created_at REAL NOT NULL, PRIMARY KEY (team_id, email));
    """,
    # Журнал действий: кто и что сделал в проекте или команде.
    """
    CREATE TABLE IF NOT EXISTS events (
      id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, user_id TEXT, user_email TEXT,
      team_id TEXT, project_id TEXT, action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
    CREATE INDEX IF NOT EXISTS events_by_project ON events(project_id, at);
    CREATE INDEX IF NOT EXISTS events_by_team ON events(team_id, at);
    """,
    # Счётчик чувствительных действий (вход, регистрация, письма) — общий для всех процессов и экземпляров.
    {
        "sqlite": """
        CREATE TABLE IF NOT EXISTS rate_events (key TEXT NOT NULL, at REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS rate_events_by_key ON rate_events(key, at);
        """,
        "postgres": """
        CREATE TABLE IF NOT EXISTS rate_events (key TEXT NOT NULL, at DOUBLE PRECISION NOT NULL);
        CREATE INDEX IF NOT EXISTS rate_events_by_key ON rate_events(key, at);
        """,
    },
    # 7: тарифы и платежи. Платежи не ссылаются на пользователя внешним ключом: запись об оплате
    # хранится и после удаления аккаунта (бухгалтерский учёт)
    {
        "sqlite": """
        CREATE TABLE IF NOT EXISTS subscriptions (owner_kind TEXT NOT NULL, owner_id TEXT NOT NULL, plan TEXT NOT NULL,
          paid_until REAL NOT NULL, updated_at REAL NOT NULL, PRIMARY KEY (owner_kind, owner_id));
        CREATE TABLE IF NOT EXISTS payments (id TEXT PRIMARY KEY, user_id TEXT, user_email TEXT, owner_kind TEXT NOT NULL,
          owner_id TEXT NOT NULL, plan TEXT NOT NULL, period TEXT NOT NULL, amount INTEGER NOT NULL, status TEXT NOT NULL,
          provider TEXT NOT NULL, provider_id TEXT, provider_status TEXT, created_at REAL NOT NULL, paid_at REAL);
        CREATE INDEX IF NOT EXISTS payments_by_owner ON payments(owner_kind, owner_id, created_at);
        CREATE INDEX IF NOT EXISTS payments_by_provider ON payments(provider_id);
        """,
        "postgres": """
        CREATE TABLE IF NOT EXISTS subscriptions (owner_kind TEXT NOT NULL, owner_id TEXT NOT NULL, plan TEXT NOT NULL,
          paid_until DOUBLE PRECISION NOT NULL, updated_at DOUBLE PRECISION NOT NULL, PRIMARY KEY (owner_kind, owner_id));
        CREATE TABLE IF NOT EXISTS payments (id TEXT PRIMARY KEY, user_id TEXT, user_email TEXT, owner_kind TEXT NOT NULL,
          owner_id TEXT NOT NULL, plan TEXT NOT NULL, period TEXT NOT NULL, amount INTEGER NOT NULL, status TEXT NOT NULL,
          provider TEXT NOT NULL, provider_id TEXT, provider_status TEXT, created_at DOUBLE PRECISION NOT NULL, paid_at DOUBLE PRECISION);
        CREATE INDEX IF NOT EXISTS payments_by_owner ON payments(owner_kind, owner_id, created_at);
        CREATE INDEX IF NOT EXISTS payments_by_provider ON payments(provider_id);
        """,
    },
    # 8: письмо об окончании тарифа отправлено для этого срока (paid_until), повтор — только после продления
    {
        "sqlite": "ALTER TABLE subscriptions ADD COLUMN reminded_for REAL",
        "postgres": "ALTER TABLE subscriptions ADD COLUMN IF NOT EXISTS reminded_for DOUBLE PRECISION",
    },
]


def _statements(script: str) -> list[str]:
    return [s.strip() for s in script.split(";") if s.strip()]


def _script(migration, dialect: str) -> str:
    return migration[dialect] if isinstance(migration, dict) else migration


class DB:
    """SQLite: одно соединение на поток, записи внутри процесса сериализуются."""

    kind = "sqlite"

    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._lock = threading.Lock()  # SQLite пишет по одному: сериализуем записи сами
        with self._lock:
            # Несколько процессов могут стартовать одновременно: схему меняет тот, кто первым взял
            # исключительную блокировку. SQLite при встречной блокировке может ответить «locked» сразу,
            # не дожидаясь таймаута, поэтому попытка повторяется.
            for attempt in range(120):
                try:
                    self._migrate()
                    break
                except sqlite3.OperationalError as ex:
                    if "locked" not in str(ex) and "busy" not in str(ex) or attempt == 119:
                        raise
                    time.sleep(0.25)

    def _migrate(self) -> None:
        conn = self.conn
        conn.execute("BEGIN EXCLUSIVE")
        try:
            for statement in _statements(SCHEMA):
                conn.execute(statement)
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            for number, migration in enumerate(MIGRATIONS[version:], version + 1):
                for statement in _statements(_script(migration, "sqlite")):
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version={number}")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
            c.row_factory = sqlite3.Row
            for attempt in range(120):   # переключение журнала тоже может упереться в чужую блокировку
                try:
                    c.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if attempt == 119:
                        raise
                    time.sleep(0.25)
            c.execute("PRAGMA foreign_keys=ON")
            self._local.conn = c
        return c

    def q(self, sql: str, *args) -> list[sqlite3.Row]:
        return self.conn.execute(sql, args).fetchall()

    def one(self, sql: str, *args) -> sqlite3.Row | None:
        return self.conn.execute(sql, args).fetchone()

    def x(self, sql: str, *args) -> int:
        with self._lock:
            return self.conn.execute(sql, args).rowcount

    def returning(self, sql: str, *args) -> list[sqlite3.Row]:
        """Запись с RETURNING: атомарно меняет строку и отдаёт её — так задачи берутся из очереди."""
        with self._lock:
            return self.conn.execute(sql, args).fetchall()

    def backup(self, target: Path | str) -> None:
        """Согласованная копия базы без остановки сервиса."""
        dest = sqlite3.connect(str(target))
        try:
            self.conn.backup(dest)
        finally:
            dest.close()

    def many(self, sql: str, rows: list[tuple]) -> None:
        with self._lock:
            self.conn.executemany(sql, rows)

    def close(self) -> None:
        pass   # соединения потоков закрываются вместе с процессом


# Схема PostgreSQL — итог всех миграций SQLite на момент появления PostgreSQL (их было PG_BASELINE).
# Порядок столбцов совпадает с SQLite: часть INSERT в коде перечисляет значения без имён столбцов.
PG_BASELINE = 5
SCHEMA_PG = """
CREATE TABLE users (
  id TEXT PRIMARY KEY, email TEXT UNIQUE, password_hash TEXT,
  is_guest INTEGER NOT NULL DEFAULT 0, created_at DOUBLE PRECISION NOT NULL,
  email_verified INTEGER NOT NULL DEFAULT 0, last_seen_at DOUBLE PRECISION);
CREATE TABLE sessions (
  token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at DOUBLE PRECISION NOT NULL);
CREATE INDEX sessions_by_expiry ON sessions(expires_at);
CREATE TABLE api_keys (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, key_hash TEXT NOT NULL UNIQUE, prefix TEXT NOT NULL,
  created_at DOUBLE PRECISION NOT NULL, last_used_at DOUBLE PRECISION);
CREATE TABLE custom_packs (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  pack_id TEXT NOT NULL, source TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL,
  UNIQUE(user_id, pack_id));
CREATE TABLE projects (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, pack_id TEXT NOT NULL, settings TEXT NOT NULL DEFAULT '{}',
  overlay TEXT NOT NULL DEFAULT '{}', overlay_text TEXT NOT NULL DEFAULT '{}',
  created_at DOUBLE PRECISION NOT NULL, team_id TEXT);
CREATE INDEX projects_by_team ON projects(team_id);
CREATE TABLE targets (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL, kind TEXT NOT NULL, config TEXT NOT NULL DEFAULT '{}',
  created_at DOUBLE PRECISION NOT NULL);
CREATE TABLE runs (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL, target_id TEXT, target_name TEXT NOT NULL, target_kind TEXT NOT NULL,
  status TEXT NOT NULL, error TEXT, total INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0,
  suite BYTEA NOT NULL, summary TEXT, share_token TEXT UNIQUE,
  created_at DOUBLE PRECISION NOT NULL, started_at DOUBLE PRECISION, finished_at DOUBLE PRECISION,
  options TEXT NOT NULL DEFAULT '{}', secret TEXT);
CREATE INDEX runs_by_project ON runs(project_id, created_at);
CREATE INDEX runs_by_status ON runs(status, created_at);
CREATE TABLE results (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, case_id TEXT NOT NULL, repeat INTEGER NOT NULL DEFAULT 0,
  category TEXT NOT NULL, hops INTEGER NOT NULL, question TEXT NOT NULL,
  answer TEXT, contexts TEXT, latency_ms DOUBLE PRECISION, error TEXT, score TEXT NOT NULL,
  passed INTEGER NOT NULL, PRIMARY KEY (run_id, case_id, repeat));
CREATE TABLE email_tokens (
  token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  purpose TEXT NOT NULL, expires_at DOUBLE PRECISION NOT NULL);
CREATE TABLE extractions (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, status TEXT NOT NULL, params TEXT NOT NULL DEFAULT '{}', secret TEXT,
  input TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
  result TEXT, stats TEXT, error TEXT, created_at DOUBLE PRECISION NOT NULL, finished_at DOUBLE PRECISION);
CREATE INDEX extractions_by_status ON extractions(status, created_at);
CREATE TABLE teams (id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL);
CREATE TABLE team_members (
  team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL, PRIMARY KEY (team_id, user_id));
CREATE TABLE team_invites (
  team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE, email TEXT NOT NULL,
  role TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL, PRIMARY KEY (team_id, email));
CREATE TABLE events (
  id BIGSERIAL PRIMARY KEY, at DOUBLE PRECISION NOT NULL, user_id TEXT, user_email TEXT,
  team_id TEXT, project_id TEXT, action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
CREATE INDEX events_by_project ON events(project_id, at);
CREATE INDEX events_by_team ON events(team_id, at);
"""


class PostgresDB:
    """PostgreSQL: пул соединений, каждый запрос — в своей автофиксации. Так несколько серверов делят одну базу."""

    kind = "postgres"
    MIGRATION_LOCK = 7243911   # номер рекомендательной блокировки: схему меняет один процесс

    def __init__(self, url: str, pool_size: int = 10):
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        self.url = url
        self.pool = ConnectionPool(url, min_size=1, max_size=max(2, pool_size), open=True, timeout=30,
                                   kwargs={"autocommit": True, "row_factory": dict_row})
        self._migrate()

    @staticmethod
    def _sql(sql: str) -> str:
        return sql.replace("%", "%%").replace("?", "%s")

    def _migrate(self) -> None:
        with self.pool.connection() as conn, conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (self.MIGRATION_LOCK,))
            conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
            row = conn.execute("SELECT version FROM schema_version").fetchone()
            if row is None:
                for statement in _statements(SCHEMA_PG):
                    conn.execute(statement)
                version = PG_BASELINE
                conn.execute("INSERT INTO schema_version VALUES (%s)", (version,))
            else:
                version = row["version"]
            for number, migration in enumerate(MIGRATIONS[version:], version + 1):
                for statement in _statements(_script(migration, "postgres")):
                    conn.execute(statement)
                conn.execute("UPDATE schema_version SET version=%s", (number,))

    def q(self, sql: str, *args) -> list[dict]:
        with self.pool.connection() as conn:
            return conn.execute(self._sql(sql), args).fetchall()

    def one(self, sql: str, *args) -> dict | None:
        with self.pool.connection() as conn:
            return conn.execute(self._sql(sql), args).fetchone()

    def x(self, sql: str, *args) -> int:
        with self.pool.connection() as conn:
            return conn.execute(self._sql(sql), args).rowcount

    def returning(self, sql: str, *args) -> list[dict]:
        return self.q(sql, *args)

    def many(self, sql: str, rows: list[tuple]) -> None:
        with self.pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.executemany(self._sql(sql), rows)

    def backup(self, target) -> None:
        raise NotImplementedError("Для PostgreSQL используйте pg_dump — см. docs/05-production.md")

    def close(self) -> None:
        self.pool.close()


# Порядок переноса: сначала таблицы, на которые ссылаются другие
COPY_ORDER = ["users", "sessions", "api_keys", "email_tokens", "custom_packs", "teams", "team_members", "team_invites",
              "projects", "targets", "runs", "results", "extractions", "events", "rate_events",
              "subscriptions", "payments"]


def copy_sqlite_to_postgres(source: DB, target: PostgresDB, chunk: int = 2000) -> dict[str, int]:
    """Переносит все данные установки на SQLite в пустую базу PostgreSQL. Возвращает число строк по таблицам."""
    if target.one("SELECT COUNT(*) c FROM users")["c"]:
        raise ValueError("Целевая база PostgreSQL не пуста — перенос возможен только в новую установку")
    copied = {}
    for table in COPY_ORDER:
        cols = [r["name"] for r in source.q(f"PRAGMA table_info({table})")]
        sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
        total, offset = 0, 0
        while True:
            rows = source.q(f"SELECT {', '.join(cols)} FROM {table} LIMIT ? OFFSET ?", chunk, offset)
            if not rows:
                break
            batch = []
            for r in rows:
                values = [r[c] for c in cols]
                if table == "runs":   # в PostgreSQL набор кейсов — всегда сжатый bytea
                    i = cols.index("suite")
                    if isinstance(values[i], str):
                        values[i] = dumps_z(loads(values[i]))
                batch.append(tuple(values))
            target.many(sql, batch)
            total += len(rows)
            offset += chunk
        copied[table] = total
    if copied.get("events"):   # счётчик журнала продолжает нумерацию после перенесённых записей
        target.one("SELECT setval(pg_get_serial_sequence('events', 'id'), (SELECT MAX(id) FROM events))")
    return copied


def connect(cfg) -> DB | PostgresDB:
    """Хранилище по настройкам: DATABASE_URL — PostgreSQL, иначе файл SQLite в DATA_DIR."""
    if getattr(cfg, "database_url", ""):
        return PostgresDB(cfg.database_url, cfg.db_pool_size)
    return DB(cfg.db_path)


def new_id() -> str:
    return uuid.uuid4().hex[:16]


def now() -> float:
    return time.time()


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def dumps_z(obj) -> bytes:
    """JSON со сжатием — для больших редко читаемых значений (набор кейсов прогона). Хранится как BLOB."""
    return zlib.compress(dumps(obj).encode(), 6)


def loads(text: str | bytes | None, default=None):
    """Читает и обычный JSON-текст, и сжатый dumps_z: старые строки базы остаются читаемыми без миграции."""
    if not text:
        return default
    if isinstance(text, (bytes, memoryview)):
        return json.loads(zlib.decompress(bytes(text)))
    return json.loads(text)
