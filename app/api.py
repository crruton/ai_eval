"""REST API и раздача фронтенда."""
from __future__ import annotations

import csv
import io
import json
import logging
import re
import secrets
import time
import uuid
from collections import Counter
from urllib.parse import urlparse
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import Settings
from .connectors import KINDS, PRESETS, ConnectorError, make_connector, normalize_http_config, public_config
from .billing import PLANS, Billing, PaymentError
from .db import connect, dumps, dumps_z, loads, new_id, now
from .generators import CATEGORIES
from .i18n import english, wants_english
from .jobs import Extractor, Janitor, file_text
from .llm import DEFAULT_CLAUDE_MODEL, PROVIDERS, ClientCache, LLMConfig, make_llm
from .mailer import Mailer
from .packs import Pack, PackError, PackRegistry, load_custom, merge_settings, parse_overlay
from .runner import INSERT_RESULT, Runner, finalize, result_row
from .scoring import compare, score_case
from .security import RateLimiter, SecretBox, SharedRateLimiter, hash_password, new_token, token_hash, verify_password

COOKIE = "aieval_session"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
CSP_APP = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
           "object-src 'none'; base-uri 'self'")


def err(status: int, msg: str, **extra):
    raise HTTPException(status, {"message": msg, **extra})


access_log = logging.getLogger("aieval.access")


def setup_logging() -> None:
    """Журнал сервиса идёт в stdout: его собирает Docker или systemd. Строки доступа — JSON."""
    root = logging.getLogger("aieval")
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        root.addHandler(handler)
        root.setLevel(logging.INFO)
        root.propagate = False


