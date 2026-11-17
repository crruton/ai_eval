import json
import time


def wait(client, rid, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        run = client.get(f"/v1/runs/{rid}").json()
        if run["status"] in ("done", "failed", "cancelled"):
            return run
        time.sleep(0.05)
    raise AssertionError("прогон не завершился")


def register(client, email="eng@example.com"):
    r = client.post("/v1/auth/register", json={"email": email, "password": "password123"})
    assert r.status_code == 200, r.text
    return r.json()


def project(client, pack="core", **kw):
    r = client.post("/v1/projects", json={"pack_id": pack, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def target(client, pid, kind="demo_naive", **kw):
    r = client.post(f"/v1/projects/{pid}/targets", json={"kind": kind, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_auth_flow(client):
    assert client.get("/v1/auth/me").status_code == 401
    assert client.post("/v1/auth/register", json={"email": "bad", "password": "password123"}).status_code == 422
    assert client.post("/v1/auth/register", json={"email": "a@b.co", "password": "short"}).status_code == 422
    register(client)
    assert client.get("/v1/auth/me").json()["email"] == "eng@example.com"
    assert client.post("/v1/auth/register", json={"email": "eng@example.com", "password": "password123"}).status_code == 409
    client.post("/v1/auth/logout")
    assert client.get("/v1/auth/me").status_code == 401
    wrong = client.post("/v1/auth/login", json={"email": "eng@example.com", "password": "nope-nope"})
    missing = client.post("/v1/auth/login", json={"email": "ghost@example.com", "password": "nope-nope"})
    assert wrong.status_code == missing.status_code == 401 and wrong.json() == missing.json()
    assert client.post("/v1/auth/login", json={"email": "eng@example.com", "password": "password123"}).status_code == 200


def test_guest_quick_start_and_upgrade(client):
    """UJ-1: гость за три шага получает отчёт, потом регистрируется и сохраняет проект."""
    user = client.post("/v1/auth/guest").json()["user"]
    assert user["is_guest"] and user["email"] is None
    pid = project(client)["id"]
    tid = target(client, pid)["id"]
    rid = client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid}).json()["id"]
    run = wait(client, rid)
    assert run["status"] == "done" and run["summary"]["total"] == 21
    assert 0 < run["summary"]["pass_rate"] < 0.7 and run["summary"]["failures"]
    assert client.post("/v1/api-keys", json={"name": "ci"}).status_code == 403
    up = client.post("/v1/auth/upgrade", json={"email": "new@example.com", "password": "password123"})
    assert up.status_code == 200 and not up.json()["user"]["is_guest"]
    assert [p["id"] for p in client.get("/v1/projects").json()] == [pid]


def test_graph_reference_scores_100_and_results_explain_cases(client):
    register(client)
    pid = project(client, "industrial")["id"]
    tid = target(client, pid, "demo_graph")["id"]
    run = wait(client, client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid}).json()["id"])
    assert run["summary"]["graph_score"] == 100.0 and run["summary"]["context_recall"] == 1.0
    rows = client.get(f"/v1/runs/{run['id']}/results").json()
    assert len(rows) == run["total"] and all(r["passed"] for r in rows)
    assert all(r["subgraph"]["nodes"] and r["gold_answer"] for r in rows)


def test_suite_preview_hides_gold(client):
    register(client)
    pid = project(client)["id"]
    suite = client.get(f"/v1/projects/{pid}/suite").json()
    assert len(suite["cases"]) == 21
    assert set(suite["cases"][0]) == {"id", "category", "question", "hops", "operation"}
    corpus = [json.loads(x) for x in client.get(f"/v1/projects/{pid}/corpus").text.splitlines()]
    assert len(corpus) == suite["documents"] and {"id", "text"} == set(corpus[0])


def test_http_rag_end_to_end(client, mock_rag):
    """UJ-2: подключить свой RAG, проверить подключение, запустить, прочитать отчёт."""
    register(client)
    pid = project(client)["id"]
    cfg = {"preset": "openai", "url": mock_rag["url"],
           "body": '{"model": "m", "messages": [{"role": "user", "content": "{{question}}"}]}',
           "answer_path": "choices.0.message.content", "contexts_path": "sources.*.text"}
    denied = client.post(f"/v1/projects/{pid}/targets/probe", json={"kind": "http", "config": cfg}).json()
    assert not denied["ok"] and "авторизации" in denied["error"]
    cfg["headers"] = {"Authorization": "Bearer rag-secret"}
    ok = client.post(f"/v1/projects/{pid}/targets/probe", json={"kind": "http", "config": cfg}).json()
    assert ok["ok"] and ok["answer"] == "не знаю" and ok["contexts_found"]

    t = target(client, pid, "http", name="Мой RAG", config=cfg)
    assert t["config"]["header_names"] == ["Authorization"]
    assert "rag-secret" not in json.dumps(t) and "headers_enc" not in t["config"]
    raw = client.app.state.db.one("SELECT config FROM targets WHERE id=?", t["id"])["config"]
    assert "rag-secret" not in raw

    # правка без поля headers не теряет сохранённый секрет
    cfg2 = {k: v for k, v in cfg.items() if k != "headers"}
    assert client.put(f"/v1/targets/{t['id']}", json={"config": cfg2}).json()["config"]["header_names"] == ["Authorization"]
    assert client.post(f"/v1/targets/{t['id']}/test").json()["ok"]

    q = "Какая валюта используется в городе, где родился руководитель Project Chimera?"
    mock_rag["answers"][q] = "В Valoria City используют Valorian Credit."
    run = wait(client, client.post(f"/v1/projects/{pid}/runs", json={"target_id": t["id"]}).json()["id"])
    # «не знаю» — верный ответ на кейсы отказа и контроля доступа, плюс заданный ответ на цепочку
    assert run["status"] == "done" and run["summary"]["passed"] == 3 and run["summary"]["errors"] == 0
    rows = {r["question"]: r for r in client.get(f"/v1/runs/{run['id']}/results").json()}
    assert rows[q]["passed"] and rows[q]["contexts"] == ["В Valoria City используют Valorian Credit."]
    multi = next(c for c in run["summary"]["categories"] if c["category"] == "multi_hop")
    assert multi["pass_rate"] == 1.0


def test_failing_rag_fails_run_with_readable_reason(client, mock_rag):
    register(client)
    pid = project(client)["id"]
    cfg = {"url": mock_rag["url"], "body": '{"messages": [{"role": "user", "content": "{{question}}"}]}',
           "answer_path": "choices.0.message.content"}
    t = target(client, pid, "http", config=cfg)  # без заголовка авторизации → 401 на каждый вопрос
    run = wait(client, client.post(f"/v1/projects/{pid}/runs", json={"target_id": t["id"], "limit": 3}).json()["id"])
    assert run["status"] == "failed" and "авторизации" in run["error"] and run["summary"]["errors"] == 3


def test_http_config_validation(client):
    register(client)
    pid = project(client)["id"]
    bad = [({}, "URL"), ({"url": "http://x.test", "body": "{oops"}, "JSON"),
           ({"url": "http://x.test", "body": '{"q": "hi"}'}, "question"),
           ({"url": "http://x.test", "headers": {"X Bad": "1"}}, "заголовок")]
    for cfg, word in bad:
        r = client.post(f"/v1/projects/{pid}/targets", json={"kind": "http", "config": cfg})
        assert r.status_code == 422 and word in r.json()["message"], r.text


def test_private_addresses_blocked_by_default(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api import create_app
    from app.config import Settings
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ALLOW_PRIVATE_TARGETS", "false")
    with TestClient(create_app(Settings())) as c:
        register(c)
        pid = project(c)["id"]
        for url in ("http://127.0.0.1:9/x", "http://169.254.169.254/latest/meta-data", "http://localhost/x"):
            r = c.post(f"/v1/projects/{pid}/targets/probe", json={"kind": "http", "config": {"url": url}}).json()
            assert not r["ok"] and "внутреннюю сеть" in r["error"], r
        r = c.post(f"/v1/projects/{pid}/targets/probe", json={"kind": "http", "config": {"url": "ftp://example.com/x"}})
        assert r.status_code == 422 and "https://" in r.json()["message"]


def test_settings_and_extension_change_suite(client):
    """UJ-4 и UJ-5."""
    register(client)
    p = project(client, "industrial")
    pid, base = p["id"], p["cases"]
    prev = client.post(f"/v1/projects/{pid}/preview", json={"settings": {"disabled_categories": ["causal"]}}).json()
    assert prev["cases"] == base - 5 and "causal" not in prev["categories"]
    assert client.get(f"/v1/projects/{pid}").json()["cases"] == base  # preview ничего не сохранил

    bad = client.put(f"/v1/projects/{pid}", json={"triples_text": "a; NOPE; b"})
    assert bad.status_code == 422 and "NOPE" in bad.json()["errors"][0]

    saved = client.put(f"/v1/projects/{pid}", json={
        "settings": {"disabled_categories": ["causal"], "strictness": "fuzzy", "weights": {"hierarchy": 5}},
        "triples_text": "Насос Н-30; MAINTAINED_BY; Бригада РМЦ-9\nБригада РМЦ-9; LED_BY; Мастер Белов"}).json()
    assert saved["cases"] == base - 5 + 1 and saved["settings"]["strictness"] == "fuzzy"
    assert saved["available"]["causal"] == 5 and saved["overlay_text"]["triples"].startswith("Насос Н-30")
    questions = client.get(f"/v1/projects/{pid}/questions").text
    assert "Насос Н-30" in questions
    assert any(e["ext"] for e in client.get(f"/v1/projects/{pid}/graph").json()["edges"])


def test_offline_upload(client):
    """UJ-3."""
    register(client)
    pid = project(client)["id"]
    qs = [json.loads(x) for x in client.get(f"/v1/projects/{pid}/questions").text.splitlines()]
    target_q = next(q for q in qs if "IT-ипотека" in q["question"])
    lines = [json.dumps({"case_id": target_q["case_id"], "answer": "Актуальный лимит — 9 млн рублей."}, ensure_ascii=False),
             json.dumps({"case_id": "unknown-1", "answer": "x"}), "not json"]
    r = client.post(f"/v1/projects/{pid}/runs/upload", json={"jsonl": "\n".join(lines)})
    assert r.status_code == 201, r.text
    run = r.json()
    assert run["status"] == "done" and run["target_kind"] == "upload"
    assert run["upload"] == {"matched": 1, "unknown_case_ids": 1, "bad_lines": 1, "missing": 20}
    assert run["summary"]["passed"] == 1 and run["summary"]["errors"] == 20
    assert client.post(f"/v1/projects/{pid}/runs/upload", json={"jsonl": "garbage"}).status_code == 422


def test_compare_share_export(client):
    register(client)
    pid = project(client)["id"]
    a = wait(client, client.post(f"/v1/projects/{pid}/runs", json={"target_id": target(client, pid)["id"]}).json()["id"])
    b = wait(client, client.post(f"/v1/projects/{pid}/runs", json={"target_id": target(client, pid, "demo_graph")["id"]}).json()["id"])
    cmp = client.get(f"/v1/runs/compare?a={a['id']}&b={b['id']}").json()
    assert cmp["common"] == 21 and cmp["broken"] == [] and len(cmp["fixed"]) == 21 - a["summary"]["passed"]

    assert client.get("/v1/public/runs/" + "x" * 24).status_code == 404
    token = client.post(f"/v1/runs/{b['id']}/share", json={"enabled": True}).json()["share_token"]
    client.cookies.clear()
    pub = client.get(f"/v1/public/runs/{token}")
    assert pub.status_code == 200 and pub.json()["run"]["summary"]["graph_score"] == 100.0
    assert "target_id" not in pub.json()["run"]
    client.post("/v1/auth/login", json={"email": "eng@example.com", "password": "password123"})
    client.post(f"/v1/runs/{b['id']}/share", json={"enabled": False})
    assert client.get(f"/v1/public/runs/{token}").status_code == 404

    md = client.get(f"/v1/runs/{a['id']}/export?format=md").text
    assert "Профиль отказов" in md and "Графовый балл" in md
    csv_text = client.get(f"/v1/runs/{a['id']}/export?format=csv").text
    assert len(csv_text.strip().splitlines()) >= 22
    assert client.get(f"/v1/runs/{a['id']}/export?format=json").json()["run"]["id"] == a["id"]


def test_api_key_for_ci(client):
    """UJ-9."""
    register(client)
    pid = project(client)["id"]
    tid = target(client, pid, "demo_graph")["id"]
    key = client.post("/v1/api-keys", json={"name": "ci"}).json()["key"]
    client.cookies.clear()
    h = {"Authorization": f"Bearer {key}"}
    assert client.get("/v1/projects").status_code == 401
    rid = client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid}, headers=h).json()["id"]
    end = time.time() + 15
    while time.time() < end:
        run = client.get(f"/v1/runs/{rid}", headers=h).json()
        if run["status"] == "done":
            break
        time.sleep(0.05)
    assert run["summary"]["graph_score"] >= 90
    assert client.get("/v1/projects", headers={"X-API-Key": "ak_wrong"}).status_code == 401
    listed = client.get("/v1/api-keys", headers=h).json()
    assert listed[0]["prefix"] == key[:10] and "key" not in listed[0]


