// Package graphops содержит детерминированные графовые операции кейсов 1–14.
// Все функции чистые: одинаковый граф и параметры дают одинаковый результат.
package graphops

import "sort"

// Spec — граф кейса в формате набора (YAML) и запроса сервиса (JSON).
type Spec struct {
	Undirected bool   `yaml:"undirected" json:"undirected"`
	Nodes      []Node `yaml:"nodes" json:"nodes"`
	Edges      []Edge `yaml:"edges" json:"edges"`
}

// Node — узел с произвольными атрибутами (type, history и т. п.).
type Node struct {
	ID    string         `yaml:"id" json:"id"`
	Attrs map[string]any `yaml:"attrs,omitempty" json:"attrs,omitempty"`
}

// Edge — ребро с типом связи.
type Edge struct {
	Source   string `yaml:"source" json:"source"`
	Target   string `yaml:"target" json:"target"`
	Relation string `yaml:"relation" json:"relation"`
}

// Triple — ребро в виде тройки (источник, связь, цель).
type Triple struct {
	Source   string `json:"source"`
	Relation string `json:"relation"`
	Target   string `json:"target"`
}

// Graph — внутреннее представление с упорядоченным обходом.
type Graph struct {
	directed bool
	attrs    map[string]map[string]any
	succ     map[string]map[string]struct{}
	pred     map[string]map[string]struct{}
	rel      map[[2]string]string
}

// New строит граф из спецификации. Для неориентированного графа каждое ребро
// хранится в обоих направлениях.
func New(spec Spec) *Graph {
	g := &Graph{
		directed: !spec.Undirected,
		attrs:    map[string]map[string]any{},
		succ:     map[string]map[string]struct{}{},
		pred:     map[string]map[string]struct{}{},
		rel:      map[[2]string]string{},
	}
	for _, n := range spec.Nodes {
		g.addNode(n.ID)
		for k, v := range n.Attrs {
			g.attrs[n.ID][k] = v
		}
	}
	for _, e := range spec.Edges {
		g.addNode(e.Source)
		g.addNode(e.Target)
		g.link(e.Source, e.Target, e.Relation)
		if !g.directed {
			g.link(e.Target, e.Source, e.Relation)
		}
	}
	return g
}

func (g *Graph) addNode(id string) {
	if _, ok := g.attrs[id]; ok {
		return
	}
	g.attrs[id] = map[string]any{}
	g.succ[id] = map[string]struct{}{}
	g.pred[id] = map[string]struct{}{}
}

func (g *Graph) link(u, v, rel string) {
	g.succ[u][v] = struct{}{}
	g.pred[v][u] = struct{}{}
	g.rel[[2]string{u, v}] = rel
}

// HasNode сообщает, есть ли узел в графе.
func (g *Graph) HasNode(id string) bool {
	_, ok := g.attrs[id]
	return ok
}

// Attr возвращает атрибут узла или nil.
func (g *Graph) Attr(id, key string) any {
	return g.attrs[id][key]
}

// Nodes возвращает отсортированный список узлов.
func (g *Graph) Nodes() []string {
	return sortedKeys(g.attrs)
}

// Successors возвращает отсортированные цели исходящих рёбер.
func (g *Graph) Successors(u string) []string {
	return sortedKeys(g.succ[u])
}

// Predecessors возвращает отсортированные источники входящих рёбер.
func (g *Graph) Predecessors(v string) []string {
	return sortedKeys(g.pred[v])
}

// Relation возвращает тип ребра u→v.
func (g *Graph) Relation(u, v string) (string, bool) {
	rel, ok := g.rel[[2]string{u, v}]
	return rel, ok
}

// HasEdge сообщает, есть ли ребро u→v.
func (g *Graph) HasEdge(u, v string) bool {
	_, ok := g.Relation(u, v)
	return ok
}

func sortedKeys[V any](m map[string]V) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}
