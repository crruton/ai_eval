"""Тарифы и оплата.

Выключено по умолчанию (BILLING_ENABLED=false): установка в своём контуре работает без тарифов,
лимиты — из настроек. Включённый биллинг подставляет лимиты тарифа пользователя или команды.

Оплата — ЮKassa: платёж создаётся на сервере, пользователь платит на странице ЮKassa,
уведомление о платеже не принимается на веру — статус перепроверяется запросом к ЮKassa.
Пока магазина нет, BILLING_PROVIDER=stub подставляет тестовую страницу оплаты (в продакшене запрещено).
"""
from __future__ import annotations

import base64
import time
import uuid
from dataclasses import asdict, dataclass

import httpx

from .db import new_id, now

DAY = 86400


@dataclass(frozen=True)
class Plan:
    id: str
    name: str
    kind: str                 # user — личный тариф, team — тариф команды
    price_month: int          # рубли
    price_year: int
    projects: int
    runs_per_day: int
    extractions_per_day: int
    server_model: bool        # извлечение и судья моделью сервиса
    max_repeats: int
    team_members: int         # для команды на этом тарифе
    team_runs_per_day: int
    purchasable: bool = True

    def public(self) -> dict:
        return asdict(self)


PLANS: dict[str, Plan] = {p.id: p for p in [
    Plan("free", "Бесплатный", "user", 0, 0, projects=3, runs_per_day=20, extractions_per_day=3, server_model=False,
         max_repeats=2, team_members=3, team_runs_per_day=100, purchasable=False),
    Plan("pro", "Про", "user", 1990, 19900, projects=30, runs_per_day=300, extractions_per_day=30, server_model=True,
         max_repeats=5, team_members=3, team_runs_per_day=100),
    Plan("team", "Команда", "team", 7990, 79900, projects=30, runs_per_day=300, extractions_per_day=30, server_model=True,
         max_repeats=5, team_members=10, team_runs_per_day=2000),
    Plan("enterprise", "Корпоративный", "team", 290000, 290000, projects=10000, runs_per_day=100000, extractions_per_day=10000,
         server_model=True, max_repeats=5, team_members=1000, team_runs_per_day=100000, purchasable=False),
]}
PERIODS = {"month": 31, "year": 366}   # дней; с запасом на разницу в длине месяцев


class PaymentError(Exception):
    """Ошибка платёжного провайдера с текстом для пользователя."""


class YooKassa:
    def __init__(self, shop_id: str, secret: str, api_url: str = "https://api.yookassa.ru/v3",
                 receipts: bool = False, vat_code: int = 1):
        token = base64.b64encode(f"{shop_id}:{secret}".encode()).decode()
        self.client = httpx.Client(base_url=api_url.rstrip("/"), timeout=30, headers={"Authorization": "Basic " + token})
        self.receipts, self.vat_code = receipts, vat_code

    def create(self, payment: dict, email: str, return_url: str) -> tuple[str, str]:
        value = f"{payment['amount'] // 100}.{payment['amount'] % 100:02d}"
        body = {"amount": {"value": value, "currency": "RUB"}, "capture": True,
                "confirmation": {"type": "redirect", "return_url": return_url},
                "description": payment["description"][:128], "metadata": {"payment_id": payment["id"]}}
        if self.receipts:   # чек по 54-ФЗ формирует ЮKassa
            body["receipt"] = {"customer": {"email": email}, "items": [{
                "description": payment["description"][:128], "quantity": "1.00", "amount": {"value": value, "currency": "RUB"},
                "vat_code": self.vat_code, "payment_mode": "full_payment", "payment_subject": "service"}]}
        try:
            r = self.client.post("/payments", json=body, headers={"Idempotence-Key": payment["id"]})
        except httpx.HTTPError:
            raise PaymentError("Платёжный сервис недоступен — попробуйте позже") from None
        if r.status_code >= 400:
            raise PaymentError(f"Платёжный сервис отклонил платёж (HTTP {r.status_code})")
        data = r.json()
        return data["id"], data["confirmation"]["confirmation_url"]

    def status(self, provider_id: str) -> dict:
        """Состояние платежа по данным ЮKassa: status, сумма в копейках, наш номер платежа."""
        try:
            r = self.client.get(f"/payments/{provider_id}")
        except httpx.HTTPError:
            raise PaymentError("Платёжный сервис недоступен") from None
        if r.status_code >= 400:
            raise PaymentError(f"Платёжный сервис ответил HTTP {r.status_code}")
        d = r.json()
        rub, _, kop = str(d["amount"]["value"]).partition(".")
        return {"status": d["status"], "amount": int(rub) * 100 + int((kop + "00")[:2]),
                "payment_id": (d.get("metadata") or {}).get("payment_id")}

    def close(self):
        self.client.close()