def test_isolation_between_users(client):
    register(client, "one@example.com")
    pid = project(client)["id"]
    tid = target(client, pid)["id"]
    rid = client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid}).json()["id"]
    wait(client, rid)
    client.cookies.clear()
    register(client, "two@example.com")
    for url in (f"/v1/projects/{pid}", f"/v1/projects/{pid}/targets", f"/v1/runs/{rid}", f"/v1/runs/{rid}/results",
                f"/v1/projects/{pid}/corpus", f"/v1/runs/{rid}/export"):
        assert client.get(url).status_code == 404, url
    assert client.delete(f"/v1/targets/{tid}").status_code == 404
    assert client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid}).status_code == 404
    assert client.get("/v1/projects").json() == []


def test_custom_pack_upload(client):
    """UJ-6."""
    register(client)
    template = client.get("/v1/packs/template").text
    assert client.post("/v1/packs", json={"source": template.replace("id: my-domain", "id: core")}).status_code == 409
    broken = client.post("/v1/packs", json={"source": template.replace("kind: set_difference", "kind: nope")})
    assert broken.status_code == 422 and any("kind" in e for e in broken.json()["errors"])
    assert client.post("/v1/packs", json={"source": "{{{"}).status_code == 422
    meta = client.post("/v1/packs", json={"source": template}).json()
    assert meta["id"] == "my-domain" and not meta["builtin"] and meta["cases"] == 2
    assert "my-domain" in [p["id"] for p in client.get("/v1/packs").json()]
    detail = client.get("/v1/packs/my-domain").json()
    assert detail["graph"]["nodes"] and detail["ontology"]["relations"]
    pid = project(client, "my-domain")["id"]
    run = wait(client, client.post(f"/v1/projects/{pid}/runs",
                                   json={"target_id": target(client, pid, "demo_graph")["id"]}).json()["id"])
    assert run["summary"]["graph_score"] == 100.0
    assert client.delete("/v1/packs/my-domain").status_code == 409
    client.cookies.clear()
    register(client, "other@example.com")
    assert client.get("/v1/packs/my-domain").status_code == 404


