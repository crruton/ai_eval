"""LLM для извлечения графа из документов.

Два независимых провайдера:
  * `anthropic` — Claude через официальный SDK со структурированным выводом;
  * `openai_compatible` — локальные и self-hosted модели (Ollama, vLLM, LM Studio)
    по протоколу chat/completions, для закрытых контуров.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

import httpx
from pydantic import BaseModel, ValidationError

from .security import UnsafeURL, check_url, pin

DEFAULT_CLAUDE_MODEL = "claude-opus-5-5"
PROVIDERS = {"anthropic": "Claude (Anthropic)", "openai_compatible": "OpenAI-совместимый сервер (Ollama, vLLM…)"}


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


class OpenAICompatLLM:
    def __init__(self, cfg: LLMConfig, allow_private: bool):
        if not cfg.base_url:
            raise LLMError("Укажите адрес сервера модели, например http://localhost:11434/v1")
        self.url = cfg.base_url.rstrip("/") + "/chat/completions"
        self.model, self.key, self.allow_private = cfg.model, cfg.api_key, allow_private
        self.client = httpx.Client(timeout=300, follow_redirects=False)

    def close(self):
        self.client.close()

    def complete(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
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
        instructions = (system + "\n\nОтветь одним JSON-объектом без пояснений. JSON Schema ответа:\n"
                        + json.dumps(schema.model_json_schema(), ensure_ascii=False))
        body = {"model": self.model, "temperature": 0, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": user}]}
        try:
            resp = self.client.send(self.client.build_request("POST", url, json=body, headers=headers, extensions=ext))
        except httpx.TimeoutException:
            raise LLMError("Сервер модели не ответил вовремя") from None
        except httpx.HTTPError as ex:
            raise LLMError(f"Нет связи с сервером модели: {type(ex).__name__}") from None
        if resp.status_code in (401, 403):
            raise LLMError("Сервер модели отклонил ключ доступа")
        if resp.status_code >= 400:
            raise LLMError(f"Сервер модели ответил ошибкой HTTP {resp.status_code}")
        try:
            text = resp.json()["choices"][0]["message"]["content"]
            match = re.search(r"\{.*\}", text, re.S)  # локальные модели любят обернуть JSON в ```json
            return schema.model_validate_json(match.group(0) if match else text)
        except (KeyError, IndexError, TypeError, ValueError, ValidationError):
            raise LLMError("Модель вернула ответ не в ожидаемом формате — попробуйте более сильную модель") from None


def make_llm(cfg: LLMConfig, allow_private: bool):
    if cfg.provider == "anthropic":
        if not cfg.api_key:
            raise LLMError("Нужен ключ Anthropic API")
        return ClaudeLLM(cfg)
    if cfg.provider == "openai_compatible":
        if not cfg.model:
            raise LLMError("Укажите название модели")
        return OpenAICompatLLM(cfg, allow_private)
    raise LLMError(f"Неизвестный провайдер модели: {cfg.provider}")
