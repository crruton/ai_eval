package graphops

import (
	"errors"
	"fmt"
	"regexp"
	"sort"
	"strings"
	"time"
)

// ErrUnknownOp — операция не зарегистрирована.
var ErrUnknownOp = errors.New("unknown operation")

// Params — параметры операции из `kg_operation.params`.
type Params map[string]any

// String возвращает строковый параметр или ошибку.
func (p Params) String(key string) (string, error) {
	v, ok := p[key].(string)
	if !ok {
		return "", fmt.Errorf("param %q: ожидается строка", key)
	}
	return v, nil
}

// Int возвращает целый параметр (JSON-число) или ошибку.
func (p Params) Int(key string) (int, error) {
	switch v := p[key].(type) {
	case float64:
		return int(v), nil
	case int:
		return v, nil
	}
	return 0, fmt.Errorf("param %q: ожидается целое число", key)
}

// OpFunc — графовая операция; возвращает сериализуемый результат.
type OpFunc func(g *Graph, p Params) (any, error)

// Conflict — конфликт двух сущностей на общей мишени (кейс 2).
type Conflict struct {
	Target string `json:"target"`
	RelA   string `json:"relation_a"`
	RelB   string `json:"relation_b"`
}

// Ownership — владельцы и дочерние компании (кейс 6).
type Ownership struct {
	Owners       []string `json:"owners"`
	Subsidiaries []string `json:"subsidiaries"`
}

// Contractors — уникальные подрядчики (кейсы 10/11).
type Contractors struct {
	Names []string `json:"names"`
	Count int      `json:"count"`
}

// compatibilityRules — пары свойств конфликта (кейс 8).
var compatibilityRules = [][2]string{{"Блокирует In-Memory", "In-Memory БД"}}

var (
	legalFormPrefix = regexp.MustCompile(`^(ооо|зао|оао|ип)\s+`)
	itSuffix        = regexp.MustCompile(`\s+ит$`)
)

// NormalizeEntity приводит название организации к ключу сравнения.
// Эвристика для эталона (регистр, кавычки, ООО/ИП в начале, « ИТ» в конце).
// В v2 заменяется таблицей алиасов.
func NormalizeEntity(name string) string {
	s := strings.NewReplacer("'", "", `"`, "").Replace(strings.ToLower(name))
	s = strings.TrimSpace(s)
	s = legalFormPrefix.ReplaceAllString(s, "")
	s = itSuffix.ReplaceAllString(s, "")
	return strings.TrimSpace(s)
}

// Run выполняет операцию по имени на графе из спецификации.
func Run(name string, spec Spec, params Params) (any, error) {
	op, ok := registry[name]
	if !ok {
		return nil, fmt.Errorf("%w: %s", ErrUnknownOp, name)
	}
	return op(New(spec), params)
}

// Names возвращает все имена операций отсортированно.
func Names() []string {
	names := make([]string, 0, len(registry))
	for n := range registry {
		names = append(names, n)
	}
	sort.Strings(names)
	return names
}

var registry = map[string]OpFunc{
	"get_graph_context": func(g *Graph, p Params) (any, error) {
		start, err := p.String("start_node")
		if err != nil {
			return nil, err
		}
		hops, err := p.Int("hops")
		if err != nil {
			return nil, err
		}
		return getGraphContext(g, start, hops), nil
	},
	"check_interaction_risk": func(g *Graph, p Params) (any, error) {
		a, b, err := twoStrings(p, "drug_a", "drug_b")
		if err != nil {
			return nil, err
		}
		return checkInteractionRisk(g, a, b), nil
	},
	"trace_hierarchy_to_root": func(g *Graph, p Params) (any, error) {
		leaf, err := p.String("leaf_node")
		if err != nil {
			return nil, err
		}
		return traceHierarchyToRoot(g, leaf), nil
	},
	"expand_query_via_graph": func(g *Graph, p Params) (any, error) {
		c, err := p.String("target_concept")
		if err != nil {
			return nil, err
		}
		return expandQueryViaGraph(g, c), nil
	},
	"filter_graph_by_intent": func(g *Graph, p Params) (any, error) {
		entity, intent, err := twoStrings(p, "entity", "intent")
		if err != nil {
			return nil, err
		}
		return filterGraphByIntent(g, entity, intent), nil
	},
	"analyze_ownership": func(g *Graph, p Params) (any, error) {
		c, err := p.String("company")
		if err != nil {
			return nil, err
		}
		return analyzeOwnership(g, c), nil
	},
	"verify_partnership": func(g *Graph, p Params) (any, error) {
		a, b, err := twoStrings(p, "a", "b")
		if err != nil {
			return nil, err
		}
		return g.HasEdge(a, b) || g.HasEdge(b, a), nil
	},
	"check_compatibility": func(g *Graph, p Params) (any, error) {
		a, b, err := twoStrings(p, "prod_a", "prod_b")
		if err != nil {
			return nil, err
		}
		return checkCompatibility(g, a, b), nil
	},
	"find_safe_options": func(g *Graph, p Params) (any, error) {
		f, err := p.String("feature")
		if err != nil {
			return nil, err
		}
		return findSafeOptions(g, f), nil
	},
	"count_unique_contractors": func(g *Graph, p Params) (any, error) {
		project, err := p.String("project")
		if err != nil {
			return nil, err
		}
		return countUniqueContractors(g, project), nil
	},
	"find_trigger": func(g *Graph, p Params) (any, error) {
		t, err := p.String("target_event")
		if err != nil {
			return nil, err
		}
		return findTrigger(g, t), nil
	},
	"resolve_latest_truth": func(g *Graph, p Params) (any, error) {
		topic, err := p.String("topic_node")
		if err != nil {
			return nil, err
		}
		return resolveLatestTruth(g, topic), nil
	},
	"find_bottleneck": func(g *Graph, _ Params) (any, error) {
		return findBottleneck(g), nil
	},
}

