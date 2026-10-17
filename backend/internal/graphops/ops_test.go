package graphops

import (
	"reflect"
	"testing"
)

// Графы из тех же данных, что и suites/kg_rag_14/suite.yaml, для простоты проверки инлайн.

func e(s, r, t string) Edge { return Edge{Source: s, Relation: r, Target: t} }

func TestGetGraphContextBFSWithDepth(t *testing.T) {
	g := New(Spec{Edges: []Edge{
		e("Project Chimera", "led_by", "Dr. Elias Thorne"),
		e("Dr. Elias Thorne", "born_in", "Valoria City"),
		e("Valoria City", "uses_currency", "Valorian Credit"),
	}})
	got := getGraphContext(g, "Project Chimera", 3)
	want := []Triple{
		{"Project Chimera", "led_by", "Dr. Elias Thorne"},
		{"Dr. Elias Thorne", "born_in", "Valoria City"},
		{"Valoria City", "uses_currency", "Valorian Credit"},
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v", got)
	}
	if short := getGraphContext(g, "Project Chimera", 1); len(short) != 1 {
		t.Fatalf("depth 1 should give 1 edge, got %v", short)
	}
}

func TestCheckInteractionRisk(t *testing.T) {
	g := New(Spec{Edges: []Edge{
		e("Zenthorax", "INHIBITS", "CYP3A4"),
		e("Vira-X", "METABOLIZED_BY", "CYP3A4"),
		e("Zenthorax", "IS_A", "Oral Medication"),
	}})
	got := checkInteractionRisk(g, "Zenthorax", "Vira-X")
	if len(got) != 1 || got[0] != (Conflict{"CYP3A4", "INHIBITS", "METABOLIZED_BY"}) {
		t.Fatalf("got %v", got)
	}
	if none := checkInteractionRisk(g, "Zenthorax", "Missing"); len(none) != 0 {
		t.Fatalf("no risk expected, got %v", none)
	}
}

func TestTraceHierarchyToRoot(t *testing.T) {
	g := New(Spec{Edges: []Edge{
		e("Zeus-X Supercomputer", "CONTAINS", "Core Processing Unit"),
		e("Core Processing Unit", "CONTAINS", "Quantum Chipset"),
		e("Quantum Chipset", "CONTAINS", "Qubit Lattice"),
	}})
	got := traceHierarchyToRoot(g, "Qubit Lattice")
	want := []string{"Zeus-X Supercomputer", "Core Processing Unit", "Quantum Chipset", "Qubit Lattice"}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v", got)
	}
	if traceHierarchyToRoot(g, "Unknown") != nil {
		t.Fatal("unknown leaf must give nil")
	}
}

func TestExpandQueryViaGraph(t *testing.T) {
	g := New(Spec{Edges: []Edge{e("esia-bridge-prod", "IMPLEMENTS", "Шлюз Госуслуг")}})
	got := expandQueryViaGraph(g, "Шлюз Госуслуг")
	want := []string{"Шлюз Госуслуг", "esia-bridge-prod"}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v", got)
	}
}

func TestFilterGraphByIntent(t *testing.T) {
	g := New(Spec{
		Nodes: []Node{
			{ID: "Байкал (Процессор)", Attrs: map[string]any{"type": "HARDWARE"}},
			{ID: "Байкал (Озеро)", Attrs: map[string]any{"type": "NATURE"}},
		},
		Edges: []Edge{
			e("Байкал (Процессор)", "столкнулся_с", "дефицит"),
			e("Байкал (Озеро)", "страдает_от", "микропластик"),
		},
	})
	got := filterGraphByIntent(g, "Байкал", "HARDWARE")
	want := []Triple{{"Байкал (Процессор)", "столкнулся_с", "дефицит"}}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v", got)
	}
}

func TestAnalyzeOwnershipDirection(t *testing.T) {
	g := New(Spec{Edges: []Edge{
		e("ТехПром", "OWNS", "НейроВижн"),
		e("НейроВижн", "OWNS", "ДатаПлюс"),
	}})
	got := analyzeOwnership(g, "НейроВижн")
	if got == nil || !reflect.DeepEqual(got.Owners, []string{"ТехПром"}) || !reflect.DeepEqual(got.Subsidiaries, []string{"ДатаПлюс"}) {
		t.Fatalf("got %+v", got)
	}
	if analyzeOwnership(g, "нет") != nil {
		t.Fatal("unknown company must give nil")
	}
}

func TestVerifyPartnershipNeedsExplicitEdge(t *testing.T) {
	g := New(Spec{Edges: []Edge{e("Сбер", "PARTNERS_WITH", "МФТИ")}})
	if !run(t, g, "verify_partnership", Params{"a": "МФТИ", "b": "Сбер"}).(bool) {
		t.Fatal("edge in either direction must confirm")
	}
	if run(t, g, "verify_partnership", Params{"a": "Сбер", "b": "Т-Банк"}).(bool) {
		t.Fatal("co-occurrence without edge must not confirm")
	}
}

