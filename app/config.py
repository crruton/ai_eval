"""Настройки сервиса из переменных окружения."""
from __future__ import annotations

import os
import sys
from pathlib import Path

# В собранном exe ресурсы (пакеты, фронтенд) распакованы PyInstaller во временный каталог
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def _bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


class Settings:
    def __init__(self):
        env = os.environ.get
        self.data_dir = Path(env("DATA_DIR", ROOT / "data"))
        self.db_path = Path(env("DB_PATH", self.data_dir / "aieval.db"))
        # PostgreSQL вместо файла SQLite: postgresql://user:password@host:5432/dbname — нужен для нескольких серверов
        self.database_url = env("DATABASE_URL", "")
        self.db_pool_size = int(env("DB_POOL_SIZE", "10"))
        self.packs_dir = Path(env("PACKS_DIR", ROOT / "packs"))
        self.web_dir = Path(env("WEB_DIR", ROOT / "web"))
        # Ключ шифрования секретов подключений. В продакшене обязателен.
        self.secret_key = env("SECRET_KEY", "")
        self.secure_cookie = _bool("SECURE_COOKIE", False)
        self.allow_registration = _bool("ALLOW_REGISTRATION", True)
        self.allow_guests = _bool("ALLOW_GUESTS", True)
        # Разрешить RAG во внутренней сети (self-hosted). В публичном сервисе — false.
        self.allow_private_targets = _bool("ALLOW_PRIVATE_TARGETS", False)
        self.session_days = int(env("SESSION_DAYS", "30"))
        self.guest_runs_per_day = int(env("GUEST_RUNS_PER_DAY", "10"))
        self.user_runs_per_day = int(env("USER_RUNS_PER_DAY", "200"))
        # Общий дневной лимит прогонов по проектам команды: иначе добавление участников умножало бы лимит
        self.team_runs_per_day = int(env("TEAM_RUNS_PER_DAY", "1000"))
        self.guest_projects = int(env("GUEST_PROJECTS", "3"))
        self.user_projects = int(env("USER_PROJECTS", "50"))
        self.max_upload_bytes = int(env("MAX_UPLOAD_BYTES", str(2 * 1024 * 1024)))
        self.max_response_bytes = int(env("MAX_RESPONSE_BYTES", str(512 * 1024)))
        self.run_workers = int(env("RUN_WORKERS", "2"))
        self.public_url = env("PUBLIC_URL", "").rstrip("/")
        self.env = env("ENV", "development").lower()            # production включает строгие проверки
        self.trust_proxy = _bool("TRUST_PROXY", False)          # брать IP клиента из X-Forwarded-For
        # Множитель всех ограничений частоты: поднимайте за общим NAT или для нагрузочного теста
        self.rate_limit_scale = float(env("RATE_LIMIT_SCALE", "1"))
        # Журнал запросов: all — все запросы к API, errors — только ответы с ошибкой (4xx/5xx), off — выключен
        self.access_log = env("ACCESS_LOG", "all").lower()
        # Через сколько дней прогоны удаляются вместе с результатами; 0 — хранить всегда
        self.run_retention_days = int(env("RUN_RETENTION_DAYS", "0"))
        self.max_body_bytes = int(env("MAX_BODY_BYTES", str(12 * 1024 * 1024)))
        self.metrics_token = env("METRICS_TOKEN", "")
        self.run_timeout = int(env("RUN_TIMEOUT_SECONDS", "3600"))
        self.guest_ttl_days = int(env("GUEST_TTL_DAYS", "14"))
        self.terms_url = env("TERMS_URL", "")
        self.privacy_url = env("PRIVACY_URL", "")
        self.contact_email = env("CONTACT_EMAIL", "")
        # Почта: подтверждение адреса и сброс пароля. Без SMTP письма не отправляются.
        self.smtp_host = env("SMTP_HOST", "")
        self.smtp_port = int(env("SMTP_PORT", "587"))
        self.smtp_user = env("SMTP_USER", "")
        self.smtp_password = env("SMTP_PASSWORD", "")
        self.smtp_from = env("SMTP_FROM", "")
        self.smtp_tls = env("SMTP_TLS", "starttls").lower()     # starttls | ssl | none
        self.require_verified_email = _bool("REQUIRE_VERIFIED_EMAIL", False)
        # Модель для извлечения графа из документов. Если не задана, пользователь даёт свой ключ.
        self.extract_provider = env("EXTRACT_PROVIDER", "anthropic" if env("ANTHROPIC_API_KEY") else "")
        self.extract_api_key = env("EXTRACT_API_KEY", "") or env("ANTHROPIC_API_KEY", "")
        self.extract_model = env("EXTRACT_MODEL", "")
        self.extract_base_url = env("EXTRACT_BASE_URL", "")
        self.max_extract_chars = int(env("MAX_EXTRACT_CHARS", "400000"))
        self.user_extractions_per_day = int(env("USER_EXTRACTIONS_PER_DAY", "20"))
        self.guest_extractions_per_day = int(env("GUEST_EXTRACTIONS_PER_DAY", "3"))
        self.allow_guest_server_llm = _bool("ALLOW_GUEST_SERVER_LLM", False)

        # Тарифы и оплата (ЮKassa). Выключено — лимиты из настроек выше, все возможности доступны.
        self.billing_enabled = _bool("BILLING_ENABLED", False)
        self.billing_provider = env("BILLING_PROVIDER", "yookassa" if env("YOOKASSA_SHOP_ID") else "stub").lower()
        self.yookassa_shop_id = env("YOOKASSA_SHOP_ID", "")
        self.yookassa_secret_key = env("YOOKASSA_SECRET_KEY", "")
        self.yookassa_api_url = env("YOOKASSA_API_URL", "https://api.yookassa.ru/v3")
        self.yookassa_receipts = _bool("YOOKASSA_RECEIPTS", False)        # чеки по 54-ФЗ через ЮKassa
        self.yookassa_vat_code = int(env("YOOKASSA_VAT_CODE", "1"))       # 1 — без НДС
        self.offer_url = env("OFFER_URL", "")                              # публичная оферта
        self.sales_email = env("SALES_EMAIL", "") or env("CONTACT_EMAIL", "")

    def production_problems(self) -> list[str]:
        """Что мешает считать конфигурацию боевой. Пустой список — можно запускать."""
        if self.env != "production":
            return []
        problems = []
        if len(self.secret_key) < 32:
            problems.append("SECRET_KEY: задайте случайную строку не короче 32 символов")
        if not self.public_url.startswith("https://"):
            problems.append("PUBLIC_URL: нужен внешний адрес сервиса, начинающийся с https://")
        if not self.secure_cookie:
            problems.append("SECURE_COOKIE: должно быть true (cookie сессии только по HTTPS)")
        if self.allow_private_targets:
            problems.append("ALLOW_PRIVATE_TARGETS: в публичном сервисе должно быть false (защита от SSRF)")
        if self.billing_enabled:
            if self.billing_provider != "yookassa":
                problems.append("BILLING_PROVIDER: тестовая оплата (stub) в продакшене запрещена — задайте YOOKASSA_SHOP_ID")
            elif not (self.yookassa_shop_id and self.yookassa_secret_key):
                problems.append("YOOKASSA_SHOP_ID и YOOKASSA_SECRET_KEY: нужны для приёма оплаты")
            if not self.offer_url:
                problems.append("OFFER_URL: для приёма оплаты нужна публичная оферта")
        return problems


settings = Settings()
