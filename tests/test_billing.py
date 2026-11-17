"""Тарифы и оплата: лимиты по тарифу, тестовая оплата, ЮKassa с перепроверкой уведомлений."""
import base64
import dataclasses
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app import admin
from app.api import create_app
from app.billing import PLANS
from app.config import Settings
from tests.test_api import project, register, target, wait

DAY = 86400


def make(tmp_path, monkeypatch, **env):
    for k, v in {"DATA_DIR": str(tmp_path), "SECRET_KEY": "k", "ALLOW_PRIVATE_TARGETS": "true",
                 "BILLING_ENABLED": "true", "BILLING_PROVIDER": "stub", **env}.items():
        monkeypatch.setenv(k, v)
    return TestClient(create_app(Settings()))


def stub_pay(c, payment_id: str, action: str = "pay"):
    page = c.get(f"/v1/billing/stub/{payment_id}")
    assert page.status_code == 200 and "Тестовая оплата" in page.text
    r = c.post(f"/v1/billing/stub/{payment_id}", content=f"action={action}",
               headers={"Content-Type": "application/x-www-form-urlencoded"}, follow_redirects=False)
    assert r.status_code == 303 and payment_id in r.headers["location"]


def test_billing_is_off_by_default(client):
    register(client)
    assert client.get("/v1/billing").json() == {"enabled": False}
    assert client.post("/v1/billing/checkout", json={"plan": "pro"}).status_code == 404
    plans = client.get("/v1/billing/plans").json()
    assert plans["enabled"] is False and [p["id"] for p in plans["plans"]] == ["free", "pro", "team", "enterprise"]


def test_free_plan_limits_and_upgrade_with_test_payment(tmp_path, monkeypatch):
    with make(tmp_path, monkeypatch) as c:
        register(c)
        info = c.get("/v1/billing").json()
        assert info["plan"]["id"] == "free" and info["usage"]["projects_limit"] == 3
        for _ in range(3):
            project(c)
        over = c.post("/v1/projects", json={"pack_id": "core"})
        assert over.status_code == 402 and over.json()["upgrade"] == "pro"
        pid = c.get("/v1/projects").json()[0]["id"]
        tid = target(c, pid, "demo_graph")["id"]
        many = c.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "repeats": 3})
        assert many.status_code == 402 and "Про" in many.json()["message"]

        bad = c.post("/v1/billing/checkout", json={"plan": "team", "period": "month"})
        assert bad.status_code == 422                                  # тариф команды — только для команды
        assert c.post("/v1/billing/checkout", json={"plan": "enterprise"}).status_code == 422
        cancelled = c.post("/v1/billing/checkout", json={"plan": "pro", "period": "month"}).json()
        stub_pay(c, cancelled["payment_id"], "cancel")
        assert c.get(f"/v1/billing/payments/{cancelled['payment_id']}").json()["status"] == "canceled"
        assert c.get("/v1/billing").json()["plan"]["id"] == "free"

        pay = c.post("/v1/billing/checkout", json={"plan": "pro", "period": "month"}).json()
        assert pay["confirmation_url"].endswith(f"/v1/billing/stub/{pay['payment_id']}")
        stub_pay(c, pay["payment_id"])
        info = c.get("/v1/billing").json()
        assert info["plan"]["id"] == "pro" and info["paid_until"] > time.time() + 30 * DAY
        assert info["payments"][0]["status"] == "succeeded" and info["payments"][0]["amount"] == 1990
        until = info["paid_until"]
        stub_pay(c, pay["payment_id"])                                  # повторная «оплата» того же платежа
        assert c.get("/v1/billing").json()["paid_until"] == until      # не продлевает тариф второй раз
        assert c.post("/v1/projects", json={"pack_id": "core"}).status_code == 201
        assert wait(c, c.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "repeats": 3}).json()["id"])["status"] == "done"

        year = c.post("/v1/billing/checkout", json={"plan": "pro", "period": "year"}).json()
        stub_pay(c, year["payment_id"])                                 # продление складывается с оплаченным сроком
        assert c.get("/v1/billing").json()["paid_until"] == pytest.approx(until + 366 * DAY, abs=5)
        assert c.app.state.db.one("SELECT COUNT(*) c FROM events WHERE action='billing.paid'")["c"] == 2


