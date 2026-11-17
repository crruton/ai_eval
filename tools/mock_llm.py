#!/usr/bin/env python3
"""Заглушка языковой модели: отвечает и как Anthropic Messages API, и как OpenAI Responses API.

Нужна, пока нет настоящего ключа: замеры извлечения и судьи, нагрузочный прогон и настройка сервиса
проходят весь путь — запрос, структурированный ответ, разбор, — но без платных вызовов.

    python tools/mock_llm.py --port 8790
    # Claude:  EXTRACT_PROVIDER=anthropic EXTRACT_API_KEY=stub EXTRACT_BASE_URL=http://127.0.0.1:8790
    # OpenAI:  EXTRACT_PROVIDER=openai    EXTRACT_API_KEY=stub EXTRACT_BASE_URL=http://127.0.0.1:8790/v1 EXTRACT_MODEL=stub

Конечные точки: POST /v1/messages (Anthropic) и POST /v1/responses (OpenAI). Ключ принимается любой
непустой, кроме `bad` — с ним заглушка отвечает 401, чтобы проверить обработку неверного ключа.

Что отвечает: объект, проходящий JSON Schema из запроса. Для схемы вердикта судьи (`correct`, `reason`) —
простое правило по пересечению слов ответа и эталона; для схемы графа (`entities`, `relations`) — связи,
найденные шаблонами режима без модели (если рядом есть пакет app); для остальных — минимальный допустимый
объект. Цифры качества с заглушкой ничего не говорят о модели — проверяется только тракт.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

STATS = {"messages": 0, "responses": 0, "rejected": 0}


def find_schema(node):
    """Схему ответа ищем в запросе где угодно: у SDK разных версий она лежит в разных полях."""
    if isinstance(node, dict):
        if node.get("type") == "object" and "properties" in node:
            return node
        for key in ("schema", "output_format", "output_config", "format", "text"):
            if key in node:
                found = find_schema(node[key])
                if found:
                    return found
    return None


def instance(schema: dict, root: dict):
    """Минимальный объект, удовлетворяющий схеме."""
    if "$ref" in schema:
        name = schema["$ref"].split("/")[-1]
        return instance((root.get("$defs") or root.get("definitions") or {})[name], root)
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            options = [s for s in schema[key] if s.get("type") != "null"] or schema[key]
            return instance(options[0], root)
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), "null")
    if kind == "object":
        return {k: instance(v, root) for k, v in (schema.get("properties") or {}).items()}
    if kind == "array":
        return [instance(schema["items"], root) for _ in range(schema.get("minItems", 0))]
    if kind == "string":
        return "заглушка"
    if kind in ("integer", "number"):
        return schema.get("minimum", 0)
    if kind == "boolean":
        return False
    return None


WORD = re.compile(r"\w{4,}", re.U)


def verdict(prompt: str) -> dict:
    """Наивный «судья»: верно, если в ответе есть большая часть основ слов из обязательных фактов."""
    facts = re.search(r"Обязательные факты: (.*)", prompt)
    answer = prompt.split("Ответ системы:", 1)[-1].lower()
    stems = {w[:5] for w in WORD.findall((facts.group(1) if facts else "").lower())}
    hit = sum(1 for s in stems if s in answer)
    ok = bool(stems) and hit / len(stems) >= 0.6 and "недостаточно" not in answer
    return {"correct": ok, "reason": f"заглушка: совпало {hit} из {len(stems)} основ"}


def graph(prompt: str) -> dict:
    """Связи по шаблонам режима без модели — чтобы сборка пакета на заглушке доходила до конца."""
    try:
        from app.extract import GraphBuilder, extract_with_rules
    except ImportError:
        return {"entities": [], "relations": []}
    passages = [{"id": int(m.group(1)), "text": m.group(2)}
                for m in re.finditer(r"^\[(\d+)\] (.*?)(?=^\[\d+\] |\Z)", prompt, re.S | re.M)]
    b = GraphBuilder()
    extract_with_rules(passages, b)
    return {"entities": [{"name": b.display[c], "type": "Entity", "aliases": []} for c in b.display],
            "relations": [{"subject": b.display[s], "relation": r, "object": b.display[o], "date": d, "passage": doc}
                          for (s, r, o, doc, d) in b.edges]}


def answer_for(schema: dict | None, prompt: str) -> str:
    if schema is None:
        return "заглушка"
    props = schema.get("properties") or {}
    if set(props) == {"correct", "reason"}:
        return json.dumps(verdict(prompt), ensure_ascii=False)
    if set(props) == {"entities", "relations"}:
        return json.dumps(graph(prompt), ensure_ascii=False)
    return json.dumps(instance(schema, schema), ensure_ascii=False)


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(text_of(c.get("text") if isinstance(c, dict) and "text" in c else c.get("content") if isinstance(c, dict) else c)
                         for c in content)
    return ""


class Handler(BaseHTTPRequestHandler):
    delay = (0.0, 0.0)

    def log_message(self, *a):
        pass

    def send(self, code: int, body: dict):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def key(self) -> str:
        return (self.headers.get("x-api-key") or self.headers.get("Authorization", "").removeprefix("Bearer ")).strip()

    def do_GET(self):
        if self.path in ("/", "/stats"):
            return self.send(200, STATS)
        self.send(404, {"error": "not found"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        path = self.path.split("?")[0].rstrip("/")
        if not self.key() or self.key() == "bad":
            STATS["rejected"] += 1
            if path.endswith("/messages"):
                return self.send(401, {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}})
            return self.send(401, {"error": {"message": "Incorrect API key provided", "type": "invalid_request_error"}})
        time.sleep(random.uniform(*self.delay))
        if path.endswith("/messages"):
            STATS["messages"] += 1
            prompt = "\n".join(text_of(m.get("content")) for m in body.get("messages") or [])
            text = answer_for(find_schema(body), prompt)
            return self.send(200, {"id": f"msg_stub_{STATS['messages']}", "type": "message", "role": "assistant",
                                   "model": body.get("model") or "stub", "content": [{"type": "text", "text": text}],
                                   "stop_reason": "end_turn", "stop_sequence": None,
                                   "usage": {"input_tokens": len(prompt) // 4, "output_tokens": len(text) // 4}})
        if path.endswith("/responses"):
            STATS["responses"] += 1
            prompt = text_of(body.get("input"))
            text = answer_for(find_schema(body), prompt)
            return self.send(200, {"id": f"resp_stub_{STATS['responses']}", "object": "response", "status": "completed",
                                   "model": body.get("model") or "stub",
                                   "output": [{"type": "message", "id": "msg_stub", "role": "assistant", "status": "completed",
                                               "content": [{"type": "output_text", "text": text, "annotations": []}]}],
                                   "usage": {"input_tokens": len(prompt) // 4, "output_tokens": len(text) // 4}})
        self.send(404, {"error": {"message": f"unknown endpoint {path}"}})


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8790)
    p.add_argument("--delay", default="0,0", help="задержка ответа в секундах: от,до (например 1,4 — как у настоящей модели)")
    a = p.parse_args()
    Handler.delay = tuple(float(x) for x in a.delay.split(","))
    print(f"mock LLM on http://{a.host}:{a.port}  (/v1/messages, /v1/responses)", flush=True)
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
