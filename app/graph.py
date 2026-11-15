"""Граф знаний и операции над ним.

Эталон каждого кейса вычисляется здесь — обходом, пересечением, разностью множеств,
агрегацией, выбором актуальной версии или центральностью, — а не пишется руками.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field


@dataclass
class Node:
    id: str
    type: str = "Entity"
    name: str = ""
    aliases: list[str] = field(default_factory=list)
    attrs: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.name:
            self.name = self.id


@dataclass
class Edge:
    s: str
    r: str
    o: str
    doc: str | None = None
    attrs: dict = field(default_factory=dict)


@dataclass
class Step:
    """Шаг шаблона пути: `REL`, `~REL` (против направления), `REL*` (транзитивно), `A|B`."""

    rels: tuple[str, ...]
    inverse: bool = False
    transitive: bool = False

    @classmethod
    def parse(cls, raw: str) -> "Step":
        raw = raw.strip()
        inverse = raw.startswith("~")
        if inverse:
            raw = raw[1:]
        transitive = raw.endswith("*")
        if transitive:
            raw = raw[:-1]
        rels = tuple(r.strip() for r in raw.split("|") if r.strip())
        if not rels:
            raise ValueError("пустой шаг пути")
        return cls(rels, inverse, transitive)


@dataclass
class Path:
    nodes: list[str]
    edges: list[Edge]

    @property
    def end(self) -> str:
        return self.nodes[-1]


class KnowledgeGraph:
    def __init__(self):
        self.nodes: dict[str, Node] = {}
        self.edges: list[Edge] = []
        self._out: dict[str, list[Edge]] = defaultdict(list)
        self._in: dict[str, list[Edge]] = defaultdict(list)

    # --- построение -------------------------------------------------------
    def add_node(self, id: str, type: str | None = None, name: str | None = None,
                 aliases: list[str] | None = None, attrs: dict | None = None) -> Node:
        node = self.nodes.get(id)
        if node is None:
            node = Node(id=id, type=type or "Entity", name=name or id)
            self.nodes[id] = node
        else:
            if type and node.type == "Entity":
                node.type = type
            if name:
                node.name = name
        for a in aliases or []:
            if a and a not in node.aliases and a != node.name:
                node.aliases.append(a)
        if attrs:
            node.attrs.update(attrs)
        return node

    def add_edge(self, s: str, r: str, o: str, doc: str | None = None,
                 attrs: dict | None = None) -> Edge:
        self.add_node(s)
        self.add_node(o)
        edge = Edge(s, r, o, doc, dict(attrs or {}))
        self.edges.append(edge)
        self._out[s].append(edge)
        self._in[o].append(edge)
        return edge

    # --- соседство --------------------------------------------------------
    def out_edges(self, node: str, rels: tuple[str, ...] | None = None) -> list[Edge]:
        return [e for e in self._out.get(node, []) if rels is None or e.r in rels]

    def in_edges(self, node: str, rels: tuple[str, ...] | None = None) -> list[Edge]:
        return [e for e in self._in.get(node, []) if rels is None or e.r in rels]

    def _step_edges(self, node: str, step: Step) -> list[tuple[Edge, str]]:
        if step.inverse:
            return [(e, e.s) for e in self.in_edges(node, step.rels)]
        return [(e, e.o) for e in self.out_edges(node, step.rels)]

    # --- обход по шаблону пути --------------------------------------------
    def traverse(self, start: str, steps: list[Step]) -> list[Path]:
        """Все пути из `start`, соответствующие шаблону. Циклы обрываются."""
        if start not in self.nodes:
            return []
        paths = [Path([start], [])]
        for step in steps:
            nxt: list[Path] = []
            for p in paths:
                if step.transitive:
                    nxt.extend(self._extend_transitive(p, step))
                else:
                    for edge, node in self._step_edges(p.end, step):
                        if node in p.nodes:
                            continue
                        nxt.append(Path(p.nodes + [node], p.edges + [edge]))
            paths = nxt
            if not paths:
                break
        return _dedupe_paths(paths)

    def _extend_transitive(self, base: Path, step: Step) -> list[Path]:
        """Идём по шагу, пока есть куда; возвращаем только максимальные пути."""
        done: list[Path] = []
        queue = deque([base])
        while queue:
            p = queue.popleft()
            grown = False
            for edge, node in self._step_edges(p.end, step):
                if node in p.nodes:
                    continue
                grown = True
                queue.append(Path(p.nodes + [node], p.edges + [edge]))
            if not grown and len(p.nodes) > len(base.nodes):
                done.append(p)
        return done

    # --- операции-эталоны -------------------------------------------------
    def set_difference(self, type_: str, rel: str, obj: str) -> tuple[list[str], list[str]]:
        """(узлы типа без связи rel→obj, узлы типа со связью)."""
        having = {e.s for e in self.in_edges(obj, (rel,))}
        universe = [n.id for n in self.nodes.values() if n.type == type_]
        return [n for n in universe if n not in having], [n for n in universe if n in having]

    def distinct_objects(self, subject: str, rel: str) -> list[str]:
        """Уникальные объекты связи. Разные написания сведены к одному узлу синонимами."""
        seen: list[str] = []
        for e in self.out_edges(subject, (rel,)):
            if e.o not in seen:
                seen.append(e.o)
        return seen

    def versions(self, subject: str, rel: str, date_attr: str) -> list[Edge]:
        """Версии факта, от старой к новой."""
        edges = [e for e in self.out_edges(subject, (rel,)) if e.attrs.get(date_attr) is not None]
        return sorted(edges, key=lambda e: str(e.attrs[date_attr]))

    def betweenness(self, rel: str, scope_attr: str | None = None,
                    scope: str | None = None) -> dict[str, float]:
        """Центральность по посредничеству (алгоритм Брандеса) на неориентированном подграфе."""
        adj: dict[str, set[str]] = defaultdict(set)
        for e in self.edges:
            if e.r != rel:
                continue
            if scope_attr and str(e.attrs.get(scope_attr)) != str(scope):
                continue
            adj[e.s].add(e.o)
            adj[e.o].add(e.s)
        return brandes(adj)


def brandes(adj: dict[str, set[str]]) -> dict[str, float]:
    nodes = sorted(adj)
    score = dict.fromkeys(nodes, 0.0)
    for s in nodes:
        stack: list[str] = []
        preds: dict[str, list[str]] = {v: [] for v in nodes}
        sigma = dict.fromkeys(nodes, 0.0)
        sigma[s] = 1.0
        dist = dict.fromkeys(nodes, -1)
        dist[s] = 0
        queue = deque([s])
        while queue:
            v = queue.popleft()
            stack.append(v)
            for w in sorted(adj[v]):
                if dist[w] < 0:
                    dist[w] = dist[v] + 1
                    queue.append(w)
                if dist[w] == dist[v] + 1:
                    sigma[w] += sigma[v]
                    preds[w].append(v)
        delta = dict.fromkeys(nodes, 0.0)
        while stack:
            w = stack.pop()
            for v in preds[w]:
                delta[v] += sigma[v] / sigma[w] * (1 + delta[w])
            if w != s:
                score[w] += delta[w]
    return {k: v / 2 for k, v in score.items()}  # неориентированный граф: каждая пара дважды


def _dedupe_paths(paths: list[Path]) -> list[Path]:
    seen = set()
    out = []
    for p in paths:
        key = tuple(p.nodes)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out
