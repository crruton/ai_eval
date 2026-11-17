"""Фоновые задачи извлечения графа и регулярная уборка."""
from __future__ import annotations

import base64
import io
import logging
import re
import threading
import zipfile

import yaml

from .db import DB, dumps, loads, now
from .extract import build_pack
from .llm import LLMConfig, LLMError, make_llm
from .packs import PackError
from .security import SecretBox

log = logging.getLogger("aieval.jobs")


def file_text(name: str, data_b64: str) -> str:
    """Текст из загруженного файла: PDF, DOCX или обычный текст."""
    raw = base64.b64decode(data_b64, validate=False)
    lower = name.lower()
    if lower.endswith(".pdf") or raw[:5] == b"%PDF-":
        from pypdf import PdfReader
        return "\n\n".join((page.extract_text() or "") for page in PdfReader(io.BytesIO(raw)).pages)
    if lower.endswith(".docx"):
        xml = zipfile.ZipFile(io.BytesIO(raw)).read("word/document.xml").decode("utf-8", "replace")
        xml = re.sub(r"</w:p>", "\n\n", xml)
        return re.sub(r"<[^>]+>", "", xml).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
    for enc in ("utf-8", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


class Extractor:
    def __init__(self, db: DB, box: SecretBox, allow_private: bool, llm_factory=make_llm):
        self.db, self.box, self.allow_private, self.llm_factory = db, box, allow_private, llm_factory
        self._wake, self._stop = threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._loop, name="extractor", daemon=True)

    def start(self):
        self.db.x("UPDATE extractions SET status='queued', done=0 WHERE status='running' AND created_at < ?", now() - 30)
        self._thread.start()

    def stop(self, timeout: float = 5.0):
        self._stop.set()
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(timeout)   # запрос к модели может идти дольше — задача вернётся в очередь при запуске

    def notify(self):
        self._wake.set()

    def _loop(self):
        while not self._stop.is_set():
            rows = self.db.returning(
                "UPDATE extractions SET status='running' WHERE id=(SELECT id FROM extractions WHERE status='queued' "
                "ORDER BY created_at LIMIT 1) AND status='queued' RETURNING id")
            if not rows:
                self._wake.wait(2.0)
                self._wake.clear()
                continue
            self.execute(rows[0]["id"])

    def execute(self, job_id: str) -> None:
        job = self.db.one("SELECT * FROM extractions WHERE id=?", job_id)
        params = loads(job["params"], {})
        llm = None

        def fail(message: str):
            if self._stop.is_set():
                return   # остановка сервиса: задача останется «running» и вернётся в очередь при запуске
            self.db.x("UPDATE extractions SET status='failed', error=?, secret=NULL, finished_at=? WHERE id=?", message, now(), job_id)

        try:
            if params.get("mode") == "llm":
                cfg = LLMConfig(params["provider"], params.get("model", ""), base_url=params.get("base_url", ""),
                                api_key=self.box.open(job["secret"]) if job["secret"] else "")
                llm = self.llm_factory(cfg, self.allow_private)
            raw, stats = build_pack(
                job["name"], loads(job["input"], []), llm=llm, pack_id=params.get("pack_id"),
                progress=lambda done, total: self.db.x("UPDATE extractions SET done=?, total=? WHERE id=?", done, total, job_id))
            source = yaml.safe_dump(raw, allow_unicode=True, sort_keys=False, width=1000)
            # исходные документы и ключ после завершения не хранятся: они уже в пакете либо больше не нужны
            self.db.x("UPDATE extractions SET status='done', result=?, stats=?, input='[]', secret=NULL, finished_at=? WHERE id=?",
                      source, dumps(stats), now(), job_id)
        except PackError as ex:
            fail(ex.errors[0])
        except LLMError as ex:
            fail(str(ex))
        except Exception as ex:  # noqa: BLE001 — задача не должна ронять поток
            log.exception("extraction %s failed", job_id)
            fail(f"Внутренняя ошибка: {type(ex).__name__}")
        finally:
            if llm is not None:
                llm.close()


class Janitor:
    """Раз в час убирает то, что не должно копиться: истёкшие сессии и токены, брошенные гостевые аккаунты."""

    def __init__(self, db: DB, guest_ttl_days: int, run_timeout: int = 3600, run_retention_days: int = 0, hooks=None):
        self.db, self.guest_ttl, self.run_timeout = db, guest_ttl_days * 86400, run_timeout
        self.hooks = hooks or {}   # имя → функция без аргументов, возвращает число; выполняется при каждой уборке
        self.run_retention = run_retention_days * 86400
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="janitor", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(5)

    def sweep(self) -> dict:
        t = now()
        out = {
            "sessions": self.db.x("DELETE FROM sessions WHERE expires_at<?", t),
            "email_tokens": self.db.x("DELETE FROM email_tokens WHERE expires_at<?", t),
            # гость считается брошенным, если давно не заходил; его проекты и прогоны удаляются каскадом
            "guests": self.db.x("DELETE FROM users WHERE is_guest=1 AND COALESCE(last_seen_at, created_at)<?", t - self.guest_ttl),
            "extractions": self.db.x("DELETE FROM extractions WHERE finished_at IS NOT NULL AND finished_at<?", t - 30 * 86400),
            # срок хранения прогонов задаёт оператор; незавершённые и опубликованные по ссылке не трогаем
            "old_runs": self.db.x("DELETE FROM runs WHERE ? > 0 AND created_at < ? AND status IN ('done','failed','cancelled') "
                                  "AND share_token IS NULL", self.run_retention, t - self.run_retention) if self.run_retention else 0,
            "events": self.db.x("DELETE FROM events WHERE at<?", t - 365 * 86400),   # журнал действий хранится год
            "rate_events": self.db.x("DELETE FROM rate_events WHERE at<?", t - 86400),  # окна лимитов — не длиннее суток
        }
        self.db.x("DELETE FROM teams WHERE id NOT IN (SELECT team_id FROM team_members)")
        self.db.x("UPDATE projects SET team_id=NULL WHERE team_id IS NOT NULL AND team_id NOT IN (SELECT id FROM teams)")
        # прогон, зависший дольше допустимого (процесс убит посреди работы), возвращается в очередь
        out["stuck_runs"] = self.db.x("UPDATE runs SET status='queued', done=0 WHERE status='running' AND COALESCE(started_at, 0) < ?",
                                      t - self.run_timeout - 120)
        for name, hook in self.hooks.items():
            out[name] = hook()
        return out

    def _loop(self):
        while not self._stop.wait(3600):
            try:
                self.sweep()
            except Exception:  # noqa: BLE001
                log.exception("janitor sweep failed")
