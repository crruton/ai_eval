"""Заглушка модели и провайдеры Messages API / Responses API: весь тракт без настоящего ключа."""
import json
import threading
from http.server import ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.config import Settings
from app.db import loads
from app.extract import PassageGraph
from app.llm import LLMConfig, LLMError, make_llm
from app.runner import Verdict
from tests.test_api import project, register, target, wait
from tests.test_production import wait_extraction
from tools import mock_llm
from tools.eval_judge import DATA, agreement, evaluate

from tests.test_repeats_judge import HTTP  # noqa: E402


@pytest.fixture()
def stub():
    for k in mock_llm.STATS:
        mock_llm.STATS[k] = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), mock_llm.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.mark.parametrize("provider,suffix", [("anthropic", ""), ("openai", "/v1")])
def test_both_apis_answer_through_the_stub(stub, provider, suffix):
    llm = make_llm(LLMConfig(provider, "stub", "stub", stub + suffix), allow_private=True)
    try:
        v = llm.complete("судья", "Обязательные факты: насос Н-12\n\nОтвет системы:\nЭто насос Н-12", Verdict)
        assert v.correct is True
        assert llm.complete("извлечение", "текст", PassageGraph) == PassageGraph(entities=[], relations=[])
    finally:
        llm.close()
    assert mock_llm.STATS["messages" if provider == "anthropic" else "responses"] == 2
    with pytest.raises(LLMError, match="ключ"):
        make_llm(LLMConfig(provider, "stub", "bad", stub + suffix), allow_private=True).complete("s", "x", Verdict)


def test_openai_needs_key_and_model():
    with pytest.raises(LLMError, match="ключ OpenAI"):
        make_llm(LLMConfig("openai", "m"), allow_private=False)
    with pytest.raises(LLMError, match="название модели"):
        make_llm(LLMConfig("openai", "", "k"), allow_private=False)


def test_service_runs_judge_and_extraction_on_the_stubbed_server_model(stub, tmp_path, monkeypatch, mock_rag):
    """Пока нет ключа, сервис настраивается на заглушку — и прогон с судьёй, и извлечение проходят целиком."""
    for k, v in {"DATA_DIR": str(tmp_path), "SECRET_KEY": "k", "ALLOW_PRIVATE_TARGETS": "true", "EXTRACT_PROVIDER": "openai",
                 "EXTRACT_API_KEY": "stub", "EXTRACT_MODEL": "stub", "EXTRACT_BASE_URL": stub + "/v1"}.items():
        monkeypatch.setenv(k, v)
    with TestClient(create_app(Settings())) as c:
        register(c)
        pid = project(c)["id"]
        tid = target(c, pid, "http", config={"url": mock_rag["url"], **HTTP})["id"]
        run = wait(c, c.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "judge": True}).json()["id"])
        assert run["status"] == "done" and run["summary"]["judge"]["judged"] > 0
        assert mock_llm.STATS["responses"] == run["summary"]["judge"]["judged"]
        e = c.post("/v1/extractions", json={"mode": "llm", "documents": [{"name": "a.txt", "text": "Насос Н-12 входит в состав линии А."}]})
        done = wait_extraction(c, e.json()["id"])
        assert done["status"] in ("done", "failed") and mock_llm.STATS["responses"] > run["summary"]["judge"]["judged"]


def test_user_cannot_point_a_cloud_provider_elsewhere(client):
    """Адрес облачного API задаёт только владелец сервиса: иначе ключ пользователя ушёл бы на чужой адрес."""
    register(client)
    body = {"mode": "llm", "documents": [{"name": "a", "text": "Текст"}],
            "llm": {"provider": "openai", "api_key": "sk-x", "model": "m", "base_url": "http://169.254.169.254/v1"}}
    eid = client.post("/v1/extractions", json=body).json()["id"]
    assert loads(client.app.state.db.one("SELECT params FROM extractions WHERE id=?", eid)["params"])["base_url"] == ""
    body["llm"].pop("api_key")
    assert client.post("/v1/extractions", json=body).status_code == 422


def test_judge_agreement_measurement(stub):
    assert agreement([(True, True), (False, False), (True, False), (False, True)]) == {
        "n": 4, "agreement": 0.5, "kappa": 0.0, "false_accept": 1, "false_reject": 1, "true_accept": 1, "true_reject": 1}
    items = [json.loads(x) for x in DATA.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(items) >= 20 and {i["human"] for i in items} == {True, False}
    llm = make_llm(LLMConfig("anthropic", "", "stub", stub), allow_private=True)
    try:
        summary, rows = evaluate(items, llm)
    finally:
        llm.close()
    assert summary["n"] == len(items) == len(rows) and 0 <= summary["agreement"] <= 1


def test_service_model_client_is_shared_and_user_clients_are_not():
    """Клиент с ключом сервиса создаётся один раз на процесс; клиент с ключом пользователя — на задачу."""
    from app.llm import ClientCache
    made = []

    class Fake:
        closed = False

        def complete(self, *a):
            return "ok"

        def close(self):
            self.closed = True

    def factory(cfg, allow):
        made.append(Fake())
        return made[-1]

    server = LLMConfig("anthropic", "", "server-key")
    cache = ClientCache(factory, server)
    a, b = cache(LLMConfig("anthropic", "", "server-key"), False), cache(LLMConfig("anthropic", "", "server-key"), False)
    a.close()
    assert len(made) == 1 and not made[0].closed and b.complete("s", "u", None) == "ok"
    user = cache(LLMConfig("anthropic", "", "user-key"), False)
    assert len(made) == 2 and user is made[1]                      # чужой ключ — свой клиент
    cache.close()
    assert made[0].closed
    assert ClientCache(factory, None)(server, False) is made[-1]   # без модели сервиса кеша нет
