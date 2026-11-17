"""Хранилище: SQLite, одно соединение на поток, схема создаётся при старте."""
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


# Миграции применяются по порядку и один раз; номер версии хранится в PRAGMA user_version.
# Новая миграция — новый элемент в конце списка. Существующие не редактируются.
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
]


class DB:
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
            for statement in (s.strip() for s in SCHEMA.split(";")):
                if statement:
                    conn.execute(statement)
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            for number, script in enumerate(MIGRATIONS[version:], version + 1):
                for statement in (s.strip() for s in script.split(";")):
                    if statement:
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