def test_quotas(client, monkeypatch):
    client.post("/v1/auth/guest")
    for _ in range(3):
        project(client)
    r = client.post("/v1/projects", json={"pack_id": "core"})
    assert r.status_code == 409 and "Зарегистрируйтесь" in r.json()["message"]
    client.app.state.cfg.guest_runs_per_day = 1
    pid = client.get("/v1/projects").json()[0]["id"]
    tid = target(client, pid, "demo_graph")["id"]
    assert client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid}).status_code == 202
    assert client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid}).status_code == 429


def test_meta_and_health(client):
    assert client.get("/healthz").json()["pack_errors"] == {}
    meta = client.get("/v1/meta").json()
    assert len(meta["categories"]) == 16 and {p["id"] for p in meta["presets"]} == {"simple", "openai", "custom"}


def test_corpus_is_pushed_to_the_rag(client, mock_rag):
    """Корпус уходит в RAG пользователя одной командой — вместо ручной индексации."""
    register(client)
    pid = project(client)["id"]
    base = mock_rag["url"].rsplit("/v1/", 1)[0]
    cfg = {"url": mock_rag["url"], "answer_path": "choices.0.message.content",
           "body": '{"messages": [{"role": "user", "content": "{{question}}"}]}', "ingest_url": base + "/ingest"}
    denied = target(client, pid, "http", config=cfg)
    r = client.post(f"/v1/targets/{denied['id']}/ingest")
    assert r.status_code == 502 and "авторизации" in r.json()["message"]
    t = target(client, pid, "http", config={**cfg, "headers": {"Authorization": "Bearer rag-secret"}})
    assert t["config"]["ingest_url"].endswith("/ingest")
    out = client.post(f"/v1/targets/{t['id']}/ingest").json()
    total = client.get(f"/v1/projects/{pid}/suite").json()["documents"]
    assert out == {"ok": True, "documents": total, "sent": total, "batches": 1}
    assert len(mock_rag["ingested"]) == total and set(mock_rag["ingested"][0]) == {"id", "text"}
    no_url = target(client, pid, "http", config={k: v for k, v in cfg.items() if k != "ingest_url"})
    assert client.post(f"/v1/targets/{no_url['id']}/ingest").status_code == 502
    assert client.post(f"/v1/targets/{target(client, pid)['id']}/ingest").status_code == 422
    bad = client.post(f"/v1/projects/{pid}/targets", json={"kind": "http", "config": {**cfg, "ingest_url": "ftp://x"}})
    assert bad.status_code == 422


