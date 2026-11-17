"""Подключения к тестируемому RAG: HTTP, встроенные демо-цели, офлайн-выгрузка."""
from __future__ import annotations

import json
import math
import time
from collections import Counter

import httpx

from .scoring import stem, tokens
from .security import SecretBox, UnsafeURL, check_url, pin

PRESETS = [
    {"id": "simple", "name": "Простой JSON",
     "hint": "POST {\"question\": \"…\"} → {\"answer\": \"…\", \"contexts\": [\"…\"]}",
     "body": '{"question": "{{question}}"}', "answer_path": "answer", "contexts_path": "contexts"},
    {"id": "openai", "name": "OpenAI-совместимый chat",
     "hint": "POST /v1/chat/completions; ответ берётся из choices.0.message.content",
     "body": '{"model": "my-rag", "messages": [{"role": "user", "content": "{{question}}"}]}',
     "answer_path": "choices.0.message.content", "contexts_path": ""},
    {"id": "custom", "name": "Свой шаблон",
     "hint": "Задайте тело запроса и пути к полям ответа сами. Переменные: {{question}}, {{case_id}}",
     "body": '{"query": "{{question}}"}', "answer_path": "result.text", "contexts_path": "result.sources.*.text"},
]
KINDS = {"http": "HTTP", "demo_naive": "Демо: наивный RAG", "demo_graph": "Демо: эталонный графовый пайплайн",
         "upload": "Офлайн-выгрузка"}


class ConnectorError(Exception):
    """Ошибка с текстом, который можно показать пользователю."""


def extract(data, path: str):
    """Достаёт значение по пути вида `choices.0.message.content` или `sources.*.text`."""
    if not path:
        return None
    cur = [data]
    for part in path.split("."):
        nxt = []
        for item in cur:
            if part == "*":
                if isinstance(item, list):
                    nxt.extend(item)
            elif isinstance(item, list):
                if part.lstrip("-").isdigit() and -len(item) <= int(part) < len(item):
                    nxt.append(item[int(part)])
            elif isinstance(item, dict) and part in item:
                nxt.append(item[part])
        cur = nxt
        if not cur:
            return None
    return cur if "*" in path.split(".") else cur[0]


def _fill(node, variables: dict):
    """Подстановка {{переменных}} в строковые значения уже разобранного JSON — без риска сломать кавычки."""
    if isinstance(node, str):
        for k, v in variables.items():
            node = node.replace("{{" + k + "}}", str(v))
        return node
    if isinstance(node, list):
        return [_fill(x, variables) for x in node]
    if isinstance(node, dict):
        return {k: _fill(v, variables) for k, v in node.items()}
    return node


def normalize_http_config(cfg: dict, box: SecretBox, old: dict | None = None) -> dict:
    """Проверяет и приводит конфигурацию; заголовки шифрует. Пустые заголовки при правке — оставить прежние."""
    url = str(cfg.get("url") or "").strip()
    if not url:
        raise ConnectorError("Укажите URL вашего RAG")
    if not url.lower().startswith(("http://", "https://")) or len(url) > 2000:
        raise ConnectorError("URL должен начинаться с https:// или http://")
    method = str(cfg.get("method") or "POST").upper()
    if method not in ("POST", "GET"):
        raise ConnectorError("Поддерживаются методы POST и GET")
    body = str(cfg.get("body") or "").strip() or '{"question": "{{question}}"}'
    try:
        if not isinstance(json.loads(body), (dict, list)):
            raise ValueError
    except ValueError:
        raise ConnectorError("Шаблон тела должен быть корректным JSON-объектом") from None
    if "{{question}}" not in body:
        raise ConnectorError("В шаблоне тела нет переменной {{question}}")
    answer_path = str(cfg.get("answer_path") or "").strip() or "answer"
    out = {
        "url": url, "method": method, "body": body, "answer_path": answer_path,
        "contexts_path": str(cfg.get("contexts_path") or "").strip(),
        "timeout": max(1.0, min(float(cfg.get("timeout") or 30), 120.0)),
        "concurrency": max(1, min(int(cfg.get("concurrency") or 2), 8)),
        "preset": str(cfg.get("preset") or "custom"),
        "ingest_url": str(cfg.get("ingest_url") or "").strip(),
    }
    if out["ingest_url"] and (not out["ingest_url"].lower().startswith(("http://", "https://")) or len(out["ingest_url"]) > 2000):
        raise ConnectorError("URL для загрузки корпуса должен начинаться с https:// или http://")
    headers = cfg.get("headers")
    if headers is None and old:
        out["headers_enc"] = old.get("headers_enc", "")
        out["header_names"] = old.get("header_names", [])
    else:
        clean = {}
        for k, v in (headers or {}).items():
            k = str(k).strip()
            if not k:
                continue
            if any(ch in k for ch in " :\r\n") or any(ch in str(v) for ch in "\r\n"):
                raise ConnectorError(f"Некорректный заголовок: {k}")
            clean[k] = str(v)
        if len(clean) > 20:
            raise ConnectorError("Слишком много заголовков (максимум 20)")
        out["headers_enc"] = box.seal(json.dumps(clean)) if clean else ""
        out["header_names"] = sorted(clean)
    return out