func twoStrings(p Params, k1, k2 string) (string, string, error) {
	a, err := p.String(k1)
	if err != nil {
		return "", "", err
	}
	b, err := p.String(k2)
	if err != nil {
		return "", "", err
	}
	return a, b, nil
}

// Кейс 1: рёбра BFS из start до глубины hops (аналог nx.bfs_edges(depth_limit)).
func getGraphContext(g *Graph, start string, hops int) []Triple {
	triples := []Triple{}
	if !g.HasNode(start) {
		return triples
	}
	type item struct {
		node  string
		depth int
	}
	visited := map[string]bool{start: true}
	queue := []item{{start, 0}}
	for len(queue) > 0 {
		cur := queue[0]
		queue = queue[1:]
		if cur.depth >= hops {
			continue
		}
		for _, next := range g.Successors(cur.node) {
			if visited[next] {
				continue
			}
			visited[next] = true
			rel, _ := g.Relation(cur.node, next)
			triples = append(triples, Triple{cur.node, rel, next})
			queue = append(queue, item{next, cur.depth + 1})
		}
	}
	return triples
}

// Кейс 2: конфликт INHIBITS/METABOLIZED_BY на общей мишени.
func checkInteractionRisk(g *Graph, a, b string) []Conflict {
	conflicts := []Conflict{}
	bTargets := setOf(g.Successors(b))
	for _, t := range g.Successors(a) {
		if !bTargets[t] {
			continue
		}
		relA, _ := g.Relation(a, t)
		relB, _ := g.Relation(b, t)
		if (relA == "INHIBITS" && relB == "METABOLIZED_BY") || (relA == "METABOLIZED_BY" && relB == "INHIBITS") {
			conflicts = append(conflicts, Conflict{Target: t, RelA: relA, RelB: relB})
		}
	}
	return conflicts
}

// Кейс 3: путь от первого (по имени) корня до leaf; nil, если пути нет.
func traceHierarchyToRoot(g *Graph, leaf string) []string {
	if !g.HasNode(leaf) {
		return nil
	}
	for _, root := range g.Nodes() {
		if len(g.Predecessors(root)) != 0 {
			continue
		}
		if path := shortestPath(g, root, leaf); path != nil {
			return path
		}
	}
	return nil
}

func shortestPath(g *Graph, src, dst string) []string {
	parent := map[string]string{src: ""}
	queue := []string{src}
	for len(queue) > 0 {
		cur := queue[0]
		queue = queue[1:]
		if cur == dst {
			var path []string
			for n := dst; n != ""; n = parent[n] {
				path = append([]string{n}, path...)
			}
			return path
		}
		for _, next := range g.Successors(cur) {
			if _, seen := parent[next]; !seen {
				parent[next] = cur
				queue = append(queue, next)
			}
		}
	}
	return nil
}

// Кейс 4: исходный термин + узлы, указывающие на него.
func expandQueryViaGraph(g *Graph, concept string) []string {
	terms := []string{concept}
	if g.HasNode(concept) {
		terms = append(terms, g.Predecessors(concept)...)
	}
	return terms
}

// Кейс 5: рёбра узлов, чё имя содержит entity и тип равен intent.
func filterGraphByIntent(g *Graph, entity, intent string) []Triple {
	triples := []Triple{}
	for _, node := range g.Nodes() {
		if !strings.Contains(node, entity) || g.Attr(node, "type") != intent {
			continue
		}
		for _, t := range g.Successors(node) {
			rel, _ := g.Relation(node, t)
			triples = append(triples, Triple{node, rel, t})
		}
	}
	return triples
}

