"""LLM для извлечения графа из документов.

Три независимых провайдера:
  * `anthropic` — Claude через официальный SDK (Messages API) со структурированным выводом;
  * `openai` — модели OpenAI через Responses API со структурированным выводом;
  * `openai_compatible` — локальные и self-hosted модели (Ollama, vLLM, LM Studio)
    по протоколу chat/completions, для закрытых контуров.

Адрес API (`base_url`) у первых двух задаёт только владелец сервиса (EXTRACT_BASE_URL) или инструменты
замеров — например, чтобы направить запросы в заглушку `tools/mock_llm.py`, пока нет настоящего ключа.
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass

import httpx
from pydantic import BaseModel, ValidationError

from .security import UnsafeURL, check_url, pin

DEFAULT_CLAUDE_MODEL = "claude-opus-5-5"
PROVIDERS = {"anthropic": "Claude (Anthropic)", "openai": "OpenAI (Responses API)",
             "openai_compatible": "OpenAI-совместимый сервер (Ollama, vLLM…)"}
OPENAI_URL = "https://api.openai.com/v1"


class LLMError(Exception):
    """Ошибка с текстом, который можно показать пользователю."""


@dataclass
class LLMConfig:
    provider: str
    model: str
    api_key: str = ""
    base_url: str = ""

    def public(self) -> dict:
        return {"provider": self.provider, "model": self.model, "base_url": self.base_url}


class ClaudeLLM:
    def __init__(self, cfg: LLMConfig, http_client=None):
        import anthropic

        self._anthropic = anthropic
        kwargs = {"api_key": cfg.api_key, "max_retries": 3, "timeout": 600.0}
        if http_client is not None:
            kwargs["http_client"] = http_client
        if cfg.base_url:
            kwargs["base_url"] = cfg.base_url.rstrip("/").removesuffix("/v1")
        self.client = anthropic.Anthropic(**kwargs)
        self.model = cfg.model or DEFAULT_CLAUDE_MODEL

    def close(self):
        self.client.close()

    def complete(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        a = self._anthropic
        try:
            # Системный промпт одинаков для всех частей документа — кешируем его.
            # fallbacks: если классификатор безопасности отклонит запрос, его выполнит резервная модель.
            response = self.client.beta.messages.parse(
                model=self.model, max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                cache_control={"type": "ephemeral"},
                system=system, messages=[{"role": "user", "content": user}],
                output_format=schema,
            )
        except a.AuthenticationError:
            raise LLMError("Ключ Anthropic API не принят — проверьте ключ") from None
        except a.PermissionDeniedError:
            raise LLMError("У ключа Anthropic API нет доступа к этой модели") from None
        except a.NotFoundError:
            raise LLMError(f"Модель «{self.model}» не найдена") from None
        except a.RateLimitError:
            raise LLMError("Превышен лимит запросов Anthropic API — повторите позже") from None
        except a.BadRequestError as ex:
            raise LLMError(f"Anthropic API отклонил запрос: {ex.message}") from None
        except a.APIStatusError as ex:
            raise LLMError(f"Ошибка Anthropic API ({ex.status_code})") from None
        except a.APIConnectionError:
            raise LLMError("Нет связи с Anthropic API") from None
        if response.stop_reason == "refusal":
            raise LLMError("Модель отказалась обрабатывать этот фрагмент документа")
        if response.stop_reason == "max_tokens" or response.parsed_output is None:
            raise LLMError("Ответ модели обрезан — уменьшите размер документа")
        return response.parsed_output


class _HttpLLM:
    """Общее для провайдеров поверх HTTP: проверка адреса, привязка к IP, ключ."""
    path = ""

    def __init__(self, cfg: LLMConfig, allow_private: bool, base_url: str):
        self.url = base_url.rstrip("/") + self.path
        self.model, self.key, self.allow_private = cfg.model, cfg.api_key, allow_private
        self.client = httpx.Client(timeout=300, follow_redirects=False)

    def close(self):
        self.client.close()

    def post(self, body: dict) -> httpx.Response:
        url, headers, ext = self.url, {"Content-Type": "application/json"}, {}
        try:
            ip = check_url(url, self.allow_private)
        except UnsafeURL as ex:
            raise LLMError(str(ex)[:1].upper() + str(ex)[1:]) from None
        if ip:
            url, host = pin(url, ip)
            headers["Host"], ext = host, {"sni_hostname": host.rsplit(":", 1)[0] if host.count(":") == 1 else host}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        try:
            resp = self.client.send(self.client.build_request("POST", url, json=body, headers=headers, extensions=ext))
        except httpx.TimeoutException:
            raise LLMError("Сервер модели не ответил вовремя") from None
        except httpx.HTTPError as ex:
            raise LLMError(f"Нет связи с сервером модели: {type(ex).__name__}") from None
        if resp.status_code in (401, 403):
            raise LLMError("Сервер модели отклонил ключ доступа")
        if resp.status_code == 429:
            raise LLMError("Превышен лимит запросов к модели — повторите позже")
        if resp.status_code >= 400:
            raise LLMError(f"Сервер модели ответил ошибкой HTTP {resp.status_code}")
        return resp


class OpenAIResponsesLLM(_HttpLLM):
    """OpenAI Responses API: структурированный вывод по JSON Schema (text.format)."""
    path = "/responses"

    def __init__(self, cfg: LLMConfig, allow_private: bool):
        super().__init__(cfg, allow_private, cfg.base_url or OPENAI_URL)

    def complete(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        body = {"model": self.model, "instructions": system, "input": user, "max_output_tokens": 16000,
                "text": {"format": {"type": "json_schema", "name": schema.__name__,
                                    "schema": schema.model_json_schema(), "strict": False}}}
        data = self.post(body).json()
        if data.get("status") == "incomplete":
            raise LLMError("Ответ модели обрезан — уменьшите размер документа")
        parts = [c for item in data.get("output") or [] if item.get("type") == "message" for c in item.get("content") or []]
        if any(c.get("type") == "refusal" for c in parts):
            raise LLMError("Модель отказалась обрабатывать этот фрагмент документа")
        text = "".join(c.get("text") or "" for c in parts if c.get("type") == "output_text")
        try:
            return schema.model_validate_json(text)
        except (ValueError, ValidationError):
            raise LLMError("Модель вернула ответ не в ожидаемом формате") from None


class OpenAICompatLLM(_HttpLLM):
    path = "/chat/completions"

    def __init__(self, cfg: LLMConfig, allow_private: bool):
        if not cfg.base_url:
            raise LLMError("Укажите адрес сервера модели, например http://localhost:11434/v1")
        super().__init__(cfg, allow_private, cfg.base_url)

    def complete(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        instructions = (system + "\n\nОтветь одним JSON-объектом без пояснений. JSON Schema ответа:\n"
                        + json.dumps(schema.model_json_schema(), ensure_ascii=False))
        body = {"model": self.model, "temperature": 0, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": user}]}
        resp = self.post(body)
        try:
            text = resp.json()["choices"][0]["message"]["content"]
            match = re.search(r"\{.*\}", text, re.S)  # локальные модели любят обернуть JSON в ```json
            return schema.model_validate_json(match.group(0) if match else text)
        except (KeyError, IndexError, TypeError, ValueError, ValidationError):
            raise LLMError("Модель вернула ответ не в ожидаемом формате — попробуйте более сильную модель") from None


class _Shared:
    """Общий клиент модели: закрывается не после задачи, а при остановке сервиса."""

    def __init__(self, llm):
        self.llm = llm

    def complete(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        return self.llm.complete(system, user, schema)

    def close(self):
        pass


class ClientCache:
    """Один клиент модели сервиса на процесс.

    Клиент SDK с собственным пулом соединений и TLS-контекстом, созданный на каждый прогон с судьёй,
    оставляет в памяти процесса около 0,05 МБ; за часы непрерывной работы это сотни мегабайт.
    Клиенты с ключом пользователя по-прежнему создаются на задачу и закрываются после неё:
    чужой ключ не должен жить в памяти дольше задачи.
    """

    def __init__(self, factory, server: LLMConfig | None):
        self.factory, self.server = factory, server
        self.clients: dict[bool, object] = {}
        self.lock = threading.Lock()

    def __call__(self, cfg: LLMConfig, allow_private: bool):
        if self.server is None or cfg != self.server:
            return self.factory(cfg, allow_private)
        with self.lock:
            if allow_private not in self.clients:
                self.clients[allow_private] = self.factory(cfg, allow_private)
            return _Shared(self.clients[allow_private])

    def close(self):
        with self.lock:
            for llm in self.clients.values():
                llm.close()
            self.clients.clear()


def make_llm(cfg: LLMConfig, allow_private: bool):
    if cfg.provider == "anthropic":
        if not cfg.api_key:
            raise LLMError("Нужен ключ Anthropic API")
        return ClaudeLLM(cfg)
    if cfg.provider == "openai":
        if not cfg.api_key:
            raise LLMError("Нужен ключ OpenAI API")
        if not cfg.model:
            raise LLMError("Укажите название модели OpenAI")
        return OpenAIResponsesLLM(cfg, allow_private)
    if cfg.provider == "openai_compatible":
        if not cfg.model:
            raise LLMError("Укажите название модели")
        return OpenAICompatLLM(cfg, allow_private)
    raise LLMError(f"Неизвестный провайдер модели: {cfg.provider}")
