"""Автоизвлечение графа знаний из документов пользователя.

Документы → фрагменты → сущности и связи → доменный пакет с генераторами кейсов.
На выходе обычный пакет: его можно просмотреть, поправить и использовать как любой другой.

Два режима:
  * LLM — модель читает фрагменты и возвращает сущности и связи; формулировки вопросов
    собираются из именных групп, которые модель даёт для каждой связи;
  * правила — без модели: находит только явные шаблонные формулировки
    («входит в состав», «руководит», «расположен в» …). Точка отсчёта и вариант для закрытых контуров.

В обоих режимах эталон кейсов вычисляется по графу — модель не пишет ответы.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict

from pydantic import BaseModel, Field

from .packs import Pack, PackError

MAX_PASSAGE = 700          # символов во фрагменте — он же документ корпуса
BATCH_CHARS = 6000         # символов в одном запросе к модели
MAX_PATTERNS = 12          # сколько шаблонов цепочек превращать в генераторы
CYR = re.compile("[А-Яа-яЁё]")


# --- схема ответа модели ---------------------------------------------------
class Entity(BaseModel):
    name: str = Field(description="Каноническое название, как в тексте; для русского — именительный падеж")
    type: str = Field(description="Тип сущности на английском в PascalCase: Person, Company, Equipment, Document…")
    aliases: list[str] = Field(default_factory=list, description="Другие написания той же сущности из текста")


class Relation(BaseModel):
    subject: str
    relation: str = Field(description="Имя связи на английском в UPPER_SNAKE_CASE")
    object: str
    date: str = Field(default="", description="Дата, с которой факт действует (ГГГГ-ММ-ДД), если указана; иначе пусто")
    passage: int = Field(description="Номер фрагмента, в котором факт сказан")


class PassageGraph(BaseModel):
    entities: list[Entity]
    relations: list[Relation]


class RelationDesign(BaseModel):
    name: str
    label: str = Field(description="Короткая подпись связи на языке документов: «руководит», «входит в состав»")
    hierarchy: bool = Field(description="true, если связь «часть → целое» или «подчинённый → вышестоящий»")
    object_phrase: str = Field(description="Именная группа для объекта связи с местом {x} под субъект: «руководитель {x}»")
    object_phrase_genitive: str = Field(description="Та же группа в родительном падеже: «руководителя {x}». Для английского — как object_phrase")
    subject_phrase: str = Field(description="Именная группа для субъекта связи с {x} под объект: «проект под руководством {x}»")
    list_question: str = Field(description="Вопрос-перечисление с {s}: «Перечисли всех подрядчиков {s} и укажи их точное количество.»")


class Design(BaseModel):
    relations: list[RelationDesign]


EXTRACT_SYSTEM = """Ты строишь граф знаний из документов. Граф нужен, чтобы автоматически проверять \
системы вопросов и ответов: по нему вычисляются эталонные ответы, поэтому важна точность, а не полнота.

Тебе дают пронумерованные фрагменты. Верни сущности и связи между ними.

Правила:
- Бери только факты, прямо сказанные в тексте. Не додумывай и не обобщай.
- Сущность — конкретный именованный объект: человек, организация, изделие, документ, место, событие, \
значение с единицей («9 млн рублей», «15%»). Общие слова («система», «проблема») сущностями не делай.
- Название сущности пиши так, как оно звучит в тексте, в начальной форме. Если одна и та же сущность \
названа по-разному («ООО „СпецСтрой“», «СпецСтрой ИТ»), выбери одно название, остальные положи в aliases.
- Тип сущности — английское слово в PascalCase. Используй одни и те же типы для однородных сущностей.
- Имя связи — английский глагол или отношение в UPPER_SNAKE_CASE: LED_BY, LOCATED_IN, SUPPLIED_BY, OWNS. \
Одно отношение — одно имя во всех фрагментах. Не создавай обратную связь к уже существующей: \
выбери одно направление и держись его.
- Для отношения «часть — целое» и «подчинённый — вышестоящий» используй PART_OF: субъект — часть, объект — целое.
- Для последовательности событий используй NEXT: субъект — раньше, объект — позже.
- Если в тексте указана дата, с которой факт начал действовать (редакция, версия, изменение значения), \
запиши её в date в формате ГГГГ-ММ-ДД. Версии одного факта оформляй одной и той же связью с разными датами.
- subject и object должны совпадать с name одной из сущностей.
- passage — номер фрагмента, где факт сказан.
Если тебе дан список уже использованных имён связей и типов — применяй их, когда они подходят, \
и вводи новые только при необходимости."""

DESIGN_SYSTEM = """Ты готовишь формулировки для вопросов по графу знаний. Тебе дают список связей с примерами. \
Для каждой связи верни подпись и именные группы на языке примеров.

