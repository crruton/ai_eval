#!/usr/bin/env python3
"""Нагрузочный сценарий AI Eval: N пользователей одновременно проходят полный путь.

Каждый виртуальный пользователь: регистрация → проект → демо-подключение → K прогонов
(с опросом статуса) → чтение результатов. Только стандартная библиотека.

    RATE_LIMIT_SCALE=1000 uvicorn app.main:app --port 8080      # на тестовом стенде, не в бою
    python tools/loadtest.py --url http://localhost:8080 --users 50 --runs 3
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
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

    def journey(self, pack: str, runs: int, done: list):
        try:
            self.call("/auth/register", {"email": f"load-{uuid.uuid4().hex[:12]}@example.com", "password": "load-test-password"})
            pid = self.call("/projects", {"pack_id": pack})["id"]
            tid = self.call(f"/projects/{pid}/targets", {"kind": "demo_naive"})["id"]
            for _ in range(runs):
                started = time.perf_counter()
                run = self.call(f"/projects/{pid}/runs", {"target_id": tid})
                while run["status"] in ("queued", "running"):
                    time.sleep(0.3)
                    run = self.call(f"/runs/{run['id']}")
                if run["status"] != "done":
                    self.errors.append("run " + run["status"])
                self.call(f"/runs/{run['id']}/results")
                done.append(time.perf_counter() - started)
        except Exception as ex:  # noqa: BLE001
            self.errors.append(type(ex).__name__)


def pct(values: list[float], q: float) -> float:
    return sorted(values)[min(len(values) - 1, int(q * len(values)))] if values else 0.0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default="http://localhost:8080")
    p.add_argument("--users", type=int, default=20)
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--pack", default="industrial")
    a = p.parse_args()
    stats, errors, done = [], [], []
    threads = [threading.Thread(target=User(a.url.rstrip("/"), stats, errors).journey, args=(a.pack, a.runs, done)) for _ in range(a.users)]
    began = time.perf_counter()
    for t in threads:
        t.start()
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
