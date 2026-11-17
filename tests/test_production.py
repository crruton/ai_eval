import base64
import io
import re
import sqlite3
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.config import Settings
from app.db import DB, SCHEMA, dumps, loads
from tests.test_api import project, register, target, wait
from tests.test_extract import DOCS, LLM_DOCS, FakeLLM


def wait_extraction(client, eid, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        e = client.get(f"/v1/extractions/{eid}").json()
        if e["status"] in ("done", "failed"):
            return e
        time.sleep(0.05)
    raise AssertionError("извлечение не завершилось")


def docx(text: str) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<w:document><w:body>" + "".join(
            f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in text.strip().splitlines() if line.strip()) + "</w:body></w:document>")
    return base64.b64encode(buf.getvalue()).decode()


def test_documents_to_pack_to_report_without_a_model(client):
    """Главный сценарий: свои документы → граф → пакет → прогон."""
    register(client)
    opts = client.get("/v1/extractions/options").json()
    assert opts["server_llm"] is False and "anthropic" in opts["providers"]
    job = client.post("/v1/extractions", json={"name": "Завод", "mode": "rules", "documents": [
        {"name": "plant.docx", "data": docx(DOCS[0]["text"])}]})
    assert job.status_code == 202, job.text
    done = wait_extraction(client, job.json()["id"])
    assert done["status"] == "done" and done["stats"]["relations"] == 4 and done["stats"]["cases"] >= 3
    assert done["source"].startswith("id: docs-")
    raw = client.app.state.db.one("SELECT input, secret FROM extractions WHERE id=?", done["id"])
    assert raw["input"] == "[]" and raw["secret"] is None      # документы после сборки не хранятся

    meta = client.post("/v1/packs", json={"source": done["source"]}).json()
    assert meta["cases"] == done["stats"]["cases"] and not meta["builtin"]
    pid = project(client, meta["id"])["id"]
    run = wait(client, client.post(f"/v1/projects/{pid}/runs", json={"target_id": target(client, pid, "demo_graph")["id"]}).json()["id"])
    assert run["summary"]["graph_score"] == 100.0


def test_extraction_with_a_model_and_its_failures(tmp_path, monkeypatch):
    from app.llm import LLMError
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "k")
    seen = {}

    def factory(cfg, allow_private):
        seen["cfg"] = cfg
        if cfg.api_key == "bad":
            raise LLMError("Ключ Anthropic API не принят — проверьте ключ")
        return type("L", (FakeLLM,), {"close": lambda self: None})()

    with TestClient(create_app(Settings(), llm_factory=factory)) as c:
        register(c)
        no_key = c.post("/v1/extractions", json={"mode": "llm", "documents": LLM_DOCS})
        assert no_key.status_code == 422 and "свой ключ" in no_key.json()["message"]
        body = {"name": "Стройка", "mode": "llm", "documents": LLM_DOCS, "llm": {"provider": "anthropic", "api_key": "sk-user"}}
        job = c.post("/v1/extractions", json=body).json()
        stored = c.app.state.db.one("SELECT secret FROM extractions WHERE id=?", job["id"])["secret"]
        assert stored is None or "sk-user" not in stored      # зашифрован, а после завершения задачи удалён
        done = wait_extraction(c, job["id"])
        assert done["status"] == "done" and done["stats"]["mode"] == "llm" and seen["cfg"].api_key == "sk-user"
        assert set(done["stats"]["categories"]) >= {"aggregation", "temporal", "multi_hop"}
        assert "sk-user" not in str(c.get("/v1/extractions").json())
        body["llm"]["api_key"] = "bad"
        failed = wait_extraction(c, c.post("/v1/extractions", json=body).json()["id"])
        assert failed["status"] == "failed" and "не принят" in failed["error"]
        assert c.post("/v1/extractions", json={"mode": "rules", "documents": [{"text": ""}]}).status_code == 422
        assert c.post("/v1/extractions", json={"mode": "rules", "documents": [{"name": "x.pdf", "data": "!!!"}]}).status_code == 422


def link_token(mailer, kind):
    return re.search(rf"#/{kind}/(\S+)", mailer.outbox[-1]["body"]).group(1)