def test_shutdown_requeues_a_run_in_progress(tmp_path, monkeypatch, mock_rag):
    """Остановка сервиса посреди прогона: прогон возвращается в очередь и после запуска выполняется заново."""
    import time as _time
    from fastapi.testclient import TestClient
    from app.api import create_app
    from app.config import Settings
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "k")
    monkeypatch.setenv("ALLOW_PRIVATE_TARGETS", "true")
    original = mock_rag["default"]
    mock_rag["default"] = "не знаю"
    cfg = {"url": mock_rag["url"], "concurrency": 1, "headers": {"Authorization": "Bearer rag-secret"},
           "body": '{"messages": [{"role": "user", "content": "{{question}}"}]}', "answer_path": "choices.0.message.content"}
    with TestClient(create_app(Settings())) as c:
        register(c)
        pid = project(c, "industrial")["id"]
        tid = target(c, pid, "http", config=cfg)["id"]
        rid = c.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "repeats": 5}).json()["id"]
        while c.get(f"/v1/runs/{rid}").json()["done"] < 3:
            _time.sleep(0.02)
    # сервис остановлен: прогон снова в очереди, а не завис в «running»
    with TestClient(create_app(Settings())) as c:
        c.post("/v1/auth/login", json={"email": "eng@example.com", "password": "password123"})
        run = wait(c, rid, timeout=60)
        assert run["status"] == "done" and run["summary"]["total"] == 31 * 5
    mock_rag["default"] = original
