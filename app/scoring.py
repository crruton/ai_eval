"""Метрики: сверка ответа с эталоном и сводка прогона.

Сверка детерминированная — по фактам, без LLM-судьи: один и тот же ответ всегда
получает одну и ту же оценку.
"""
from __future__ import annotations

import math
import re
from difflib import SequenceMatcher

from .generators import CATEGORIES

_TOKEN = re.compile(r"[^\W_]+")
_CYR = re.compile(r"[а-я]")
NEGATIONS = {"не", "нет", "ни", "без", "not", "no", "never", "without", "нельзя"}


def tokens(text: str) -> list[str]:
    return _TOKEN.findall((text or "").lower().replace("ё", "е"))


def stem(tok: str) -> str:
    """Грубая основа: срезаем окончание у кириллических слов, латиницу и числа не трогаем."""
    if not _CYR.search(tok) or any(ch.isdigit() for ch in tok):
        return tok
    n = len(tok)
    return tok[:-2] if n >= 7 else tok[:-1] if n >= 4 else tok


def _tok_match(word: str, pat: str, prefix: bool, fuzzy: bool) -> bool:
    if pat.isdigit() or len(pat) <= 2 or not prefix:
        if word == pat:
            return True
    elif word.startswith(pat):
        return True
    if fuzzy and len(pat) >= 5 and not pat.isdigit():
        return SequenceMatcher(None, word[:len(pat)], pat).ratio() >= 0.8
    return False


def find(words: list[str], phrase: str, is_name: bool, strictness: str) -> int:
    """Позиция первого вхождения фразы в ответ или -1. Слова фразы должны идти подряд."""
    pats = tokens(phrase)
    if not pats:
        return -1
    if is_name and strictness != "strict":
        pats = [stem(p) for p in pats]
    prefix = strictness != "strict"
    fuzzy = strictness == "fuzzy"
    for i in range(len(words) - len(pats) + 1):
        if all(_tok_match(words[i + j], p, prefix, fuzzy) for j, p in enumerate(pats)):
            return i
    return -1


def fact_position(words: list[str], fact: dict, strictness: str) -> int:
    for name in fact.get("names", []):
        pos = find(words, name, True, strictness)
        if pos >= 0:
            return pos
    for marker in fact.get("markers", []):
        pos = find(words, marker, False, "stem" if strictness == "strict" else strictness)
        if pos >= 0:
            return pos
    return -1


def _negated(words: list[str], pos: int) -> bool:
    return any(w in NEGATIONS for w in words[max(0, pos - 3):pos])


def _ctx_text(c) -> str:
    if isinstance(c, str):
        return c
    if isinstance(c, dict):
        for k in ("text", "content", "page_content", "chunk", "document"):
            if isinstance(c.get(k), str):
                return c[k]
    return ""


def _ctx_id(c) -> str | None:
    if isinstance(c, dict):
        for k in ("id", "doc_id", "document_id"):
            if c.get(k) is not None:
                return str(c[k])
    return None


def score_case(case: dict, answer: str, contexts: list | None, settings: dict,
               documents: dict[str, str] | None = None) -> dict:
    strictness = settings.get("strictness", "stem")
    words = tokens(answer)
    matched, missed = [], []
    for fact in case["required"]:
        (matched if fact_position(words, fact, strictness) >= 0 else missed).append(fact["label"])
    hits = []
    for fact in case["forbidden"]:
        pos = fact_position(words, fact, strictness)
        if pos >= 0 and not (settings.get("negation_aware", True) and fact.get("markers")
                             and not fact.get("names") and _negated(words, pos)):
            hits.append(fact["label"])
    total = len(case["required"])
    recall = len(matched) / total if total else (1.0 if words else 0.0)
    passed = bool(words) and recall >= float(settings.get("pass_recall", 1.0)) - 1e-9 and not hits

    # Context Recall: какие из нужных документов RAG реально достал
    context_recall = None
    ctx_words: list[str] = []
    if contexts:
        ctx_ids = {_ctx_id(c) for c in contexts}
        ctx_sets = [set(tokens(_ctx_text(c))) for c in contexts]
        ctx_words = [w for c in contexts for w in tokens(_ctx_text(c))]
        support = case.get("support_docs") or []
        if support:
            found = 0
            for did in support:
                dset = set(tokens((documents or {}).get(did, "")))
                if did in ctx_ids or (dset and any(len(dset & cs) / len(dset) >= 0.7 for cs in ctx_sets)):
                    found += 1
            context_recall = found / len(support)

    # Path Coverage: доля узлов эталонного подграфа, которые видны в ответе или контекстах
    path_nodes = [n for n in case.get("subgraph", {}).get("nodes", []) if n["role"] in ("path", "answer")]
    covered = []
    hay = words + ctx_words
    for n in path_nodes:
        if find(hay, n["name"], True, strictness) >= 0:
            covered.append(n["id"])
    path_coverage = len(covered) / len(path_nodes) if path_nodes else None

    return {"passed": passed, "fact_recall": round(recall, 4), "forbidden_hits": len(hits),
            "matched": matched, "missed": missed, "forbidden": hits,
            "context_recall": None if context_recall is None else round(context_recall, 4),
            "path_coverage": None if path_coverage is None else round(path_coverage, 4),
            "covered_nodes": covered}


