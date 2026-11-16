"""Исполнитель прогонов: забирает прогоны из очереди и опрашивает подключённый RAG."""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from .connectors import ConnectorError, make_connector
from .db import DB, dumps, loads, now
from .scoring import score_case, summarize
from .security import SecretBox

log = logging.getLogger("aieval.runner")

INSERT_RESULT = ("INSERT OR REPLACE INTO results (run_id, case_id, category, hops, question, answer, contexts, "
                 "latency_ms, error, score, passed) VALUES (?,?,?,?,?,?,?,?,?,?,?)")


def result_row(run_id: str, case: dict, reply: dict, score: dict) -> tuple:
    return (run_id, case["id"], case["category"], case["hops"], case["question"],
            (reply.get("answer") or "")[:20000], dumps((reply.get("contexts") or [])[:30]),
            reply.get("latency_ms"), reply.get("error"), dumps(score), 1 if score["passed"] else 0)


def finalize(db: DB, run_id: str, suite: dict, status: str = "done", error: str | None = None) -> dict:
    """Сводка считается по сохранённым результатам — её можно пересчитать в любой момент."""
    rows = db.q("SELECT * FROM results WHERE run_id=?", run_id)
    flat = [{"case_id": r["case_id"], "category": r["category"], "hops": r["hops"],
             "latency_ms": r["latency_ms"], "error": r["error"], **loads(r["score"])} for r in rows]
    summary = summarize(flat, suite["settings"])
    db.x("UPDATE runs SET status=?, error=?, summary=?, done=?, finished_at=? WHERE id=?",
         status, error, dumps(summary), len(rows), now(), run_id)
    return summary


class Runner:
    def __init__(self, db: DB, box: SecretBox, allow_private: bool, max_bytes: int, workers: int = 2, timeout: int = 3600):
        self.db, self.box, self.timeout = db, box, timeout
        self.allow_private, self.max_bytes = allow_private, max_bytes
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._claim = threading.Lock()
        self._threads = [threading.Thread(target=self._loop, name=f"runner-{i}", daemon=True)
                         for i in range(max(1, workers))]

    def start(self):
        # Прогоны, прерванные перезапуском, возвращаются в очередь
        self.db.x("UPDATE runs SET status='queued', done=0 WHERE status='running'")
        for t in self._threads:
            t.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def notify(self):
        self._wake.set()

    def _loop(self):
        while not self._stop.is_set():
            run_id = self._take()
            if run_id is None:
                self._wake.wait(2.0)
                self._wake.clear()
                continue
            try:
                self.execute(run_id)
            except Exception as ex:  # noqa: BLE001 — прогон не должен ронять исполнителя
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
        done, started, timed_out = 0, now(), False
        try:
            with ThreadPoolExecutor(max_workers=conn.concurrency) as pool:
                for case, reply in zip(cases, pool.map(conn.ask, cases)):
                    score = score_case(case, reply.get("answer") or "", reply.get("contexts"),
                                       suite["settings"], docs)
                    self.db.x(INSERT_RESULT, *result_row(run_id, case, reply, score))
                    done += 1
                    self.db.x("UPDATE runs SET done=? WHERE id=? AND status='running'", done, run_id)
                    timed_out = now() - started > self.timeout
                    if timed_out or (done % 5 == 0 and self._cancelled(run_id)):
                        pool.shutdown(wait=False, cancel_futures=True)
                        break
        finally:
            conn.close()
        if self._cancelled(run_id):
            if self.db.one("SELECT id FROM runs WHERE id=?", run_id):
                finalize(self.db, run_id, suite, status="cancelled")
            return
        if timed_out:
            finalize(self.db, run_id, suite, status="failed",
                     error=f"Прогон остановлен: превышено время выполнения ({self.timeout // 60} мин). Оценено {done} из {len(cases)} кейсов.")
            return
        errors = self.db.one("SELECT COUNT(*) c FROM results WHERE run_id=? AND error IS NOT NULL", run_id)["c"]
        if cases and errors == len(cases):
            first = self.db.one("SELECT error FROM results WHERE run_id=? LIMIT 1", run_id)["error"]
            finalize(self.db, run_id, suite, status="failed",
                     error=f"RAG не ответил ни на один вопрос. Первая ошибка: {first}")
        else:
            finalize(self.db, run_id, suite)
