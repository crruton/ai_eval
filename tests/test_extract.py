import json

import pytest

from app.connectors import GraphDemo
from app.extract import (Design, Entity, PassageGraph, Relation, RelationDesign, build_pack, chain_question,
                         split_passages)
from app.packs import Pack, PackError
from app.scoring import score_case

DOCS = [{"name": "plant.txt", "text": """
Насос Н-7 входит в состав Блок Б-2. Блок Б-2 входит в состав Установка У-1.
Установка У-1 расположена в городе Тобольск.

Мастер Орлов руководит Блок Б-2.
"""}]


def all_cases_solvable(raw):
    suite = Pack(raw, builtin=False).suite()
    demo = GraphDemo(suite["documents"])
    docs = {d["id"]: d["text"] for d in suite["documents"]}
    for case in suite["cases"]:
        reply = demo.ask(case)
        score = score_case(case, reply["answer"], reply["contexts"], suite["settings"], docs)
        assert score["passed"] and score["context_recall"] == 1.0, (case["question"], score)
    return suite


def test_passages_split_and_dedupe():
    text = "Первое предложение про насос. " * 40 + "\n\nВторой абзац.\n\nВторой абзац."
    parts = split_passages([{"text": text}])
    assert len(parts) > 2 and all(len(p["text"]) <= 1400 for p in parts)
    assert sum(1 for p in parts if p["text"] == "Второй абзац.") == 1


def test_rules_mode_builds_a_working_pack():
    raw, stats = build_pack("Завод", DOCS)
    assert stats["mode"] == "rules" and stats["language"] == "ru" and stats["relations"] == 4
    suite = all_cases_solvable(raw)
    by_cat = {}
    for c in suite["cases"]:
        by_cat.setdefault(c["category"], []).append(c)
    hier = by_cat["hierarchy"][0]
    assert hier["gold_answer"] == "Насос Н-7 → Блок Б-2 → Установка У-1"
    hops = {c["question"]: c["gold_answer"] for c in by_cat["multi_hop"]}
    assert hops["Назови: место расположения того, во что входит «Блок Б-2»."] == "Тобольск"
    assert hops["Назови: руководитель того, во что входит «Насос Н-7»."] == "Мастер Орлов"
    assert "directionality" in by_cat


def test_rules_mode_explains_when_nothing_is_found():
    with pytest.raises(PackError) as ex:
        build_pack("x", [{"text": "Просто текст без каких-либо распознаваемых фактов и названий."}])
    assert "режим с моделью" in ex.value.errors[0]
    with pytest.raises(PackError):
        build_pack("x", [{"text": "   "}])


class FakeLLM:
    """Отвечает как модель: сущности и связи по фрагментам, затем формулировки."""

    def __init__(self):
        self.calls = []

    def complete(self, system, user, schema):
        self.calls.append((schema.__name__, user))
        if schema is Design:
            return Design(relations=[
                RelationDesign(name="HAS_CONTRACTOR", label="подрядчик", hierarchy=False, object_phrase="подрядчик {x}",
                               object_phrase_genitive="подрядчика {x}", subject_phrase="объект, где работает {x}",
                               list_question="Перечисли всех подрядчиков {s} и укажи их точное количество."),
                RelationDesign(name="LOCATED_IN", label="находится в", hierarchy=False, object_phrase="город {x}",
                               object_phrase_genitive="города {x}", subject_phrase="то, что находится в {x}",
                               list_question="Где находится {s}? Укажи количество мест."),
                RelationDesign(name="HAS_LIMIT", label="лимит", hierarchy=False, object_phrase="лимит {x}",
                               object_phrase_genitive="лимита {x}", subject_phrase="программа с лимитом {x}",
                               list_question="broken template without slot"),
            ])
        idx = [int(x) for x in __import__("re").findall(r"\[(\d+)\]", user)]
        first = idx[0]
        return PassageGraph(
            entities=[Entity(name="ЖК Горизонт", type="construction site"), Entity(name="СпецСтрой", type="Contractor", aliases=["ООО СпецСтрой", "СпецСтрой ИТ"]),
                      Entity(name="Монолит", type="Contractor"), Entity(name="Вектор", type="Contractor"), Entity(name="Казань", type="City"),
                      Entity(name="IT-ипотека", type="Program"), Entity(name="18 млн", type="Value"), Entity(name="9 млн", type="Value")],
            relations=[Relation(subject="ЖК Горизонт", relation="has contractor", object="ООО СпецСтрой", passage=first),
                       Relation(subject="ЖК Горизонт", relation="HAS_CONTRACTOR", object="СпецСтрой ИТ", passage=first + 1),
                       Relation(subject="ЖК Горизонт", relation="HAS_CONTRACTOR", object="Монолит", passage=first + 1),
                       Relation(subject="ЖК Горизонт", relation="HAS_CONTRACTOR", object="Вектор", passage=first + 2),
                       Relation(subject="Вектор", relation="LOCATED_IN", object="Казань", passage=first + 2),
                       Relation(subject="Монолит", relation="LOCATED_IN", object="Казань", passage=first + 1),
                       Relation(subject="СпецСтрой", relation="LOCATED_IN", object="Казань", passage=first),
                       Relation(subject="IT-ипотека", relation="HAS_LIMIT", object="18 млн", date="2022-05-01", passage=first + 3),
                       Relation(subject="IT-ипотека", relation="HAS_LIMIT", object="9 млн", date="2024-08-15", passage=first + 4),
                       Relation(subject="Неизвестный", relation="HAS_LIMIT", object="Неизвестный", passage=99)])