def test_server_model_needs_a_paid_plan(tmp_path, monkeypatch):
    from tests.test_repeats_judge import HTTP, FakeJudge
    for k, v in {"DATA_DIR": str(tmp_path), "SECRET_KEY": "k", "ALLOW_PRIVATE_TARGETS": "true", "BILLING_ENABLED": "true",
                 "BILLING_PROVIDER": "stub", "EXTRACT_PROVIDER": "anthropic", "EXTRACT_API_KEY": "server-key"}.items():
        monkeypatch.setenv(k, v)
    with TestClient(create_app(Settings(), llm_factory=lambda cfg, allow: FakeJudge())) as c:
        register(c)
        pid = project(c)["id"]
        tid = target(c, pid, "http", config={"url": "https://rag.example.com/ask", **HTTP})["id"]
        r = c.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "judge": True})
        assert r.status_code == 402 and r.json()["upgrade"] == "pro"
        assert c.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "judge": True, "judge_api_key": "sk-own"}).status_code == 202
        docs = {"mode": "llm", "documents": [{"name": "a", "text": "Насос входит в состав линии."}]}
        assert c.post("/v1/extractions", json=docs).status_code == 402
        assert c.get("/v1/extractions/options").json()["server_llm_needs_plan"] is True
        stub_pay(c, c.post("/v1/billing/checkout", json={"plan": "pro"}).json()["payment_id"])
        assert c.post(f"/v1/projects/{pid}/runs", json={"target_id": tid, "judge": True}).status_code == 202
        assert c.post("/v1/extractions", json=docs).status_code == 202


def test_team_plan_seats_and_shared_run_limit(tmp_path, monkeypatch):
    monkeypatch.setitem(PLANS, "free", dataclasses.replace(PLANS["free"], runs_per_day=1))
    with make(tmp_path, monkeypatch) as c:
        register(c)
        team = c.post("/v1/teams", json={"name": "Команда"}).json()["id"]
        for i in range(2):   # вместе с администратором — 3 места бесплатной команды
            assert c.post(f"/v1/teams/{team}/members", json={"email": f"m{i}@example.com"}).status_code == 201
        full = c.post(f"/v1/teams/{team}/members", json={"email": "m9@example.com"})
        assert full.status_code == 402 and full.json()["upgrade"] == "team"
        assert c.post(f"/v1/teams/{team}/members", json={"email": "m0@example.com", "role": "viewer"}).status_code == 201  # смена роли

        pid = project(c)["id"]
        c.put(f"/v1/projects/{pid}", json={"team_id": team})
        tid = target(c, pid, "demo_graph")["id"]
        wait(c, c.post(f"/v1/projects/{pid}/runs", json={"target_id": tid}).json()["id"])
        assert c.post(f"/v1/projects/{pid}/runs", json={"target_id": tid}).status_code == 429   # личный лимит 1 в день

        pay = c.post("/v1/billing/checkout", json={"plan": "team", "period": "month", "team_id": team}).json()
        stub_pay(c, pay["payment_id"])
        view = next(t for t in c.get("/v1/teams").json() if t["id"] == team)
        assert view["billing"]["plan"] == "team" and view["members_limit"] == 10 and view["runs_per_day"] == 2000
        assert c.post(f"/v1/teams/{team}/members", json={"email": "m9@example.com"}).status_code == 201
        assert c.post(f"/v1/projects/{pid}/runs", json={"target_id": tid}).status_code == 202    # в счёт команды
        assert c.get("/v1/billing").json()["effective"] == "team"
        assert len(c.get(f"/v1/teams/{team}/events").json()) >= 1