def create_app(cfg: Settings | None = None, llm_factory=make_llm) -> FastAPI:
    cfg = cfg or Settings()
    setup_logging()
    problems = cfg.production_problems()
    if problems:
        raise RuntimeError("Конфигурация не готова для ENV=production:\n  - " + "\n  - ".join(problems))
    db = connect(cfg)
    secret = cfg.secret_key
    if not secret:  # для локального запуска: ключ живёт рядом с базой
        key_file = Path(cfg.data_dir) / "secret.key"
        key_file.parent.mkdir(parents=True, exist_ok=True)
        try:   # режим 'x': при одновременном старте нескольких процессов ключ создаст только один
            with open(key_file, "x") as fh:
                fh.write(secrets.token_urlsafe(48))
            key_file.chmod(0o600)
        except FileExistsError:
            pass
        secret = key_file.read_text().strip()
    box = SecretBox(secret)
    registry = PackRegistry(cfg.packs_dir)
    llm_factory = ClientCache(llm_factory, LLMConfig(cfg.extract_provider, cfg.extract_model, cfg.extract_api_key,
                                                     cfg.extract_base_url) if cfg.extract_provider else None)
    def judge_factory(params: dict, key: str):
        return llm_factory(LLMConfig(params["provider"], params.get("model", ""), api_key=key,
                                     base_url=params.get("base_url", "")), cfg.allow_private_targets)

    runner = Runner(db, box, cfg.allow_private_targets, cfg.max_response_bytes, cfg.run_workers, cfg.run_timeout, judge_factory)
    extractor = Extractor(db, box, cfg.allow_private_targets, llm_factory)
    billing = Billing(db, cfg, lambda: cfg.public_url or "http://localhost:8080")
    mailer = Mailer(cfg)
    janitor = Janitor(db, cfg.guest_ttl_days, cfg.run_timeout, cfg.run_retention_days,
                      hooks={"plan_reminders": lambda: billing.remind(mailer, cfg.public_url or "http://localhost:8080")})
    limiter = RateLimiter()               # общий лимит запросов к API: в памяти процесса
    shared_limiter = SharedRateLimiter(db)  # вход, регистрация, письма: общий на все процессы и экземпляры
    metrics: Counter = Counter()
    started_at = time.time()
    origin = urlparse(cfg.public_url).netloc if cfg.public_url else ""

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        janitor.sweep()
        runner.start()
        extractor.start()
        janitor.start()
        yield
        runner.stop()
        extractor.stop()
        janitor.stop()
        llm_factory.close()
        billing.close()
        db.close()

    app = FastAPI(title="AI Eval", version=__version__, lifespan=lifespan, docs_url="/v1/docs", openapi_url="/v1/openapi.json")
    app.state.db, app.state.runner, app.state.registry, app.state.cfg = db, runner, registry, cfg
    app.state.mailer, app.state.janitor, app.state.extractor, app.state.billing = mailer, janitor, extractor, billing

    en = english(str(cfg.web_dir))

    def localized(request: Request, detail: dict) -> dict:
        if not wants_english(request.headers.get("accept-language")):
            return detail
        out = dict(detail)
        if isinstance(out.get("message"), str):
            out["message"] = en.tr(out["message"])
        if isinstance(out.get("errors"), list):
            out["errors"] = [en.tr(e) for e in out["errors"]]
        return out

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, ex: HTTPException):
        detail = ex.detail if isinstance(ex.detail, dict) else {"message": str(ex.detail)}
        return JSONResponse(localized(request, detail), status_code=ex.status_code)

    def client_ip(request: Request) -> str:
        if cfg.trust_proxy:  # за обратным прокси настоящий адрес клиента — первый в X-Forwarded-For
            forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            if forwarded:
                return forwarded
        return request.client.host if request.client else "?"

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path, method = request.url.path, request.method
        rid = request.headers.get("x-request-id", "")[:64] or uuid.uuid4().hex[:16]
        begun = time.perf_counter()

        def reject(status: int, message: str):
            return JSONResponse(localized(request, {"message": message}), status_code=status, headers={"X-Request-ID": rid})

        resp = None
        if path.startswith("/v1/"):
            length = request.headers.get("content-length", "")
            if length.isdigit() and int(length) > cfg.max_body_bytes:
                resp = reject(413, f"Запрос больше {cfg.max_body_bytes // (1024 * 1024)} МБ")
            # CSRF: запрос, меняющий данные по cookie, должен прийти с нашей же страницы
            elif method not in ("GET", "HEAD", "OPTIONS") and request.cookies.get(COOKIE) \
                    and not request.headers.get("authorization") and not request.headers.get("x-api-key"):
                source = urlparse(request.headers.get("origin") or "").netloc
                if source and source not in {request.headers.get("host", ""), origin}:
                    resp = reject(403, "Запрос с постороннего сайта отклонён")
            if resp is None and not limiter.allow("api:" + client_ip(request), int(600 * cfg.rate_limit_scale), 60):
                resp = reject(429, "Слишком много запросов. Подождите минуту")
        if resp is None:
            try:
                resp = await call_next(request)
            except Exception:  # noqa: BLE001 — клиент получает номер запроса, подробности — в журнале
                logging.getLogger("aieval").exception("unhandled error, request %s", rid)
                resp = reject(500, f"Внутренняя ошибка. Номер запроса для поддержки: {rid}")
        resp.headers["X-Request-ID"] = rid
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if cfg.secure_cookie:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if path.startswith("/embed/"):
            resp.headers["Content-Security-Policy"] = CSP_APP + "; frame-ancestors *"
        elif not path.startswith("/v1/"):
            resp.headers["Content-Security-Policy"] = CSP_APP + "; frame-ancestors 'none'"
            resp.headers["X-Frame-Options"] = "DENY"
        if path.startswith("/v1/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        elapsed = (time.perf_counter() - begun) * 1000
        metrics[f"requests_total|{resp.status_code // 100}xx"] += 1
        metrics["request_ms_sum"] += elapsed
        if cfg.access_log != "off" and (resp.status_code >= 400 or (cfg.access_log == "all" and path.startswith("/v1/"))):
            access_log.info(json.dumps({"rid": rid, "method": method, "path": path, "status": resp.status_code,
                                        "ms": round(elapsed, 1), "ip": client_ip(request)}))
        return resp

    # ------------------------------------------------------------------ auth
    def current_user(request: Request):
        token = request.cookies.get(COOKIE)
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
        token = request.headers.get("x-api-key") or token
        if not token:
            err(401, "Требуется вход")
        h = token_hash(token)
        if token.startswith("ak_"):
            key = db.one("SELECT * FROM api_keys WHERE key_hash=?", h)
            if not key:
                err(401, "Неверный API-ключ")
            db.x("UPDATE api_keys SET last_used_at=? WHERE id=?", now(), key["id"])
            user_id = key["user_id"]
        else:
            sess = db.one("SELECT * FROM sessions WHERE token_hash=?", h)
            if not sess or sess["expires_at"] < now():
                err(401, "Сессия истекла — войдите снова")
            user_id = sess["user_id"]
        user = db.one("SELECT * FROM users WHERE id=?", user_id)
        if not user:
            err(401, "Требуется вход")
        if (user["last_seen_at"] or 0) < now() - 3600:   # по этой отметке убираются брошенные гостевые аккаунты
            db.x("UPDATE users SET last_seen_at=? WHERE id=?", now(), user_id)
        return user

    User = Depends(current_user)

    def user_view(u) -> dict:
        return {"id": u["id"], "email": u["email"], "is_guest": bool(u["is_guest"]),
                "email_verified": bool(u["email_verified"]),
                "must_verify": bool(cfg.require_verified_email and not u["is_guest"] and not u["email_verified"]),
                "limits": {"runs_per_day": user_runs_limit(u),
                           "projects": cfg.guest_projects if u["is_guest"] else
                           billing.user_plan(u).projects if billing.enabled else cfg.user_projects},
                **({"plan": billing.user_plan(u).id} if billing.enabled and not u["is_guest"] else {})}

    def open_session(response: Response, user_id: str) -> str:
        token = new_token("s_")
        db.x("INSERT INTO sessions VALUES (?,?,?)", token_hash(token), user_id, now() + cfg.session_days * 86400)
        response.set_cookie(COOKIE, token, max_age=cfg.session_days * 86400, httponly=True,
                            samesite="lax", secure=cfg.secure_cookie, path="/")
        return token

    def check_credentials(body: dict) -> tuple[str, str]:
        email = str(body.get("email") or "").strip().lower()
        password = str(body.get("password") or "")
        if not EMAIL_RE.match(email) or len(email) > 200:
            err(422, "Укажите корректную почту")
        if len(password) < 8 or len(password) > 200:
            err(422, "Пароль должен быть не короче 8 символов")
        return email, password

    def throttle(request: Request, name: str, limit: int, window: float = 600):
        if not shared_limiter.allow(f"{name}:{client_ip(request)}", int(limit * cfg.rate_limit_scale), window):
            err(429, "Слишком много попыток. Подождите несколько минут")

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "version": __version__, "packs": sorted(registry.builtin), "pack_errors": registry.errors}

    @app.get("/readyz")
    def readyz():
        """Готовность принимать запросы: база отвечает, исполнители живы."""
        try:
            db.one("SELECT 1")
        except Exception:  # noqa: BLE001
            return JSONResponse({"ok": False, "reason": "database"}, status_code=503)
        alive = all(t.is_alive() for t in runner._threads) and extractor._thread.is_alive()
        return JSONResponse({"ok": alive, "reason": None if alive else "workers"}, status_code=200 if alive else 503)

    @app.get("/metrics", response_class=PlainTextResponse)
    def prometheus(request: Request):
        if cfg.metrics_token:
            if request.headers.get("authorization") != "Bearer " + cfg.metrics_token:
                err(401, "Требуется токен метрик")
        elif cfg.env == "production":
            err(404, "Метрики выключены: задайте METRICS_TOKEN")
        count = lambda sql: db.one(sql)["c"]  # noqa: E731
        lines = ["# TYPE aieval_requests_total counter"]
        lines += [f'aieval_requests_total{{class="{k.split("|")[1]}"}} {v}' for k, v in sorted(metrics.items()) if k.startswith("requests_total")]
        lines += [
            "# TYPE aieval_request_duration_ms_sum counter", f"aieval_request_duration_ms_sum {metrics['request_ms_sum']:.0f}",
            "# TYPE aieval_uptime_seconds gauge", f"aieval_uptime_seconds {time.time() - started_at:.0f}",
            "# TYPE aieval_users gauge", f'aieval_users{{kind="registered"}} {count("SELECT COUNT(*) c FROM users WHERE is_guest=0")}',
            f'aieval_users{{kind="guest"}} {count("SELECT COUNT(*) c FROM users WHERE is_guest=1")}',
            "# TYPE aieval_runs gauge"]
        lines += [f'aieval_runs{{status="{r["status"]}"}} {r["c"]}' for r in db.q("SELECT status, COUNT(*) c FROM runs GROUP BY status")]
        lines += ["# TYPE aieval_queue_depth gauge",
                  f'aieval_queue_depth{{queue="runs"}} {count("SELECT COUNT(*) c FROM runs WHERE status=\'queued\'")}',
                  f'aieval_queue_depth{{queue="extractions"}} {count("SELECT COUNT(*) c FROM extractions WHERE status=\'queued\'")}']
        return "\n".join(lines) + "\n"

    @app.get("/v1/meta")
    def meta():
        return {"categories": [{"id": k, **v} for k, v in CATEGORIES.items()], "presets": PRESETS,
                "kinds": KINDS, "allow_registration": cfg.allow_registration, "allow_guests": cfg.allow_guests,
                "allow_private_targets": cfg.allow_private_targets, "public_url": cfg.public_url,
                "terms_url": cfg.terms_url, "privacy_url": cfg.privacy_url, "contact_email": cfg.contact_email,
                "mail_enabled": mailer.enabled, "require_verified_email": cfg.require_verified_email,
                "server_llm": bool(cfg.extract_provider), "billing": billing.enabled}

    @app.post("/v1/auth/register")
    def register(request: Request, response: Response, body: dict = Body(...)):
        if not cfg.allow_registration:
            err(403, "Регистрация отключена администратором")
        throttle(request, "register", 10)
        email, password = check_credentials(body)
        if db.one("SELECT 1 FROM users WHERE email=?", email):
            err(409, "Эта почта уже зарегистрирована — войдите")
        uid = new_id()
        db.x("INSERT INTO users (id, email, password_hash, is_guest, created_at) VALUES (?,?,?,0,?)",
             uid, email, hash_password(password), now())
        send_verification(uid, email)
        accept_invites(uid, email)
        token = open_session(response, uid)
        return {"user": user_view(db.one("SELECT * FROM users WHERE id=?", uid)), "token": token}

    def accept_invites(user_id: str, email: str) -> None:
        for inv in db.q("SELECT * FROM team_invites WHERE email=?", email):
            db.x("INSERT INTO team_members VALUES (?,?,?,?) ON CONFLICT DO NOTHING", inv["team_id"], user_id, inv["role"], now())
        db.x("DELETE FROM team_invites WHERE email=?", email)

    @app.post("/v1/auth/login")
    def login(request: Request, response: Response, body: dict = Body(...)):
        throttle(request, "login", 20)
        email = str(body.get("email") or "").strip().lower()
        user = db.one("SELECT * FROM users WHERE email=?", email)
        # Одинаковый ответ на «нет такого» и «не тот пароль»: перебором их не различить
        if not user or not verify_password(str(body.get("password") or ""), user["password_hash"]):
            err(401, "Неверная почта или пароль")
        token = open_session(response, user["id"])
        return {"user": user_view(user), "token": token}

    @app.post("/v1/auth/guest")
    def guest(request: Request, response: Response):
        if not cfg.allow_guests:
            err(403, "Гостевой режим отключён")
        throttle(request, "guest", 20, 3600)
        uid = new_id()
        db.x("INSERT INTO users (id, email, password_hash, is_guest, created_at) VALUES (?,?,?,1,?)", uid, None, None, now())
        token = open_session(response, uid)
        return {"user": user_view(db.one("SELECT * FROM users WHERE id=?", uid)), "token": token}

    @app.post("/v1/auth/upgrade")
    def upgrade(body: dict = Body(...), user=User):
        """Гость завершает регистрацию и сохраняет свои проекты."""
        if not user["is_guest"]:
            err(409, "Аккаунт уже зарегистрирован")
        if not cfg.allow_registration:
            err(403, "Регистрация отключена администратором")
        email, password = check_credentials(body)
        if db.one("SELECT 1 FROM users WHERE email=?", email):
            err(409, "Эта почта уже зарегистрирована")
        db.x("UPDATE users SET email=?, password_hash=?, is_guest=0 WHERE id=?", email, hash_password(password), user["id"])
        send_verification(user["id"], email)
        accept_invites(user["id"], email)
        return {"user": user_view(db.one("SELECT * FROM users WHERE id=?", user["id"]))}

    @app.post("/v1/auth/logout")
    def logout(request: Request, response: Response):
        token = request.cookies.get(COOKIE)
        if token:
            db.x("DELETE FROM sessions WHERE token_hash=?", token_hash(token))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.get("/v1/auth/me")
    def me(user=User):
        return user_view(user)

    # Письма: подтверждение адреса и сброс пароля. В базе лежит только хеш одноразового токена.
    def email_token(user_id: str, purpose: str, ttl: int) -> str:
        token = new_token()
        db.x("DELETE FROM email_tokens WHERE user_id=? AND purpose=?", user_id, purpose)
        db.x("INSERT INTO email_tokens VALUES (?,?,?,?)", token_hash(token), user_id, purpose, now() + ttl)
        return token

    def take_token(token: str, purpose: str):
        row = db.one("SELECT * FROM email_tokens WHERE token_hash=? AND purpose=?", token_hash(str(token or "")), purpose)
        if not row or row["expires_at"] < now():
            err(400, "Ссылка недействительна или устарела — запросите новую")
        db.x("DELETE FROM email_tokens WHERE token_hash=?", row["token_hash"])
        return row["user_id"]

    def site() -> str:
        return cfg.public_url or "http://localhost:8080"

    def send_verification(user_id: str, email: str) -> None:
        if not mailer.enabled and not cfg.require_verified_email:
            return
        link = f"{site()}/app#/verify/{email_token(user_id, 'verify', 3 * 86400)}"
        mailer.send(email, "AI Eval: подтвердите почту / confirm your email",
                    f"Подтвердите адрес, чтобы пользоваться AI Eval:\n{link}\n\nConfirm your email to use AI Eval:\n{link}\n\n"
                    "Если вы не регистрировались — просто проигнорируйте письмо. / If this was not you, ignore this email.")

    @app.post("/v1/auth/verify")
    def verify_email(body: dict = Body(...)):
        db.x("UPDATE users SET email_verified=1 WHERE id=?", take_token(body.get("token"), "verify"))
        return {"ok": True}

    @app.post("/v1/auth/verify/resend")
    def resend_verification(request: Request, user=User):
        throttle(request, f"mail:{user['id']}", 3, 3600)
        if user["is_guest"] or user["email_verified"]:
            err(409, "Почта уже подтверждена")
        send_verification(user["id"], user["email"])
        return {"ok": True, "sent": mailer.enabled}

    @app.post("/v1/auth/password/forgot")
    def forgot_password(request: Request, body: dict = Body(...)):
        """Ответ одинаков, есть такой адрес или нет: по нему нельзя узнать, кто зарегистрирован."""
        throttle(request, "forgot", 5, 3600)
        user = db.one("SELECT * FROM users WHERE email=?", str(body.get("email") or "").strip().lower())
        if user:
            link = f"{site()}/app#/reset/{email_token(user['id'], 'reset', 3600)}"
            mailer.send(user["email"], "AI Eval: сброс пароля / password reset",
                        f"Чтобы задать новый пароль, откройте ссылку (действует час):\n{link}\n\n"
                        f"To set a new password, open the link (valid for one hour):\n{link}\n\n"
                        "Если вы не запрашивали сброс — ничего делать не нужно. / If you did not ask for this, ignore this email.")
        return {"ok": True, "mail_enabled": mailer.enabled}

    @app.post("/v1/auth/password/reset")
    def reset_password(body: dict = Body(...)):
        password = str(body.get("password") or "")
        if len(password) < 8 or len(password) > 200:
            err(422, "Пароль должен быть не короче 8 символов")
        user_id = take_token(body.get("token"), "reset")
        # получив письмо, человек доказал владение адресом; старые сессии закрываются
        db.x("UPDATE users SET password_hash=?, email_verified=1 WHERE id=?", hash_password(password), user_id)
        db.x("DELETE FROM sessions WHERE user_id=?", user_id)
        return {"ok": True}

    @app.post("/v1/auth/password/change")
    def change_password(request: Request, response: Response, body: dict = Body(...), user=User):
        throttle(request, f"pw:{user['id']}", 10)
        if user["is_guest"] or not verify_password(str(body.get("current") or ""), user["password_hash"]):
            err(403, "Текущий пароль неверен")
        password = str(body.get("password") or "")
        if len(password) < 8 or len(password) > 200:
            err(422, "Пароль должен быть не короче 8 символов")
        db.x("UPDATE users SET password_hash=? WHERE id=?", hash_password(password), user["id"])
        db.x("DELETE FROM sessions WHERE user_id=?", user["id"])
        open_session(response, user["id"])
        return {"ok": True}

    @app.post("/v1/auth/logout-all")
    def logout_all(response: Response, user=User):
        db.x("DELETE FROM sessions WHERE user_id=?", user["id"])
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.delete("/v1/auth/me")
    def delete_account(response: Response, body: dict = Body(default={}), user=User):
        """Удаляет аккаунт со всеми проектами, прогонами, пакетами и ключами. Необратимо."""
        if not user["is_guest"] and not verify_password(str(body.get("password") or ""), user["password_hash"]):
            err(403, "Пароль неверен")
        db.x("DELETE FROM users WHERE id=?", user["id"])
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    def require_verified(user, what: str):
        if cfg.require_verified_email and not user["is_guest"] and not user["email_verified"]:
            err(403, f"Подтвердите почту, чтобы {what}")

    @app.get("/v1/api-keys")
    def list_keys(user=User):
        return [{"id": k["id"], "name": k["name"], "prefix": k["prefix"], "created_at": k["created_at"],
                 "last_used_at": k["last_used_at"]}
                for k in db.q("SELECT * FROM api_keys WHERE user_id=? ORDER BY created_at DESC", user["id"])]

    @app.post("/v1/api-keys", status_code=201)
    def create_key(body: dict = Body(...), user=User):
        if user["is_guest"]:
            err(403, "API-ключи доступны после регистрации")
        if db.one("SELECT COUNT(*) c FROM api_keys WHERE user_id=?", user["id"])["c"] >= 20:
            err(409, "Достигнут лимит ключей (20)")
        name = str(body.get("name") or "").strip()[:80] or "ключ"
        key = new_token("ak_")
        kid = new_id()
        db.x("INSERT INTO api_keys VALUES (?,?,?,?,?,?,NULL)", kid, user["id"], name, token_hash(key), key[:10], now())
        return {"id": kid, "name": name, "key": key, "prefix": key[:10]}

    @app.delete("/v1/api-keys/{kid}")
    def delete_key(kid: str, user=User):
        if not db.x("DELETE FROM api_keys WHERE id=? AND user_id=?", kid, user["id"]):
            err(404, "Ключ не найден")
        return {"ok": True}

    # ----------------------------------------------------------------- packs
    def custom_pack(user_id: str, pack_id: str) -> Pack | None:
        row = db.one("SELECT source FROM custom_packs WHERE user_id=? AND pack_id=?", user_id, pack_id)
        return load_custom(row["source"], user_id) if row else None

    def resolve_pack(user, pack_id: str) -> Pack:
        pack = registry.get(pack_id) or custom_pack(user["id"], pack_id)
        if pack is None:
            err(404, "Пакет не найден")
        return pack

    @app.get("/v1/packs")
    def list_packs(user=User):
        out = [p.meta() for p in registry.builtin.values()]
        for row in db.q("SELECT source FROM custom_packs WHERE user_id=? ORDER BY created_at", user["id"]):
            try:
                out.append(load_custom(row["source"], user["id"]).meta())
            except PackError:
                continue
        return out

    @app.get("/v1/packs/template", response_class=PlainTextResponse)
    def pack_template():
        return (cfg.packs_dir / "template.yaml").read_text(encoding="utf-8")

    @app.get("/v1/packs/{pack_id}")
    def get_pack(pack_id: str, user=User):
        return resolve_pack(user, pack_id).detail()

    @app.post("/v1/packs", status_code=201)
    def upload_pack(body: dict = Body(...), user=User):
        source = str(body.get("source") or "")
        if not source.strip():
            err(422, "Пустой файл пакета")
        if len(source.encode()) > cfg.max_upload_bytes:
            err(413, f"Файл больше {cfg.max_upload_bytes // 1024} КБ")
        try:
            pack = load_custom(source, user["id"])
        except PackError as ex:
            err(422, "Пакет не прошёл проверку", errors=ex.errors[:50])
        if registry.get(pack.id):
            err(409, f"Идентификатор «{pack.id}» занят встроенным пакетом — выберите другой id")
        if not db.one("SELECT 1 FROM custom_packs WHERE user_id=? AND pack_id=?", user["id"], pack.id) and \
                db.one("SELECT COUNT(*) c FROM custom_packs WHERE user_id=?", user["id"])["c"] >= 20:
            err(409, "Достигнут лимит собственных пакетов (20)")
        db.x("INSERT INTO custom_packs VALUES (?,?,?,?,?) ON CONFLICT(user_id, pack_id) DO UPDATE SET source=excluded.source",
             new_id(), user["id"], pack.id, source, now())
        return pack.meta()

    @app.delete("/v1/packs/{pack_id}")
    def delete_pack(pack_id: str, user=User):
        if db.one("SELECT 1 FROM projects WHERE user_id=? AND pack_id=?", user["id"], pack_id):
            err(409, "Пакет используется в проекте — сначала удалите проект")
        if not db.x("DELETE FROM custom_packs WHERE user_id=? AND pack_id=?", user["id"], pack_id):
            err(404, "Собственный пакет не найден")
        return {"ok": True}

    # ---------------------------------------------------------------- журнал
    def log_event(user, action: str, project=None, team_id: str | None = None, detail: str = "") -> None:
        """Запись в журнал действий. Видна участникам проекта и команды; секретов в detail быть не должно."""
        db.x("INSERT INTO events (at, user_id, user_email, team_id, project_id, action, detail) VALUES (?,?,?,?,?,?,?)",
             now(), user["id"], user["email"] or "гость", team_id or (project["team_id"] if project else None),
             project["id"] if project else None, action, str(detail)[:300])

    def events_view(rows) -> list[dict]:
        return [{"at": e["at"], "user": e["user_email"], "action": e["action"], "detail": e["detail"],
                 "project_id": e["project_id"]} for e in rows]

    @app.get("/v1/projects/{pid}/events")
    def project_events(pid: str, user=User):
        get_project(user, pid)
        return events_view(db.q("SELECT * FROM events WHERE project_id=? ORDER BY id DESC LIMIT 200", pid))

    @app.get("/v1/teams/{team_id}/events")
    def team_events(team_id: str, user=User):
        team_role(user, team_id)
        return events_view(db.q("SELECT * FROM events WHERE team_id=? ORDER BY id DESC LIMIT 200", team_id))

    # ----------------------------------------------------------------- teams
    ROLES = ("admin", "editor", "viewer")

    def team_role(user, team_id: str, admin: bool = False) -> str:
        m = db.one("SELECT role FROM team_members WHERE team_id=? AND user_id=?", team_id, user["id"])
        if not m:
            err(404, "Команда не найдена")
        if admin and m["role"] != "admin":
            err(403, "Это действие доступно только администратору команды")
        return m["role"]

    def team_view(user, team_id: str) -> dict:
        t = db.one("SELECT * FROM teams WHERE id=?", team_id)
        members = db.q("SELECT u.id, u.email, m.role FROM team_members m JOIN users u ON u.id=m.user_id "
                       "WHERE m.team_id=? ORDER BY m.created_at", team_id)
        return {"id": t["id"], "name": t["name"], "role": team_role(user, team_id),
                "members": [{"user_id": m["id"], "email": m["email"], "role": m["role"], "me": m["id"] == user["id"]} for m in members],
                "invites": [{"email": i["email"], "role": i["role"]} for i in
                            db.q("SELECT email, role FROM team_invites WHERE team_id=? ORDER BY created_at", team_id)],
                "projects": db.one("SELECT COUNT(*) c FROM projects WHERE team_id=?", team_id)["c"],
                "runs_today": db.one("SELECT COUNT(*) c FROM runs r JOIN projects p ON p.id=r.project_id WHERE p.team_id=? AND r.created_at>?",
                                     team_id, now() - 86400)["c"],
                "runs_per_day": team_runs_limit(team_id),
                **({"billing": billing.view("team", team_id), "members_limit": team_members_limit(team_id)} if billing.enabled else {})}

    def team_runs_limit(team_id: str) -> int:
        if not billing.enabled:
            return cfg.team_runs_per_day
        return (billing.team_plan(team_id) or PLANS["free"]).team_runs_per_day

    def team_members_limit(team_id: str) -> int:
        return (billing.team_plan(team_id) or PLANS["free"]).team_members if billing.enabled else 100

    def admins(team_id: str) -> int:
        return db.one("SELECT COUNT(*) c FROM team_members WHERE team_id=? AND role='admin'", team_id)["c"]

    @app.get("/v1/teams")
    def list_teams(user=User):
        return [team_view(user, r["team_id"]) for r in
                db.q("SELECT team_id FROM team_members WHERE user_id=? ORDER BY created_at", user["id"])]

    @app.post("/v1/teams", status_code=201)
    def create_team(body: dict = Body(...), user=User):
        if user["is_guest"]:
            err(403, "Команды доступны после регистрации")
        name = str(body.get("name") or "").strip()[:80]
        if not name:
            err(422, "Укажите название команды")
        if db.one("SELECT COUNT(*) c FROM team_members WHERE user_id=?", user["id"])["c"] >= 20:
            err(409, "Достигнут лимит команд (20)")
        tid = new_id()
        db.x("INSERT INTO teams VALUES (?,?,?)", tid, name, now())
        db.x("INSERT INTO team_members VALUES (?,?,?,?)", tid, user["id"], "admin", now())
        return team_view(user, tid)

    @app.post("/v1/teams/{team_id}/members", status_code=201)
    def add_member(team_id: str, request: Request, body: dict = Body(...), user=User):
        team_role(user, team_id, admin=True)
        throttle(request, f"team:{user['id']}", 30, 3600)
        role = str(body.get("role") or "editor")
        if role not in ROLES:
            err(422, "Роль: admin, editor или viewer")
        email = str(body.get("email") or "").strip().lower()
        other = db.one("SELECT * FROM users WHERE email=? AND is_guest=0", email)
        already = other and db.one("SELECT 1 FROM team_members WHERE team_id=? AND user_id=?", team_id, other["id"])
        if billing.enabled and not already and not db.one("SELECT 1 FROM team_invites WHERE team_id=? AND email=?", team_id, email):
            seats = (db.one("SELECT COUNT(*) c FROM team_members WHERE team_id=?", team_id)["c"]
                     + db.one("SELECT COUNT(*) c FROM team_invites WHERE team_id=?", team_id)["c"])
            limit = team_members_limit(team_id)
            if seats >= limit and not billing.team_plan(team_id):
                err(402, f"В команде без тарифа «Команда» — до {limit} участников вместе с приглашёнными", upgrade="team")
            if seats >= limit:
                err(402, f"Достигнут лимит участников по тарифу команды ({limit})", upgrade="enterprise")
        if not other:
            # Аккаунта ещё нет: сохраняем приглашение — оно сработает, когда человек зарегистрируется с этой почтой
            if not EMAIL_RE.match(email):
                err(422, "Укажите корректную почту")
            if db.one("SELECT COUNT(*) c FROM team_invites WHERE team_id=?", team_id)["c"] >= 50:
                err(409, "Слишком много неподтверждённых приглашений (50)")
            db.x("INSERT INTO team_invites VALUES (?,?,?,?) ON CONFLICT(team_id, email) DO UPDATE SET role=excluded.role",
                 team_id, email, role, now())
            team_name = db.one("SELECT name FROM teams WHERE id=?", team_id)["name"]
            sent = mailer.send(email, "AI Eval: приглашение в команду / team invitation",
                               f"{user['email']} приглашает вас в команду «{team_name}» в AI Eval. Зарегистрируйтесь с этой почтой:\n"
                               f"{site()}/app#/login\n\n{user['email']} invites you to the team “{team_name}” in AI Eval. "
                               f"Sign up with this email address:\n{site()}/app#/login")
            log_event(user, "team.invited", team_id=team_id, detail=f"{email} ({role})")
            return {**team_view(user, team_id), "invited": email, "mail_sent": sent}
        if db.one("SELECT COUNT(*) c FROM team_members WHERE team_id=?", team_id)["c"] >= 100:
            err(409, "Достигнут лимит участников команды (100)")
        db.x("INSERT INTO team_members VALUES (?,?,?,?) ON CONFLICT(team_id, user_id) DO UPDATE SET role=excluded.role",
             team_id, other["id"], role, now())
        if not admins(team_id):   # администратор понизил сам себя и остался последним
            db.x("UPDATE team_members SET role='admin' WHERE team_id=? AND user_id=?", team_id, user["id"])
            err(409, "В команде должен остаться хотя бы один администратор")
        log_event(user, "team.member_added", team_id=team_id, detail=f"{other['email']} ({role})")
        return team_view(user, team_id)

    @app.delete("/v1/teams/{team_id}/members/{member_id}")
    def remove_member(team_id: str, member_id: str, user=User):
        """Администратор убирает участника; любой участник может выйти сам."""
        role = team_role(user, team_id, admin=member_id != user["id"])
        target_row = db.one("SELECT role FROM team_members WHERE team_id=? AND user_id=?", team_id, member_id)
        if not target_row:
            err(404, "Участник не найден")
        if target_row["role"] == "admin" and admins(team_id) == 1:
            err(409, "Нельзя убрать последнего администратора — назначьте другого или удалите команду")
        gone = db.one("SELECT email FROM users WHERE id=?", member_id)
        db.x("DELETE FROM team_members WHERE team_id=? AND user_id=?", team_id, member_id)
        log_event(user, "team.member_left" if member_id == user["id"] else "team.member_removed", team_id=team_id,
                  detail=gone["email"] if gone else "")
        # проекты ушедшего участника перестают быть командными: без него команда не должна ими распоряжаться
        db.x("UPDATE projects SET team_id=NULL WHERE team_id=? AND user_id=?", team_id, member_id)
        return {"ok": True, "left": member_id == user["id"], "role": role}

    @app.delete("/v1/teams/{team_id}/invites/{email}")
    def revoke_invite(team_id: str, email: str, user=User):
        team_role(user, team_id, admin=True)
        if not db.x("DELETE FROM team_invites WHERE team_id=? AND email=?", team_id, email.strip().lower()):
            err(404, "Приглашение не найдено")
        log_event(user, "team.invite_revoked", team_id=team_id, detail=email.strip().lower())
        return {"ok": True}

    @app.delete("/v1/teams/{team_id}")
    def delete_team(team_id: str, user=User):
        team_role(user, team_id, admin=True)
        db.x("UPDATE projects SET team_id=NULL WHERE team_id=?", team_id)   # проекты остаются у своих создателей
        db.x("DELETE FROM teams WHERE id=?", team_id)
        return {"ok": True}

    # --------------------------------------------------------------- billing
    def payment_view(p) -> dict:
        return {"id": p["id"], "plan": p["plan"], "period": p["period"], "amount": p["amount"] / 100, "status": p["status"],
                "owner_kind": p["owner_kind"], "owner_id": p["owner_id"], "created_at": p["created_at"], "paid_at": p["paid_at"]}

    def paid(payment) -> None:
        """Платёж прошёл: запись в журнал команды или в журнал без проекта."""
        payer = db.one("SELECT * FROM users WHERE id=?", payment["user_id"]) or {"id": payment["user_id"], "email": payment["user_email"]}
        plan = PLANS[payment["plan"]]
        log_event(payer, "billing.paid", team_id=payment["owner_id"] if payment["owner_kind"] == "team" else None,
                  detail=f"{plan.name} · {'1 мес.' if payment['period'] == 'month' else '1 год'} · {payment['amount'] // 100} ₽")

    def sync_payment(payment, strict: bool = False) -> str:
        """strict — ошибку сверки с провайдером не глотать (уведомление ЮKassa должно прийти повторно)."""
        before = payment["status"]
        try:
            status = billing.sync(payment)
        except PaymentError:
            if strict:
                raise
            return before
        if before == "pending" and status == "succeeded":
            paid(payment)
        return status

    @app.get("/v1/billing/plans")
    def billing_plans():
        """Тарифы для страницы цен: открыто без входа."""
        return {"enabled": billing.enabled, "currency": "RUB", "offer_url": cfg.offer_url, "sales_email": cfg.sales_email,
                "plans": [p.public() for p in PLANS.values()]}

    @app.get("/v1/billing")
    def billing_overview(user=User):
        if not billing.enabled:
            return {"enabled": False}
        for p in db.q("SELECT * FROM payments WHERE user_id=? AND status='pending' AND created_at>? ORDER BY created_at DESC LIMIT 3",
                      user["id"], now() - 86400):
            sync_payment(p)   # на случай, если уведомление ЮKassa не дошло
        plan = billing.user_plan(user)
        teams = [{"id": t["id"], "name": t["name"], "role": t["role"], **billing.view("team", t["id"]),
                  "runs_per_day": team_runs_limit(t["id"]), "members_limit": team_members_limit(t["id"])}
                 for t in db.q("SELECT t.id, t.name, m.role FROM teams t JOIN team_members m ON m.team_id=t.id WHERE m.user_id=? "
                               "ORDER BY t.created_at", user["id"])]
        return {"enabled": True, "provider": cfg.billing_provider, "offer_url": cfg.offer_url, "sales_email": cfg.sales_email,
                "plan": plan.public(), "paid_until": billing.view("user", user["id"])["paid_until"],
                "effective": billing.plan_for(user).id,
                "usage": {"runs_today": db.one("SELECT COUNT(*) c FROM runs WHERE user_id=? AND created_at>?", user["id"], now() - 86400)["c"],
                          "runs_per_day": user_runs_limit(user),
                          "projects": db.one("SELECT COUNT(*) c FROM projects WHERE user_id=?", user["id"])["c"],
                          "projects_limit": plan.projects,
                          "extractions_today": db.one("SELECT COUNT(*) c FROM extractions WHERE user_id=? AND created_at>?",
                                                      user["id"], now() - 86400)["c"],
                          "extractions_per_day": extractions_limit(user)},
                "teams": teams,
                "payments": [payment_view(p) for p in db.q("SELECT * FROM payments WHERE user_id=? ORDER BY created_at DESC LIMIT 20", user["id"])]}

    @app.post("/v1/billing/checkout")
    def billing_checkout(body: dict = Body(...), user=User):
        if not billing.enabled:
            err(404, "Оплата на этом сервере не включена")
        if user["is_guest"]:
            err(403, "Оплата доступна после регистрации")
        team_id = str(body.get("team_id") or "") or None
        if team_id:
            team_role(user, team_id, admin=True)
        try:
            return billing.checkout(user, str(body.get("plan") or ""), str(body.get("period") or "month"), team_id)
        except PaymentError as ex:
            err(422 if "тариф" in str(ex).lower() or "период" in str(ex).lower() else 502, str(ex))

    @app.get("/v1/billing/payments/{payment_id}")
    def billing_payment(payment_id: str, user=User):
        p = db.one("SELECT * FROM payments WHERE id=? AND user_id=?", payment_id, user["id"])
        if not p:
            err(404, "Платёж не найден")
        sync_payment(p)
        return payment_view(db.one("SELECT * FROM payments WHERE id=?", payment_id))

    @app.post("/v1/billing/yookassa")
    def yookassa_webhook(body: dict = Body(...)):
        """Уведомление ЮKassa. Телу не верим: статус и сумму перепроверяем запросом к ЮKassa."""
        if not billing.enabled or cfg.billing_provider != "yookassa":
            err(404, "Не найдено")
        provider_id = str(((body or {}).get("object") or {}).get("id") or "")
        p = db.one("SELECT * FROM payments WHERE provider_id=?", provider_id) if provider_id else None
        if p:
            try:
                sync_payment(p, strict=True)
            except PaymentError:
                err(503, "Повторите позже")   # ЮKassa повторит уведомление
        return {"ok": True}

    STUB_PAGE = """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Тестовая оплата</title><style>body{{font:16px system-ui;max-width:420px;margin:60px auto;padding:0 16px}}
button{{font:inherit;padding:10px 18px;margin-right:8px;border-radius:8px;border:1px solid #888;cursor:pointer}}
.pay{{background:#1f6feb;color:#fff;border-color:#1f6feb}}</style>
<h1>Тестовая оплата</h1><p>Магазин ЮKassa не подключён — это заглушка для проверки. Деньги не списываются.
<br><small>Test payment: no YooKassa shop is connected, no money is charged.</small></p>
<p><b>{description}</b><br>{amount} ₽</p>
<form method="post"><button class="pay" name="action" value="pay">Оплатить</button><button name="action" value="cancel">Отменить</button></form>"""

    @app.get("/v1/billing/stub/{payment_id}", response_class=HTMLResponse)
    def stub_page(payment_id: str):
        p = db.one("SELECT * FROM payments WHERE id=? AND provider='stub'", payment_id)
        if not p or not billing.enabled or cfg.billing_provider != "stub":
            err(404, "Платёж не найден")
        plan = PLANS[p["plan"]]
        return STUB_PAGE.format(description=f"AI Eval, тариф «{plan.name}», {'1 месяц' if p['period'] == 'month' else '1 год'}",
                                amount=p["amount"] // 100)

    @app.post("/v1/billing/stub/{payment_id}")
    async def stub_pay(payment_id: str, request: Request):
        p = db.one("SELECT * FROM payments WHERE id=? AND provider='stub'", payment_id)
        if not p or not billing.enabled or cfg.billing_provider != "stub":
            err(404, "Платёж не найден")
        form = (await request.body()).decode()
        db.x("UPDATE payments SET provider_status=? WHERE id=? AND status='pending'",
             "succeeded" if "action=pay" in form else "canceled", payment_id)
        sync_payment(db.one("SELECT * FROM payments WHERE id=?", payment_id))
        return RedirectResponse(f"/app#/billing?payment={payment_id}", status_code=303)

    # ----------------------------------------------------------- extractions
    def server_llm_for(user) -> bool:
        return bool(cfg.extract_provider) and (not user["is_guest"] or cfg.allow_guest_server_llm)

    def extraction_view(e, full: bool = False) -> dict:
        out = {"id": e["id"], "name": e["name"], "status": e["status"], "done": e["done"], "total": e["total"],
               "error": e["error"], "stats": loads(e["stats"]), "created_at": e["created_at"], "finished_at": e["finished_at"],
               "params": {k: v for k, v in loads(e["params"], {}).items() if k in ("mode", "provider", "model")}}
        if full:
            out["source"] = e["result"]
        return out

    def get_extraction(user, eid: str):
        e = db.one("SELECT * FROM extractions WHERE id=? AND user_id=?", eid, user["id"])
        if not e:
            err(404, "Задача извлечения не найдена")
        return e

    @app.get("/v1/extractions/options")
    def extraction_options(user=User):
        return {"server_llm": server_llm_for(user), "server_provider": cfg.extract_provider if server_llm_for(user) else "",
                "server_model": (cfg.extract_model or (DEFAULT_CLAUDE_MODEL if cfg.extract_provider == "anthropic" else "")) if server_llm_for(user) else "",
                "providers": PROVIDERS, "default_claude_model": DEFAULT_CLAUDE_MODEL, "max_chars": cfg.max_extract_chars,
                "per_day": extractions_limit(user),
                "server_llm_needs_plan": bool(server_llm_for(user)) and not billing.server_model_allowed(user)}

    def extractions_limit(user) -> int:
        if user["is_guest"]:
            return cfg.guest_extractions_per_day
        return billing.plan_for(user).extractions_per_day if billing.enabled else cfg.user_extractions_per_day

    @app.get("/v1/extractions")
    def list_extractions(user=User):
        return [extraction_view(e) for e in db.q("SELECT * FROM extractions WHERE user_id=? ORDER BY created_at DESC LIMIT 50", user["id"])]

    @app.post("/v1/extractions", status_code=202)
    def create_extraction(body: dict = Body(...), user=User):
        """Собрать доменный пакет из документов пользователя."""
        limit = extractions_limit(user)
        if db.one("SELECT COUNT(*) c FROM extractions WHERE user_id=? AND created_at>?", user["id"], now() - 86400)["c"] >= limit:
            err(429, f"Дневной лимит извлечений исчерпан ({limit})")
        documents = []
        for i, d in enumerate(body.get("documents") or []):
            if not isinstance(d, dict):
                continue
            name = str(d.get("name") or f"документ {i + 1}")[:200]
            try:
                text = file_text(name, d["data"]) if d.get("data") else str(d.get("text") or "")
            except Exception:  # noqa: BLE001 — битый PDF или DOCX не должен ронять запрос
                err(422, f"Не удалось прочитать файл «{name}». Поддерживаются PDF, DOCX и текстовые файлы")
            if text.strip():
                documents.append({"name": name, "text": text})
        size = sum(len(d["text"]) for d in documents)
        if not documents:
            err(422, "Добавьте хотя бы один документ с текстом")
        if size > cfg.max_extract_chars:
            err(413, f"Документы слишком большие: {size} символов при лимите {cfg.max_extract_chars}")
        mode = "llm" if body.get("mode") == "llm" else "rules"
        params, secret = {"mode": mode}, None
        if mode == "llm":
            require_verified(user, "использовать модель")
            own = body.get("llm") or {}
            if own.get("provider"):
                if own["provider"] not in PROVIDERS:
                    err(422, "Неизвестный провайдер модели")
                if own["provider"] == "anthropic" and not own.get("api_key"):
                    err(422, "Нужен ключ Anthropic API")
                if own["provider"] == "openai" and not (own.get("api_key") and own.get("model")):
                    err(422, "Нужен ключ OpenAI API и название модели")
                if own["provider"] == "openai_compatible" and not (own.get("base_url") and own.get("model")):
                    err(422, "Укажите адрес сервера модели и название модели")
                # адрес облачных API пользователь не задаёт: иначе запрос с его ключом ушёл бы куда угодно мимо проверки адресов
                params.update({"provider": own["provider"], "model": str(own.get("model") or "")[:100],
                               "base_url": str(own.get("base_url") or "")[:500] if own["provider"] == "openai_compatible" else ""})
                secret = box.seal(str(own["api_key"])) if own.get("api_key") else None
            elif server_llm_for(user):
                if not billing.server_model_allowed(user):
                    err(402, "Модель сервиса доступна на тарифах «Про» и «Команда». Укажите свой ключ, выберите режим без модели или повысьте тариф",
                        upgrade="pro")
                params.update({"provider": cfg.extract_provider, "model": cfg.extract_model, "base_url": cfg.extract_base_url})
                secret = box.seal(cfg.extract_api_key) if cfg.extract_api_key else None
            else:
                err(422, "На сервере не настроена модель — укажите свой ключ или выберите режим без модели")
        name = str(body.get("name") or "").strip()[:120] or documents[0]["name"]
        eid = new_id()
        params["pack_id"] = "docs-" + eid[:10]
        db.x("INSERT INTO extractions (id, user_id, name, status, params, secret, input, created_at) VALUES (?,?,?,?,?,?,?,?)",
             eid, user["id"], name, "queued", dumps(params), secret, dumps(documents), now())
        extractor.notify()
        return extraction_view(db.one("SELECT * FROM extractions WHERE id=?", eid))

    @app.get("/v1/extractions/{eid}")
    def read_extraction(eid: str, user=User):
        return extraction_view(get_extraction(user, eid), full=True)

    @app.delete("/v1/extractions/{eid}")
    def delete_extraction(eid: str, user=User):
        get_extraction(user, eid)
        db.x("DELETE FROM extractions WHERE id=?", eid)
        return {"ok": True}

    # -------------------------------------------------------------- projects
    def project_role(user, p) -> str | None:
        """owner — создатель проекта; admin, editor, viewer — роль в команде, которой проект открыт."""
        if p["user_id"] == user["id"]:
            return "owner"
        if not p["team_id"]:
            return None
        m = db.one("SELECT role FROM team_members WHERE team_id=? AND user_id=?", p["team_id"], user["id"])
        return m["role"] if m else None

    def get_project(user, pid: str, write: bool = False, manage: bool = False):
        p = db.one("SELECT * FROM projects WHERE id=?", pid)
        role = project_role(user, p) if p else None
        if not role:
            err(404, "Проект не найден")   # чужой проект неотличим от несуществующего
        if (write and role == "viewer") or (manage and role not in ("owner", "admin")):
            err(403, "Недостаточно прав: ваша роль в команде не позволяет это действие")
        return p

    def project_pack(p) -> Pack:
        """Пакет проекта. Свой пакет принадлежит создателю проекта, а пользуется им вся команда."""
        pack = registry.get(p["pack_id"]) or custom_pack(p["user_id"], p["pack_id"])
        if pack is None:
            err(404, "Пакет не найден")
        return pack

    def build_suite(user, project, settings=None, overlay=None) -> tuple[Pack, dict]:
        pack = project_pack(project)
        try:
            suite = pack.suite(loads(project["settings"], {}) if settings is None else settings,
                               loads(project["overlay"], {}) if overlay is None else overlay)
        except PackError as ex:
            err(422, "Не удалось собрать набор", errors=ex.errors)
        return pack, suite

    def counts(cases: list[dict]) -> dict:
        out: dict[str, int] = {}
        for c in cases:
            out[c["category"]] = out.get(c["category"], 0) + 1
        return out

    def last_run(pid: str):
        r = db.one("SELECT id, status, summary, created_at, target_name FROM runs WHERE project_id=? "
                   "ORDER BY created_at DESC LIMIT 1", pid)
        if not r:
            return None
        s = loads(r["summary"]) or {}
        return {"id": r["id"], "status": r["status"], "created_at": r["created_at"], "target_name": r["target_name"],
                "graph_score": s.get("graph_score"), "pass_rate": s.get("pass_rate")}

    def project_view(user, p, full: bool = False) -> dict:
        out = {"id": p["id"], "name": p["name"], "pack_id": p["pack_id"], "created_at": p["created_at"],
               "last_run": last_run(p["id"]),
               "runs": db.one("SELECT COUNT(*) c FROM runs WHERE project_id=?", p["id"])["c"]}
        pack = registry.get(p["pack_id"]) or custom_pack(p["user_id"], p["pack_id"])
        out["pack_name"] = pack.name if pack else p["pack_id"]
        team = db.one("SELECT name FROM teams WHERE id=?", p["team_id"]) if p["team_id"] else None
        out.update({"role": project_role(user, p), "team_id": p["team_id"] if team else None, "team_name": team["name"] if team else None})
        if p["user_id"] != user["id"]:
            owner = db.one("SELECT email FROM users WHERE id=?", p["user_id"])
            out["owner_email"] = owner["email"] if owner else None
        if full and pack:
            settings = loads(p["settings"], {})
            overlay = loads(p["overlay"], {})
            suite = pack.suite(settings, overlay)
            everything = pack.suite({**settings, "disabled_categories": []}, overlay)
            out.update({
                "settings": suite["settings"], "pack_settings": pack.settings,
                "overlay_text": loads(p["overlay_text"], {}) or {"aliases": "", "triples": ""},
                "cases": len(suite["cases"]), "categories": counts(suite["cases"]),
                "available": counts(everything["cases"]), "documents": len(suite["documents"]),
                "relations": [{"id": k, "label": (v or {}).get("label", k), "needs_text": not (v or {}).get("text")}
                              for k, v in pack.raw["ontology"]["relations"].items()],
            })
        return out

    @app.get("/v1/projects")
    def list_projects(user=User):
        return [project_view(user, p) for p in
                db.q("SELECT * FROM projects WHERE user_id=? OR team_id IN (SELECT team_id FROM team_members WHERE user_id=?) "
                     "ORDER BY created_at DESC", user["id"], user["id"])]

    @app.post("/v1/projects", status_code=201)
    def create_project(body: dict = Body(...), user=User):
        limit = cfg.guest_projects if user["is_guest"] else billing.user_plan(user).projects if billing.enabled else cfg.user_projects
        if db.one("SELECT COUNT(*) c FROM projects WHERE user_id=?", user["id"])["c"] >= limit:
            if not user["is_guest"] and billing.enabled and billing.user_plan(user).id == "free":
                err(402, f"Достигнут лимит проектов ({limit}). До {PLANS['pro'].projects} проектов — на тарифе «Про»", upgrade="pro")
            err(409, f"Достигнут лимит проектов ({limit})" +
                (". Зарегистрируйтесь, чтобы создать больше" if user["is_guest"] else ""))
        pack = resolve_pack(user, str(body.get("pack_id") or ""))
        name = str(body.get("name") or "").strip()[:120] or pack.name
        settings = {k: v for k, v in (body.get("settings") or {}).items() if k in pack.settings}
        pid = new_id()
        db.x("INSERT INTO projects (id, user_id, name, pack_id, settings, created_at) VALUES (?,?,?,?,?,?)",
             pid, user["id"], name, pack.id, dumps(settings), now())
        created = db.one("SELECT * FROM projects WHERE id=?", pid)
        log_event(user, "project.created", created, detail=f"{name} · {pack.id}")
        return project_view(user, created, full=True)

    @app.get("/v1/projects/{pid}")
    def read_project(pid: str, user=User):
        return project_view(user, get_project(user, pid), full=True)

    def parse_project_update(user, project, body: dict):
        pack = project_pack(project)
        settings = loads(project["settings"], {})
        if isinstance(body.get("settings"), dict):
            settings = {k: v for k, v in body["settings"].items() if k in pack.settings}
        text = loads(project["overlay_text"], {}) or {}
        aliases = str(body["aliases_text"]) if "aliases_text" in body else text.get("aliases", "")
        triples = str(body["triples_text"]) if "triples_text" in body else text.get("triples", "")
        if len(aliases) + len(triples) > cfg.max_upload_bytes:
            err(413, "Расширение слишком большое")
        overlay, errors = parse_overlay(pack, aliases, triples)
        if errors:
            err(422, "Проверьте расширение пакета", errors=errors[:50])
        try:
            suite = pack.suite(settings, overlay)
            base = pack.suite(settings, {})
        except PackError as ex:
            err(422, "Не удалось собрать набор", errors=ex.errors)
        return settings, overlay, {"aliases": aliases, "triples": triples}, suite, base

    @app.post("/v1/projects/{pid}/preview")
    def preview_project(pid: str, body: dict = Body(...), user=User):
        """Как изменится набор, если применить настройки. Ничего не сохраняет."""
        _, _, _, suite, base = parse_project_update(user, get_project(user, pid), body)
        return {"cases": len(suite["cases"]), "categories": counts(suite["cases"]),
                "added_by_extension": len(suite["cases"]) - len(base["cases"]),
                "documents": len(suite["documents"])}

    @app.put("/v1/projects/{pid}")
    def update_project(pid: str, body: dict = Body(...), user=User):
        project = get_project(user, pid, write=True)
        settings, overlay, text, _, _ = parse_project_update(user, project, body)
        name = str(body.get("name") or project["name"]).strip()[:120] or project["name"]
        if body.get("owner_email"):   # передать проект другому участнику команды
            if project["user_id"] != user["id"]:
                err(403, "Передать проект может только его создатель")
            new_owner = db.one("SELECT u.id FROM users u JOIN team_members m ON m.user_id=u.id WHERE u.email=? AND m.team_id=? "
                               "AND m.role IN ('admin','editor')", str(body["owner_email"]).strip().lower(), project["team_id"] or "")
            if not new_owner:
                err(422, "Новый владелец должен быть администратором или редактором команды, которой открыт проект")
            if not registry.get(project["pack_id"]):
                err(409, "Проект на собственном пакете передать нельзя: пакет принадлежит вам")
            db.x("UPDATE projects SET user_id=? WHERE id=?", new_owner["id"], pid)
            log_event(user, "project.transferred", project, detail=str(body["owner_email"]).strip().lower())
            return project_view(user, get_project(user, pid), full=True)
        if "team_id" in body:   # открыть проект команде или вернуть в личные — решает только создатель проекта
            team_id = str(body["team_id"] or "") or None
            if project["user_id"] != user["id"]:
                err(403, "Перенести проект может только его создатель")
            if team_id and not db.one("SELECT 1 FROM team_members WHERE team_id=? AND user_id=? AND role IN ('admin','editor')",
                                      team_id, user["id"]):
                err(403, "Вы не состоите в этой команде или у вас роль наблюдателя")
            db.x("UPDATE projects SET team_id=? WHERE id=?", team_id, pid)
            team_row = db.one("SELECT name FROM teams WHERE id=?", team_id) if team_id else None
            log_event(user, "project.shared" if team_id else "project.unshared", project,
                      team_id=team_id or project["team_id"], detail=team_row["name"] if team_row else "")
        db.x("UPDATE projects SET name=?, settings=?, overlay=?, overlay_text=? WHERE id=?",
             name, dumps(settings), dumps(overlay), dumps(text), pid)
        if any(k in body for k in ("settings", "aliases_text", "triples_text", "name")):
            log_event(user, "project.settings", project, detail=", ".join(sorted(k for k in ("settings", "aliases_text", "triples_text", "name") if k in body)))
        return project_view(user, get_project(user, pid), full=True)

    @app.delete("/v1/projects/{pid}")
    def delete_project(pid: str, user=User):
        get_project(user, pid, manage=True)
        doomed = db.one("SELECT * FROM projects WHERE id=?", pid)
        db.x("DELETE FROM projects WHERE id=?", pid)
        log_event(user, "project.deleted", doomed, detail=doomed["name"])
        return {"ok": True}

    @app.get("/v1/projects/{pid}/suite")
    def project_suite(pid: str, user=User):
        """Вопросы без эталона: эталон не отдаётся до прогона."""
        _, suite = build_suite(user, get_project(user, pid))
        return {"cases": [{"id": c["id"], "category": c["category"], "question": c["question"], "hops": c["hops"],
                           "operation": c["operation"]} for c in suite["cases"]],
                "categories": counts(suite["cases"]), "documents": len(suite["documents"])}

    def jsonl(rows: list[dict], filename: str) -> Response:
        text = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
        return Response(text, media_type="application/x-ndjson",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    @app.get("/v1/projects/{pid}/corpus")
    def project_corpus(pid: str, user=User):
        project = get_project(user, pid)
        _, suite = build_suite(user, project)
        return jsonl(suite["documents"], f"corpus-{project['pack_id']}.jsonl")

    @app.get("/v1/projects/{pid}/questions")
    def project_questions(pid: str, user=User):
        project = get_project(user, pid)
        _, suite = build_suite(user, project)
        return jsonl([{"case_id": c["id"], "question": c["question"], **({"role": c["role"]} if c.get("role") else {})}
                      for c in suite["cases"]],
                     f"questions-{project['pack_id']}.jsonl")

    @app.get("/v1/projects/{pid}/graph")
    def project_graph(pid: str, user=User):
        from .packs import graph_view
        project = get_project(user, pid)
        kg, _, _ = project_pack(project).build(loads(project["overlay"], {}))
        return graph_view(kg)

    # --------------------------------------------------------------- targets
    def target_view(t) -> dict:
        return {"id": t["id"], "name": t["name"], "kind": t["kind"], "kind_name": KINDS.get(t["kind"], t["kind"]),
                "config": public_config(t["kind"], loads(t["config"], {})), "created_at": t["created_at"]}

    def get_target(user, tid: str, write: bool = True):
        t = db.one("SELECT * FROM targets WHERE id=?", tid)
        p = db.one("SELECT * FROM projects WHERE id=?", t["project_id"]) if t else None
        if not p or not project_role(user, p):
            err(404, "Подключение не найдено")
        get_project(user, p["id"], write=write)
        return t

    def target_config(kind: str, body: dict, old: dict | None = None) -> dict:
        if kind == "http":
            try:
                return normalize_http_config(body.get("config") or {}, box, old)
            except ConnectorError as ex:
                err(422, str(ex))
        if kind == "demo_naive":
            return {"top_k": max(1, min(int((body.get("config") or {}).get("top_k") or 2), 10))}
        if kind == "demo_graph":
            return {}
        err(422, "Неизвестный тип подключения")

    @app.get("/v1/projects/{pid}/targets")
    def list_targets(pid: str, user=User):
        get_project(user, pid)
        return [target_view(t) for t in db.q("SELECT * FROM targets WHERE project_id=? ORDER BY created_at", pid)]

    @app.post("/v1/projects/{pid}/targets", status_code=201)
    def create_target(pid: str, body: dict = Body(...), user=User):
        get_project(user, pid, write=True)
        if body.get("kind") == "http":
            require_verified(user, "подключать внешний RAG")
        if db.one("SELECT COUNT(*) c FROM targets WHERE project_id=?", pid)["c"] >= 20:
            err(409, "Достигнут лимит подключений в проекте (20)")
        kind = str(body.get("kind") or "")
        config = target_config(kind, body)
        name = str(body.get("name") or "").strip()[:120] or KINDS[kind]
        tid = new_id()
        db.x("INSERT INTO targets VALUES (?,?,?,?,?,?)", tid, pid, name, kind, dumps(config), now())
        log_event(user, "target.created", db.one("SELECT * FROM projects WHERE id=?", pid), detail=f"{name} · {kind}")   # код типа, а не русское название: журнал читают на разных языках
        return target_view(db.one("SELECT * FROM targets WHERE id=?", tid))

    @app.put("/v1/targets/{tid}")
    def update_target(tid: str, body: dict = Body(...), user=User):
        t = get_target(user, tid)
        config = target_config(t["kind"], body, loads(t["config"], {}))
        name = str(body.get("name") or t["name"]).strip()[:120] or t["name"]
        db.x("UPDATE targets SET name=?, config=? WHERE id=?", name, dumps(config), tid)
        log_event(user, "target.updated", db.one("SELECT * FROM projects WHERE id=?", t["project_id"]), detail=name)
        return target_view(db.one("SELECT * FROM targets WHERE id=?", tid))

    @app.delete("/v1/targets/{tid}")
    def delete_target(tid: str, user=User):
        t = get_target(user, tid)
        db.x("DELETE FROM targets WHERE id=?", tid)
        log_event(user, "target.deleted", db.one("SELECT * FROM projects WHERE id=?", t["project_id"]), detail=t["name"])
        return {"ok": True}

    def probe(user, project, kind: str, config: dict) -> dict:
        _, suite = build_suite(user, project)
        if not suite["cases"]:
            err(422, "В наборе нет кейсов — включите хотя бы одну категорию")
        case = suite["cases"][0]
        conn = make_connector(kind, config, suite, box, cfg.allow_private_targets, cfg.max_response_bytes)
        try:
            reply = conn.ask(case)
        finally:
            conn.close()
        return {"ok": reply["error"] is None, "question": case["question"], "answer": reply["answer"][:2000],
                "contexts": (reply.get("contexts") or [])[:5], "contexts_found": reply.get("contexts") is not None,
                "latency_ms": reply["latency_ms"], "error": reply["error"], "raw": reply.get("raw", "")[:2000]}

    @app.post("/v1/projects/{pid}/targets/probe")
    def probe_unsaved(pid: str, request: Request, body: dict = Body(...), user=User):
        """Проверка подключения до сохранения: один пробный вопрос."""
        throttle(request, f"probe:{user['id']}", 30, 300)
        project = get_project(user, pid, write=True)
        kind = str(body.get("kind") or "")
        return probe(user, project, kind, target_config(kind, body))

    @app.post("/v1/targets/{tid}/ingest")
    def ingest_corpus(tid: str, request: Request, user=User):
        """Отправить корпус пакета в RAG пользователя — вместо ручной индексации."""
        throttle(request, f"ingest:{user['id']}", 10, 600)
        t = get_target(user, tid)
        if t["kind"] != "http":
            err(422, "Загрузка корпуса доступна только для HTTP-подключений")
        _, suite = build_suite(user, db.one("SELECT * FROM projects WHERE id=?", t["project_id"]))
        if len(suite["documents"]) > 5000:
            err(413, "Корпус слишком большой для отправки — скачайте его файлом")
        conn = make_connector("http", loads(t["config"], {}), suite, box, cfg.allow_private_targets, cfg.max_response_bytes)
        try:
            sent = conn.ingest(suite["documents"])
            log_event(user, "corpus.pushed", db.one("SELECT * FROM projects WHERE id=?", t["project_id"]),
                      detail=f"{t['name']} · {sent['sent']}")
            return {"ok": True, "documents": len(suite["documents"]), **sent}
        except ConnectorError as ex:
            err(502, str(ex))
        finally:
            conn.close()

    @app.post("/v1/targets/{tid}/test")
    def test_target(tid: str, request: Request, user=User):
        throttle(request, f"probe:{user['id']}", 30, 300)
        t = get_target(user, tid)
        return probe(user, db.one("SELECT * FROM projects WHERE id=?", t["project_id"]), t["kind"], loads(t["config"], {}))

    # ------------------------------------------------------------------ runs
    def run_view(r, with_suite_info: bool = False) -> dict:
        out = {"id": r["id"], "project_id": r["project_id"], "target_id": r["target_id"],
               "target_name": r["target_name"], "target_kind": r["target_kind"], "status": r["status"],
               "error": r["error"], "total": r["total"], "done": r["done"], "summary": loads(r["summary"]),
               "created_at": r["created_at"], "started_at": r["started_at"], "finished_at": r["finished_at"],
               "share_token": r["share_token"]}
        opts = loads(r["options"], {})
        out["repeats"] = opts.get("repeats", 1)
        out["judge"] = bool(opts.get("judge"))
        if with_suite_info:
            # Сведения о пакете лежат в options: статус опрашивают часто, и разбирать ради этого весь набор дорого.
            info = opts.get("pack")
            if not info:   # прогоны, созданные до этой оптимизации
                raw = r["suite"] if "suite" in r.keys() else db.one("SELECT suite FROM runs WHERE id=?", r["id"])["suite"]
                info = {k: v for k, v in loads(raw).items() if k in ("pack_id", "pack_name", "settings")}
            out.update({"pack_id": info["pack_id"], "pack_name": info["pack_name"], "settings": info["settings"]})
        return out

    RUN_COLUMNS = ("id, project_id, user_id, target_id, target_name, target_kind, status, error, total, done, summary, "
                   "share_token, created_at, started_at, finished_at, options")

    def get_run(user, rid: str, with_suite: bool = False, write: bool = False):
        r = db.one(f"SELECT {'*' if with_suite else RUN_COLUMNS} FROM runs WHERE id=?", rid)
        p = db.one("SELECT * FROM projects WHERE id=?", r["project_id"]) if r else None
        if not p or not project_role(user, p):
            err(404, "Прогон не найден")
        get_project(user, p["id"], write=write)
        return r

    def user_runs_limit(user) -> int:
        if user["is_guest"]:
            return cfg.guest_runs_per_day
        return billing.user_plan(user).runs_per_day if billing.enabled else cfg.user_runs_per_day

    def check_quota(user, project=None):
        team_id = project["team_id"] if project is not None else None
        # прогоны в проекте оплаченной команды идут в счёт команды, а не личного лимита
        if not (billing.enabled and billing.team_plan(team_id)):
            limit = user_runs_limit(user)
            used = db.one("SELECT COUNT(*) c FROM runs WHERE user_id=? AND created_at>?", user["id"], now() - 86400)["c"]
            if used >= limit:
                if user["is_guest"]:
                    err(429, f"Дневной лимит прогонов исчерпан ({limit}). Зарегистрируйтесь, чтобы увеличить лимит")
                if billing.enabled and billing.user_plan(user).id == "free":
                    err(429, f"Дневной лимит прогонов исчерпан ({limit}). Больше прогонов — на тарифе «Про»", upgrade="pro")
                err(429, f"Дневной лимит прогонов исчерпан ({limit})")
        if team_id:
            limit = team_runs_limit(team_id)
            team_used = db.one("SELECT COUNT(*) c FROM runs r JOIN projects p ON p.id=r.project_id "
                               "WHERE p.team_id=? AND r.created_at>?", team_id, now() - 86400)["c"]
            if team_used >= limit:
                if billing.enabled and not billing.team_plan(team_id):
                    err(429, f"Дневной лимит прогонов команды исчерпан ({limit}). Больше прогонов — на тарифе «Команда»", upgrade="team")
                err(429, f"Дневной лимит прогонов команды исчерпан ({limit})")

    def narrowed_suite(user, project, body: dict) -> dict:
        _, suite = build_suite(user, project)
        cats = body.get("categories")
        if cats:
            suite["cases"] = [c for c in suite["cases"] if c["category"] in cats]
        if body.get("limit"):
            suite["cases"] = suite["cases"][:max(1, int(body["limit"]))]
        if not suite["cases"]:
            err(422, "В наборе нет кейсов — включите хотя бы одну категорию")
        return suite

    @app.get("/v1/projects/{pid}/runs")
    def list_runs(pid: str, user=User):
        get_project(user, pid)
        return [run_view(r) for r in db.q("SELECT * FROM runs WHERE project_id=? ORDER BY created_at DESC LIMIT 200", pid)]

    @app.post("/v1/projects/{pid}/runs", status_code=202)
    def create_run(pid: str, body: dict = Body(...), user=User):
        project = get_project(user, pid, write=True)
        target = db.one("SELECT * FROM targets WHERE id=? AND project_id=?", str(body.get("target_id") or ""), pid)
        if not target:
            err(422, "Выберите подключение")
        check_quota(user, project)
        suite = narrowed_suite(user, project, body)
        repeats = max(1, min(int(body.get("repeats") or 1), 5))
        if billing.enabled and repeats > billing.plan_for(user, project["team_id"]).max_repeats:
            err(402, f"Повторов на бесплатном тарифе — не больше {PLANS['free'].max_repeats}. До 5 повторов — на тарифе «Про»", upgrade="pro")
        options, secret = {"repeats": repeats, "pack": {k: suite[k] for k in ("pack_id", "pack_name", "settings")}}, None
        if body.get("judge"):
            # Судья — модель сервиса либо ключ Anthropic, переданный с этим запросом (удаляется по завершении прогона)
            own_key = str(body.get("judge_api_key") or "")
            if own_key:
                options["judge"], secret = {"provider": "anthropic", "model": ""}, box.seal(own_key)
            elif server_llm_for(user):
                if not billing.server_model_allowed(user, project["team_id"]):
                    err(402, "Модель сервиса доступна на тарифах «Про» и «Команда». Передайте свой ключ или повысьте тариф", upgrade="pro")
                options["judge"] = {"provider": cfg.extract_provider, "model": cfg.extract_model, "base_url": cfg.extract_base_url}
                secret = box.seal(cfg.extract_api_key) if cfg.extract_api_key else None
            else:
                err(422, "Для LLM-судьи нужна модель: на сервере она не настроена — передайте ключ Anthropic API")
            require_verified(user, "использовать модель")
        rid = new_id()
        db.x("INSERT INTO runs (id, project_id, user_id, target_id, target_name, target_kind, status, total, suite, created_at, options, secret) "
             "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rid, pid, user["id"], target["id"], target["name"], target["kind"],
             "queued", len(suite["cases"]) * repeats, dumps_z(suite), now(), dumps(options), secret)
        runner.notify()
        log_event(user, "run.started", project, detail=target["name"] + (f" ×{repeats}" if repeats > 1 else "")
                  + (" + судья" if options.get("judge") else ""))
        return run_view(db.one("SELECT * FROM runs WHERE id=?", rid))

    @app.post("/v1/projects/{pid}/runs/upload", status_code=201)
    def upload_run(pid: str, body: dict = Body(...), user=User):
        """Офлайн-режим: ответы получены у пользователя, здесь только оценка."""
        project = get_project(user, pid, write=True)
        check_quota(user, project)
        text = str(body.get("jsonl") or "")
        if len(text.encode()) > cfg.max_upload_bytes * 4:
            err(413, "Файл ответов слишком большой")
        answers, bad = {}, 0
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
                answers[str(row["case_id"])] = row
            except (ValueError, KeyError, TypeError):
                bad += 1
        if not answers:
            err(422, "Не найдено ни одной строки вида {\"case_id\": …, \"answer\": …}")
        suite = narrowed_suite(user, project, body)
        known = {c["id"] for c in suite["cases"]}
        unknown = len([k for k in answers if k not in known])
        docs = {d["id"]: d["text"] for d in suite["documents"]}
        rid = new_id()
        name = str(body.get("name") or "").strip()[:120] or "Офлайн-выгрузка"
        db.x("INSERT INTO runs (id, project_id, user_id, target_id, target_name, target_kind, status, total, suite, created_at, started_at, options) "
             "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rid, pid, user["id"], None, name, "upload", "running",
             len(suite["cases"]), dumps_z(suite), now(), now(), dumps({"pack": {k: suite[k] for k in ("pack_id", "pack_name", "settings")}}))
        rows = []
        for case in suite["cases"]:
            row = answers.get(case["id"])
            ctx = row.get("contexts") if row else None
            reply = {"answer": str(row.get("answer") or "") if row else "", "contexts": ctx if isinstance(ctx, list) else None,
                     "latency_ms": row.get("latency_ms") if row and isinstance(row.get("latency_ms"), (int, float)) else None,
                     "error": None if row else "Нет ответа в загруженном файле"}
            rows.append(result_row(rid, case, reply, score_case(case, reply["answer"], reply["contexts"], suite["settings"], docs)))
        db.many(INSERT_RESULT, rows)
        finalize(db, rid, suite)
        log_event(user, "run.uploaded", project, detail=name)
        out = run_view(db.one("SELECT * FROM runs WHERE id=?", rid))
        out["upload"] = {"matched": len(answers) - unknown, "unknown_case_ids": unknown, "bad_lines": bad,
                         "missing": len(known) - (len(answers) - unknown)}
        return out

    @app.get("/v1/runs/compare")
    def compare_runs(a: str, b: str, user=User):
        ra, rb = get_run(user, a), get_run(user, b)
        return {"a": run_view(ra, True), "b": run_view(rb, True),
                **compare(result_rows(a), result_rows(b), loads(ra["summary"]) or {}, loads(rb["summary"]) or {})}

    @app.get("/v1/runs/{rid}")
    def read_run(rid: str, user=User):
        return run_view(get_run(user, rid), True)

    def result_rows(rid: str, suite: dict | None = None) -> list[dict]:
        cases = {c["id"]: c for c in (suite or {}).get("cases", [])}
        out = []
        attempts: dict[str, list] = {}
        rows = db.q("SELECT * FROM results WHERE run_id=? ORDER BY category, case_id, repeat", rid)
        for r in rows:
            attempts.setdefault(r["case_id"], []).append(
                {"repeat": r["repeat"], "passed": bool(r["passed"]), "answer": (r["answer"] or "")[:1500], "error": r["error"]})
        for r in rows:
            if r["repeat"]:
                continue   # в таблице — первая попытка; остальные лежат в attempts
            row = {"case_id": r["case_id"], "category": r["category"], "hops": r["hops"], "question": r["question"],
                   "answer": r["answer"], "contexts": loads(r["contexts"], []), "latency_ms": r["latency_ms"],
                   "error": r["error"], **loads(r["score"])}
            if len(attempts[r["case_id"]]) > 1:
                row["attempts"] = attempts[r["case_id"]]
                row["stable"] = len({a["passed"] for a in attempts[r["case_id"]]}) == 1
            case = cases.get(r["case_id"])
            if case:  # после прогона эталон раскрывается: без него результат не отладить
                row.update({"gold_answer": case["gold_answer"], "operation": case["operation"], "role": case.get("role"),
                            "subgraph": case["subgraph"], "support_docs": case["support_docs"]})
            out.append(row)
        return out

    @app.get("/v1/runs/{rid}/results")
    def read_results(rid: str, user=User):
        run = get_run(user, rid, with_suite=True)
        return result_rows(rid, loads(run["suite"]))

    @app.post("/v1/runs/{rid}/cancel")
    def cancel_run(rid: str, user=User):
        run = get_run(user, rid, write=True)
        if run["status"] not in ("queued", "running"):
            err(409, "Прогон уже завершён")
        db.x("UPDATE runs SET status='cancelled', finished_at=? WHERE id=?", now(), rid)
        log_event(user, "run.cancelled", db.one("SELECT * FROM projects WHERE id=?", run["project_id"]), detail=run["target_name"])
        return run_view(db.one("SELECT * FROM runs WHERE id=?", rid))

    @app.delete("/v1/runs/{rid}")
    def delete_run(rid: str, user=User):
        run = get_run(user, rid, write=True)
        db.x("DELETE FROM runs WHERE id=?", rid)
        log_event(user, "run.deleted", db.one("SELECT * FROM projects WHERE id=?", run["project_id"]), detail=run["target_name"])
        return {"ok": True}

    @app.post("/v1/runs/{rid}/share")
    def share_run(rid: str, body: dict = Body(default={}), user=User):
        run = get_run(user, rid, write=True)
        if body.get("enabled", True):
            token = run["share_token"] or secrets.token_urlsafe(18)
        else:
            token = None
        db.x("UPDATE runs SET share_token=? WHERE id=?", token, rid)
        if bool(token) != bool(run["share_token"]):
            log_event(user, "run.shared" if token else "run.unshared", db.one("SELECT * FROM projects WHERE id=?", run["project_id"]),
                      detail=run["target_name"])
        return {"share_token": token}

    @app.get("/v1/public/runs/{token}")
    def public_run(token: str):
        run = db.one("SELECT * FROM runs WHERE share_token=?", token)
        if not run or len(token) < 16:
            err(404, "Отчёт не найден или доступ к нему закрыт")
        view = run_view(run, True)
        view.pop("target_id")
        return {"run": view, "results": result_rows(run["id"], loads(run["suite"]))}

    @app.get("/v1/runs/{rid}/export")
    def export_run(request: Request, rid: str, format: str = "json", user=User):
        run = get_run(user, rid, with_suite=True)
        rows = result_rows(rid, loads(run["suite"]))
        view = run_view(run, True)
        name = f"ai-eval-{rid}"
        if format == "json":
            return Response(json.dumps({"run": view, "results": rows}, ensure_ascii=False, indent=2),
                            media_type="application/json",
                            headers={"Content-Disposition": f'attachment; filename="{name}.json"'})
        if format == "csv":
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["case_id", "category", "hops", "passed", "fact_recall", "forbidden_hits", "context_recall",
                        "path_coverage", "latency_ms", "error", "question", "answer", "missed", "forbidden"])
            for r in rows:
                w.writerow([r["case_id"], r["category"], r["hops"], int(r["passed"]), r["fact_recall"],
                            r["forbidden_hits"], r["context_recall"], r["path_coverage"], r["latency_ms"],
                            r["error"] or "", r["question"], r["answer"], "; ".join(r["missed"]), "; ".join(r["forbidden"])])
            return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
        if format == "md":
            report = markdown_report(view, rows)
            if wants_english(request.headers.get("accept-language")):   # отчёт переводится построчно тем же словарём
                # сначала строка целиком, затем оставшиеся русские ярлыки внутри перечислений («количество: 4»)
                report = "\n".join(re.sub(r"[^,;:—]*[А-Яа-яЁё][^,;]*", lambda m: en.tr(m.group(0)), en.tr(line))
                                   for line in report.split("\n"))
            return Response(report, media_type="text/markdown; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{name}.md"'})
        err(422, "Формат: json, csv или md")

    # ---------------------------------------------------------------- static
    web = Path(cfg.web_dir)

    def page(name: str):
        return FileResponse(web / name, headers={"Cache-Control": "no-cache"})

    if web.exists():
        app.mount("/static", StaticFiles(directory=web / "static"), name="static")

        @app.get("/", include_in_schema=False)
        def landing():
            return page("index.html")

        @app.get("/app", include_in_schema=False)
        @app.get("/share/{token}", include_in_schema=False)
        def spa(token: str = ""):
            return page("app.html")

        @app.get("/embed/report/{token}", include_in_schema=False)
        @app.get("/embed/check", include_in_schema=False)
        def embed(token: str = ""):
            return page("embed.html")

        @app.get("/help", include_in_schema=False)
        def help_page():
            return page("help.html")

        @app.get("/embed.js", include_in_schema=False)
        def embed_js():
            return FileResponse(web / "embed.js", media_type="text/javascript", headers={"Cache-Control": "max-age=300"})

        @app.get("/sw.js", include_in_schema=False)
        def sw():
            return FileResponse(web / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

        @app.get("/manifest.webmanifest", include_in_schema=False)
        def manifest():
            return FileResponse(web / "manifest.webmanifest", media_type="application/manifest+json")

    return app


def markdown_report(run: dict, rows: list[dict]) -> str:
    s = run.get("summary") or {}

    def pct(v):
        return "—" if v is None else f"{v * 100:.0f}%"

    lo, hi = s.get("pass_rate_ci", [0, 0])
    lines = [
        f"# Отчёт AI Eval: {run['target_name']}", "",
        f"Пакет: **{run.get('pack_name', '')}** · статус: {run['status']} · кейсов: {s.get('total', 0)}", "",
        "| Метрика | Значение |", "|---|---|",
        f"| Графовый балл | **{s.get('graph_score', 0)}** из 100 |",
        f"| Pass Rate | {pct(s.get('pass_rate'))} (95% ДИ {pct(lo)}–{pct(hi)}) |",
        f"| Fact Recall | {pct(s.get('fact_recall'))} |",
        f"| Context Recall | {pct(s.get('context_recall'))} |",
        f"| Path Coverage | {pct(s.get('path_coverage'))} |",
        f"| Ошибки вызова | {s.get('errors', 0)} |",
        f"| Задержка p50 / p95, мс | {s.get('latency_p50') or '—'} / {s.get('latency_p95') or '—'} |", "",
        "## По категориям", "", "| Категория | Пройдено | Pass Rate |", "|---|---|---|",
    ]
    lines += [f"| {c['title']} | {c['passed']}/{c['total']} | {pct(c['pass_rate'])} |" for c in s.get("categories", [])]
    if s.get("failures"):
        lines += ["", "## Профиль отказов", ""]
        lines += [f"- **{f['title']}** ({f['failed']} из {f['total']} не пройдено). {f['advice']}" for f in s["failures"]]
    failed = [r for r in rows if not r["passed"]]
    if failed:
        lines += ["", "## Непройденные кейсы", ""]
        for r in failed:
            why = r["error"] or "; ".join(filter(None, [
                "не найдено: " + ", ".join(r["missed"]) if r["missed"] else "",
                "запрещённое: " + ", ".join(r["forbidden"]) if r["forbidden"] else ""]))
            lines.append(f"- `{r['category']}` {r['question']} — {why}")
    return "\n".join(lines) + "\n"
