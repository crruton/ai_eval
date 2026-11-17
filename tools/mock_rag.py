#!/usr/bin/env python3
"""Имитация RAG для нагрузочных прогонов: отвечает с задержкой и изредка ошибается.

    python tools/mock_rag.py --port 9100 --latency 0.1-0.6 --error-rate 0.02

Принимает POST {"question": "..."} и отвечает {"answer": "...", "contexts": ["..."]}.
Только для тестовых стендов: ответы не имеют смысла.
"""
from __future__ import annotations

import argparse
import json
import random
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="127.0.0.1", help="0.0.0.0 — для контейнера")
    p.add_argument("--port", type=int, default=9100)
    p.add_argument("--latency", default="0.1-0.6", help="задержка ответа, секунды: «мин-макс»")
    p.add_argument("--error-rate", type=float, default=0.02, help="доля ответов HTTP 500")
    a = p.parse_args()
    lo, hi = (float(x) for x in a.latency.split("-"))

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            time.sleep(random.uniform(lo, hi))
            if random.random() < a.error_rate:
                payload, status = b'{"error": "internal"}', 500
            else:
                q = str(body.get("question", ""))
                payload = json.dumps({"answer": f"Ответ на вопрос: {q[:200]}", "contexts": [q[:300]]}, ensure_ascii=False).encode()
                status = 200
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
