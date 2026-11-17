from fastapi.testclient import TestClient

from tests.test_api import project, register, target, wait


def login(client, email):
    client.cookies.clear()
    r = client.post("/v1/auth/login", json={"email": email, "password": "password123"})
    assert r.status_code == 200, r.text


def users(client, *emails):
    for e in emails:
        client.cookies.clear()
        register(client, e)


def test_team_shares_a_project_with_roles(client):
    users(client, "viewer@example.com", "editor@example.com", "outsider@example.com", "lead@example.com")
    # lead создаёт команду и проект, открывает проект команде
    team = client.post("/v1/teams", json={"name": "Платформа RAG"}).json()
    assert team["role"] == "admin" and [m["email"] for m in team["members"]] == ["lead@example.com"]
    tid_team = team["id"]
    ghost = client.post(f"/v1/teams/{tid_team}/members", json={"email": "ghost@example.com"})
    assert ghost.status_code == 201 and ghost.json()["invited"] == "ghost@example.com"      # аккаунта нет — сохранено приглашение
    assert client.delete(f"/v1/teams/{tid_team}/invites/ghost@example.com").status_code == 200
    assert client.post(f"/v1/teams/{tid_team}/members", json={"email": "editor@example.com", "role": "boss"}).status_code == 422
    client.post(f"/v1/teams/{tid_team}/members", json={"email": "editor@example.com", "role": "editor"})
    members = client.post(f"/v1/teams/{tid_team}/members", json={"email": "viewer@example.com", "role": "viewer"}).json()["members"]
    assert {m["email"]: m["role"] for m in members} == {"lead@example.com": "admin", "editor@example.com": "editor", "viewer@example.com": "viewer"}
    pid = project(client, "industrial")["id"]
    tid = target(client, pid, "demo_graph")["id"]
    shared = client.put(f"/v1/projects/{pid}", json={"team_id": tid_team}).json()
    assert shared["team_name"] == "Платформа RAG" and shared["role"] == "owner"
    rid = client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid}).json()["id"]
    wait(client, rid)

    # посторонний не видит ничего
    login(client, "outsider@example.com")
    assert client.get("/v1/projects").json() == [] and client.get("/v1/teams").json() == []
    for url in (f"/v1/projects/{pid}", f"/v1/runs/{rid}", f"/v1/runs/{rid}/results", f"/v1/teams/{tid_team}/members"):
        assert client.get(url).status_code in (404, 405), url
    assert client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid}).status_code == 404
    assert client.post(f"/v1/teams/{tid_team}/members", json={"email": "outsider@example.com"}).status_code == 404

    # наблюдатель читает, но не меняет
    login(client, "viewer@example.com")
    listed = client.get("/v1/projects").json()
    assert [(p["id"], p["role"], p["owner_email"]) for p in listed] == [(pid, "viewer", "lead@example.com")]
    assert client.get(f"/v1/runs/{rid}").json()["summary"]["graph_score"] == 100.0
    assert len(client.get(f"/v1/runs/{rid}/results").json()) == 31
    assert client.get(f"/v1/projects/{pid}/corpus").status_code == 200
    for method, url, body in [("post", f"/v1/projects/{pid}/runs", {"target_id": tid}), ("put", f"/v1/projects/{pid}", {"name": "x"}),
                              ("post", f"/v1/projects/{pid}/targets", {"kind": "demo_naive"}), ("delete", f"/v1/targets/{tid}", None),
                              ("post", f"/v1/runs/{rid}/share", {}), ("delete", f"/v1/runs/{rid}", None), ("delete", f"/v1/projects/{pid}", None),
                              ("post", f"/v1/teams/{tid_team}/members", {"email": "outsider@example.com"}), ("delete", f"/v1/teams/{tid_team}", None)]:
        r = client.request(method.upper(), url, json=body)
        assert r.status_code == 403, (method, url, r.status_code)

    # редактор запускает прогоны и правит настройки, но не удаляет проект и не управляет командой
    login(client, "editor@example.com")
    own_run = wait(client, client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid}).json()["id"])
    assert own_run["status"] == "done"
    assert client.put(f"/v1/projects/{pid}", json={"settings": {"disabled_categories": ["causal"]}}).status_code == 200
    assert client.put(f"/v1/projects/{pid}", json={"team_id": ""}).status_code == 403        # перенос — только создатель
    assert client.delete(f"/v1/projects/{pid}").status_code == 403
    assert client.post(f"/v1/teams/{tid_team}/members", json={"email": "outsider@example.com"}).status_code == 403
    assert len(client.get(f"/v1/projects/{pid}/runs").json()) == 2                            # виден и прогон коллеги

    # редактор выходит из команды сам — доступ пропадает
    me = next(m["user_id"] for m in client.get("/v1/teams").json()[0]["members"] if m["me"])
    assert client.delete(f"/v1/teams/{tid_team}/members/{me}").json()["left"] is True
    assert client.get(f"/v1/projects/{pid}").status_code == 404

    # последний администратор не может уйти; удаление команды возвращает проект в личные
    login(client, "lead@example.com")
    lead = next(m["user_id"] for m in client.get("/v1/teams").json()[0]["members"] if m["me"])
    assert client.delete(f"/v1/teams/{tid_team}/members/{lead}").status_code == 409
    assert client.post(f"/v1/teams/{tid_team}/members", json={"email": "lead@example.com", "role": "viewer"}).status_code == 409
    assert client.delete(f"/v1/teams/{tid_team}").status_code == 200
    back = client.get(f"/v1/projects/{pid}").json()
    assert back["team_id"] is None and len(client.get(f"/v1/projects/{pid}/runs").json()) == 2
    login(client, "viewer@example.com")
    assert client.get("/v1/projects").json() == []