def test_password_reset_and_email_verification(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "k")
    monkeypatch.setenv("REQUIRE_VERIFIED_EMAIL", "true")
    with TestClient(create_app(Settings())) as c:
        mailer = c.app.state.mailer
        user = register(c)["user"]
        assert user["must_verify"] and mailer.outbox[-1]["to"] == "eng@example.com"
        pid = project(c)["id"]
        blocked = c.post(f"/v1/projects/{pid}/targets", json={"kind": "http", "config": {"url": "https://x.test"}})
        assert blocked.status_code == 403 and "Подтвердите почту" in blocked.json()["message"]
        assert c.post("/v1/auth/verify", json={"token": "nope"}).status_code == 400
        token = link_token(mailer, "verify")
        assert c.post("/v1/auth/verify", json={"token": token}).status_code == 200
        assert c.post("/v1/auth/verify", json={"token": token}).status_code == 400       # одноразовая
        assert not c.get("/v1/auth/me").json()["must_verify"]

        known = c.post("/v1/auth/password/forgot", json={"email": "eng@example.com"})
        sent = len(mailer.outbox)
        unknown = c.post("/v1/auth/password/forgot", json={"email": "ghost@example.com"})
        assert known.json() == unknown.json() and len(mailer.outbox) == sent           # одинаковый ответ, письмо не ушло
        token = link_token(mailer, "reset")
        assert c.post("/v1/auth/password/reset", json={"token": token, "password": "short"}).status_code == 422
        assert c.post("/v1/auth/password/reset", json={"token": token, "password": "new-password-1"}).status_code == 200
        assert c.get("/v1/auth/me").status_code == 401                                    # старые сессии закрыты
        assert c.post("/v1/auth/login", json={"email": "eng@example.com", "password": "password123"}).status_code == 401
        assert c.post("/v1/auth/login", json={"email": "eng@example.com", "password": "new-password-1"}).status_code == 200


def test_change_password_and_delete_account(client):
    register(client)
    pid = project(client)["id"]
    rid = client.post(f"/v1/projects/{pid}/runs", json={"target_id": target(client, pid)["id"]}).json()["id"]
    wait(client, rid)
    assert client.post("/v1/auth/password/change", json={"current": "wrong", "password": "another-pass-1"}).status_code == 403
    assert client.post("/v1/auth/password/change", json={"current": "password123", "password": "another-pass-1"}).status_code == 200
    assert client.get("/v1/auth/me").status_code == 200
    assert client.request("DELETE", "/v1/auth/me", json={"password": "password123"}).status_code == 403
    assert client.request("DELETE", "/v1/auth/me", json={"password": "another-pass-1"}).status_code == 200
    db = client.app.state.db
    for table in ("users", "projects", "targets", "runs", "results", "sessions"):
        assert db.one(f"SELECT COUNT(*) c FROM {table}")["c"] == 0, table


