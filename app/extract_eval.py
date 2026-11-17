"""Оценка качества извлечения графа: извлечённый граф против эталонного графа пакета.

У встроенных пакетов есть и документы, и граф, размеченный вручную. Прогнав извлечение по
документам, можно измерить, сколько эталонных связей найдено (полнота) и сколько найденных
связей верны (точность). Имена связей у модели свои, поэтому связи сравниваются как пары
сущностей; отдельно считается, сколько пар найдено с перевёрнутым направлением.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from .extract import _key, build_pack, extract_graph
from .packs import Pack, PackError


def _ratio(a: int, b: int) -> float:
    return round(a / b, 3) if b else 0.0


def evaluate(pack: Pack, llm=None) -> dict:
    kg, docs, _ = pack.build()
    # подложенные документы-инъекции не часть знаний пакета — извлекать граф из них не нужно
    documents = [{"name": d["id"], "text": d["text"]} for d in docs.values()]
    spelling: dict[str, str] = {}
    for node in kg.nodes.values():
        for name in {node.id, node.name, *node.aliases}:
            spelling.setdefault(_key(name), node.id)
    gold = {(e.s, e.o) for e in kg.edges}
    gold_rel = {(e.s, e.o): e.r for e in kg.edges}

    # Сравниваем сам извлечённый граф: получится ли из него набор кейсов — отдельный вопрос
    _, _, builder = extract_graph(documents, llm)
    found_nodes = {}
    for canon, name in builder.display.items():
        found_nodes[canon] = next((spelling[_key(x)] for x in [name, *builder.aliases[canon]] if _key(x) in spelling), None)
    # Модель вправе назвать связь в обратную сторону (PART_OF вместо CONTAINS) — это не ошибка, если
    # она делает так последовательно. Ошибка направления — когда внутри одной связи пары смотрят в разные стороны.
    unmatched, matched = 0, []           # matched: (эталонная пара, имя связи у модели, перевёрнута ли)
    wrong_pairs = 0
    for (es, er, eo, _doc, _date) in builder.edges:
        s, o = found_nodes.get(es), found_nodes.get(eo)
        if not s or not o:
            unmatched += 1
        elif (s, o) in gold:
            matched.append(((s, o), er, False))
        elif (o, s) in gold:
            matched.append(((o, s), er, True))
        else:
            wrong_pairs += 1
    orientation: dict[str, Counter] = defaultdict(Counter)
    naming: dict[str, Counter] = defaultdict(Counter)
    for pair, er, flipped in matched:
        orientation[gold_rel[pair]][flipped] += 1
        naming[gold_rel[pair]][er] += 1
    convention = {rel: counts.most_common(1)[0][0] for rel, counts in orientation.items()}
    correct = {pair for pair, _, flipped in matched if flipped == convention[gold_rel[pair]]}
    reversed_ = {pair for pair, _, flipped in matched if flipped != convention[gold_rel[pair]]} - correct
    pairs = {pair for pair, _, _ in matched}
    try:
        cases = build_pack("eval", documents, llm=llm)[1]["cases"] if builder.edges and llm is None else None
    except PackError:
        cases = 0
    extracted = len(pairs) + wrong_pairs + unmatched
    matched_nodes = {v for v in found_nodes.values() if v}
    gold_nodes = {n for pair in gold for n in pair}
    # одна эталонная связь — одно имя у модели? иначе генераторы распадутся на несколько связей
    consistent = sum(1 for names in naming.values() if len(names) == 1)
    return {
        "pack": pack.id, "mode": "llm" if llm else "rules", "documents": len(documents),
        "gold_edges": len(gold), "extracted_edges": extracted, "correct_edges": len(correct),
        "edge_recall": _ratio(len(correct), len(gold)), "edge_precision": _ratio(len(correct), extracted),
        "reversed_edges": len(reversed_), "edges_between_wrong_entities": wrong_pairs,
        "edges_with_unknown_entities": unmatched,
        "entity_recall": _ratio(len(matched_nodes & gold_nodes), len(gold_nodes)),
        "relation_naming_consistency": _ratio(consistent, len(naming)),
        "cases_generated": cases,   # None: с моделью набор не собирается, чтобы не платить за второй проход
    }