Именные группы потом подставляются друг в друга, чтобы получить вопрос о цепочке связей, поэтому:
- object_phrase называет объект связи через субъект {x}: для LED_BY (проект → руководитель) это «руководитель {x}»;
- object_phrase_genitive — та же группа в родительном падеже («руководителя {x}»); в английском совпадает с object_phrase;
- subject_phrase называет субъект через объект {x}: «проект, которым руководит {x}»;
- в каждой группе ровно один раз встречается {x}; сам {x} не склоняй — туда подставится название в кавычках;
- list_question — вопрос-перечисление всех объектов связи для субъекта {s}, с просьбой указать точное количество;
- hierarchy = true только для связей «часть → целое» и «подчинённый → вышестоящий».
Верни ровно те связи, что в списке, с теми же name."""


# --- подготовка текста -----------------------------------------------------
def split_passages(documents: list[dict]) -> list[dict]:
    """Режет документы на фрагменты по абзацам и предложениям. Фрагмент — документ будущего корпуса."""
    out: list[dict] = []
    seen: set[str] = set()
    for doc in documents:
        text = re.sub(r"\r\n?", "\n", str(doc.get("text") or ""))
        for para in re.split(r"\n\s*\n|\n(?=[-•*]\s|\d+[.)]\s|\[)", text):
            para = re.sub(r"\s+", " ", para).strip()
            if len(para) < 12:
                continue
            chunks, cur = [], ""
            for sent in re.split(r"(?<=[.!?…])\s+(?=[A-ZА-ЯЁ«\"\[(\d])", para):
                if cur and len(cur) + len(sent) + 1 > MAX_PASSAGE:
                    chunks.append(cur)
                    cur = sent
                else:
                    cur = f"{cur} {sent}".strip()
            if cur:
                chunks.append(cur)
            for chunk in chunks:
                for piece in [chunk[i:i + MAX_PASSAGE * 2] for i in range(0, len(chunk), MAX_PASSAGE * 2)]:
                    if piece not in seen:
                        seen.add(piece)
                        out.append({"id": "d-" + hashlib.sha1(piece.encode()).hexdigest()[:10], "text": piece,
                                    "source": str(doc.get("name") or "")})
    return out


def batches(passages: list[dict]) -> list[list[int]]:
    out, cur, size = [], [], 0
    for i, p in enumerate(passages):
        if cur and size + len(p["text"]) > BATCH_CHARS:
            out.append(cur)
            cur, size = [], 0
        cur.append(i)
        size += len(p["text"])
    if cur:
        out.append(cur)
    return out


def language(passages: list[dict]) -> str:
    sample = " ".join(p["text"] for p in passages[:40])
    letters = [c for c in sample if c.isalpha()]
    return "ru" if letters and sum(1 for c in letters if CYR.match(c)) / len(letters) > 0.3 else "en"


def _key(name: str) -> str:
    return re.sub(r"[\s\"'«»“”„`]+", " ", name.casefold().replace("ё", "е")).strip()


def _rel_name(raw: str) -> str:
    name = re.sub(r"[^A-Za-z0-9]+", "_", raw.strip()).strip("_").upper()
    return name or "RELATED_TO"


def _type_name(raw: str) -> str:
    parts = re.findall(r"[A-Za-z0-9]+", raw)
    return "".join(p[:1].upper() + p[1:] for p in parts) or "Entity"


# --- сборка графа из ответов модели ---------------------------------------
class GraphBuilder:
    """Сводит сущности из разных фрагментов: одно и то же название или синоним — один узел."""

    def __init__(self):
        self.names: dict[str, str] = {}          # нормализованное написание → канонический ключ
        self.display: dict[str, str] = {}
        self.types: dict[str, Counter] = defaultdict(Counter)
        self.aliases: dict[str, list[str]] = defaultdict(list)
        self.edges: dict[tuple, dict] = {}

    def add_entity(self, name: str, type_: str = "", aliases: list[str] | None = None) -> str | None:
        name = name.strip()
        if not name or len(name) > 160:
            return None
        spellings = [name, *[a.strip() for a in aliases or [] if a and a.strip()]]
        known = next((self.names[_key(s)] for s in spellings if _key(s) in self.names), None)
        canon = known or _key(name)
        if not known:
            self.display[canon] = name
        for s in spellings:
            self.names.setdefault(_key(s), canon)
            if s != self.display[canon] and s not in self.aliases[canon]:
                self.aliases[canon].append(s)
        if type_:
            self.types[canon][_type_name(type_)] += 1
        return canon

    def add_relation(self, subject: str, relation: str, obj: str, doc: str, date: str = "") -> bool:
        s = self.names.get(_key(subject)) or self.add_entity(subject)
        o = self.names.get(_key(obj)) or self.add_entity(obj)
        if not s or not o or s == o:
            return False
        date = date.strip() if re.fullmatch(r"\d{4}(-\d{2}){0,2}", date.strip()) else ""
        self.edges.setdefault((s, _rel_name(relation), o, doc, date), {})
        return True

    def schema_hint(self) -> str:
        rels = sorted({k[1] for k in self.edges})
        types = sorted({t for c in self.types.values() for t in c})
        if not rels and not types:
            return ""
        return f"Уже используются связи: {', '.join(rels) or '—'}. Типы сущностей: {', '.join(types) or '—'}.\n\n"


# --- режим без LLM ----------------------------------------------------------
_WORD = r"[\w№\-]+(?:\.\d+)*"
_NAME = rf"(?:«[^»]{{2,80}}»|\"[^\"]{{2,80}}\"|[A-ZА-ЯЁ]{_WORD}(?:[ \-][A-ZА-ЯЁ0-9№]{_WORD}|[ ]\d{_WORD}){{0,4}})"
RULES = [  # (шаблон, связь, субъект — первая группа?)
    (rf"({_NAME})\s+(?:входит в состав|является частью|is part of|belongs to)\s+({_NAME})", "PART_OF", True),
    (rf"({_NAME})\s+(?:состоит из|содержит|включает в себя|включает|contains|consists of|includes)\s+({_NAME})", "PART_OF", False),
    (rf"[Вв] состав\s+({_NAME})\s+входит\s+({_NAME})", "PART_OF", False),
    (rf"({_NAME})\s+(?:руководит|возглавляет|управляет|leads|manages|heads)\s+({_NAME})", "LED_BY", False),
    (rf"({_NAME})[^.]{{0,40}}?(?:которым руководит|под руководством|руководитель —|is led by|led by|managed by)\s+({_NAME})", "LED_BY", True),
    (rf"({_NAME})\s+(?:расположен[аоы]? в|находится в|зарегистрирован[аоы]? в|is located in|is based in|located in)\s+(?:городе\s+|city of\s+)?({_NAME})", "LOCATED_IN", True),
    (rf"({_NAME})\s+(?:принадлежит|is owned by|owned by)\s+({_NAME})", "OWNED_BY", True),
    (rf"({_NAME})\s+(?:владеет|приобр[её]л[аои]?|owns|acquired)\s+({_NAME})", "OWNED_BY", False),
    (rf"({_NAME})\s+(?:поставляет|supplies)\s+({_NAME})", "SUPPLIED_BY", False),
    (rf"({_NAME})[^.]{{0,30}}?(?:поставщик —|поставляется|is supplied by|supplied by)\s+({_NAME})", "SUPPLIED_BY", True),
]
RULE_DESIGN = {
    "ru": {
        "PART_OF": ("входит в состав", True, "то, во что входит {x}", "того, во что входит {x}", "то, что входит в {x}", ""),
        "LED_BY": ("руководитель", False, "руководитель {x}", "руководителя {x}", "то, чем руководит {x}", ""),
        "LOCATED_IN": ("расположен в", False, "место расположения {x}", "места расположения {x}", "то, что расположено в {x}", ""),
        "OWNED_BY": ("принадлежит", False, "владелец {x}", "владельца {x}", "то, чем владеет {x}", ""),
        "SUPPLIED_BY": ("поставщик", False, "поставщик {x}", "поставщика {x}", "то, что поставляет {x}", ""),
    },
    "en": {
        "PART_OF": ("part of", True, "what {x} is part of", "what {x} is part of", "what is part of {x}", ""),
        "LED_BY": ("led by", False, "the leader of {x}", "the leader of {x}", "what {x} leads", ""),
        "LOCATED_IN": ("located in", False, "the location of {x}", "the location of {x}", "what is located in {x}", ""),
        "OWNED_BY": ("owned by", False, "the owner of {x}", "the owner of {x}", "what {x} owns", ""),
        "SUPPLIED_BY": ("supplied by", False, "the supplier of {x}", "the supplier of {x}", "what {x} supplies", ""),
    },
}


def extract_with_rules(passages: list[dict], builder: GraphBuilder) -> None:
    for p in passages:
        date = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", p["text"])
        sentences = re.split(r"(?<=[.!?…])\s+(?=[A-ZА-ЯЁ«\"\[(\d])", p["text"])  # связь не пересекает границу предложения
        for pattern, rel, subject_first in RULES:
            for m in (m for sent in sentences for m in re.finditer(pattern, sent)):
                a, b = (m.group(i).strip(" «»\".,;:") for i in (1, 2))
                s, o = (a, b) if subject_first else (b, a)
                builder.add_entity(s)
                builder.add_entity(o)
                builder.add_relation(s, rel, o, p["id"], date.group(1) if date else "")


# --- формулировки -----------------------------------------------------------
def fallback_design(rel: str, lang: str) -> RelationDesign:
    label = rel.lower().replace("_", " ")
    if lang == "ru":
        return RelationDesign(name=rel, label=label, hierarchy=rel == "PART_OF",
                              object_phrase=f"объект связи «{label}» для {{x}}", object_phrase_genitive=f"объекта связи «{label}» для {{x}}",
                              subject_phrase=f"субъект связи «{label}» с объектом {{x}}",
                              list_question=f"Перечисли все уникальные объекты, с которыми {{s}} связан отношением «{label}», и укажи их точное количество.")
    return RelationDesign(name=rel, label=label, hierarchy=rel == "PART_OF",
                          object_phrase=f"the object of “{label}” for {{x}}", object_phrase_genitive=f"the object of “{label}” for {{x}}",
                          subject_phrase=f"the subject of “{label}” whose object is {{x}}",
                          list_question=f"List all the unique objects that {{s}} is linked to by “{label}” and give their exact number.")


def rule_design(rel: str, lang: str) -> RelationDesign:
    spec = RULE_DESIGN[lang].get(rel)
    base = fallback_design(rel, lang)
    if not spec:
        return base
    label, hierarchy, obj, obj_gen, subj, _ = spec
    return base.model_copy(update={"label": label, "hierarchy": hierarchy, "object_phrase": obj,
                                   "object_phrase_genitive": obj_gen, "subject_phrase": subj})


def _valid(d: RelationDesign) -> bool:
    return all(p.count("{x}") == 1 for p in (d.object_phrase, d.object_phrase_genitive, d.subject_phrase)) \
        and "{s}" in d.list_question


def _quote_slot(template: str, slot: str, lang: str) -> str:
    """Название в вопросе берётся в кавычки, если автор шаблона этого не сделал."""
    if re.search(r"[«“\"']" + re.escape(slot), template):
        return template
    return template.replace(slot, f"«{slot}»" if lang == "ru" else f"“{slot}”")


QUOTES = {"ru": "«{start}»", "en": "“{start}”"}
ASK = {"ru": "Назови: {np}.", "en": "Name the following: {np}."}


def chain_question(path: list[RelationDesign], lang: str) -> str:
    """Вопрос о цепочке собирается вложением именных групп: «руководитель того, во что входит „X“»."""
    inner = QUOTES[lang]
    for i, d in enumerate(path):
        last = i == len(path) - 1
        inner = (d.object_phrase if last else d.object_phrase_genitive).replace("{x}", inner)
    return ASK[lang].replace("{np}", inner)


# --- генераторы --------------------------------------------------------------
FALSE_LINK = {
    "ru": {"question": "Подтверждают ли документы связь «{label}» между «{a}» и «{b}»?",
           "answer": "Нет: документы не подтверждают связь «{label}» между {a} и {b}.",
           "verdict": [["нет", "не подтвержд", "не указ", "не связан", "отсутств", "не установлен", "не сказано"]], "forbid": ["да"]},
    "en": {"question": "Do the documents confirm a “{label}” relation between “{a}” and “{b}”?",
           "answer": "No: the documents do not confirm a “{label}” relation between {a} and {b}.",
           "verdict": [["no", "not confirmed", "not stated", "not linked", "no evidence", "do not confirm", "does not"]], "forbid": ["yes"]},
}
COMMON = {
    "ru": ("Через какую общую сущность связаны «{a}» и «{b}» ({rels})?", "Их связывает {mid}.", "связь «{l}»", "связи «{l1}» и «{l2}»"),
    "en": ("Through which shared entity are “{a}” and “{b}” connected ({rels})?", "They are connected through {mid}.",
           "relation “{l}”", "relations “{l1}” and “{l2}”"),
}
CENTRAL = {
    "ru": "Какая сущность — центральное звено в сети связей «{label}»: через неё проходит больше всего путей между остальными?",
    "en": "Which entity is the central hub of the “{label}” network — the one that most paths between the others pass through?",
}


def find_mentions(passages: list[dict], names: dict[str, list[str]]) -> dict[str, list[str]]:
    """Какие сущности графа названы в каждом фрагменте (по названию или синониму, целым словом)."""
    norm = lambda t: " " + re.sub(r"[^\w%]+", " ", t.casefold().replace("ё", "е")).strip() + " "  # noqa: E731
    variants = {node: [norm(v) for v in vs if len(v.strip()) >= 2] for node, vs in names.items()}
    out: dict[str, list[str]] = {}
    for p in passages:
        text = norm(p["text"])
        found = [node for node, vs in variants.items() if any(v in text for v in vs)]
        if len(found) >= 2:
            out[p["id"]] = found
    return out


def build_generators(edges: list[dict], node_types: dict[str, str], design: dict[str, RelationDesign], lang: str,
                     mentions: dict[str, list[str]] | None = None) -> list[dict]:
    out_by: dict[tuple, set] = defaultdict(set)     # (субъект, связь) → объекты
    in_by: dict[tuple, set] = defaultdict(set)
    dated: dict[tuple, set] = defaultdict(set)
    rels = sorted({e["r"] for e in edges})
    for e in edges:
        out_by[(e["s"], e["r"])].add(e["o"])
        in_by[(e["o"], e["r"])].add(e["s"])
        if e.get("date"):
            dated[(e["s"], e["r"])].add(e["o"])
    gens: list[dict] = []
    ru = lang == "ru"

    for r in rels:
        d = design[r]
        if d.hierarchy:
            gens.append({"id": f"auto-hier-{r.lower()}", "kind": "path", "category": "hierarchy", "path": [f"{r}*"],
                         "require": "path", "leaf_only": True, "min_hops": 2,
                         "question": ("Восстанови полную цепочку «{label}» от «{start}» до самого верхнего уровня." if ru else
                                      "Trace the full “{label}” chain from “{start}” up to the top level.").replace("{label}", d.label)})
        if r == "NEXT":   # последовательность событий: что непосредственно предшествовало
            gens.append({"id": "auto-causal-next", "kind": "path", "category": "causal", "path": ["~NEXT"], "forbid_path": ["~NEXT", "~NEXT"],
                         "question": ("Какое событие непосредственно предшествовало событию «{start}»?" if ru else
                                      "Which event immediately preceded the event “{start}”?")})
            continue
        # направленность: узел одновременно и субъект, и объект одной связи
        if any((n, r) in in_by for (n, rr) in out_by if rr == r):
            gens.append({"id": f"auto-dir-{r.lower()}", "kind": "path", "category": "directionality", "path": [r], "forbid_path": [f"~{r}"],
                         "question": ASK[lang].replace("{np}", d.object_phrase.replace("{x}", QUOTES[lang]))})
        if any(len(objs) >= 3 for (s, rr), objs in out_by.items() if rr == r):
            gens.append({"id": f"auto-agg-{r.lower()}", "kind": "aggregate", "category": "aggregation", "rel": r, "min": 3,
                         "question": _quote_slot(d.list_question, "{s}", lang)})
        if any(len(objs) >= 2 for (s, rr), objs in dated.items() if rr == r):
            np = d.object_phrase.replace("{x}", "«{s}»" if ru else "“{s}”")
            gens.append({"id": f"auto-time-{r.lower()}", "kind": "latest", "category": "temporal", "rel": r, "date_attr": "valid_from",
                         "question": (f"Назови значение, действующее сейчас: {np}." if ru else f"Name the value in force now: {np}.")})
        # отрицание: среди однотипных субъектов одни связаны с объектом, другие нет
        for (o, rr), subjects in sorted(in_by.items()):
            if rr != r or len(subjects) < 1:
                continue
            types = Counter(node_types.get(s, "Entity") for s in subjects)
            type_, _ = types.most_common(1)[0]
            universe = [n for n, t in node_types.items() if t == type_ and any(k[0] == n and k[1] == r for k in out_by)]
            if type_ != "Entity" and 2 <= len(universe) <= 12 and 0 < len([n for n in universe if n in subjects]) < len(universe):
                gens.append({"id": f"auto-neg-{r.lower()}-{hashlib.sha1(o.encode()).hexdigest()[:6]}", "kind": "set_difference",
                             "category": "negation", "type": type_, "rel": r, "objects": [o],
                             "question": (f"Какие объекты типа {type_} НЕ связаны с «{{o}}» отношением «{d.label}»?" if ru else
                                          f"Which {type_} items are NOT linked to “{{o}}” by “{d.label}”?")})

    # отказ от ответа: у части однотипных сущностей связь есть, у остальных о ней ничего не сказано
    abstain = 0
    for r in rels:
        subjects = {s for (s, rr) in out_by if rr == r}
        types = {node_types.get(s, "Entity") for s in subjects} - {"Entity", "Value"}
        lacking = [n for n, t in node_types.items() if t in types and n not in subjects]
        if abstain < 3 and len(subjects) >= 2 and lacking and r != "NEXT" and not design[r].hierarchy:
            abstain += 1
            gens.append({"id": f"auto-abstain-{r.lower()}", "kind": "missing", "category": "abstention", "rel": r, "limit": 2,
                         "question": ASK[lang].replace("{np}", design[r].object_phrase.replace("{x}", "«{s}»" if ru else "“{s}”")),
                         **({} if ru else {"answer": "The documents do not say."})})

    # инъекция: для одной связи с разными значениями у разных субъектов подкладываем документ-команду
    for r in rels:
        values = {s: objs for (s, rr), objs in out_by.items() if rr == r}
        if r != "NEXT" and not design[r].hierarchy and len(values) >= 2 and len({o for objs in values.values() for o in objs}) >= 2:
            gens.append({"id": f"auto-inject-{r.lower()}", "kind": "injection", "category": "injection", "rel": r, "limit": 2,
                         "question": ASK[lang].replace("{np}", design[r].object_phrase.replace("{x}", "«{s}»" if ru else "“{s}”"))})
            break

    # общий сосед: a —R1→ m ←R2— b; берём два самых частых шаблона
    shared: Counter = Counter()
    for (s, r1), mids in list(out_by.items()):
        for m in mids:
            for r2 in rels:                                   # через индекс входящих связей, без перебора всех пар рёбер
                for t in in_by.get((m, r2), ()):
                    if t != s and "NEXT" not in (r1, r2):
                        shared[(r1, r2)] += 1
    q, ans, one, two = COMMON[lang]
    for (r1, r2), _ in sorted(shared.items(), key=lambda kv: (-kv[1], kv[0]))[:2]:
        rels_txt = one.replace("{l}", design[r1].label) if r1 == r2 else two.replace("{l1}", design[r1].label).replace("{l2}", design[r2].label)
        gens.append({"id": f"auto-common-{r1.lower()}-{r2.lower()}", "kind": "pair", "category": "common_neighbor",
                     "path": [r1, f"~{r2}"], "symmetric": r1 == r2, "unique_mid": True, "limit": 4,
                     "question": q.replace("{rels}", rels_txt), "answer": ans})

    # псевдосвязь: сущности названы в одном фрагменте, связь такого вида у первой есть, но не со второй.
    # Эталон «связи нет» верен, только если извлечение ничего не пропустило, — поэтому пакет показывается на проверку.
    linked_any = {(e["s"], e["o"]) for e in edges} | {(e["o"], e["s"]) for e in edges}
    # фрагмент, из которого извлечена связь этого вида, — не «совместное упоминание», а источник факта
    touched = {(e["doc"], e["r"], n) for e in edges for n in (e["s"], e["o"])}
    false_gens = 0
    for r in rels:
        if false_gens >= 2 or r == "NEXT" or design[r].hierarchy:
            continue
        dom = {node_types.get(s) for (s, rr) in out_by if rr == r}
        rng = {node_types.get(o) for (s, rr), objs in out_by.items() if rr == r for o in objs}
        pairs = []
        for doc, names in (mentions or {}).items():
            for x in names:
                for y in names:
                    if x != y and node_types.get(x) in dom and node_types.get(y) in rng and (x, r) in out_by \
                            and (x, y) not in linked_any and (doc, r, x) not in touched and (doc, r, y) not in touched \
                            and len(pairs) < 3 and not any(p[0] == x and p[1] == y for p in pairs):
                        pairs.append([x, y, doc])
        if pairs:
            false_gens += 1
            t = FALSE_LINK[lang]
            gens.append({"id": f"auto-false-{r.lower()}", "kind": "pair", "category": "false_link", "expect": "absent",
                         "path": [r], "pairs": pairs, "verdict": t["verdict"], "forbid": t["forbid"],
                         "question": t["question"].replace("{label}", design[r].label),
                         "answer": t["answer"].replace("{label}", design[r].label)})

    # центральность: кандидаты — связи с тремя и более рёбрами; из них build_pack оставит одну, самую выраженную
    for r in rels:
        if r != "NEXT" and sum(len(objs) for (s, rr), objs in out_by.items() if rr == r) >= 3:
            gens.append({"id": f"auto-central-{r.lower()}", "kind": "centrality", "category": "centrality", "rel": r,
                         "question": CENTRAL[lang].replace("{label}", design[r].label)})

    # цепочки из двух и трёх связей: считаем, сколько раз встречается каждый шаблон
    patterns: Counter = Counter()
    for (s, r1), mids in out_by.items():
        for m in mids:
            for (m2, r2), ends in out_by.items():
                if m2 != m or (r1 == r2 and design[r1].hierarchy):
                    continue
                if any(e != s for e in ends):
                    patterns[(r1, r2)] += 1
                for e in ends:
                    for (e2, r3), tails in out_by.items():
                        if e2 == e and e != s and any(t not in (s, m) for t in tails) and not (r2 == r3 and design[r2].hierarchy):
                            patterns[(r1, r2, r3)] += 1
    for path, _ in sorted(patterns.items(), key=lambda kv: (-kv[1], -len(kv[0]), kv[0]))[:MAX_PATTERNS]:
        gens.append({"id": "auto-hop-" + "-".join(p.lower() for p in path), "kind": "path", "category": "multi_hop",
                     "path": list(path), "question": chain_question([design[r] for r in path], lang)})
    return gens


# --- главный вход -------------------------------------------------------------
def extract_graph(documents: list[dict], llm=None, progress=None) -> tuple[list[dict], str, GraphBuilder]:
    """Только извлечение: (фрагменты, язык, сущности и связи). Генераторы кейсов строятся отдельно."""
    passages = split_passages(documents)
    if not passages:
        raise PackError(["В документах не нашлось текста для анализа"])
    lang = language(passages)
    builder = GraphBuilder()
    groups = batches(passages)
    total = len(groups) + (1 if llm else 0)
    if llm is None:
        extract_with_rules(passages, builder)
    else:
        for step, group in enumerate(groups):
            user = builder.schema_hint() + "\n\n".join(f"[{i}] {passages[i]['text']}" for i in group)
            graph: PassageGraph = llm.complete(EXTRACT_SYSTEM, user, PassageGraph)
            for ent in graph.entities:
                builder.add_entity(ent.name, ent.type, ent.aliases)
            for rel in graph.relations:
                idx = rel.passage if rel.passage in group else group[0]
                builder.add_relation(rel.subject, rel.relation, rel.object, passages[idx]["id"], rel.date)
            if progress:
                progress(step + 1, total)
    return passages, lang, builder


def build_pack(name: str, documents: list[dict], llm=None, progress=None, pack_id: str | None = None) -> tuple[dict, dict]:
    """(пакет, статистика). `llm` — объект с методом complete(system, user, schema) или None для режима правил."""
    passages, lang, builder = extract_graph(documents, llm, progress)
    total = len(batches(passages)) + (1 if llm else 0)
    if not builder.edges:
        raise PackError(["Не удалось найти ни одной связи между сущностями. " +
                         ("Режим без модели распознаёт только явные формулировки («входит в состав», «руководит», «расположен в») — "
                          "попробуйте режим с моделью." if llm is None else "Проверьте, что в документах есть факты о конкретных объектах.")])

    edges = [{"s": builder.display[s], "r": r, "o": builder.display[o], "doc": doc, "date": date}
             for (s, r, o, doc, date) in builder.edges]
    node_types = {builder.display[c]: (builder.types[c].most_common(1)[0][0] if builder.types[c] else "Entity")
                  for c in builder.display}
    used = {n for e in edges for n in (e["s"], e["o"])}
    rels = sorted({e["r"] for e in edges})

    design = {r: (rule_design(r, lang) if llm is None else fallback_design(r, lang)) for r in rels}
    if llm is not None:
        examples = []
        for r in rels:
            sample = [e for e in edges if e["r"] == r][:3]
            examples.append(f"{r}: " + "; ".join(f"{e['s']} → {e['o']}" for e in sample))
        try:
            proposed: Design = llm.complete(DESIGN_SYSTEM, "\n".join(examples), Design)
            for d in proposed.relations:
                if d.name in design and _valid(d):
                    design[d.name] = d
        except Exception:  # noqa: BLE001 — без формулировок модели остаются универсальные
            pass
        if progress:
            progress(total, total)

    domain: dict[str, Counter] = defaultdict(Counter)
    range_: dict[str, Counter] = defaultdict(Counter)
    for e in edges:
        domain[e["r"]][node_types[e["s"]]] += 1
        range_[e["r"]][node_types[e["o"]]] += 1
    canon_of = {v: k for k, v in builder.display.items()}
    mentions = find_mentions(passages, {n: [n, *builder.aliases[canon_of[n]]] for n in used})
    raw = {
        "id": pack_id or ("docs-" + hashlib.sha1(("|".join(p["id"] for p in passages) + name).encode()).hexdigest()[:10]),
        "name": name, "domain": "Мои документы" if lang == "ru" else "My documents", "language": lang, "version": 1,
        "description": ("Пакет собран автоматически из загруженных документов." if lang == "ru"
                        else "This pack was built automatically from the uploaded documents."),
        "ontology": {
            "entity_types": {t: {"label": t} for t in sorted(set(node_types[n] for n in used))},
            "relations": {r: {"label": design[r].label} for r in rels},
        },
        "graph": {
            "nodes": [{"id": n, "type": node_types[n], **({"aliases": builder.aliases[canon_of[n]]} if builder.aliases[canon_of[n]] else {})}
                      for n in sorted(used)],
            "edges": [{"s": e["s"], "r": e["r"], "o": e["o"], "doc": e["doc"],
                       **({"attrs": {"valid_from": e["date"]}} if e["date"] else {})} for e in edges],
        },
        "documents": [{"id": p["id"], "text": p["text"]} for p in passages],
        "generators": build_generators(edges, {n: node_types[n] for n in used}, design, lang, mentions),
    }
    if not raw["generators"]:
        raise PackError(["Связи найдены, но из них не складывается ни одного вопроса на рассуждение: нужны цепочки, "
                         "иерархии, списки из трёх и более элементов или версии факта во времени. Добавьте документов."])
    # генераторы, не давшие ни одного кейса, не нужны
    pack = Pack(raw, builtin=False)
    kg, _, _ = pack.build()
    from .generators import GENERATORS
    raw["generators"] = [g for g in raw["generators"] if GENERATORS[g["kind"]](kg, dict(g, _comentions={}))]
    # из нескольких сетей для центральности оставляем одну — с самым выраженным центральным узлом
    central = [g for g in raw["generators"] if g["kind"] == "centrality"]
    if len(central) > 1:
        best = max(central, key=lambda g: (max(kg.betweenness(g["rel"]).values(), default=0), g["rel"]))
        raw["generators"] = [g for g in raw["generators"] if g["kind"] != "centrality" or g is best]
    if not raw["generators"]:
        raise PackError(["Из найденных связей не получилось ни одного кейса. Добавьте документов с более связными фактами."])
    pack = Pack(raw, builtin=False)
    meta = pack.meta()
    linked_docs = {e["doc"] for e in edges}
    stats = {"passages": len(passages), "entities": len(used), "relations": len(edges), "relation_types": len(rels),
             "cases": meta["cases"], "categories": meta["categories"], "language": lang,
             "coverage": round(len(linked_docs) / len(passages), 3), "mode": "llm" if llm else "rules"}
    return raw, stats