func TestCheckCompatibility(t *testing.T) {
	g := New(Spec{Edges: []Edge{
		e("Антивирус Щит", "HAS_PROPERTY", "Блокирует In-Memory"),
		e("СУБД Авангард", "IS_A", "In-Memory БД"),
	}})
	got := checkCompatibility(g, "Антивирус Щит", "СУБД Авангард")
	if !reflect.DeepEqual(got, [][2]string{{"Блокирует In-Memory", "In-Memory БД"}}) {
		t.Fatalf("got %v", got)
	}
	// порядок аргументов не влияет
	if len(checkCompatibility(g, "СУБД Авангард", "Антивирус Щит")) != 1 {
		t.Fatal("argument order must not matter")
	}
}

func TestFindSafeOptions(t *testing.T) {
	g := New(Spec{
		Nodes: []Node{
			{ID: "Тариф Базовый", Attrs: map[string]any{"type": "Product"}},
			{ID: "Тариф Смарт", Attrs: map[string]any{"type": "Product"}},
			{ID: "Тариф Премиум", Attrs: map[string]any{"type": "Product"}},
		},
		Edges: []Edge{
			e("Тариф Смарт", "INCLUDES", "Мобильный интернет"),
			e("Тариф Премиум", "INCLUDES", "Мобильный интернет"),
		},
	})
	got := findSafeOptions(g, "Мобильный интернет")
	if !reflect.DeepEqual(got, []string{"Тариф Базовый"}) {
		t.Fatalf("got %v", got)
	}
}

func TestNormalizeEntityAndCountContractors(t *testing.T) {
	cases := map[string]string{
		"ООО 'СпецСтрой'": "спецстрой",
		"СпецСтрой ИТ":    "спецстрой",
		"Монолит":         "монолит",
		"ООО 'Высота'":    "высота",
	}
	for in, want := range cases {
		if got := NormalizeEntity(in); got != want {
			t.Errorf("NormalizeEntity(%q) = %q, want %q", in, got, want)
		}
	}

	g := New(Spec{Edges: []Edge{
		e("Проект", "HAS_CONTRACTOR", "ООО 'СпецСтрой'"),
		e("Проект", "HAS_CONTRACTOR", "СпецСтрой ИТ"),
		e("Проект", "HAS_CONTRACTOR", "Монолит"),
		e("Проект", "HAS_CONTRACTOR", "Вектор"),
		e("Проект", "HAS_CONTRACTOR", "ООО 'Высота'"),
	}})
	got := countUniqueContractors(g, "Проект")
	if got.Count != 4 {
		t.Fatalf("want 4 unique contractors, got %+v", got)
	}
}

func TestFindTriggerUsesNextEdges(t *testing.T) {
	g := New(Spec{Edges: []Edge{
		e("Кривой SQL-скрипт", "NEXT", "CPU 100%"),
		e("CPU 100%", "NEXT", "OOM Killer убил БД"),
	}})
	got := findTrigger(g, "OOM Killer убил БД")
	if got == nil || *got != "CPU 100%" {
		t.Fatalf("got %v", got)
	}
	if findTrigger(g, "Кривой SQL-скрипт") != nil {
		t.Fatal("first event has no trigger")
	}
}

func TestResolveLatestTruthByDate(t *testing.T) {
	g := New(Spec{Nodes: []Node{{ID: "IT-Ипотека", Attrs: map[string]any{"history": []any{
		map[string]any{"value": "Лимит 18 млн", "date": "2022-05-01"},
		map[string]any{"value": "Лимит 9 млн", "date": "2024-08-15"},
		map[string]any{"value": "Ставка 5%, лимит 18 млн", "date": "2023-01-10"},
	}}}}})
	got := resolveLatestTruth(g, "IT-Ипотека")
	if got == nil || got["value"] != "Лимит 9 млн" {
		t.Fatalf("got %v", got)
	}
}

func TestFindBottleneckStarCenter(t *testing.T) {
	g := New(Spec{Undirected: true, Nodes: []Node{{ID: "Директор Иван"}}, Edges: []Edge{
		e("Менеджер Петр", "COMMUNICATES", "Анна"),
		e("Разработчик Олег", "COMMUNICATES", "Анна"),
		e("Тестировщик Ольга", "COMMUNICATES", "Анна"),
	}})
	if got := findBottleneck(g); got == nil || *got != "Анна" {
		t.Fatalf("got %v", got)
	}
	scores := betweenness(g)
	if scores["Анна"] != 0.5 {
		t.Fatalf("Anna betweenness want 0.5 (networkx normalized), got %v", scores["Анна"])
	}
}

func run(t *testing.T, g *Graph, name string, p Params) any {
	t.Helper()
	res, err := registry[name](g, p)
	if err != nil {
		t.Fatalf("%s: %v", name, err)
	}
	return res
}