def test_only_team_admin_pays_for_the_team(tmp_path, monkeypatch):
    with make(tmp_path, monkeypatch) as c:
        register(c, "admin@example.com")
        team = c.post("/v1/teams", json={"name": "К"}).json()["id"]
        c.post("/v1/auth/logout")
        register(c, "viewer@example.com")
        c.post("/v1/auth/logout")
        c.post("/v1/auth/login", json={"email": "admin@example.com", "password": "password123"})
        c.post(f"/v1/teams/{team}/members", json={"email": "viewer@example.com", "role": "viewer"})
        c.post("/v1/auth/logout")
        c.post("/v1/auth/login", json={"email": "viewer@example.com", "password": "password123"})
        assert c.post("/v1/billing/checkout", json={"plan": "team", "team_id": team}).status_code == 403


@pytest.fixture()
def yookassa():
    """Поддельная ЮKassa: создаёт платежи и отдаёт их статус; статус меняет тест."""
    state = {"payments": {}, "requests": [], "down": False}

    class H(BaseHTTPRequestHandler):
        def reply(self, code, body):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["requests"].append({"headers": dict(self.headers), "body": body})
            if self.headers.get("Authorization") != "Basic " + base64.b64encode(b"shop:secret").decode():
                return self.reply(401, {"type": "error"})
            pid = f"yk-{len(state['payments']) + 1}"
            state["payments"][pid] = {"id": pid, "status": "pending", "amount": body["amount"], "metadata": body["metadata"]}
            self.reply(200, {**state["payments"][pid], "confirmation": {"type": "redirect", "confirmation_url": f"https://yoomoney.example/{pid}"}})

        def do_GET(self):
            if state["down"]:
                return self.reply(500, {})
            p = state["payments"].get(self.path.rsplit("/", 1)[-1])
            self.reply(200, p) if p else self.reply(404, {})

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_port}/v3"
    yield state
    server.shutdown()


def test_yookassa_webhook_is_verified_with_the_api(tmp_path, monkeypatch, yookassa):
    with make(tmp_path, monkeypatch, BILLING_PROVIDER="yookassa", YOOKASSA_SHOP_ID="shop", YOOKASSA_SECRET_KEY="secret",
              YOOKASSA_API_URL=yookassa["url"], YOOKASSA_RECEIPTS="true", PUBLIC_URL="https://eval.example.com") as c:
        register(c)
        pay = c.post("/v1/billing/checkout", json={"plan": "pro", "period": "month"}).json()
        assert pay["confirmation_url"] == "https://yoomoney.example/yk-1"
        sent = yookassa["requests"][0]
        assert sent["headers"]["Idempotence-Key"] == pay["payment_id"]
        assert sent["body"]["amount"] == {"value": "1990.00", "currency": "RUB"}
        assert sent["body"]["confirmation"]["return_url"] == f"https://eval.example.com/app#/billing?payment={pay['payment_id']}"
        assert sent["body"]["receipt"]["customer"]["email"] == "eng@example.com"
        assert "secret" not in json.dumps(c.get("/v1/billing").json())

        forged = {"type": "notification", "event": "payment.succeeded", "object": {"id": "yk-1", "status": "succeeded"}}
        assert c.post("/v1/billing/yookassa", json=forged).status_code == 200
        assert c.get("/v1/billing").json()["plan"]["id"] == "free"        # ЮKassa говорит pending — не засчитано

        yookassa["payments"]["yk-1"]["amount"] = {"value": "1.00", "currency": "RUB"}
        yookassa["payments"]["yk-1"]["status"] = "succeeded"
        c.post("/v1/billing/yookassa", json=forged)
        assert c.get("/v1/billing").json()["plan"]["id"] == "free"        # сумма не сходится — не засчитано

        yookassa["payments"]["yk-1"]["amount"] = {"value": "1990.00", "currency": "RUB"}
        yookassa["down"] = True
        assert c.post("/v1/billing/yookassa", json=forged).status_code == 503   # ЮKassa повторит уведомление
        yookassa["down"] = False
        assert c.post("/v1/billing/yookassa", json=forged).status_code == 200
        assert c.get("/v1/billing").json()["plan"]["id"] == "pro"
        assert c.post("/v1/billing/yookassa", json={"object": {"id": "unknown"}}).status_code == 200
        assert c.get(f"/v1/billing/stub/{pay['payment_id']}").status_code == 404   # заглушка выключена