def test_csrf_request_id_and_body_limit(client):
    register(client)
    evil = client.post("/v1/projects", json={"pack_id": "core"}, headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403 and evil.headers["X-Request-ID"]
    assert client.post("/v1/projects", json={"pack_id": "core"}, headers={"Origin": "http://testserver"}).status_code == 201
    key = client.post("/v1/api-keys", json={"name": "ci"}).json()["key"]
    client.cookies.clear()                      # ключ API — не cookie, CSRF к нему неприменим
    assert client.post("/v1/projects", json={"pack_id": "core"},
                       headers={"Origin": "https://ci.example", "Authorization": f"Bearer {key}"}).status_code == 201
    client.app.state.cfg.max_body_bytes = 100
    big = client.post("/v1/packs", json={"source": "x" * 500}, headers={"Authorization": f"Bearer {key}"})
    assert big.status_code == 413
    assert client.get("/healthz", headers={"X-Request-ID": "abc-123"}).headers["X-Request-ID"] == "abc-123"


def test_readiness_and_metrics(client):
    assert client.get("/readyz").json() == {"ok": True, "reason": None}
    client.post("/v1/auth/guest")
    text = client.get("/metrics").text
    assert 'aieval_users{kind="guest"} 1' in text and "aieval_requests_total" in text and 'aieval_queue_depth{queue="runs"} 0' in text
    client.app.state.cfg.metrics_token = "m-secret"
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer m-secret"}).status_code == 200


def test_production_config_is_checked_at_start(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "short")
    with pytest.raises(RuntimeError) as ex:
        create_app(Settings())
    for name in ("SECRET_KEY", "PUBLIC_URL", "SECURE_COOKIE"):
        assert name in str(ex.value)
    monkeypatch.setenv("SECRET_KEY", "x" * 40)
    monkeypatch.setenv("PUBLIC_URL", "https://aieval.example.com")
    monkeypatch.setenv("SECURE_COOKIE", "true")
    with TestClient(create_app(Settings()), base_url="https://aieval.example.com") as c:
        r = c.get("/healthz")
        assert r.headers["Strict-Transport-Security"].startswith("max-age=")
        assert c.get("/metrics").status_code == 404        # без токена метрики в бою закрыты


def test_janitor_removes_abandoned_guests_and_expired_sessions(client):
    client.post("/v1/auth/guest")
    project(client)
    db, janitor = client.app.state.db, client.app.state.janitor
    assert janitor.sweep()["guests"] == 0
    db.x("UPDATE users SET created_at=0, last_seen_at=0")
    db.x("UPDATE sessions SET expires_at=1")
    swept = janitor.sweep()
    assert swept["guests"] == 1 and swept["sessions"] == 1
    assert swept["stuck_runs"] == 0
    assert db.one("SELECT COUNT(*) c FROM projects")["c"] == 0


@pytest.mark.sqlite_only
def test_existing_database_is_migrated_in_place(tmp_path):
    """База первой версии (без новых колонок и таблиц) открывается новой версией без потери данных."""
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(SCHEMA)
    old.execute("INSERT INTO users VALUES ('u1', 'a@b.co', 'hash', 0, 1.0)")
    old.commit()
    old.close()
    db = DB(path)
    user = db.one("SELECT * FROM users WHERE id='u1'")
    assert user["email"] == "a@b.co" and user["email_verified"] == 0 and user["last_seen_at"] is None
    assert db.one("SELECT COUNT(*) c FROM extractions")["c"] == 0
    version = db.one("PRAGMA user_version")[0]
    assert version >= 1 and DB(path).one("PRAGMA user_version")[0] == version      # повторный запуск ничего не ломает
    db.backup(tmp_path / "copy.db")
    assert sqlite3.connect(tmp_path / "copy.db").execute("SELECT email FROM users").fetchone()[0] == "a@b.co"


def test_run_times_out_instead_of_hanging(client, mock_rag):
    register(client)
    pid = project(client)["id"]
    client.app.state.runner.timeout = -1
    cfg = {"url": mock_rag["url"], "headers": {"Authorization": "Bearer rag-secret"},
           "body": '{"messages": [{"role": "user", "content": "{{question}}"}]}', "answer_path": "choices.0.message.content"}
    run = wait(client, client.post(f"/v1/projects/{pid}/runs", json={"target_id": target(client, pid, "http", config=cfg)["id"]}).json()["id"])
    assert run["status"] == "failed" and "превышено время" in run["error"] and run["summary"]["total"] < 18


@pytest.mark.sqlite_only
def test_concurrent_start_migrates_once(tmp_path):
    """Несколько процессов открывают новую базу одновременно — схема создаётся один раз и без ошибок."""
    import threading
    path, errors = tmp_path / "shared.db", []

    def open_db():
        try:
            DB(path)
        except Exception as ex:  # noqa: BLE001
            errors.append(repr(ex))

    threads = [threading.Thread(target=open_db) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    db = DB(path)
    assert db.one("PRAGMA user_version")[0] == len(__import__("app.db", fromlist=["MIGRATIONS"]).MIGRATIONS)
    assert db.one("SELECT COUNT(*) c FROM results")["c"] == 0


def test_api_answers_in_english_when_asked(client):
    """Сообщения об ошибках и экспорт переводятся тем же словарём, что и интерфейс."""
    en = {"Accept-Language": "en-US,en;q=0.9"}
    assert client.get("/v1/auth/me").json()["message"] == "Требуется вход"                  # по умолчанию — русский
    assert client.get("/v1/auth/me", headers=en).json()["message"] == "Sign-in required"
    assert client.get("/v1/auth/me", headers={"Accept-Language": "ru,en;q=0.5"}).json()["message"] == "Требуется вход"
    register(client)
    pid = project(client, "core_en")["id"]
    bad = client.put(f"/v1/projects/{pid}", json={"triples_text": "a; NOPE; b"}, headers=en).json()
    assert bad["message"] == "Check the pack extension" and bad["errors"][0].startswith("Relations, line 1: relation “NOPE” is not in the pack")
    limit = client.post("/v1/projects/x/runs", json={}, headers=en)
    assert limit.json()["message"] == "Project not found"
    rid = client.post(f"/v1/projects/{pid}/runs", json={"target_id": target(client, pid)["id"]}).json()["id"]
    wait(client, rid)
    md = client.get(f"/v1/runs/{rid}/export?format=md", headers=en).text
    assert "| Graph score |" in md and "## Failure profile" in md and "## Failed cases" in md and "Chains (multi-hop)" in md
    import re
    leftovers = [line for line in md.splitlines() if re.search("[А-Яа-яЁё]", line)]
    assert leftovers == [], leftovers[:3]
    assert "| Графовый балл |" in client.get(f"/v1/runs/{rid}/export?format=md").text


@pytest.mark.sqlite_only
def test_suites_are_stored_compressed_and_old_rows_stay_readable(client, tmp_path, monkeypatch):
    register(client)
    pid = project(client, "industrial")["id"]
    rid = wait(client, client.post(f"/v1/projects/{pid}/runs", json={"target_id": target(client, pid, "demo_graph")["id"]}).json()["id"])["id"]
    db = client.app.state.db
    row = db.one("SELECT typeof(suite) t, length(suite) n FROM runs WHERE id=?", rid)
    assert row["t"] == "blob"
    plain = len(db.one("SELECT suite FROM runs WHERE id=?", rid)["suite"])
    from app.db import loads, dumps
    suite = loads(db.one("SELECT suite FROM runs WHERE id=?", rid)["suite"])
    assert len(dumps(suite).encode()) > 3 * plain                         # сжатие не меньше чем втрое
    # прогон, записанный прежней версией текстом, читается как раньше
    db.x("UPDATE runs SET suite=? WHERE id=?", dumps(suite), rid)
    assert len(client.get(f"/v1/runs/{rid}/results").json()) == 31
    # административная команда сжимает такие строки
    from app import admin
    monkeypatch.setenv("DATA_DIR", str(client.app.state.cfg.data_dir))
    assert admin.main(["compact"]) == 0
    assert db.one("SELECT typeof(suite) t FROM runs WHERE id=?", rid)["t"] == "blob"
    assert len(client.get(f"/v1/runs/{rid}/results").json()) == 31


def test_run_retention_keeps_shared_and_unfinished_runs(client):
    register(client)
    pid = project(client)["id"]
    tid = target(client, pid, "demo_graph")["id"]
    ids = [wait(client, client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "limit": 1}).json()["id"])["id"] for _ in range(3)]
    client.post(f"/v1/runs/{ids[1]}/share", json={"enabled": True})
    db, janitor = client.app.state.db, client.app.state.janitor
    db.x("UPDATE runs SET created_at=1")
    db.x("UPDATE runs SET status='queued' WHERE id=?", ids[2])
    assert janitor.sweep()["old_runs"] == 0                                   # по умолчанию храним всё
    janitor.run_retention = 30 * 86400
    assert janitor.sweep()["old_runs"] == 1
    assert {r["id"] for r in db.q("SELECT id FROM runs")} == {ids[1], ids[2]}
    assert db.one("SELECT COUNT(*) c FROM results WHERE run_id=?", ids[0])["c"] == 0


