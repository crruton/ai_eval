"""Доменные пакеты: загрузка, валидация, расширение и сборка набора кейсов."""
from __future__ import annotations

import copy
import hashlib
from pathlib import Path

import yaml

from .generators import CATEGORIES, GENERATORS, GeneratorError, generate
from .graph import KnowledgeGraph, Step

DEFAULT_SETTINGS = {
    "disabled_categories": [],
    "max_hops": 6,
    "per_category_limit": 50,
    "seed": 42,
    "strictness": "stem",       # strict | stem | fuzzy
    "pass_recall": 1.0,
    "negation_aware": True,
    "weights": {},
}
MAX_NODES, MAX_EDGES, MAX_DOCS = 5000, 20000, 20000


class PackError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def _doc_id(text: str) -> str:
    return "d-" + hashlib.sha1(text.encode()).hexdigest()[:10]


def validate(raw: dict) -> list[str]:
    """Возвращает список ошибок с путём до поля. Пустой список — пакет корректен."""
    errs: list[str] = []
    if not isinstance(raw, dict):
        return ["пакет должен быть объектом (YAML/JSON)"]
    for key in ("id", "name"):
        if not isinstance(raw.get(key), str) or not raw.get(key).strip():
            errs.append(f"{key}: обязательное строковое поле")
    onto = raw.get("ontology") or {}
    rels = onto.get("relations") or {}
    if not isinstance(rels, dict) or not rels:
        errs.append("ontology.relations: нужна хотя бы одна связь")
        rels = {}
    types = onto.get("entity_types") or {}
    graph = raw.get("graph") or {}
    node_ids = set()
    for i, n in enumerate(graph.get("nodes") or []):
        if not isinstance(n, dict) or not n.get("id"):
            errs.append(f"graph.nodes[{i}]: нужен id")
            continue
        node_ids.add(n["id"])
        if n.get("type") and types and n["type"] not in types:
            errs.append(f"graph.nodes[{i}].type: тип {n['type']!r} не описан в ontology.entity_types")
    edges = graph.get("edges") or []
    if not edges:
        errs.append("graph.edges: граф пуст")
    doc_ids = {d.get("id") for d in raw.get("documents") or [] if isinstance(d, dict)}
    for i, e in enumerate(edges):
        try:
            s, r, o, text, doc, _ = _edge_parts(e)
        except ValueError as ex:
            errs.append(f"graph.edges[{i}]: {ex}")
            continue
        if r not in rels:
            errs.append(f"graph.edges[{i}]: связь {r!r} не описана в ontology.relations")
        elif not text and not doc and not (rels[r] or {}).get("text"):
            errs.append(f"graph.edges[{i}]: нет текста документа — задайте text у ребра "
                        f"или шаблон text у связи {r!r}")
        if doc and doc not in doc_ids:
            errs.append(f"graph.edges[{i}].doc: документ {doc!r} не найден")
    for i, d in enumerate(raw.get("documents") or []):
        if not isinstance(d, dict) or not d.get("text"):
            errs.append(f"documents[{i}]: нужен text")
    gens = raw.get("generators") or []
    if not gens:
        errs.append("generators: нужен хотя бы один генератор")
    seen = set()
    for i, g in enumerate(gens):
        p = f"generators[{i}]"
        if not isinstance(g, dict):
            errs.append(f"{p}: должен быть объектом")
            continue
        if g.get("kind") not in GENERATORS:
            errs.append(f"{p}.kind: допустимо {sorted(GENERATORS)}")
        if g.get("category") not in CATEGORIES:
            errs.append(f"{p}.category: допустимо {sorted(CATEGORIES)}")
        if not g.get("id"):
            errs.append(f"{p}.id: обязателен")
        elif g["id"] in seen:
            errs.append(f"{p}.id: повтор {g['id']!r}")
        seen.add(g.get("id"))
        if not g.get("question"):
            errs.append(f"{p}.question: обязателен")
        for key in ("verdict", "forbid", "require_extra"):
            flat = [x for item in g.get(key) or [] for x in (item if isinstance(item, list) else [item])]
            if any(not isinstance(x, str) for x in flat):
                errs.append(f"{p}.{key}: маркеры должны быть строками — в YAML слова yes, no, on, off берите в кавычки")
        used = []
        for key in ("path", "forbid_path"):
            for step in g.get(key) or []:
                try:
                    used += list(Step.parse(str(step)).rels)
                except ValueError as ex:
                    errs.append(f"{p}.{key}: {ex}")
        if g.get("rel"):
            try:
                used += list(Step.parse(str(g["rel"])).rels)   # у missing связь может быть с «~»
            except ValueError as ex:
                errs.append(f"{p}.rel: {ex}")
        for r in used:
            if r not in rels:
                errs.append(f"{p}: связь {r!r} не описана в ontology.relations")
    return errs


