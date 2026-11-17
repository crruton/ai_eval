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
    assert client.post(f"/v1/teams/{tid_team}/members", json={"email": "ghost@example.com"}).status_code == 404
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