class StubPayments:
    """Тестовая оплата без магазина: страница сервиса с кнопками «оплатить» и «отменить»."""

    def __init__(self, db, site):
        self.db, self.site = db, site

    def create(self, payment: dict, email: str, return_url: str) -> tuple[str, str]:
        pid = "stub-" + uuid.uuid4().hex[:16]
        return pid, f"{self.site()}/v1/billing/stub/{payment['id']}"

    def status(self, provider_id: str) -> dict:
        p = self.db.one("SELECT * FROM payments WHERE provider_id=?", provider_id)
        return {"status": p["provider_status"] or "pending", "amount": p["amount"], "payment_id": p["id"]}

    def close(self):
        pass


class Billing:
    def __init__(self, db, cfg, site):
        self.db, self.cfg, self.enabled, self.site = db, cfg, cfg.billing_enabled, site
        self.provider = None
        if self.enabled and cfg.billing_provider == "yookassa":
            self.provider = YooKassa(cfg.yookassa_shop_id, cfg.yookassa_secret_key, cfg.yookassa_api_url,
                                     cfg.yookassa_receipts, cfg.yookassa_vat_code)
        elif self.enabled:
            self.provider = StubPayments(db, site)

    def close(self):
        if self.provider:
            self.provider.close()

    # ----------------------------------------------------------- тарифы
    def _active(self, kind: str, owner_id: str):
        row = self.db.one("SELECT * FROM subscriptions WHERE owner_kind=? AND owner_id=? AND paid_until>?", kind, owner_id, now())
        return (PLANS.get(row["plan"]), row["paid_until"]) if row and row["plan"] in PLANS else (None, None)

    def user_plan(self, user) -> Plan:
        return self._active("user", user["id"])[0] or PLANS["free"]

    def team_plan(self, team_id: str | None) -> Plan | None:
        """Тариф команды; None — у команды нет своего тарифа (действуют лимиты бесплатной команды)."""
        return self._active("team", team_id)[0] if team_id else None

    def plan_for(self, user, team_id: str | None = None) -> Plan:
        """Что доступно пользователю: в командном проекте — лучшее из личного тарифа и тарифа команды,
        вне проектов (извлечение) — лучшее из личного тарифа и тарифов его оплаченных команд."""
        options = [self.user_plan(user)]
        if team_id:
            options.append(self.team_plan(team_id))
        else:
            options += self.paid_teams(user)
        return max((p for p in options if p), key=lambda p: (p.server_model, p.runs_per_day))

    def paid_teams(self, user) -> list[Plan]:
        rows = self.db.q("SELECT s.plan FROM subscriptions s JOIN team_members m ON m.team_id=s.owner_id "
                         "WHERE s.owner_kind='team' AND m.user_id=? AND s.paid_until>?", user["id"], now())
        return [PLANS[r["plan"]] for r in rows if r["plan"] in PLANS]

    def server_model_allowed(self, user, team_id: str | None = None) -> bool:
        return not self.enabled or self.plan_for(user, team_id).server_model

    def view(self, kind: str, owner_id: str) -> dict:
        plan, until = self._active(kind, owner_id)
        return {"plan": (plan or PLANS["free"]).id if kind == "user" else (plan.id if plan else "free"), "paid_until": until}

    def remind(self, mailer, site: str, days: int = 3) -> int:
        """Письма о том, что тариф заканчивается через несколько дней. Одно письмо на оплаченный срок."""
        if not self.enabled:
            return 0
        sent = 0
        for s in self.db.q("SELECT * FROM subscriptions WHERE paid_until>? AND paid_until<=? AND plan<>'enterprise' "
                           "AND (reminded_for IS NULL OR reminded_for<>paid_until)", now(), now() + days * DAY):
            # отметка ставится до отправки одним UPDATE: из нескольких процессов письмо уйдёт один раз
            if not self.db.x("UPDATE subscriptions SET reminded_for=paid_until WHERE owner_kind=? AND owner_id=? "
                             "AND (reminded_for IS NULL OR reminded_for<>paid_until)", s["owner_kind"], s["owner_id"]):
                continue
            plan = PLANS.get(s["plan"])
            if s["owner_kind"] == "user":
                to = [r["email"] for r in self.db.q("SELECT email FROM users WHERE id=?", s["owner_id"])]
                whose_ru, whose_en = "Ваш тариф", "Your plan"
            else:
                to = [r["email"] for r in self.db.q("SELECT u.email FROM team_members m JOIN users u ON u.id=m.user_id "
                                                    "WHERE m.team_id=? AND m.role='admin'", s["owner_id"])]
                team = self.db.one("SELECT name FROM teams WHERE id=?", s["owner_id"])
                name = team["name"] if team else ""
                whose_ru, whose_en = f"Тариф команды «{name}»", f"The plan of the team “{name}”"
            until = time.strftime("%d.%m.%Y", time.localtime(s["paid_until"]))
            for email in to:
                mailer.send(email, "AI Eval: тариф скоро закончится / your plan ends soon",
                            f"{whose_ru} «{plan.name if plan else s['plan']}» действует до {until}. Продлить: {site}/app#/billing\n"
                            f"После окончания срока действуют лимиты бесплатного тарифа; проекты и отчёты сохранятся.\n\n"
                            f"{whose_en} ({s['plan']}) is active until {until}. Renew: {site}/app#/billing\n"
                            f"After that, free plan limits apply; your projects and reports are kept.")
                sent += 1
        return sent

    # ----------------------------------------------------------- оплата
    def checkout(self, user, plan_id: str, period: str, team_id: str | None) -> dict:
        plan = PLANS.get(plan_id)
        if not plan or not plan.purchasable:
            raise PaymentError("Этот тариф нельзя купить онлайн — напишите нам")
        if period not in PERIODS:
            raise PaymentError("Период оплаты: month или year")
        if (plan.kind == "team") != bool(team_id):
            raise PaymentError("Тариф «Команда» оплачивается для команды, «Про» — для себя")
        amount = (plan.price_month if period == "month" else plan.price_year) * 100
        pid = new_id()
        owner_kind, owner_id = ("team", team_id) if team_id else ("user", user["id"])
        description = f"AI Eval, тариф «{plan.name}», {'1 месяц' if period == 'month' else '1 год'}"
        payment = {"id": pid, "amount": amount, "description": description}
        provider_id, url = self.provider.create(payment, user["email"], f"{self.site()}/app#/billing?payment={pid}")
        self.db.x("INSERT INTO payments (id, user_id, user_email, owner_kind, owner_id, plan, period, amount, status, provider, "
                  "provider_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", pid, user["id"], user["email"], owner_kind, owner_id,
                  plan.id, period, amount, "pending", self.cfg.billing_provider, provider_id, now())
        return {"payment_id": pid, "confirmation_url": url}

    def sync(self, payment: dict) -> str:
        """Сверяет платёж с провайдером и, если он оплачен, продлевает тариф. Повторный вызов ничего не меняет."""
        if payment["status"] != "pending":
            return payment["status"]
        state = self.provider.status(payment["provider_id"])
        if state["payment_id"] != payment["id"] or state["amount"] != payment["amount"]:
            return "pending"   # чужой или изменённый платёж не засчитываем
        if state["status"] == "succeeded":
            if self.db.x("UPDATE payments SET status='succeeded', paid_at=? WHERE id=? AND status='pending'", now(), payment["id"]):
                self.extend(payment["owner_kind"], payment["owner_id"], payment["plan"], PERIODS[payment["period"]])
            return "succeeded"
        if state["status"] == "canceled":
            self.db.x("UPDATE payments SET status='canceled' WHERE id=? AND status='pending'", payment["id"])
            return "canceled"
        return "pending"

    def extend(self, kind: str, owner_id: str, plan_id: str, days: int) -> float:
        row = self.db.one("SELECT * FROM subscriptions WHERE owner_kind=? AND owner_id=?", kind, owner_id)
        start = max(now(), row["paid_until"]) if row and row["plan"] == plan_id else now()
        until = start + days * DAY
        self.db.x("INSERT INTO subscriptions (owner_kind, owner_id, plan, paid_until, updated_at) VALUES (?,?,?,?,?) "
                  "ON CONFLICT (owner_kind, owner_id) DO UPDATE SET plan=excluded.plan, paid_until=excluded.paid_until, "
                  "updated_at=excluded.updated_at", kind, owner_id, plan_id, until, now())
        return until