def test_team_uses_the_owners_custom_pack(client):
    """Свой пакет принадлежит создателю проекта, но работать с проектом может вся команда."""
    users(client, "mate@example.com", "author@example.com")
    template = client.get("/v1/packs/template").text
    client.post("/v1/packs", json={"source": template})
    team = client.post("/v1/teams", json={"name": "T"}).json()["id"]
    client.post(f"/v1/teams/{team}/members", json={"email": "mate@example.com"})
    pid = project(client, "my-domain")["id"]
    client.put(f"/v1/projects/{pid}", json={"team_id": team})
    login(client, "mate@example.com")
    assert client.get("/v1/packs/my-domain").status_code == 404           # сам пакет остаётся личным
    assert client.get(f"/v1/projects/{pid}").json()["cases"] == 2
    run = wait(client, client.post(f"/v1/projects/{pid}/runs", json={"target_id": target(client, pid, "demo_graph")["id"]}).json()["id"])
    assert run["summary"]["graph_score"] == 100.0


def test_guests_cannot_create_teams_and_cannot_join_foreign_ones(client):
    client.post("/v1/auth/guest")
    assert client.post("/v1/teams", json={"name": "x"}).status_code == 403
    client.cookies.clear()
    register(client, "solo@example.com")
    assert client.post("/v1/teams", json={"name": ""}).status_code == 422
    pid = project(client)["id"]
    assert client.put(f"/v1/projects/{pid}", json={"team_id": "no-such-team"}).status_code == 403


def test_invite_by_email_joins_on_signup(client):
    """Приглашение для ещё не зарегистрированного человека срабатывает при регистрации с этой почтой."""
    register(client, "lead@example.com")
    team = client.post("/v1/teams", json={"name": "Команда"}).json()["id"]
    assert client.post(f"/v1/teams/{team}/members", json={"email": "not-an-email"}).status_code == 422
    r = client.post(f"/v1/teams/{team}/members", json={"email": "New@Example.com", "role": "viewer"})
    assert r.status_code == 201 and r.json()["invited"] == "new@example.com" and r.json()["mail_sent"] is False
    assert r.json()["invites"] == [{"email": "new@example.com", "role": "viewer"}]
    assert "приглашает вас в команду «Команда»" in client.app.state.mailer.outbox[-1]["body"]
    pid = project(client)["id"]
    client.put(f"/v1/projects/{pid}", json={"team_id": team})
    client.post(f"/v1/teams/{team}/members", json={"email": "gone@example.com"})
    assert client.delete(f"/v1/teams/{team}/invites/gone@example.com").status_code == 200
    assert client.delete(f"/v1/teams/{team}/invites/gone@example.com").status_code == 404

    client.cookies.clear()
    register(client, "new@example.com")
    assert [(p["id"], p["role"]) for p in client.get("/v1/projects").json()] == [(pid, "viewer")]
    client.cookies.clear()
    register(client, "gone@example.com")                       # отозванное приглашение не действует
    assert client.get("/v1/projects").json() == []
    login(client, "lead@example.com")
    view = client.get("/v1/teams").json()[0]
    assert view["invites"] == [] and len(view["members"]) == 2