def test_access_log_levels(client):
    import logging
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    log = logging.getLogger("aieval.access")
    log.addHandler(handler)
    try:
        cfg = client.app.state.cfg
        client.get("/v1/meta")
        client.get("/v1/auth/me")
        assert len(records) == 2
        cfg.access_log = "errors"
        client.get("/v1/meta")
        client.get("/v1/auth/me")                                              # 401 — пишется
        assert len(records) == 3 and '"status": 401' in records[-1].getMessage()
        cfg.access_log = "off"
        client.get("/v1/auth/me")
        assert len(records) == 3
    finally:
        log.removeHandler(handler)


@pytest.mark.postgres_only
def test_postgres_schema_is_created_once_by_concurrent_processes(postgres_database):
    """Несколько серверов стартуют одновременно на одной базе — схему создаёт один, остальные ждут блокировку."""
    import threading
    from app.db import MIGRATIONS, PostgresDB
    errors, dbs = [], []

    def start():
        try:
            dbs.append(PostgresDB(postgres_database, pool_size=2))
        except Exception as ex:  # noqa: BLE001
            errors.append(repr(ex))

    threads = [threading.Thread(target=start) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    try:
        assert errors == []
        assert dbs[0].one("SELECT version FROM schema_version")["version"] == len(MIGRATIONS)
        assert dbs[0].one("SELECT COUNT(*) c FROM schema_version")["c"] == 1
        # набор кейсов хранится как bytea и читается тем же loads
        from app.db import dumps_z, loads
        dbs[0].x("INSERT INTO users (id, email, password_hash, is_guest, created_at) VALUES (?,?,?,0,?)", "u", "a@b.co", "h", 1.5)
        dbs[0].x("INSERT INTO projects (id, user_id, name, pack_id, created_at) VALUES (?,?,?,?,?)", "p", "u", "n", "core", 1.0)
        dbs[0].x("INSERT INTO runs (id, project_id, user_id, target_name, target_kind, status, suite, created_at) VALUES (?,?,?,?,?,?,?,?)",
                 "r", "p", "u", "t", "upload", "done", dumps_z({"cases": [1, 2]}), 1794854123.456789)
        row = dbs[0].one("SELECT suite, created_at FROM runs WHERE id=?", "r")
        assert loads(row["suite"]) == {"cases": [1, 2]} and row["created_at"] == 1794854123.456789   # время без потери точности
    finally:
        for db in dbs:
            db.close()


def test_login_limit_is_shared_between_processes(tmp_path, monkeypatch):
    """Два процесса на одной базе считают попытки входа вместе: лимит не умножается на число процессов."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "k")
    with TestClient(create_app(Settings())) as a, TestClient(create_app(Settings())) as b:
        bad = {"email": "nobody@example.com", "password": "wrong-password"}
        for i in range(20):
            assert (a if i % 2 else b).post("/v1/auth/login", json=bad).status_code == 401
        assert a.post("/v1/auth/login", json=bad).status_code == 429
        assert b.post("/v1/auth/login", json=bad).status_code == 429
        a.app.state.db.x("UPDATE rate_events SET at=at-86400")
        assert a.app.state.janitor.sweep()["rate_events"] == 20       # старые отметки убираются
        assert b.post("/v1/auth/login", json=bad).status_code == 401


@pytest.mark.postgres_only
def test_sqlite_installation_moves_to_postgres(tmp_path, monkeypatch, postgres_database):
    """Работающая установка на SQLite переносится в PostgreSQL: те же пользователи, команды, прогоны и журнал."""
    from app import admin
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "same-secret")
    monkeypatch.delenv("DATABASE_URL")
    with TestClient(create_app(Settings())) as c:                       # исходная установка — SQLite
        register(c)
        team = c.post("/v1/teams", json={"name": "Команда"}).json()["id"]
        pid = project(c, "industrial")["id"]
        c.put(f"/v1/projects/{pid}", json={"team_id": team})
        tid = target(c, pid, "http", config={"url": "https://rag.example.com/ask", "headers": {"Authorization": "Bearer s"}})["id"]
        rid = wait(c, c.post(f"/v1/projects/{pid}/runs", json={"target_id": target(c, pid, "demo_graph")["id"]}).json()["id"])["id"]
        db = c.app.state.db   # старый прогон с несжатым набором кейсов, как до версии 0.6
        db.x("UPDATE runs SET suite=? WHERE id=?", dumps(loads(db.one("SELECT suite FROM runs WHERE id=?", rid)["suite"])), rid)
        before = c.get(f"/v1/runs/{rid}/results").json()
        events = len(c.get(f"/v1/projects/{pid}/events").json())
    monkeypatch.setenv("DATABASE_URL", postgres_database)
    assert admin.main(["copy-to-postgres", str(tmp_path / "aieval.db")]) == 0
    assert admin.main(["copy-to-postgres", str(tmp_path / "aieval.db")]) == 1  # вторая попытка в непустую базу отклоняется
    with TestClient(create_app(Settings())) as c:                       # та же установка — уже на PostgreSQL
        assert c.app.state.db.kind == "postgres"
        assert c.post("/v1/auth/login", json={"email": "eng@example.com", "password": "password123"}).status_code == 200
        assert c.get(f"/v1/runs/{rid}/results").json() == before        # и текстовый набор старого прогона читается
        assert c.get("/v1/teams").json()[0]["name"] == "Команда"
        assert c.post(f"/v1/targets/{tid}/test").status_code == 200     # секрет подключения расшифровывается
        c.post(f"/v1/projects/{pid}/runs", json={"target_id": target(c, pid, "demo_graph")["id"]})
        assert len(c.get(f"/v1/projects/{pid}/events").json()) == events + 2   # журнал продолжает нумерацию
