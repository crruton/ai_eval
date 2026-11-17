#!/usr/bin/env python3
"""Многочасовой нагрузочный прогон (N-14): пользователи гоняют прогоны по кругу, раз в минуту — замер.

Что делает:
  * N виртуальных пользователей непрерывно запускают прогоны против подключения (настоящий RAG или имитация);
  * часть прогонов — с LLM-судьёй (модель сервиса), раз в несколько минут — извлечение графа из документа;
  * каждую минуту пишет строку в timeseries.csv: запросы, задержки, ошибки, прогоны, судья, извлечения,
    очередь, память процессов сервиса, размер базы;
  * в конце — report.md с проверкой критериев приёмки (см. CRITERIA) и кодом выхода 0/1.

Только стандартная библиотека. Примеры:

    # сухой прогон на заглушках (RAG и модель), 10 минут
    python tools/soak.py --minutes 10 --users 20 --rag-url http://127.0.0.1:9100/ask --judge-share 0.2 --extract-every 120

    # настоящий RAG: подключение целиком из файла (как в POST /v1/projects/{id}/targets), 4 часа
    python tools/soak.py --url https://eval.example.com --hours 4 --users 40 --target-file my_rag.json \\
        --judge-share 0.1 --extract-every 600 --metrics-token $METRICS_TOKEN --container aieval-aieval-1

Сервис на стенде запускается с RATE_LIMIT_SCALE=1000 (иначе упрётся в лимит регистраций) и, для RAG
во внутренней сети, ALLOW_PRIVATE_TARGETS=true. Судья и извлечение требуют модели на сервере (EXTRACT_*).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from loadtest import User, pct  # noqa: E402

CRITERIA = {
    "api_error_rate": 0.005,        # ответов сервиса 5xx и сетевых сбоев — не больше 0,5 % запросов
    "p95_growth": 2.0,              # p95 задержки API в последний час не больше чем вдвое выше первого
    "memory_growth_tail": 0.10,     # память за последнюю треть прогона растёт не больше чем на 10 %
    "failed_runs": 0.01,            # прогонов, упавших по вине сервиса, — не больше 1 %
    "stuck_queue_minutes": 10,      # очередь прогонов не растёт без остановки дольше 10 минут
    "failed_extractions": 0.05,     # извлечений с ошибкой — не больше 5 %
}
# Документ с явными формулировками: из него собирается пакет и на заглушке модели (она отвечает шаблонами режима без модели)
DOC = ("Насос Н-7 входит в состав Блок Б-2. Блок Б-2 входит в состав Установка У-1.\n"
       "Установка У-1 расположена в городе Тобольск.\n\nМастер Орлов руководит Блок Б-2.\n")


def rss_local(pattern: str = "", root_pid: str = "") -> float:
    """Резидентная память процесса root_pid (или процессов с pattern в командной строке) и всех их потомков
    (рабочих процессов uvicorn), МБ. По номеру процесса точнее: шаблон зацепит и соседний экземпляр сервиса."""
    info = {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="ignore")
            status = dict(line.split(":", 1) for line in Path(f"/proc/{pid}/status").read_text().splitlines() if ":" in line)
            info[pid] = (cmd, status["PPid"].strip(), int(status.get("VmRSS", "0 kB").split()[0]))
        except (OSError, KeyError, ValueError):
            continue
    chosen = {root_pid} & set(info) if root_pid else {pid for pid, (cmd, _, _) in info.items() if pattern in cmd and "soak.py" not in cmd}
    grew = True
    while grew:
        more = {pid for pid, (_, ppid, _) in info.items() if ppid in chosen} - chosen
        chosen |= more
        grew = bool(more)
    return round(sum(info[p][2] for p in chosen) / 1024, 1)


def rss_docker(names: list[str]) -> float:
    total = 0.0
    for name in names:
        out = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", name],
                             capture_output=True, text=True, timeout=30).stdout
        m = re.match(r"([\d.]+)\s*([KMG]i?B)", out.strip())
        if m:
            total += float(m.group(1)) * {"K": 1 / 1024, "M": 1, "G": 1024}[m.group(2)[0]]
    return round(total, 1)


def metrics(base: str, token: str) -> dict:
    req = urllib.request.Request(base + "/metrics", headers={"Authorization": "Bearer " + token} if token else {})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=15) as r:
            text = r.read().decode()
    except Exception:  # noqa: BLE001 — недоступные метрики не останавливают прогон
        return {}
    out = {}
    for line in text.splitlines():
        m = re.match(r'aieval_(runs|queue_depth)\{\w+="(\w+)"\} (\d+)', line)
        if m:
            out[f"{m.group(1)}_{m.group(2)}"] = int(m.group(3))
    return out


class Extractions:
    """Фоновое извлечение графа моделью сервиса раз в N секунд."""

    def __init__(self, base: str, every: int, deadline: float):
        self.base, self.every, self.deadline = base, every, deadline
        self.ok, self.failed, self.errors, self.stats = 0, 0, [], []

    def loop(self):
        user = User(self.base, self.stats, self.errors)
        try:
            user.call("/auth/register", {"email": f"soak-extract-{int(time.time())}@example.com", "password": "load-test-password"})
        except Exception:  # noqa: BLE001
            return
        while time.time() < self.deadline:
            try:
                job = user.call("/extractions", {"name": "soak", "mode": "llm", "documents": [{"name": "doc.txt", "text": DOC}]})
                while job["status"] in ("queued", "running") and time.time() < self.deadline + 600:
                    time.sleep(2)
                    job = user.call(f"/extractions/{job['id']}")
                if job["status"] == "done":
                    self.ok += 1
                else:
                    self.failed += 1
                    self.errors.append(str(job.get("error"))[:120])
            except Exception as ex:  # noqa: BLE001
                self.failed += 1
                self.errors.append(type(ex).__name__)
            time.sleep(self.every)


def verdict(rows: list[dict], outcomes: list[dict], requests: int, api_errors: int,
            extracted: tuple[int, int] | None = None) -> list[tuple[str, bool, str]]:
    checks = []
    rate = api_errors / requests if requests else 0
    checks.append(("Ошибки сервиса", rate <= CRITERIA["api_error_rate"], f"{api_errors} из {requests} запросов ({rate:.2%})"))
    hour = min(60, max(1, len(rows) // 3))
    first = [r["p95_ms"] for r in rows[:hour] if r["requests"]]
    last = [r["p95_ms"] for r in rows[-hour:] if r["requests"]]
    if first and last:
        a, b = sorted(first)[len(first) // 2], sorted(last)[len(last) // 2]
        checks.append(("Задержка не растёт", b <= max(a, 5) * CRITERIA["p95_growth"],
                       f"медиана p95: {a:.0f} мс в начале, {b:.0f} мс в конце"))
    mem = [r["rss_mb"] for r in rows if r["rss_mb"]]
    if len(mem) >= 6:
        tail = mem[len(mem) * 2 // 3:]
        growth = (tail[-1] - tail[0]) / tail[0] if tail[0] else 0
        checks.append(("Память выходит на плато", growth <= CRITERIA["memory_growth_tail"],
                       f"{mem[0]:.0f} → {mem[-1]:.0f} МБ; за последнюю треть {growth:+.1%}"))
    else:
        checks.append(("Память выходит на плато", True, "не измерялась (задайте --pid, --process или --container)"))
    service_failed = [o for o in outcomes if o["status"] == "failed" and not str(o.get("error") or "").startswith("RAG не ответил")]
    share = len(service_failed) / len(outcomes) if outcomes else 0
    checks.append(("Прогоны завершаются", bool(outcomes) and share <= CRITERIA["failed_runs"],
                   f"{len(outcomes)} прогонов, упали не по вине RAG: {len(service_failed)} ({share:.1%})"))
    streak, worst = 0, 0
    for prev, cur in zip(rows, rows[1:]):
        streak = streak + 1 if cur.get("queue_runs", 0) > prev.get("queue_runs", 0) > 0 else 0
        worst = max(worst, streak)
    checks.append(("Очередь не копится", worst < CRITERIA["stuck_queue_minutes"], f"самый долгий рост очереди подряд: {worst} мин"))
    if extracted is not None:
        ok, failed = extracted
        checks.append(("Извлечения проходят", ok + failed > 0 and failed <= CRITERIA["failed_extractions"] * (ok + failed),
                       f"{ok} успешно, {failed} с ошибкой"))
    return checks


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default="http://localhost:8080")
    p.add_argument("--hours", type=float, default=0)
    p.add_argument("--minutes", type=float, default=0)
    p.add_argument("--users", type=int, default=40)
    p.add_argument("--pack", default="industrial")
    p.add_argument("--rag-url", default="", help="RAG с протоколом {question} → {answer, contexts} (например tools/mock_rag.py)")
    p.add_argument("--target-file", default="", help="JSON подключения целиком: kind и config, как в API")
    p.add_argument("--judge-share", type=float, default=0.0, help="доля прогонов с LLM-судьёй (модель сервиса)")
    p.add_argument("--extract-every", type=int, default=0, help="извлечение графа моделью сервиса раз в N секунд")
    p.add_argument("--metrics-token", default=os.environ.get("METRICS_TOKEN", ""))
    p.add_argument("--process", default="", help="замерять память локальных процессов с этой строкой в команде, например «app.main:app»")
    p.add_argument("--pid", default="", help="замерять память процесса с этим номером и его потомков (главный процесс uvicorn)")
    p.add_argument("--container", action="append", default=[], help="замерять память контейнера (можно несколько раз)")
    p.add_argument("--db-file", default="", help="файл SQLite, чтобы следить за размером базы")
    p.add_argument("--out", default=f"soak-{time.strftime('%Y%m%d-%H%M')}")
    p.add_argument("--sample", type=int, default=60, help="период замера, секунды")
    a = p.parse_args()
    seconds = a.hours * 3600 + a.minutes * 60
    if seconds <= 0:
        p.error("задайте --hours или --minutes")
    base = a.url.rstrip("/")
    target = json.loads(Path(a.target_file).read_text()) if a.target_file else None
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "params.json").write_text(json.dumps({**vars(a), "criteria": CRITERIA, "started": time.strftime("%Y-%m-%d %H:%M:%S")},
                                                ensure_ascii=False, indent=1))
    deadline = time.time() + seconds
    stats, errors, done, outcomes = [], [], [], []
    users = [threading.Thread(target=User(base, stats, errors).journey, daemon=True,
                              args=(a.pack, 0, done, a.rag_url, deadline, target, a.judge_share, outcomes)) for _ in range(a.users)]
    extractor = Extractions(base, a.extract_every, deadline) if a.extract_every else None
    if extractor:
        users.append(threading.Thread(target=extractor.loop, daemon=True))
    began = time.time()
    for t in users:
        t.start()
    fields = ["minute", "requests", "p50_ms", "p95_ms", "api_errors", "runs_done", "run_p95_s", "judge_runs", "runs_failed",
              "extractions_ok", "extractions_failed", "queue_runs", "queue_extractions", "rss_mb", "db_mb"]
    rows, seen_req, seen_done, seen_err, seen_out = [], 0, 0, 0, 0
    with open(out / "timeseries.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        while any(t.is_alive() for t in users):
            time.sleep(a.sample)
            window, seen_req = stats[seen_req:], len(stats)
            turn, seen_done = done[seen_done:], len(done)
            errs, seen_err = errors[seen_err:], len(errors)
            outs, seen_out = outcomes[seen_out:], len(outcomes)
            m = metrics(base, a.metrics_token)
            row = {"minute": round((time.time() - began) / 60, 1), "requests": len(window),
                   "p50_ms": round(pct(window, 0.5)), "p95_ms": round(pct(window, 0.95)),
                   "api_errors": sum(1 for e in errs if not e.startswith(("run ", "4"))),
                   "runs_done": len(turn), "run_p95_s": round(pct(turn, 0.95), 1),
                   "judge_runs": sum(1 for o in outs if o["judge"]), "runs_failed": sum(1 for o in outs if o["status"] == "failed"),
                   "extractions_ok": extractor.ok if extractor else 0, "extractions_failed": extractor.failed if extractor else 0,
                   "queue_runs": m.get("queue_depth_runs", 0), "queue_extractions": m.get("queue_depth_extractions", 0),
                   "rss_mb": rss_docker(a.container) if a.container else rss_local(a.process, a.pid) if a.process or a.pid else 0,
                   "db_mb": round(os.path.getsize(a.db_file) / 2**20, 1) if a.db_file and os.path.exists(a.db_file) else 0}
            rows.append(row)
            w.writerow(row)
            f.flush()
            print(" ".join(f"{k}={row[k]}" for k in fields), flush=True)
    api_errors = sum(1 for e in errors if not e.startswith(("run ", "4")))
    checks = verdict(rows, outcomes, len(stats), api_errors, (extractor.ok, extractor.failed) if extractor else None)
    ok = all(c[1] for c in checks)
    judge = [o for o in outcomes if o["judge"]]
    judge_failed = sum(1 for o in judge if str(o.get("error") or "").startswith("LLM-судья"))
    lines = [f"# Многочасовой прогон — {'пройден' if ok else 'НЕ пройден'}", "",
             f"Сервис: {base}; пользователей: {a.users}; длительность: {seconds / 3600:.2f} ч; пакет: {a.pack}; "
             f"подключение: {'файл ' + a.target_file if a.target_file else a.rag_url or 'демо-RAG'}", "",
             "| Критерий | Итог | Значение |", "|---|---|---|"]
    lines += [f"| {name} | {'✅' if passed else '❌'} | {value} |" for name, passed, value in checks]
    lines += ["", "| Показатель | Значение |", "|---|---|",
              f"| Запросов к API | {len(stats)}; p50 {pct(stats, 0.5):.0f} мс, p95 {pct(stats, 0.95):.0f} мс, p99 {pct(stats, 0.99):.0f} мс |",
              f"| Прогонов | {len(outcomes)} ({len(outcomes) / (seconds / 60):.1f} в минуту); до отчёта p95 {pct(done, 0.95):.1f} с |",
              f"| С LLM-судьёй | {len(judge)}; судья недоступен в {judge_failed} |",
              f"| Извлечений | {extractor.ok if extractor else 0} успешно, {extractor.failed if extractor else 0} с ошибкой |",
              f"| Ошибки по видам | {dict((e, errors.count(e)) for e in set(errors)) if errors else '—'} |",
              "", "Поминутные значения — timeseries.csv, параметры — params.json."]
    if extractor and extractor.errors:
        lines += ["", "Ошибки извлечения (первые 5): " + "; ".join(extractor.errors[:5])]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