def test_billing_in_production_needs_a_real_shop_and_an_offer():
    base = {"env": "production", "secret_key": "x" * 40, "public_url": "https://e.example", "secure_cookie": True,
            "allow_private_targets": False, "billing_enabled": True}
    problems = Settings.production_problems(type("C", (), {**base, "billing_provider": "stub", "offer_url": ""})())
    assert any("stub" in p for p in problems) and any("OFFER_URL" in p for p in problems)
    ok = {**base, "billing_provider": "yookassa", "yookassa_shop_id": "1", "yookassa_secret_key": "s", "offer_url": "https://e.example/offer"}
    assert Settings.production_problems(type("C", (), ok)()) == []


def test_admin_grants_plans(tmp_path, monkeypatch, capsys):
    with make(tmp_path, monkeypatch) as c:
        register(c)
        team = c.post("/v1/teams", json={"name": "К"}).json()["id"]
    assert admin.main(["grant-plan", "eng@example.com", "pro", "30"]) == 0
    assert admin.main(["grant-plan", f"team:{team}", "enterprise", "365"]) == 0
    assert admin.main(["grant-plan", "eng@example.com", "team", "30"]) == 2          # тариф команды — только команде
    assert admin.main(["grant-plan", "nobody@example.com", "pro", "30"]) == 1
    assert admin.main(["plans"]) == 0
    out = capsys.readouterr().out
    assert "eng@example.com" in out and "enterprise" in out
    with make(tmp_path, monkeypatch) as c:
        c.post("/v1/auth/login", json={"email": "eng@example.com", "password": "password123"})
        info = c.get("/v1/billing").json()
        assert info["plan"]["id"] == "pro" and info["teams"][0]["plan"] == "enterprise"
    assert admin.main(["grant-plan", "eng@example.com", "free", "0"]) == 0


def test_plan_end_reminder_is_sent_once_per_paid_period(tmp_path, monkeypatch):
    with make(tmp_path, monkeypatch) as c:
        register(c)
        team = c.post("/v1/teams", json={"name": "Альфа"}).json()["id"]
        db, billing, mailer = c.app.state.db, c.app.state.billing, c.app.state.mailer
        uid = c.get("/v1/auth/me").json()["id"]
        billing.extend("user", uid, "pro", 2)                      # заканчивается через 2 дня
        billing.extend("team", team, "team", 30)                   # через месяц — рано напоминать
        assert c.app.state.janitor.sweep()["plan_reminders"] == 1
        mail = mailer.outbox[-1]
        assert mail["to"] == "eng@example.com" and "Про" in mail["body"] and "/app#/billing" in mail["body"]
        assert c.app.state.janitor.sweep()["plan_reminders"] == 0   # второй раз за тот же срок — нет
        db.x("UPDATE subscriptions SET paid_until=? WHERE owner_kind='team'", time.time() + DAY)
        assert billing.remind(mailer, "https://e.example") == 1
        assert "Альфа" in mailer.outbox[-1]["body"]                 # письмо администратору команды
        billing.extend("user", uid, "pro", 1)                       # продление — новый срок
        db.x("UPDATE subscriptions SET paid_until=? WHERE owner_kind='user'", time.time() + 2 * DAY)
        assert billing.remind(mailer, "https://e.example") == 1