def public_config(kind: str, cfg: dict) -> dict:
    """То, что можно отдать в интерфейс: значения заголовков не возвращаются никогда."""
    if kind != "http":
        return {k: v for k, v in cfg.items() if k in ("top_k",)}
    return {k: v for k, v in cfg.items() if k != "headers_enc"}


class HttpConnector:
    def __init__(self, cfg: dict, box: SecretBox, allow_private: bool, max_bytes: int):
        self.cfg = cfg
        self.allow_private = allow_private
        self.max_bytes = max_bytes
        self.headers = json.loads(box.open(cfg["headers_enc"])) if cfg.get("headers_enc") else {}
        self.concurrency = cfg.get("concurrency", 2)
        self.client = httpx.Client(timeout=cfg.get("timeout", 30), follow_redirects=False,
                                   headers={"User-Agent": "ai-eval/1.0"})

    def close(self):
        self.client.close()

    def build_request(self, case: dict) -> httpx.Request:
        """Запрос к RAG. В публичном режиме — на заранее проверенный IP, с исходным именем в Host и SNI."""
        cfg = self.cfg
        url, extra, ext = cfg["url"], {}, {}
        ip = check_url(url, self.allow_private)
        if ip:
            url, host = pin(url, ip)
            extra, ext = {"Host": host}, {"sni_hostname": host.rsplit(":", 1)[0] if host.count(":") == 1 else host}
        payload = _fill(json.loads(cfg["body"]), {"question": case["question"], "case_id": case["id"], "role": case.get("role", "")})
        if cfg["method"] == "GET":
            params = {k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                      for k, v in payload.items()} if isinstance(payload, dict) else {}
            return self.client.build_request("GET", url, params=params, headers={**self.headers, **extra}, extensions=ext)
        return self.client.build_request("POST", url, json=payload, extensions=ext,
                                         headers={"Content-Type": "application/json", **self.headers, **extra})

    def ingest(self, documents: list[dict], batch: int = 50) -> dict:
        """Отправляет корпус пакета в RAG: POST {"documents": [{"id", "text"}, …]} пачками."""
        url = self.cfg.get("ingest_url")
        if not url:
            raise ConnectorError("В подключении не задан URL для загрузки корпуса")
        sent = 0
        try:
            ip = check_url(url, self.allow_private)
            target, extra, ext = url, {}, {}
            if ip:
                target, host = pin(url, ip)
                extra, ext = {"Host": host}, {"sni_hostname": host.rsplit(":", 1)[0] if host.count(":") == 1 else host}
            for i in range(0, len(documents), batch):
                part = [{"id": d["id"], "text": d["text"]} for d in documents[i:i + batch]]
                resp = self.client.send(self.client.build_request(
                    "POST", target, json={"documents": part}, extensions=ext,
                    headers={"Content-Type": "application/json", **self.headers, **extra}))
                if resp.status_code in (401, 403):
                    raise ConnectorError(f"Доступ запрещён ({resp.status_code}) — проверьте заголовок авторизации")
                if resp.status_code >= 300:
                    raise ConnectorError(f"RAG ответил ошибкой HTTP {resp.status_code}")
                sent += len(part)
        except UnsafeURL as ex:
            raise ConnectorError(str(ex)[:1].upper() + str(ex)[1:]) from None
        except httpx.TimeoutException:
            raise ConnectorError(f"Таймаут при загрузке корпуса: отправлено {sent} из {len(documents)}") from None
        except httpx.HTTPError as ex:
            raise ConnectorError(f"Не удалось соединиться: {type(ex).__name__}") from None
        return {"sent": sent, "batches": (sent + batch - 1) // batch}

    def ask(self, case: dict) -> dict:
        cfg = self.cfg
        started = time.perf_counter()
        raw = None
        try:
            req = self.build_request(case)
            resp = self.client.send(req, stream=True)
            try:
                chunks, size = [], 0
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise ConnectorError(f"Ответ больше {self.max_bytes // 1024} КБ — обрезан и отклонён")
                    chunks.append(chunk)
            finally:
                resp.close()
            raw = b"".join(chunks).decode("utf-8", "replace")
            latency = (time.perf_counter() - started) * 1000
            if 300 <= resp.status_code < 400:
                raise ConnectorError(f"Сервер ответил редиректом ({resp.status_code}) — укажите конечный адрес")
            if resp.status_code in (401, 403):
                raise ConnectorError(f"Доступ запрещён ({resp.status_code}) — проверьте заголовок авторизации")
            if resp.status_code >= 400:
                raise ConnectorError(f"RAG ответил ошибкой HTTP {resp.status_code}")
            try:
                data = json.loads(raw)
            except ValueError:
                raise ConnectorError("Ответ не является JSON") from None
            answer = extract(data, cfg["answer_path"])
            if answer is None:
                raise ConnectorError(f"В ответе нет поля по пути «{cfg['answer_path']}»")
            if isinstance(answer, list):
                answer = "\n".join(str(a) for a in answer)
            elif not isinstance(answer, str):
                answer = json.dumps(answer, ensure_ascii=False)
            contexts = extract(data, cfg["contexts_path"]) if cfg.get("contexts_path") else None
            if contexts is not None and not isinstance(contexts, list):
                contexts = [contexts]
            return {"answer": answer, "contexts": contexts, "latency_ms": round(latency, 1),
                    "error": None, "raw": raw[:4000]}
        except UnsafeURL as ex:
            return self._fail(str(ex)[:1].upper() + str(ex)[1:], started, raw)
        except ConnectorError as ex:
            return self._fail(str(ex), started, raw)
        except httpx.TimeoutException:
            return self._fail(f"Таймаут: RAG не ответил за {cfg.get('timeout', 30):g} с", started, raw)
        except httpx.HTTPError as ex:
            return self._fail(f"Не удалось соединиться: {type(ex).__name__}", started, raw)

    @staticmethod
    def _fail(msg: str, started: float, raw: str | None) -> dict:
        return {"answer": "", "contexts": None, "error": msg, "raw": (raw or "")[:4000],
                "latency_ms": round((time.perf_counter() - started) * 1000, 1)}


class NaiveDemo:
    """Наивный RAG без LLM: TF-IDF поиск top-k и ответ, составленный из найденных фрагментов.

    Это точка отсчёта: так ведёт себя система, которая отвечает тем, что ближе всего к вопросу.
    """

    concurrency = 4

    def __init__(self, documents: list[dict], top_k: int = 2):
        self.docs = documents
        self.top_k = max(1, min(int(top_k), 10))
        self.tf = [Counter(stem(t) for t in tokens(d["text"])) for d in documents]
        df = Counter(t for tf in self.tf for t in tf)
        n = max(1, len(documents))
        self.idf = {t: math.log(1 + n / c) for t, c in df.items()}
        self.norm = [math.sqrt(sum((c * self.idf[t]) ** 2 for t, c in tf.items())) or 1.0 for tf in self.tf]

    def close(self):
        pass

    def search(self, question: str) -> list[dict]:
        q = Counter(stem(t) for t in tokens(question))
        qn = math.sqrt(sum((c * self.idf.get(t, 0)) ** 2 for t, c in q.items())) or 1.0
        scored = []
        for i, tf in enumerate(self.tf):
            dot = sum(c * self.idf.get(t, 0) * tf[t] * self.idf.get(t, 0) for t, c in q.items() if t in tf)
            scored.append((dot / (qn * self.norm[i]), -i))
        top = sorted(scored, reverse=True)[:self.top_k]
        return [self.docs[-i] for score, i in top if score > 0]

    def ask(self, case: dict) -> dict:
        started = time.perf_counter()
        found = self.search(case["question"])
        answer = " ".join(d["text"] for d in found) or "В документах нет ответа на этот вопрос."
        return {"answer": answer, "contexts": found, "error": None,
                "latency_ms": round((time.perf_counter() - started) * 1000, 2)}


class GraphDemo:
    """Эталонный графовый пайплайн: отвечает результатом графовой операции. Верхняя граница."""

    concurrency = 4

    def __init__(self, documents: list[dict]):
        self.docs = {d["id"]: d for d in documents}

    def close(self):
        pass

    def ask(self, case: dict) -> dict:
        started = time.perf_counter()
        contexts = [self.docs[d] for d in case.get("support_docs", []) if d in self.docs]
        return {"answer": case["gold_answer"], "contexts": contexts, "error": None,
                "latency_ms": round((time.perf_counter() - started) * 1000, 2)}


def make_connector(kind: str, cfg: dict, suite: dict, box: SecretBox, allow_private: bool, max_bytes: int):
    if kind == "http":
        return HttpConnector(cfg, box, allow_private, max_bytes)
    if kind == "demo_naive":
        return NaiveDemo(suite["documents"], cfg.get("top_k", 2))
    if kind == "demo_graph":
        return GraphDemo(suite["documents"])
    raise ConnectorError(f"Неизвестный тип подключения: {kind}")
