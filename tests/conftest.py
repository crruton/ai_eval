import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.config import Settings
from app.packs import PackRegistry

ROOT = Path(__file__).resolve().parent.parent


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