def test_project_ownership_transfer(client):
    users(client, "editor@example.com", "viewer@example.com", "lead@example.com")
    team = client.post("/v1/teams", json={"name": "T"}).json()["id"]
    client.post(f"/v1/teams/{team}/members", json={"email": "editor@example.com", "role": "editor"})
    client.post(f"/v1/teams/{team}/members", json={"email": "viewer@example.com", "role": "viewer"})
    pid = project(client)["id"]
    assert client.put(f"/v1/projects/{pid}", json={"owner_email": "editor@example.com"}).status_code == 422    # проект ещё личный
    client.put(f"/v1/projects/{pid}", json={"team_id": team})
    assert client.put(f"/v1/projects/{pid}", json={"owner_email": "viewer@example.com"}).status_code == 422    # наблюдателю нельзя
    moved = client.put(f"/v1/projects/{pid}", json={"owner_email": "editor@example.com"}).json()
    assert moved["role"] == "admin" and moved["owner_email"] == "editor@example.com"     # прежний владелец остался админом команды
    assert client.put(f"/v1/projects/{pid}", json={"team_id": ""}).status_code == 403     # и больше не распоряжается проектом
    login(client, "editor@example.com")
    assert client.get(f"/v1/projects/{pid}").json()["role"] == "owner"
    # удаление аккаунта прежнего владельца больше не уносит проект
    login(client, "lead@example.com")
    assert client.request("DELETE", "/v1/auth/me", json={"password": "password123"}).status_code == 200
    login(client, "editor@example.com")
    assert client.get(f"/v1/projects/{pid}").status_code == 200
    # проект на собственном пакете не передаётся
    client.post("/v1/packs", json={"source": client.get("/v1/packs/template").text})
    team2 = client.post("/v1/teams", json={"name": "T2"}).json()["id"]
    client.post(f"/v1/teams/{team2}/members", json={"email": "viewer@example.com", "role": "editor"})
    custom = project(client, "my-domain")["id"]
    client.put(f"/v1/projects/{custom}", json={"team_id": team2})
    assert client.put(f"/v1/projects/{custom}", json={"owner_email": "viewer@example.com"}).status_code == 409


def test_audit_log_records_who_did_what(client):
    users(client, "editor@example.com", "lead@example.com")
    team = client.post("/v1/teams", json={"name": "Команда"}).json()["id"]
    client.post(f"/v1/teams/{team}/members", json={"email": "editor@example.com", "role": "editor"})
    client.post(f"/v1/teams/{team}/members", json={"email": "later@example.com"})
    pid = project(client, name="Проект А")["id"]
    client.put(f"/v1/projects/{pid}", json={"team_id": team})
    tid = target(client, pid, "http", name="Мой RAG", config={"url": "https://rag.example.com/ask", "headers": {"Authorization": "Bearer top-secret"}})["id"]
    login(client, "editor@example.com")
    rid = client.post(f"/v1/projects/{pid}/runs", json={"target_id": target(client, pid, "demo_graph")["id"], "repeats": 2}).json()["id"]
    wait(client, rid)
    client.put(f"/v1/projects/{pid}", json={"settings": {"disabled_categories": ["causal"]}})
    client.post(f"/v1/runs/{rid}/share", json={"enabled": True})
    client.post(f"/v1/runs/{rid}/share", json={"enabled": True})          # повторное включение не плодит записей
    client.delete(f"/v1/targets/{tid}")

    events = client.get(f"/v1/projects/{pid}/events").json()
    seen = [(e["user"], e["action"]) for e in reversed(events)]
    assert seen == [("lead@example.com", "project.created"), ("lead@example.com", "project.shared"), ("lead@example.com", "target.created"),
                    ("editor@example.com", "target.created"), ("editor@example.com", "run.started"), ("editor@example.com", "project.settings"),
                    ("editor@example.com", "run.shared"), ("editor@example.com", "target.deleted")]
    started = next(e for e in events if e["action"] == "run.started")
    assert "×2" in started["detail"] and "top-secret" not in str(events)
    team_log = [e["action"] for e in client.get(f"/v1/teams/{team}/events").json()]
    assert {"team.member_added", "team.invited", "project.shared", "run.started"} <= set(team_log)
    assert "project.created" not in team_log                              # проект был личным, когда создавался

    client.cookies.clear()
    register(client, "stranger@example.com")
    assert client.get(f"/v1/projects/{pid}/events").status_code == 404
    assert client.get(f"/v1/teams/{team}/events").status_code == 404


def test_team_has_a_shared_daily_run_limit(client):
    """Добавление участников не умножает лимит: прогоны по проектам команды считаются вместе."""
    users(client, "one@example.com", "two@example.com", "lead@example.com")
    team = client.post("/v1/teams", json={"name": "T"}).json()["id"]
    for e in ("one@example.com", "two@example.com"):
        client.post(f"/v1/teams/{team}/members", json={"email": e, "role": "editor"})
    pid = project(client)["id"]
    tid = target(client, pid, "demo_graph")["id"]
    client.put(f"/v1/projects/{pid}", json={"team_id": team})
    client.app.state.cfg.team_runs_per_day = 2
    assert client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "limit": 1}).status_code == 202
    login(client, "one@example.com")
    assert client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "limit": 1}).status_code == 202
    login(client, "two@example.com")
    blocked = client.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "limit": 1}, headers={"Accept-Language": "en"})
    assert blocked.status_code == 429 and blocked.json()["message"] == "The team's daily run limit has been reached (2)"
    own = project(client)["id"]                                   # личные проекты под командный лимит не попадают
    assert client.post(f"/v1/projects/{own}/runs", json={"target_id": target(client, own, "demo_graph")["id"], "limit": 1}).status_code == 202
    card = client.get("/v1/teams").json()[0]
    assert (card["runs_today"], card["runs_per_day"]) == (2, 2)
