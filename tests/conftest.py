import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.config import Settings
from app.packs import PackRegistry

ROOT = Path(__file__).resolve().parent.parent


# Тот же набор тестов гоняется и на PostgreSQL: TEST_DATABASE_URL=postgresql://user:pass@host:5432/postgres pytest
PG_ADMIN_URL = os.environ.get("TEST_DATABASE_URL", "")


def pytest_configure(config):
    config.addinivalue_line("markers", "sqlite_only: проверяет устройство файла SQLite; на PostgreSQL пропускается")
    config.addinivalue_line("markers", "postgres_only: проверяет поведение на PostgreSQL")


def pytest_collection_modifyitems(config, items):
    for item in items:
        if PG_ADMIN_URL and "sqlite_only" in item.keywords:
            item.add_marker(pytest.mark.skip(reason="SQLite-специфичный тест"))
        if not PG_ADMIN_URL and "postgres_only" in item.keywords:
            item.add_marker(pytest.mark.skip(reason="нужен TEST_DATABASE_URL"))


@pytest.fixture(autouse=True)
def postgres_database(monkeypatch):
    """В режиме PostgreSQL каждый тест получает свою пустую базу, после теста она удаляется."""
    if not PG_ADMIN_URL:
        yield None
        return
    import psycopg
    name = "t_" + uuid.uuid4().hex[:12]
    # Служебное соединение открывается до теста и живёт до конца: тесты защиты от SSRF подменяют
    # разрешение DNS, и новое соединение к «localhost» после этого ушло бы на поддельный адрес.
    admin = psycopg.connect(PG_ADMIN_URL, autocommit=True)
    try:
        admin.execute(f'CREATE DATABASE "{name}"')
        url = PG_ADMIN_URL.rsplit("/", 1)[0] + "/" + name
        monkeypatch.setenv("DATABASE_URL", url)
        yield url
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        admin.close()


@pytest.fixture(scope="session")
def registry():
    reg = PackRegistry(ROOT / "packs")
    assert reg.errors == {}
    return reg


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ALLOW_PRIVATE_TARGETS", "true")
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    with TestClient(create_app(Settings())) as c:
        yield c


@pytest.fixture()
def mock_rag():
    """Чужой RAG: отвечает заранее заданным текстом и проверяет заголовок авторизации."""
    state = {"answers": {}, "default": "не знаю", "calls": 0, "status": 200}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            state["calls"] += 1
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.headers.get("Authorization") != "Bearer rag-secret":
                self.send_response(401)
                self.end_headers()
                return
            if self.path == "/ingest":
                state.setdefault("ingested", []).extend(body["documents"])
                self.send_response(204)
                self.end_headers()
                return
            question = body["messages"][0]["content"]
            answer = state["answers"].get(question, state["default"])
            payload = json.dumps({"choices": [{"message": {"content": answer}}],
                                  "sources": [{"text": answer}]}).encode()
            self.send_response(state["status"])
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
    yield state
    server.shutdown()
