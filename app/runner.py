"""Исполнитель прогонов: забирает прогоны из очереди и опрашивает подключённый RAG."""
from __future__ import annotations

import json
import logging
import os
import socket
import threading
from concurrent.futures import ThreadPoolExecutor

from .connectors import ConnectorError, make_connector
from .db import DB, dumps, loads, now
from pydantic import BaseModel, Field

from .scoring import judge_summary, score_case, stability, summarize
from .security import SecretBox

log = logging.getLogger("aieval.runner")

INSERT_RESULT = ("INSERT INTO results (run_id, case_id, repeat, category, hops, question, answer, contexts, "
                 "latency_ms, error, score, passed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                 "ON CONFLICT (run_id, case_id, repeat) DO UPDATE SET category=excluded.category, hops=excluded.hops, "
                 "question=excluded.question, answer=excluded.answer, contexts=excluded.contexts, latency_ms=excluded.latency_ms, "
                 "error=excluded.error, score=excluded.score, passed=excluded.passed")
MAX_JUDGED = 300   # потолок обращений к судье за один прогон

JUDGE_SYSTEM = """Ты проверяешь ответ системы вопросов и ответов. Автоматическая сверка по ключевым фактам \
его не засчитала — возможно, только из-за другой формулировки. Реши, верен ли ответ по существу.

Ответ верен, если он сообщает то же, что эталон: все обязательные факты переданы (можно другими словами, \
синонимами, в другом порядке), и нет утверждений, противоречащих эталону или входящих в список запрещённых.
Ответ неверен, если хотя бы один обязательный факт отсутствует или заменён другим, если ответ уклончив \
(«недостаточно данных») или если он утверждает запрещённое.
Суди только по эталону, не по своим знаниям. Причину дай одной короткой фразой на языке вопроса."""


class Verdict(BaseModel):
    correct: bool = Field(description="true, если ответ по существу совпадает с эталоном")
    reason: str = Field(description="Одна короткая фраза: почему")


def judge_prompt(case: dict, answer: str) -> str:
    """Что видит судья: вопрос, эталон, обязательные и запрещённые факты, ответ системы."""
    return (f"Вопрос: {case['question']}\n\nЭталонный ответ: {case['gold_answer']}\n"
            f"Обязательные факты: {'; '.join(f['label'] for f in case['required']) or '—'}\n"
            f"Запрещённые утверждения: {'; '.join(f['label'] for f in case['forbidden']) or '—'}\n\n"
            f"Ответ системы:\n{answer[:6000]}")


def result_row(run_id: str, case: dict, reply: dict, score: dict, repeat: int = 0) -> tuple:
    return (run_id, case["id"], repeat, case["category"], case["hops"], case["question"],
            (reply.get("answer") or "")[:20000], dumps((reply.get("contexts") or [])[:30]),
            reply.get("latency_ms"), reply.get("error"), dumps(score), 1 if score["passed"] else 0)


def finalize(db: DB, run_id: str, suite: dict, status: str = "done", error: str | None = None) -> dict:
    """Сводка считается по сохранённым результатам — её можно пересчитать в любой момент."""
    rows = db.q("SELECT * FROM results WHERE run_id=?", run_id)
    flat = [{"case_id": r["case_id"], "category": r["category"], "hops": r["hops"],
             "latency_ms": r["latency_ms"], "error": r["error"], **loads(r["score"])} for r in rows]
    summary = summarize(flat, suite["settings"])
    stab = stability(flat)
    if stab["repeats"] > 1:
        summary["stability"] = stab
    judged = judge_summary(flat)
    if judged:
        summary["judge"] = judged
    db.x("UPDATE runs SET status=?, error=?, summary=?, done=?, finished_at=? WHERE id=?",
         status, error, dumps(summary), len(rows), now(), run_id)
    return summary


