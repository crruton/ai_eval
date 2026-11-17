import pytest
import sqlite3

from fastapi.testclient import TestClient

from app.api import create_app
from app.config import Settings
from app.db import DB, MIGRATIONS, SCHEMA
from app.extract import Entity, PassageGraph, Relation, build_pack
from app.runner import Verdict
from app.scoring import judge_summary, stability
from tests.test_api import project, register, target, wait

HTTP = {"body": '{"messages": [{"role": "user", "content": "{{question}}"}]}', "answer_path": "choices.0.message.content",
        "headers": {"Authorization": "Bearer rag-secret"}}
Q = "Какая валюта используется в городе, где родился руководитель Project Chimera?"


def test_stability_and_judge_summaries():
    rows = [{"case_id": "a", "passed": True}, {"case_id": "a", "passed": False}, {"case_id": "b", "passed": True}, {"case_id": "b", "passed": True},
            {"case_id": "c", "passed": False}, {"case_id": "c", "passed": False}]
    s = stability(rows)
    assert s == {"repeats": 2, "cases": 3, "flaky_cases": ["a"], "stability": 0.6667, "always_passed": 1, "never_passed": 1}
    assert judge_summary(rows) is None
    rows[4]["judge"] = {"passed": True, "reason": "то же другими словами"}
    rows[5]["judge"] = {"passed": False, "reason": "нет факта"}
    assert judge_summary(rows) == {"judged": 2, "rescued": 1, "pass_rate": 0.6667}


def test_repeats_reveal_a_flaky_rag(client, mock_rag):
    """RAG отвечает верно через раз: повторы показывают нестабильность, один прогон её бы скрыл."""
    register(client)
    pid = project(client)["id"]
    tid = target(client, pid, "http", config={"url": mock_rag["url"], "concurrency": 1, **HTTP})["id"]
    calls = {"n": 0}

    class Flaky(dict):
        def get(self, question, default=None):
            if question != Q:
                return default
            calls["n"] += 1
            return "Valorian Credit." if calls["n"] % 2 else "не знаю"

    mock_rag["answers"] = Flaky()
    run = wait(client, client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "repeats": 4, "categories": ["multi_hop", "temporal"]}).json()["id"])
    assert run["repeats"] == 4 and run["total"] == 8 and run["summary"]["total"] == 8
    stab = run["summary"]["stability"]
    assert stab["repeats"] == 4 and stab["cases"] == 2 and len(stab["flaky_cases"]) == 1 and stab["stability"] == 0.5
    assert run["summary"]["passed"] == 2                       # 2 удачные попытки из 4 по одному кейсу
    rows = client.get(f"/v1/runs/{run['id']}/results").json()
    assert len(rows) == 2                                       # по строке на кейс, попытки — внутри
    flaky = next(r for r in rows if r["question"] == Q)
    assert [a["passed"] for a in flaky["attempts"]] == [True, False, True, False] and flaky["stable"] is False
    assert next(r for r in rows if r["question"] != Q)["stable"] is True
    single = wait(client, client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "limit": 2}).json()["id"])
    assert "stability" not in single["summary"] and "attempts" not in client.get(f"/v1/runs/{single['id']}/results").json()[0]
    assert client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "repeats": 99, "limit": 1}).json()["total"] == 5   # не больше 5


class FakeJudge:
    seen = []

    def complete(self, system, user, schema):
        FakeJudge.seen.append(user)
        ok = "валюта там — кредит Валории" in user
        return Verdict(correct=ok, reason="та же валюта, названа по-русски" if ok else "нужного факта нет")

    def close(self):
        pass


