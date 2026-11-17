#!/usr/bin/env python3
"""Насколько точно сервис извлекает граф из документов.

Берёт встроенные пакеты (в них есть и документы, и граф, размеченный вручную), извлекает граф
из документов заново и сравнивает с эталоном.

    python tools/eval_extraction.py                         # режим без модели
    ANTHROPIC_API_KEY=... python tools/eval_extraction.py --provider anthropic
    OPENAI_API_KEY=... python tools/eval_extraction.py --provider openai --model <модель>
    python tools/eval_extraction.py --provider openai_compatible --base-url http://localhost:11434/v1 --model qwen2.5:7b
    # без ключа — через заглушку tools/mock_llm.py (проверяет тракт, цифры качества не значимы):
    python tools/eval_extraction.py --provider anthropic --api-key stub --base-url http://127.0.0.1:8790

Запросы к модели платные: на все десять пакетов уходит несколько десятков вызовов.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.extract_eval import evaluate  # noqa: E402
from app.llm import LLMConfig, LLMError, make_llm  # noqa: E402
from app.packs import PackError, PackRegistry  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--provider", choices=["anthropic", "openai", "openai_compatible"], help="модель; без неё — режим правил")
    p.add_argument("--model", default="")
    p.add_argument("--base-url", default="")
    p.add_argument("--api-key", default=os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("OPENAI_API_KEY") or os.environ.get("EXTRACT_API_KEY") or "")
    p.add_argument("--packs", default="", help="список пакетов через запятую (по умолчанию все)")
    p.add_argument("--json", action="store_true", help="вывести JSON вместо таблицы")
    a = p.parse_args()
    registry = PackRegistry(Path(__file__).resolve().parent.parent / "packs")
    wanted = [x.strip() for x in a.packs.split(",") if x.strip()] or sorted(registry.builtin)
    llm = make_llm(LLMConfig(a.provider, a.model, a.api_key, a.base_url), allow_private=True) if a.provider else None
    rows = []
    try:
        for pack_id in wanted:
            try:
                rows.append(evaluate(registry.builtin[pack_id], llm))
            except (PackError, LLMError) as ex:
                rows.append({"pack": pack_id, "error": getattr(ex, "errors", [str(ex)])[0]})
    finally:
        if llm:
            llm.close()
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    print(f"{'pack':<15}{'gold':>6}{'found':>7}{'recall':>8}{'precis':>8}{'revers':>8}{'entity':>8}{'naming':>8}{'cases':>7}")
    for r in rows:
        if "error" in r:
            print(f"{r['pack']:<15}  — {r['error'][:90]}")
            continue
        print(f"{r['pack']:<15}{r['gold_edges']:>6}{r['extracted_edges']:>7}{r['edge_recall']:>8.0%}{r['edge_precision']:>8.0%}"
              f"{r['reversed_edges']:>8}{r['entity_recall']:>8.0%}{r['relation_naming_consistency']:>8.0%}"
              f"{'—' if r['cases_generated'] is None else r['cases_generated']:>7}")
    ok = [r for r in rows if "error" not in r]
    if ok:
        g, c, e = sum(r["gold_edges"] for r in ok), sum(r["correct_edges"] for r in ok), sum(r["extracted_edges"] for r in ok)
        print(f"{'TOTAL':<15}{g:>6}{e:>7}{c / g:>8.0%}{(c / e if e else 0):>8.0%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
