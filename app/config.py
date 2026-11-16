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
        self.guest_projects = int(env("GUEST_PROJECTS", "3"))
        self.user_projects = int(env("USER_PROJECTS", "50"))
        self.max_upload_bytes = int(env("MAX_UPLOAD_BYTES", str(2 * 1024 * 1024)))
        self.max_response_bytes = int(env("MAX_RESPONSE_BYTES", str(512 * 1024)))
        self.run_workers = int(env("RUN_WORKERS", "2"))
        self.public_url = env("PUBLIC_URL", "").rstrip("/")


settings = Settings()
