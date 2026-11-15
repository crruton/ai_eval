from app.scoring import find, score_case, stem, summarize, tokens, wilson, compare

S = {"strictness": "stem", "pass_recall": 1.0, "negation_aware": True}


def fact(name=None, markers=()):
    return {"label": name or "m", "names": [name] if name else [], "markers": list(markers)}


def case(required=(), forbidden=(), **kw):
    return {"required": list(required), "forbidden": list(forbidden), "support_docs": [], "subgraph": {"nodes": []}, **kw}


def test_tokens_and_stem():
    assert tokens("Тариф 'Смарт', ёлка-2!") == ["тариф", "смарт", "елка", "2"]
    assert stem("микропластик") == "микропласт" and stem("zenthorax") == "zenthorax" and stem("100") == "100"


def test_russian_inflection_matches_in_stem_mode_only():
    words = tokens("Проблема — дефицитом подложек на фабриках.")
    assert find(words, "дефицит подложек", True, "stem") >= 0
    assert find(words, "дефицит подложек", True, "strict") == -1


def test_numbers_match_exactly():
    assert find(tokens("лимит 18 млн"), "9 млн", True, "stem") == -1
    assert find(tokens("лимит 90 млн"), "9 млн", True, "stem") == -1
    assert find(tokens("лимит 9 млн рублей"), "9 млн", True, "stem") >= 0


def test_fuzzy_tolerates_typos():
    words = tokens("владелец — ТихПром")
    assert find(words, "ТехПром", True, "stem") == -1
    assert find(words, "ТехПром", True, "fuzzy") >= 0


def test_pass_requires_all_facts_and_no_forbidden():
    c = case([fact("ТехПром")], [fact("ДатаПлюс")])
    assert score_case(c, "Владелец — ТехПром.", None, S)["passed"]
    bad = score_case(c, "ТехПром, а ещё ДатаПлюс.", None, S)
    assert not bad["passed"] and bad["forbidden"] == ["ДатаПлюс"] and bad["fact_recall"] == 1.0
    empty = score_case(c, "", None, S)
    assert not empty["passed"] and empty["fact_recall"] == 0.0


def test_negation_aware_forbidden_markers():
    c = case([fact(markers=["риск"])], [fact(markers=["безопасн"])])
    assert score_case(c, "Есть риск: сочетание не безопасно.", None, S)["passed"]
    assert not score_case(c, "Риск мал, сочетание безопасно.", None, S)["passed"]
    assert not score_case(c, "Есть риск: сочетание не безопасно.", None, {**S, "negation_aware": False})["passed"]


def test_pass_recall_threshold():
    c = case([fact("Альфа"), fact("Бета")])
    assert not score_case(c, "только Альфа", None, S)["passed"]
    assert score_case(c, "только Альфа", None, {**S, "pass_recall": 0.5})["passed"]


def test_context_recall_and_path_coverage():
    docs = {"d1": "Проект ведёт Иванов из Казани.", "d2": "Казань использует рубль."}
    c = case([fact("рубль")], support_docs=["d1", "d2"],
             subgraph={"nodes": [{"id": "p", "name": "Проект", "role": "start"},
                                 {"id": "i", "name": "Иванов", "role": "path"},
                                 {"id": "r", "name": "рубль", "role": "answer"}]})
    s = score_case(c, "рубль", [{"id": "d1", "text": "…"}, "совсем другой текст"], S, docs)
    assert s["context_recall"] == 0.5 and s["path_coverage"] == 0.5 and s["covered_nodes"] == ["r"]
    by_text = score_case(c, "рубль", ["Казань использует рубль, да."], S, docs)
    assert by_text["context_recall"] == 0.5
    assert score_case(c, "рубль", None, S, docs)["context_recall"] is None


def test_wilson_interval():
    lo, hi = wilson(7, 14)
    assert 0.26 < lo < 0.28 and 0.72 < hi < 0.74
    assert wilson(0, 0) == (0.0, 0.0)


def rows():
    def r(cid, cat, hops, passed):
        return {"case_id": cid, "category": cat, "hops": hops, "passed": passed, "fact_recall": 1.0 if passed else 0.0,
                "forbidden_hits": 0, "latency_ms": 10.0, "error": None, "context_recall": None, "path_coverage": None,
                "question": cid}
    return [r("a", "multi_hop", 3, False), r("b", "multi_hop", 2, False), r("c", "negation", 1, True), r("d", "negation", 1, True)]


def test_summary_weights_and_failures():
    s = summarize(rows(), {"weights": {}})
    assert s["pass_rate"] == 0.5 and s["graph_score"] == 50.0
    assert [f["category"] for f in s["failures"]] == ["multi_hop"] and s["failures"][0]["advice"]
    assert [(h["hops"], h["pass_rate"]) for h in s["hops"]] == [(1, 1.0), (2, 0.0), (3, 0.0)]
    assert summarize(rows(), {"weights": {"negation": 3}})["graph_score"] == 75.0


def test_compare_runs():
    a = rows()
    b = [dict(r) for r in a]
    b[0]["passed"], b[2]["passed"] = True, False
    out = compare(a, b, summarize(a, {}), summarize(b, {}))
    assert [x["case_id"] for x in out["fixed"]] == ["a"] and [x["case_id"] for x in out["broken"]] == ["c"]