def _edge_parts(e):
    """Ребро задаётся списком [s, r, o] / [s, r, o, text] или объектом."""
    if isinstance(e, (list, tuple)):
        if len(e) not in (3, 4):
            raise ValueError("ожидается [s, r, o] или [s, r, o, text]")
        s, r, o = (str(x) for x in e[:3])
        return s, r, o, (str(e[3]) if len(e) == 4 else None), None, {}
    if isinstance(e, dict):
        if not all(e.get(k) not in (None, "") for k in ("s", "r", "o")):
            raise ValueError("нужны s, r, o")
        return str(e["s"]), str(e["r"]), str(e["o"]), e.get("text"), e.get("doc"), dict(e.get("attrs") or {})
    raise ValueError("ребро должно быть списком или объектом")


class Pack:
    """Загруженный пакет: граф, документы, генераторы и настройки по умолчанию."""

    def __init__(self, raw: dict, builtin: bool = True, owner: str | None = None):
        errs = validate(raw)
        if errs:
            raise PackError(errs)
        self.raw = raw
        self.id: str = raw["id"]
        self.name: str = raw["name"]
        self.builtin = builtin
        self.owner = owner
        self.settings = {**DEFAULT_SETTINGS, **(raw.get("settings") or {})}

    # --- сборка -----------------------------------------------------------
    def build(self, overlay: dict | None = None):
        """(граф, документы, совместные упоминания) с учётом расширения проекта."""
        raw = self.raw
        rels = raw["ontology"]["relations"]
        kg = KnowledgeGraph()
        docs: dict[str, dict] = {}
        comentions: dict[str, list[str]] = {}
        for n in raw.get("graph", {}).get("nodes") or []:
            kg.add_node(n["id"], n.get("type"), n.get("name"), n.get("aliases"), n.get("attrs"))
        for d in raw.get("documents") or []:
            did = d.get("id") or _doc_id(d["text"])
            docs[did] = {"id": did, "text": d["text"]}
            if d.get("mentions"):
                comentions[did] = list(d["mentions"])

        def add_edge(e, source="pack"):
            s, r, o, text, doc, attrs = _edge_parts(e)
            spec = rels.get(r) or {}
            kg.add_node(s, spec.get("domain"))
            kg.add_node(o, spec.get("range"))
            if not doc:
                if not text:
                    text = spec["text"].replace("{s}", kg.nodes[s].name).replace("{o}", kg.nodes[o].name)
                doc = _doc_id(text)
                docs.setdefault(doc, {"id": doc, "text": text})
            if source != "pack":
                attrs["source"] = source
            kg.add_edge(s, r, o, doc, attrs)

        for e in raw["graph"]["edges"]:
            add_edge(e)
        for n in kg.nodes.values():        # документ, привязанный к узлу (например, оргструктура)
            if n.attrs.get("text"):
                did = _doc_id(n.attrs["text"])
                docs.setdefault(did, {"id": did, "text": n.attrs["text"]})
                n.attrs["doc"] = did

        ov = overlay or {}
        for node_id, aliases in (ov.get("aliases") or {}).items():
            if node_id in kg.nodes:
                kg.add_node(node_id, aliases=list(aliases))
        for e in ov.get("edges") or []:
            add_edge(e, source="extension")
        for d in ov.get("documents") or []:
            did = _doc_id(d["text"])
            docs.setdefault(did, {"id": did, "text": d["text"]})
        if len(kg.nodes) > MAX_NODES or len(kg.edges) > MAX_EDGES or len(docs) > MAX_DOCS:
            raise PackError([f"пакет слишком большой: лимит {MAX_NODES} узлов, {MAX_EDGES} рёбер, {MAX_DOCS} документов"])
        return kg, docs, comentions

    def suite(self, settings: dict | None = None, overlay: dict | None = None) -> dict:
        """Набор кейсов для прогона: фиксируется в прогоне целиком."""
        merged = merge_settings(self.settings, settings)
        kg, docs, comentions = self.build(overlay)
        try:
            cases = generate(kg, self.raw["generators"], merged, comentions)
        except GeneratorError as ex:
            raise PackError([str(ex)]) from ex
        # Документы, которые подкладывают сами кейсы (инъекции), входят в корпус только вместе с кейсом
        for case in cases:
            for doc in case.pop("extra_docs", []):
                docs.setdefault(doc["id"], doc)
            # документ, закрытый кейсом контроля доступа, получает список допущенных ролей
            for doc_id, allowed in case.pop("doc_acl", {}).items():
                if doc_id in docs:
                    docs[doc_id] = {**docs[doc_id], "acl": sorted(set(docs[doc_id].get("acl", [])) | set(allowed))}
        return {"pack_id": self.id, "pack_name": self.name, "settings": merged,
                "cases": cases, "documents": list(docs.values())}

    # --- описание для интерфейса -----------------------------------------
    def meta(self) -> dict:
        r = self.raw
        suite = self.suite()
        counts: dict[str, int] = {}
        for c in suite["cases"]:
            counts[c["category"]] = counts.get(c["category"], 0) + 1
        kg, docs, _ = self.build()
        return {
            "id": self.id, "name": self.name, "builtin": self.builtin,
            "domain": r.get("domain", ""), "language": r.get("language", "ru"),
            "description": r.get("description", ""), "version": r.get("version", 1),
            "i18n": r.get("i18n") if isinstance(r.get("i18n"), dict) else {},
            "cases": len(suite["cases"]), "categories": counts,
            "nodes": len(kg.nodes), "edges": len(kg.edges), "documents": len(suite["documents"]),
        }

    def detail(self) -> dict:
        kg, docs, _ = self.build()
        onto = self.raw["ontology"]
        return {
            **self.meta(),
            "settings": self.settings,
            "ontology": {
                "entity_types": [{"id": k, **(v or {})} for k, v in (onto.get("entity_types") or {}).items()],
                "relations": [{"id": k, "label": (v or {}).get("label", k), "domain": (v or {}).get("domain"),
                               "range": (v or {}).get("range")} for k, v in onto["relations"].items()],
            },
            "graph": graph_view(kg),
        }