LLM_DOCS = [{"text": "Смета ЖК Горизонт: оплата ООО «СпецСтрой» из Казани.\n\nПисьмо: ждём арматуру от СпецСтрой ИТ; Монолит из Казани залил фундамент.\n\n"
                     "Договор: компания Вектор из Казани поставит окна на ЖК Горизонт.\n\n[2022-05-01] Лимит по IT-ипотеке — 18 млн рублей.\n\n"
                     "[2024-08-15] Лимит по IT-ипотеке снижен до 9 млн рублей."}]


def test_llm_mode_merges_aliases_and_generates_graph_cases():
    llm, seen = FakeLLM(), []
    raw, stats = build_pack("Стройка", LLM_DOCS, llm=llm, progress=lambda done, total: seen.append((done, total)))
    assert stats["mode"] == "llm" and seen[-1][0] == seen[-1][1]
    assert [c[0] for c in llm.calls] == ["PassageGraph", "Design"]
    nodes = {n["id"]: n for n in raw["graph"]["nodes"]}
    assert set(nodes["СпецСтрой"]["aliases"]) == {"ООО СпецСтрой", "СпецСтрой ИТ"} and "ООО СпецСтрой" not in nodes
    assert nodes["ЖК Горизонт"]["type"] == "ConstructionSite"
    assert {e["r"] for e in raw["graph"]["edges"]} == {"HAS_CONTRACTOR", "LOCATED_IN", "HAS_LIMIT"}

    suite = all_cases_solvable(raw)
    cases = {c["category"]: c for c in suite["cases"]}
    agg = cases["aggregation"]
    assert agg["question"] == "Перечисли всех подрядчиков «ЖК Горизонт» и укажи их точное количество."
    assert agg["gold_answer"].startswith("3:")           # два написания СпецСтроя не дали дубля
    assert cases["temporal"]["gold_answer"].startswith("9 млн") and [f["label"] for f in cases["temporal"]["forbidden"]] == ["18 млн"]
    assert cases["multi_hop"]["question"] == "Назови: город подрядчика «ЖК Горизонт»." and cases["multi_hop"]["gold_answer"] == "Казань"
    # сломанный шаблон модели не попал в пакет: для HAS_LIMIT остались универсальные формулировки
    assert "broken template" not in json.dumps(raw, ensure_ascii=False)


def test_chain_question_nests_phrases_in_english():
    d = lambda n: RelationDesign(name=n, label=n, hierarchy=False, object_phrase=f"the {n} of {{x}}",  # noqa: E731
                                 object_phrase_genitive=f"the {n} of {{x}}", subject_phrase="{x}", list_question="{s}")
    assert chain_question([d("leader"), d("city")], "en") == "Name the following: the city of the leader of “{start}”."


def test_claude_client_request_shape_and_structured_output():
    """Запрос к Claude через официальный SDK: проверяем форму запроса и разбор структурированного ответа."""
    import httpx2

    from app.llm import ClaudeLLM, LLMConfig, LLMError

    seen = {}
    answer = PassageGraph(entities=[Entity(name="A", type="T")], relations=[Relation(subject="A", relation="R", object="B", passage=0)])

    def handler(request):
        seen["url"], seen["body"], seen["headers"] = str(request.url), json.loads(request.content), request.headers
        if seen.get("refuse"):
            return httpx2.Response(200, json={"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
                                              "content": [], "stop_reason": "refusal", "stop_sequence": None,
                                              "usage": {"input_tokens": 1, "output_tokens": 0}})
        return httpx2.Response(200, json={"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
                                          "content": [{"type": "text", "text": answer.model_dump_json()}], "stop_reason": "end_turn",
                                          "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 20}})

    llm = ClaudeLLM(LLMConfig("anthropic", "", api_key="sk-test"), http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))
    out = llm.complete("system prompt", "[0] text", PassageGraph)
    assert out == answer
    body = seen["body"]
    assert seen["url"].endswith("/v1/messages") and "sk-test" in " ".join(seen["headers"].values())
    assert body["model"] == "claude-opus-5-5" and body["fallbacks"] == "default" and body["cache_control"] == {"type": "ephemeral"}
    assert body["output_config"]["format"]["type"] == "json_schema" and "thinking" not in body and "temperature" not in body
    assert "server-side-fallback-2026-07-01" in seen["headers"]["anthropic-beta"]
    seen["refuse"] = True
    with pytest.raises(LLMError, match="отказалась"):
        llm.complete("s", "u", PassageGraph)
    llm.close()