// Кейс 6: владельцы (входящие рёбра) и дочерние (исходящие); nil — компании нет.
func analyzeOwnership(g *Graph, company string) *Ownership {
	if !g.HasNode(company) {
		return nil
	}
	return &Ownership{
		Owners:       g.Predecessors(company),
		Subsidiaries: g.Successors(company),
	}
}

// Кейс 8: пары свойств по правилам совместимости (свойства — это цели ребер продукта).
func checkCompatibility(g *Graph, a, b string) [][2]string {
	propsA := setOf(g.Successors(a))
	propsB := setOf(g.Successors(b))
	conflicts := [][2]string{}
	for _, rule := range compatibilityRules {
		if propsA[rule[0]] && propsB[rule[1]] {
			conflicts = append(conflicts, [2]string{rule[0], rule[1]})
		} else if propsA[rule[1]] && propsB[rule[0]] {
			conflicts = append(conflicts, [2]string{rule[1], rule[0]})
		}
	}
	return conflicts
}

// Кейс 9: продукты (type=Product) без ребра к feature (разность множеств).
func findSafeOptions(g *Graph, feature string) []string {
	unsafe := setOf(g.Predecessors(feature))
	safe := []string{}
	for _, n := range g.Nodes() {
		if g.Attr(n, "type") == "Product" && !unsafe[n] {
			safe = append(safe, n)
		}
	}
	return safe
}

// Кейс 10/11: уникальные нормализованные подрядчики проекта.
func countUniqueContractors(g *Graph, project string) Contractors {
	uniq := map[string]bool{}
	for _, n := range g.Successors(project) {
		uniq[NormalizeEntity(n)] = true
	}
	names := sortedKeys(uniq)
	return Contractors{Names: names, Count: len(names)}
}

// Кейс 12: непосредственный предшественник по рёбрам NEXT; nil, если нет.
func findTrigger(g *Graph, target string) *string {
	if !g.HasNode(target) {
		return nil
	}
	for _, p := range g.Predecessors(target) {
		if rel, _ := g.Relation(p, target); rel == "NEXT" {
			return &p
		}
	}
	return nil
}

// Кейс 13: запись history с самой поздней датой (формат YYYY-MM-DD); nil, если истории нет.
func resolveLatestTruth(g *Graph, topic string) map[string]any {
	if !g.HasNode(topic) {
		return nil
	}
	history, _ := g.Attr(topic, "history").([]any)
	var latest map[string]any
	var latestDate time.Time
	for _, item := range history {
		m, ok := item.(map[string]any)
		if !ok {
			continue
		}
		d, err := time.Parse("2006-01-02", fmt.Sprint(m["date"]))
		if err != nil {
			continue
		}
		if latest == nil || d.After(latestDate) {
			latest, latestDate = m, d
		}
	}
	return latest
}

// Кейс 14: узел с максимальной betweenness centrality; nil, если все значения нулевые.
func findBottleneck(g *Graph) *string {
	scores := betweenness(g)
	best := ""
	bestScore := 0.0
	for _, n := range g.Nodes() { // узлы уже отсортированы: при равенстве берётся первый по имени
		if scores[n] > bestScore {
			best, bestScore = n, scores[n]
		}
	}
	if best == "" {
		return nil
	}
	return &best
}

// betweenness — алгоритм Брандеса (невзвешенный), нормализация 1/((n-1)(n-2)) как в networkx.
func betweenness(g *Graph) map[string]float64 {
	nodes := g.Nodes()
	cb := make(map[string]float64, len(nodes))
	for _, s := range nodes {
		var stack []string
		pred := map[string][]string{}
		sigma := map[string]float64{s: 1}
		dist := map[string]int{s: 0}
		queue := []string{s}
		for len(queue) > 0 {
			v := queue[0]
			queue = queue[1:]
			stack = append(stack, v)
			for _, w := range g.Successors(v) {
				if _, seen := dist[w]; !seen {
					dist[w] = dist[v] + 1
					queue = append(queue, w)
				}
				if dist[w] == dist[v]+1 {
					sigma[w] += sigma[v]
					pred[w] = append(pred[w], v)
				}
			}
		}
		delta := map[string]float64{}
		for i := len(stack) - 1; i >= 0; i-- {
			w := stack[i]
			for _, v := range pred[w] {
				delta[v] += sigma[v] / sigma[w] * (1 + delta[w])
			}
			if w != s {
				cb[w] += delta[w]
			}
		}
	}
	if n := len(nodes); n > 2 {
		scale := 1 / float64((n-1)*(n-2))
		for k := range cb {
			cb[k] *= scale
		}
	}
	return cb
}

func setOf(items []string) map[string]bool {
	m := make(map[string]bool, len(items))
	for _, i := range items {
		m[i] = true
	}
	return m
}
