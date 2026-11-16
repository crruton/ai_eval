"""Локализация ответов сервера. Словарь один на интерфейс и API — web/static/en.js.

Русский — язык исходников. Если клиент просит английский (заголовок Accept-Language),
сообщения об ошибках и экспорт в Markdown переводятся тем же словарём, что и интерфейс.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

CYR = re.compile("[А-Яа-яЁё]")


class Translator:
    def __init__(self, table: dict[str, str]):
        self.table = table
        by_len = sorted(table.items(), key=lambda kv: -len(kv[0]))
        self.patterns = [(re.compile("^" + re.escape(k).replace(r"\{\}", "(.*?)") + "$", re.S), v) for k, v in by_len if "{}" in k]
        self.prefixes = [(k, v) for k, v in by_len if k[-1:].isspace() and "{}" not in k]
        self.suffixes = [(k, v) for k, v in by_len if k[:1].isspace() and "{}" not in k]

    def _lookup(self, s: str, depth: int) -> str | None:
        if s in self.table:
            return self.table[s]
        for pattern, out in self.patterns:
            m = pattern.match(s)
            if m:
                groups = iter(m.groups())
                return re.sub(r"\{\}", lambda _: self.tr(next(groups, ""), depth + 1), out)
        return None

    def tr(self, s: str, depth: int = 0) -> str:
        if not isinstance(s, str) or depth > 3 or not CYR.search(s):
            return s
        out = self._lookup(s, depth)
        if out is None:
            core = s.strip()
            hit = self._lookup(core, depth) if core != s else None
            if hit is not None:
                out = s[:len(s) - len(s.lstrip())] + hit + s[len(s.rstrip()):]
        if out is None:
            for k, v in self.prefixes:
                if s.startswith(k) and len(s) > len(k):
                    return v + self.tr(s[len(k):], depth + 1)
            for k, v in self.suffixes:
                if s.endswith(k) and len(s) > len(k):
                    return self.tr(s[:-len(k)], depth + 1) + v
        return s if out is None else out


@lru_cache(maxsize=4)
def english(web_dir: str) -> Translator:
    try:
        src = (Path(web_dir) / "static" / "en.js").read_text(encoding="utf-8")
        table = json.loads(src[src.index("export const EN = ") + len("export const EN = "):].rstrip().rstrip(";"))
    except (OSError, ValueError):
        table = {}
    return Translator(table)


def wants_english(accept_language: str | None) -> bool:
    """Первый язык в Accept-Language. Без заголовка ответ остаётся русским, как раньше."""
    first = (accept_language or "").split(",")[0].strip().lower()
    return first.startswith("en")