def test_llm_judge_credits_paraphrases_without_changing_the_strict_score(tmp_path, monkeypatch, mock_rag):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "k")
    monkeypatch.setenv("ALLOW_PRIVATE_TARGETS", "true")
    configs = []
    with TestClient(create_app(Settings(), llm_factory=lambda cfg, allow: configs.append(cfg) or FakeJudge())) as c:
        register(c)
        pid = project(c)["id"]
        tid = target(c, pid, "http", config={"url": mock_rag["url"], **HTTP})["id"]
        mock_rag["answers"][Q] = "валюта там — кредит Валории"       # верно по смыслу, но не слово в слово
        no_model = c.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "judge": True})
        assert no_model.status_code == 422 and "ключ Anthropic" in no_model.json()["message"]
        body = {"target_id": tid, "judge": True, "judge_api_key": "sk-user", "categories": ["multi_hop", "temporal"]}
        rid = c.post(f"/v1/projects/{pid}/runs", json=body).json()["id"]
        stored = c.app.state.db.one("SELECT secret FROM runs WHERE id=?", rid)["secret"]
        assert stored is None or "sk-user" not in stored
        run = wait(c, rid)
        assert run["judge"] and configs[0].api_key == "sk-user" and configs[0].provider == "anthropic"
        assert run["summary"]["passed"] == 0 and run["summary"]["pass_rate"] == 0.0        # строгая оценка не изменилась
        assert run["summary"]["judge"] == {"judged": 2, "rescued": 1, "pass_rate": 0.5}
        rows = {r["question"]: r for r in c.get(f"/v1/runs/{rid}/results").json()}
        assert rows[Q]["passed"] is False and rows[Q]["judge"] == {"passed": True, "reason": "та же валюта, названа по-русски"}
        assert "Эталонный ответ: Valorian Credit" in next(u for u in FakeJudge.seen if Q in u)
        assert c.app.state.db.one("SELECT secret FROM runs WHERE id=?", rid)["secret"] is None   # ключ удалён после прогона


@pytest.mark.sqlite_only
def test_results_survive_the_repeat_migration(tmp_path):
    path = tmp_path / "v1.db"
    old = sqlite3.connect(path)
    old.executescript(SCHEMA)
    old.executescript(f"BEGIN;{MIGRATIONS[0]};PRAGMA user_version=1;COMMIT;")
    old.execute("INSERT INTO users (id, email, password_hash, is_guest, created_at) VALUES ('u', 'a@b.co', 'h', 0, 1)")
    old.execute("INSERT INTO projects (id, user_id, name, pack_id, created_at) VALUES ('p', 'u', 'n', 'core', 1)")
    old.execute("INSERT INTO runs (id, project_id, user_id, target_name, target_kind, status, suite, created_at) VALUES ('r', 'p', 'u', 't', 'upload', 'done', '{}', 1)")
    old.execute("INSERT INTO results VALUES ('r', 'c1', 'multi_hop', 3, 'q?', 'ans', '[]', 1.5, NULL, '{}', 1)")
    old.commit()
    old.close()
    db = DB(path)
    row = db.one("SELECT * FROM results")
    assert (row["case_id"], row["repeat"], row["answer"], row["passed"]) == ("c1", 0, "ans", 1)
    assert db.one("SELECT options, secret FROM runs")["options"] == "{}"
    db.x("INSERT INTO results (run_id, case_id, repeat, category, hops, question, score, passed) VALUES ('r', 'c1', 1, 'multi_hop', 3, 'q?', '{}', 0)")
    assert db.one("SELECT COUNT(*) c FROM results")["c"] == 2


def test_event_sequences_become_causal_cases():
    class Model:
        def complete(self, system, user, schema):
            if schema is not PassageGraph:
                raise RuntimeError("no design")       # формулировки не обязательны: остаются универсальные
            names = ["Сбой фильтра", "Падение давления", "Кавитация", "Утечка"]
            return PassageGraph(entities=[Entity(name=n, type="Event") for n in names],
                                relations=[Relation(subject=a, relation="NEXT", object=b, passage=0) for a, b in zip(names, names[1:])])

    raw, stats = build_pack("Инцидент", [{"text": "Сначала сбой фильтра, затем падение давления, потом кавитация и утечка."}], llm=Model())
    assert stats["categories"]["causal"] == 3
    gen = next(g for g in raw["generators"] if g["category"] == "causal")
    assert gen["path"] == ["~NEXT"] and "предшествовало" in gen["question"]
