#!/usr/bin/env python3
"""Насколько вердикты LLM-судьи совпадают с человеком.

Берёт размеченный набор ответов (`tools/data/judge_labels.jsonl`: вопрос, эталон, обязательные
и запрещённые факты, ответ системы и вердикт человека), задаёт судье тот же вопрос, что и сервис
во время прогона, и считает совпадение, каппу Коэна и ошибки обоих видов.

    python tools/eval_judge.py --provider anthropic --api-key sk-ant-…
    python tools/eval_judge.py --provider openai --api-key sk-… --model <модель>
    # без ключа — через заглушку tools/mock_llm.py:
    python tools/eval_judge.py --provider anthropic --api-key stub --base-url http://127.0.0.1:8790

Набор-затравка размечен разработчиком: прежде чем доверять цифрам, проверьте разметку и добавьте
ответы из своих прогонов (поле human — вердикт человека).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.llm import LLMConfig, LLMError, make_llm  # noqa: E402
from app.runner import JUDGE_SYSTEM, Verdict, judge_prompt  # noqa: E402

DATA = Path(__file__).resolve().parent / "data" / "judge_labels.jsonl"


def agreement(pairs: list[tuple[bool, bool]]) -> dict:
    """pairs: (человек, судья). Каппа Коэна учитывает совпадения, ожидаемые случайно."""
    n = len(pairs)
    if not n:
        return {"n": 0}
    tp = sum(1 for h, j in pairs if h and j)
    tn = sum(1 for h, j in pairs if not h and not j)
    fp = sum(1 for h, j in pairs if not h and j)      # судья засчитал неверный ответ — опаснее
    fn = sum(1 for h, j in pairs if h and not j)
    po = (tp + tn) / n
    pe = ((tp + fp) * (tp + fn) + (tn + fn) * (tn + fp)) / (n * n)
    kappa = 1.0 if pe == 1 else (po - pe) / (1 - pe)
    return {"n": n, "agreement": round(po, 3), "kappa": round(kappa, 3),
            "false_accept": fp, "false_reject": fn, "true_accept": tp, "true_reject": tn}


def evaluate(items: list[dict], llm) -> tuple[dict, list[dict]]:
    rows = []
    for it in items:
        case = {"question": it["question"], "gold_answer": it["gold_answer"],
                "required": [{"label": x} for x in it["required"]], "forbidden": [{"label": x} for x in it["forbidden"]]}
        v: Verdict = llm.complete(JUDGE_SYSTEM, judge_prompt(case, it["answer"]), Verdict)
        rows.append({"id": it["id"], "kind": it.get("kind", ""), "human": bool(it["human"]), "judge": bool(v.correct),
                     "reason": v.reason})
    return agreement([(r["human"], r["judge"]) for r in rows]), rows


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--provider", choices=["anthropic", "openai", "openai_compatible"], required=True)
    p.add_argument("--model", default="")
    p.add_argument("--base-url", default="")
    p.add_argument("--api-key", default=os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("OPENAI_API_KEY") or "")
    p.add_argument("--data", default=str(DATA))
    p.add_argument("--json", action="store_true")
    a = p.parse_args()
    items = [json.loads(line) for line in Path(a.data).read_text(encoding="utf-8").splitlines() if line.strip()]
    try:
        llm = make_llm(LLMConfig(a.provider, a.model, a.api_key, a.base_url), allow_private=True)
        try:
            summary, rows = evaluate(items, llm)
        finally:
            llm.close()
    except LLMError as ex:
        print(f"Ошибка модели: {ex}", file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1))
        return 0
    for r in rows:
        mark = "  " if r["human"] == r["judge"] else "≠ "
        print(f"{mark}{r['id']}  {r['kind']:<14} человек={'да ' if r['human'] else 'нет'}  судья={'да ' if r['judge'] else 'нет'}  {r['reason'][:70]}")
    print(f"\nОтветов: {summary['n']}  совпадение: {summary['agreement']:.0%}  каппа Коэна: {summary['kappa']:.2f}")
    print(f"Судья засчитал неверный ответ: {summary['false_accept']}   отклонил верный: {summary['false_reject']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
