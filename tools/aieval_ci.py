#!/usr/bin/env python3
"""AI Eval в CI: запустить прогон, дождаться результата, упасть при балле ниже порога.

Один файл без зависимостей — достаточно Python 3.8+.

    AIEVAL_KEY=ak_... python aieval_ci.py --url https://HOST --project ID --target ID --min-score 70

Коды выхода: 0 — балл не ниже порога; 1 — ниже порога; 2 — прогон не удался.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request


def call(base: str, key: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        base + "/v1" + path, method="POST" if body is not None else "GET",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "Accept-Language": "en"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as ex:
        try:
            message = json.load(ex).get("message", "")
        except ValueError:
            message = ""
        print(f"AI Eval: HTTP {ex.code} {path} {message}".rstrip(), file=sys.stderr)
        sys.exit(2)
    except (urllib.error.URLError, TimeoutError) as ex:
        print(f"AI Eval: cannot reach {base}: {ex}", file=sys.stderr)
        sys.exit(2)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", required=True, help="service address, e.g. https://aieval.example.com")
    p.add_argument("--project", required=True, help="project id")
    p.add_argument("--target", required=True, help="connection (target) id")
    p.add_argument("--key", default=os.environ.get("AIEVAL_KEY"), help="API key (default: $AIEVAL_KEY)")
    p.add_argument("--min-score", type=float, default=70, help="fail below this graph score (default: 70)")
    p.add_argument("--categories", help="comma-separated categories to run (default: all enabled)")
    p.add_argument("--limit", type=int, help="run only the first N cases")
    p.add_argument("--repeats", type=int, default=1, help="ask every question N times (1-5) to measure stability")
    p.add_argument("--min-stability", type=float, default=0, help="with --repeats: fail if the share of stable cases is below this (0-1)")
    p.add_argument("--judge", action="store_true", help="re-check failed answers with the service's LLM judge")
    p.add_argument("--timeout", type=int, default=1800, help="seconds to wait for the run (default: 1800)")
    a = p.parse_args()
    if not a.key:
        print("AI Eval: API key is missing — pass --key or set AIEVAL_KEY", file=sys.stderr)
        return 2
    base = a.url.rstrip("/")
    body: dict = {"target_id": a.target}
    if a.categories:
        body["categories"] = [c.strip() for c in a.categories.split(",") if c.strip()]
    if a.limit:
        body["limit"] = a.limit
    if a.repeats > 1:
        body["repeats"] = a.repeats
    if a.judge:
        body["judge"] = True
    run = call(base, a.key, f"/projects/{a.project}/runs", body)
    link = f"{base}/app#/r/{run['id']}"
    print(f"AI Eval: run {run['id']} started, {run['total']} cases — {link}", flush=True)
    deadline = time.time() + a.timeout
    while run["status"] in ("queued", "running"):
        if time.time() > deadline:
            print(f"AI Eval: timed out after {a.timeout}s ({run['done']}/{run['total']} cases)", file=sys.stderr)
            return 2
        time.sleep(3)
        run = call(base, a.key, f"/runs/{run['id']}")
    summary = run.get("summary") or {}
    if run["status"] != "done" or not summary.get("total"):
        print(f"AI Eval: run {run['status']}: {run.get('error') or 'no results'}", file=sys.stderr)
        return 2
    lo, hi = summary["pass_rate_ci"]
    print(f"Graph score: {summary['graph_score']} / 100   (threshold {a.min_score:g})")
    print(f"Pass rate:   {summary['pass_rate']:.0%}  ({summary['passed']}/{summary['total']}, 95% CI {lo:.0%}-{hi:.0%})")
    if summary.get("errors"):
        print(f"Call errors: {summary['errors']}")
    stab = summary.get("stability")
    if stab:
        print(f"Stability:   {stab['stability']:.0%}  ({len(stab['flaky_cases'])} flaky of {stab['cases']} cases over {stab['repeats']} attempts)")
    if summary.get("judge"):
        print(f"With judge:  {summary['judge']['pass_rate']:.0%}  (judge accepted {summary['judge']['rescued']} of {summary['judge']['judged']})")
    for c in summary["categories"]:
        mark = "ok  " if c["pass_rate"] >= 0.6 else "FAIL"
        print(f"  {mark} {c['category']:<16} {c['passed']}/{c['total']}")
    print(f"Report: {link}")
    if stab and stab["stability"] < a.min_stability:
        print(f"FAILED: stability {stab['stability']:.0%} is below {a.min_stability:.0%}")
        return 1
    return 0 if summary["graph_score"] >= a.min_score else 1


if __name__ == "__main__":
    sys.exit(main())