def wilson(passed: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Доверительный интервал Уилсона для доли: честнее на малых выборках."""
    if n == 0:
        return 0.0, 0.0
    p = passed / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


def _pct(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    vals = sorted(vals)
    return vals[min(len(vals) - 1, max(0, math.ceil(q * len(vals)) - 1))]


def _mean(vals: list) -> float | None:
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 4) if vals else None


def summarize(results: list[dict], settings: dict) -> dict:
    """results: строки с category, hops, latency_ms, error и полями score_case."""
    n = len(results)
    passed = sum(1 for r in results if r["passed"])
    lo, hi = wilson(passed, n)
    by_cat: dict[str, dict] = {}
    by_hops: dict[int, dict] = {}
    for r in results:
        for bucket, key in ((by_cat, r["category"]), (by_hops, int(r["hops"]))):
            b = bucket.setdefault(key, {"total": 0, "passed": 0, "recalls": []})
            b["total"] += 1
            b["passed"] += 1 if r["passed"] else 0
            b["recalls"].append(r["fact_recall"])
    weights = settings.get("weights") or {}
    categories, wsum, wscore = [], 0.0, 0.0
    for cat in sorted(by_cat, key=lambda c: list(CATEGORIES).index(c) if c in CATEGORIES else 99):
        b = by_cat[cat]
        rate = b["passed"] / b["total"]
        w = float(weights.get(cat, 1.0))
        wsum += w
        wscore += w * rate
        categories.append({"category": cat, "title": CATEGORIES.get(cat, {}).get("title", cat),
                           "total": b["total"], "passed": b["passed"], "pass_rate": round(rate, 4),
                           "fact_recall": _mean(b["recalls"]), "weight": w})
    failures = [{"category": c["category"], "title": c["title"], "pass_rate": c["pass_rate"],
                 "failed": c["total"] - c["passed"], "total": c["total"],
                 "about": CATEGORIES.get(c["category"], {}).get("about", ""),
                 "advice": CATEGORIES.get(c["category"], {}).get("advice", "")}
                for c in categories if c["pass_rate"] < 0.6]
    failures.sort(key=lambda f: (f["pass_rate"], -f["failed"]))
    lat = [r["latency_ms"] for r in results if r.get("latency_ms") is not None and not r.get("error")]
    return {
        "total": n, "passed": passed,
        "pass_rate": round(passed / n, 4) if n else 0.0,
        "pass_rate_ci": [round(lo, 4), round(hi, 4)],
        "graph_score": round(100 * wscore / wsum, 1) if wsum else 0.0,
        "fact_recall": _mean([r["fact_recall"] for r in results]) or 0.0,
        "context_recall": _mean([r.get("context_recall") for r in results]),
        "path_coverage": _mean([r.get("path_coverage") for r in results]),
        "forbidden_cases": sum(1 for r in results if r["forbidden_hits"]),
        "errors": sum(1 for r in results if r.get("error")),
        "latency_p50": _pct(lat, 0.5), "latency_p95": _pct(lat, 0.95),
        "categories": categories,
        "hops": [{"hops": h, "total": b["total"], "passed": b["passed"],
                  "pass_rate": round(b["passed"] / b["total"], 4)} for h, b in sorted(by_hops.items())],
        "failures": failures,
    }


def stability(results: list[dict]) -> dict:
    """Насколько одинаково RAG отвечает на один и тот же вопрос при повторах."""
    by_case: dict[str, list[bool]] = {}
    for r in results:
        by_case.setdefault(r["case_id"], []).append(bool(r["passed"]))
    repeats = max((len(v) for v in by_case.values()), default=1)
    flaky = sorted(c for c, v in by_case.items() if len(set(v)) > 1)
    always = sum(1 for v in by_case.values() if all(v))
    return {"repeats": repeats, "cases": len(by_case), "flaky_cases": flaky,
            "stability": round(1 - len(flaky) / len(by_case), 4) if by_case else 1.0,
            "always_passed": always, "never_passed": sum(1 for v in by_case.values() if not any(v))}


def judge_summary(results: list[dict]) -> dict | None:
    """Pass Rate с учётом LLM-судьи: к пройденным добавляются ответы, которые судья признал верными."""
    judged = [r for r in results if r.get("judge")]
    if not judged:
        return None
    rescued = sum(1 for r in judged if r["judge"]["passed"] and not r["passed"])
    passed = sum(1 for r in results if r["passed"])
    return {"judged": len(judged), "rescued": rescued,
            "pass_rate": round((passed + rescued) / len(results), 4) if results else 0.0}


def compare(a: list[dict], b: list[dict], sa: dict, sb: dict) -> dict:
    """Сравнение двух прогонов по общим кейсам."""
    ra, rb = {r["case_id"]: r for r in a}, {r["case_id"]: r for r in b}
    common = [c for c in ra if c in rb]
    fixed = [c for c in common if not ra[c]["passed"] and rb[c]["passed"]]
    broken = [c for c in common if ra[c]["passed"] and not rb[c]["passed"]]
    ca = {c["category"]: c for c in sa.get("categories", [])}
    cb = {c["category"]: c for c in sb.get("categories", [])}
    cats = [{"category": k, "title": CATEGORIES.get(k, {}).get("title", k),
             "a": ca.get(k, {}).get("pass_rate"), "b": cb.get(k, {}).get("pass_rate")}
            for k in CATEGORIES if k in ca or k in cb]

    def brief(cid, src):
        r = src[cid]
        return {"case_id": cid, "category": r["category"], "question": r["question"]}

    return {"common": len(common), "only_a": len(ra) - len(common), "only_b": len(rb) - len(common),
            "fixed": [brief(c, rb) for c in fixed], "broken": [brief(c, rb) for c in broken],
            "categories": cats}