class Runner:
    def __init__(self, db: DB, box: SecretBox, allow_private: bool, max_bytes: int, workers: int = 2, timeout: int = 3600,
                 judge_factory=None):
        self.db, self.box, self.timeout = db, box, timeout
        self.judge_factory = judge_factory   # (параметры судьи, ключ) → модель; None — судья недоступен
        self.allow_private, self.max_bytes = allow_private, max_bytes
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._claim = threading.Lock()
        self._threads = [threading.Thread(target=self._loop, name=f"runner-{i}", daemon=True)
                         for i in range(max(1, workers))]

    def start(self):
        # Прогоны, прерванные перезапуском, возвращаются в очередь. Только что начатые не трогаем:
        # их мог взять соседний процесс, стартовавший секундой раньше.
        self.db.x("UPDATE runs SET status='queued', done=0 WHERE status='running' AND COALESCE(started_at, 0) < ?", now() - 30)
        for t in self._threads:
            t.start()

    def stop(self, timeout: float = 15.0):
        """Останавливает исполнителей и ждёт их, чтобы база закрылась после последней записи.
        Прерванный прогон возвращается в очередь и будет выполнен заново после запуска."""
        self._stop.set()
        self._wake.set()
        deadline = now() + timeout
        for t in self._threads:
            if t.is_alive():
                t.join(max(0.0, deadline - now()))

    def notify(self):
        self._wake.set()

    def _loop(self):
        while not self._stop.is_set():
            run_id = self._take()
            if run_id is None:
                self._wake.wait(2.0)
                self._wake.clear()
                continue
            began = now()
            try:
                log.info(json.dumps({"event": "run.started", "run": run_id, "worker": f"{socket.gethostname()}/{os.getpid()}"}))
                self.execute(run_id)
                row = self.db.one("SELECT status FROM runs WHERE id=?", run_id)
                log.info(json.dumps({"event": "run.finished", "run": run_id, "status": row["status"] if row else "deleted",
                                     "seconds": round(now() - began, 1)}))
            except Exception as ex:  # noqa: BLE001 — прогон не должен ронять исполнителя
                if self._stop.is_set():
                    # сервис останавливается и база уже закрыта: прогон останется «running»
                    # и вернётся в очередь при следующем запуске
                    log.warning("run %s interrupted by shutdown", run_id)
                    return
                log.exception("run %s failed", run_id)
                self.db.x("UPDATE runs SET status='failed', error=?, finished_at=? WHERE id=?",
                          f"Внутренняя ошибка: {type(ex).__name__}", now(), run_id)

    def _take(self) -> str | None:
        # Один UPDATE … RETURNING: прогон не достанется двум исполнителям, даже в разных процессах
        rows = self.db.returning(
            "UPDATE runs SET status='running', started_at=? WHERE id=(SELECT id FROM runs WHERE status='queued' "
            "ORDER BY created_at LIMIT 1) AND status='queued' RETURNING id", now())
        return rows[0]["id"] if rows else None

    def _cancelled(self, run_id: str) -> bool:
        row = self.db.one("SELECT status FROM runs WHERE id=?", run_id)
        return row is None or row["status"] == "cancelled"

    def execute(self, run_id: str) -> None:
        run = self.db.one("SELECT * FROM runs WHERE id=?", run_id)
        suite = loads(run["suite"])
        cfg = {}
        if run["target_id"]:
            target = self.db.one("SELECT config FROM targets WHERE id=?", run["target_id"])
            cfg = loads(target["config"], {}) if target else {}
        try:
            conn = make_connector(run["target_kind"], cfg, suite, self.box, self.allow_private, self.max_bytes)
        except (ConnectorError, ValueError) as ex:
            self.db.x("UPDATE runs SET status='failed', error=?, finished_at=? WHERE id=?", str(ex), now(), run_id)
            return
        docs = {d["id"]: d["text"] for d in suite["documents"]}
        cases = suite["cases"]
        options = loads(run["options"], {}) if "options" in run.keys() else {}
        repeats = max(1, min(int(options.get("repeats") or 1), 5))
        work = [(rep, case) for rep in range(repeats) for case in cases]
        done, started, timed_out, interrupted = 0, now(), False, False
        try:
            with ThreadPoolExecutor(max_workers=conn.concurrency) as pool:
                for (rep, case), reply in zip(work, pool.map(conn.ask, [c for _, c in work])):
                    score = score_case(case, reply.get("answer") or "", reply.get("contexts"),
                                       suite["settings"], docs)
                    self.db.x(INSERT_RESULT, *result_row(run_id, case, reply, score, rep))
                    done += 1
                    self.db.x("UPDATE runs SET done=? WHERE id=? AND status='running'", done, run_id)
                    timed_out = now() - started > self.timeout
                    interrupted = self._stop.is_set()
                    if timed_out or interrupted or (done % 5 == 0 and self._cancelled(run_id)):
                        pool.shutdown(wait=False, cancel_futures=True)
                        break
        finally:
            conn.close()
        if interrupted:   # остановка сервиса: прогон начнётся заново после запуска
            self.db.x("UPDATE runs SET status='queued', done=0 WHERE id=? AND status='running'", run_id)
            return
        if self._cancelled(run_id):
            if self.db.one("SELECT id FROM runs WHERE id=?", run_id):
                finalize(self.db, run_id, suite, status="cancelled")
            return
        if timed_out:
            finalize(self.db, run_id, suite, status="failed",
                     error=f"Прогон остановлен: превышено время выполнения ({self.timeout // 60} мин). Оценено {done} из {len(work)} кейсов.")
            return
        if options.get("judge"):
            self.judge(run, options, {c["id"]: c for c in cases})
        self.db.x("UPDATE runs SET secret=NULL WHERE id=?", run_id)
        errors = self.db.one("SELECT COUNT(*) c FROM results WHERE run_id=? AND error IS NOT NULL", run_id)["c"]
        if cases and errors == len(work):
            first = self.db.one("SELECT error FROM results WHERE run_id=? LIMIT 1", run_id)["error"]
            finalize(self.db, run_id, suite, status="failed",
                     error=f"RAG не ответил ни на один вопрос. Первая ошибка: {first}")
        else:
            finalize(self.db, run_id, suite)

    def judge(self, run, options: dict, cases: dict) -> None:
        """Перепроверка непройденных ответов моделью. Итог сверки не меняется — вердикт хранится рядом."""
        if self.judge_factory is None:
            return
        try:
            llm = self.judge_factory(options["judge"], self.box.open(run["secret"]) if run["secret"] else "")
        except Exception as ex:  # noqa: BLE001 — нет судьи — прогон всё равно завершается
            self.db.x("UPDATE runs SET error=? WHERE id=?", f"LLM-судья недоступен: {ex}", run["id"])
            return
        rows = self.db.q("SELECT * FROM results WHERE run_id=? AND passed=0 AND error IS NULL AND answer<>'' LIMIT ?",
                         run["id"], MAX_JUDGED)
        try:
            for r in rows:
                case = cases.get(r["case_id"])
                if not case:
                    continue
                try:
                    verdict: Verdict = llm.complete(JUDGE_SYSTEM, judge_prompt(case, r["answer"] or ""), Verdict)
                except Exception as ex:  # noqa: BLE001 — один сбой судьи не останавливает остальные
                    self.db.x("UPDATE runs SET error=? WHERE id=?", f"LLM-судья: {ex}", run["id"])
                    break
                score = loads(r["score"])
                score["judge"] = {"passed": bool(verdict.correct), "reason": verdict.reason[:300]}
                self.db.x("UPDATE results SET score=? WHERE run_id=? AND case_id=? AND repeat=?",
                          dumps(score), r["run_id"], r["case_id"], r["repeat"])
                if self._cancelled(run["id"]):
                    break
        finally:
            llm.close()
