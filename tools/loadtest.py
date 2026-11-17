#!/usr/bin/env python3
"""Нагрузочный сценарий AI Eval: N пользователей одновременно проходят полный путь.

Каждый виртуальный пользователь: регистрация → проект → демо-подключение → K прогонов
(с опросом статуса) → чтение результатов. Только стандартная библиотека.

    RATE_LIMIT_SCALE=1000 uvicorn app.main:app --port 8080      # на тестовом стенде, не в бою
    python tools/loadtest.py --url http://localhost:8080 --users 50 --runs 3

Длительный прогон против RAG с настоящими задержками (сервис запускается с ALLOW_PRIVATE_TARGETS=true):

    python tools/mock_rag.py --port 9100 &
    python tools/loadtest.py --users 40 --duration 900 --rag-url http://127.0.0.1:9100/ask --report-every 60
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import random
import statistics
import threading
import time
import urllib.error
import urllib.request
import uuid


class User:
    def __init__(self, base: str, stats: list, errors: list):
        self.base, self.stats, self.errors = base, stats, errors
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
                                                  urllib.request.ProxyHandler({}))

    def call(self, path: str, body: dict | None = None):
        req = urllib.request.Request(self.base + "/v1" + path, method="POST" if body is not None else "GET",
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        t = time.perf_counter()
        try:
            with self.opener.open(req, timeout=60) as resp:
                data = json.load(resp)
        except urllib.error.HTTPError as ex:
            self.errors.append(f"{ex.code} {path.split('/')[1]}")
            raise
        finally:
            self.stats.append((time.perf_counter() - t) * 1000)
        return data

    def journey(self, pack: str, runs: int, done: list, rag_url: str = "", deadline: float = 0.0,
                target: dict | None = None, judge_share: float = 0.0, outcomes: list | None = None):
        """target — подключение целиком (как в POST /projects/{id}/targets); judge_share — доля прогонов с LLM-судьёй."""
        try:
            self.call("/auth/register", {"email": f"load-{uuid.uuid4().hex[:12]}@example.com", "password": "load-test-password"})
            pid = self.call("/projects", {"pack_id": pack})["id"]
            if target is None:
                target = {"kind": "http", "config": {"url": rag_url, "body": '{"question": "{{question}}"}', "answer_path": "answer",
                                                     "contexts_path": "contexts", "concurrency": 4, "timeout": 10}} if rag_url \
                    else {"kind": "demo_naive"}
            tid = self.call(f"/projects/{pid}/targets", target)["id"]
        except Exception as ex:  # noqa: BLE001
            self.errors.append(type(ex).__name__)
            return
        n = 0
        while (time.time() < deadline) if deadline else (n < runs):
            n += 1
            try:
                started = time.perf_counter()
                judged = judge_share > 0 and random.random() < judge_share
                run = self.call(f"/projects/{pid}/runs", {"target_id": tid, **({"judge": True} if judged else {})})
                while run["status"] in ("queued", "running"):
                    time.sleep(0.3)
                    run = self.call(f"/runs/{run['id']}")
                if run["status"] != "done":
                    self.errors.append("run " + run["status"])
                self.call(f"/runs/{run['id']}/results")
                done.append(time.perf_counter() - started)
                if outcomes is not None:
                    outcomes.append({"status": run["status"], "judge": judged, "error": run.get("error")})
            except Exception as ex:  # noqa: BLE001 — в длительном прогоне сбой одного прогона не выводит пользователя из игры
                if not isinstance(ex, urllib.error.HTTPError):
                    self.errors.append(type(ex).__name__)
                if not deadline:
                    return
                time.sleep(5)


def pct(values: list[float], q: float) -> float:
    return sorted(values)[min(len(values) - 1, int(q * len(values)))] if values else 0.0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default="http://localhost:8080")
    p.add_argument("--users", type=int, default=20)
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--pack", default="industrial")
    p.add_argument("--rag-url", default="", help="адрес RAG для HTTP-подключения; по умолчанию встроенный демо-RAG")
    p.add_argument("--duration", type=int, default=0, help="длительность в секундах; пользователи гоняют прогоны по кругу")
    p.add_argument("--report-every", type=int, default=0, help="печатать промежуточные показатели каждые N секунд")
    a = p.parse_args()
    stats, errors, done = [], [], []
    deadline = time.time() + a.duration if a.duration else 0.0
    threads = [threading.Thread(target=User(a.url.rstrip("/"), stats, errors).journey, args=(a.pack, a.runs, done, a.rag_url, deadline))
               for _ in range(a.users)]
    began = time.perf_counter()
    for t in threads:
        t.start()
    seen_req, seen_done = 0, 0
    while any(t.is_alive() for t in threads):
        time.sleep(a.report_every or 1)
        if a.report_every:
            window, seen_req = stats[seen_req:], len(stats)
            runs_now, seen_done = len(done) - seen_done, len(done)
            print(f"[{time.perf_counter() - began:6.0f}s] req {len(window):6d}  p95 {pct(window, 0.95):6.0f} ms  "
                  f"runs {runs_now:4d}  total runs {len(done):5d}  errors {len(errors)}", flush=True)
    for t in threads:
        t.join()
    wall = time.perf_counter() - began
    print(f"users {a.users}, runs per user {a.runs}, pack {a.pack}")
    print(f"wall time            {wall:7.1f} s")
    print(f"requests             {len(stats):7d}   ({len(stats) / wall:.0f} req/s)")
    print(f"request latency ms   p50 {statistics.median(stats):.0f}   p95 {pct(stats, 0.95):.0f}   p99 {pct(stats, 0.99):.0f}   max {max(stats):.0f}")
    print(f"runs completed       {len(done):7d}   ({len(done) / wall * 60:.0f} runs/min)")
    if done:
        print(f"run turnaround s     p50 {statistics.median(done):.1f}   p95 {pct(done, 0.95):.1f}   max {max(done):.1f}")
    print(f"errors               {len(errors):7d}   {dict((e, errors.count(e)) for e in set(errors)) if errors else ''}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