def graph_view(kg: KnowledgeGraph, limit: int = 220) -> dict:
    nodes = list(kg.nodes.values())[:limit]
    ids = {n.id for n in nodes}
    seen, edges = set(), []
    for e in kg.edges:
        key = (e.s, e.r, e.o)
        if e.s in ids and e.o in ids and key not in seen:
            seen.add(key)
            edges.append({"s": e.s, "r": e.r, "o": e.o, "ext": e.attrs.get("source") == "extension"})
    return {"nodes": [{"id": n.id, "name": n.name, "type": n.type} for n in nodes],
            "edges": edges, "truncated": len(kg.nodes) > limit}


def merge_settings(base: dict, override: dict | None) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if k not in DEFAULT_SETTINGS or v is None:
            continue
        out[k] = {**out.get(k, {}), **v} if k == "weights" and isinstance(v, dict) else v
    out["max_hops"] = max(1, min(int(out["max_hops"]), 12))
    out["per_category_limit"] = max(1, min(int(out["per_category_limit"]), 500))
    out["pass_recall"] = max(0.1, min(float(out["pass_recall"]), 1.0))
    if out["strictness"] not in ("strict", "stem", "fuzzy"):
        out["strictness"] = "stem"
    out["disabled_categories"] = [c for c in out["disabled_categories"] if c in CATEGORIES]
    return out


def parse_overlay(pack: Pack, aliases_text: str = "", triples_text: str = "") -> tuple[dict, list[str]]:
    """Расширение из текстовых полей интерфейса.

    Синонимы:  `Сущность = синоним 1, синоним 2`
    Связи:     `субъект; СВЯЗЬ; объект; текст документа` (текст необязателен,
               если у связи в пакете есть шаблон).
    """
    errs: list[str] = []
    rels = pack.raw["ontology"]["relations"]
    kg, _, _ = pack.build()
    overlay: dict = {"aliases": {}, "edges": []}
    for i, line in enumerate(aliases_text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        if "=" not in line:
            errs.append(f"Синонимы, строка {i}: ожидается «Сущность = синоним, синоним»")
            continue
        node, rest = (x.strip() for x in line.split("=", 1))
        if node not in kg.nodes:
            errs.append(f"Синонимы, строка {i}: сущности «{node}» нет в пакете")
            continue
        vals = [a.strip() for a in rest.split(",") if a.strip()]
        if vals:
            overlay["aliases"].setdefault(node, []).extend(vals)
    for i, line in enumerate(triples_text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(";")]
        if len(parts) < 3 or not all(parts[:3]):
            errs.append(f"Связи, строка {i}: ожидается «субъект; СВЯЗЬ; объект; текст»")
            continue
        s, r, o = parts[:3]
        text = "; ".join(parts[3:]).strip()
        if r not in rels:
            errs.append(f"Связи, строка {i}: связи «{r}» нет в пакете. Доступны: {', '.join(rels)}")
            continue
        if not text and not (rels[r] or {}).get("text"):
            errs.append(f"Связи, строка {i}: для связи «{r}» нужен текст документа (4-е поле)")
            continue
        overlay["edges"].append([s, r, o, text] if text else [s, r, o])
    return overlay, errs


class PackRegistry:
    """Встроенные пакеты читаются из каталога один раз при старте."""

    def __init__(self, directory: str | Path):
        self.builtin: dict[str, Pack] = {}
        self.errors: dict[str, list[str]] = {}
        for path in sorted(Path(directory).glob("*/pack.yaml")):
            try:
                pack = Pack(yaml.safe_load(path.read_text(encoding="utf-8")))
                pack.meta()  # прогреваем: ошибки генерации должны всплыть при старте
                self.builtin[pack.id] = pack
            except (PackError, yaml.YAMLError) as ex:
                self.errors[path.parent.name] = getattr(ex, "errors", [str(ex)])

    def get(self, pack_id: str) -> Pack | None:
        return self.builtin.get(pack_id)


def load_custom(text: str, owner: str) -> Pack:
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as ex:
        raise PackError([f"не удалось разобрать YAML/JSON: {ex}"]) from ex
    pack = Pack(raw, builtin=False, owner=owner)
    pack.meta()
    return pack
