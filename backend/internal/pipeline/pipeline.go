// Package pipeline — два варианта RAG: naive (векторный поиск) и kg (граф через graph-сервис).
// Пайплайны не видят эталона (required/forbidden facts) — только запрос и документы.
package pipeline

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"sort"
	"strings"

	"aieval/internal/clients"
	"aieval/internal/graphops"
	"aieval/internal/llm"
	"aieval/internal/suite"
)

// Имена пайплайнов в запросе и в отчётах.
const (
	Naive = "naive_rag"
	KG    = "kg_rag"
)

// Known — допустимые имена пайплайнов.
var Known = []string{Naive, KG}

// Deps — внешние зависимости пайплайнов.
type Deps struct {
	LLM        *llm.Client
	Graph      *clients.GraphClient
	EmbedModel string
}

// Output — результат исполнения пайплайна до оценки.
type Output struct {
	Answer      string
	Retrieved   []string // id документов (naive)
	GraphResult any      // результат графовой операции (kg)
}

// Run выполняет пайплайн по имени для кейса.
func Run(ctx context.Context, name string, d Deps, c suite.Case, llmModel string, seed int) (Output, error) {
	switch name {
	case Naive:
		return runNaive(ctx, d, c, llmModel, seed)
	case KG:
		return runKG(ctx, d, c, llmModel, seed)
	}
	return Output{}, fmt.Errorf("unknown pipeline %q", name)
}

func runNaive(ctx context.Context, d Deps, c suite.Case, model string, seed int) (Output, error) {
	inputs := make([]string, 0, len(c.Documents)+1)
	inputs = append(inputs, c.Query)
	for _, doc := range c.Documents {
		inputs = append(inputs, doc.Text)
	}
	vecs, err := d.LLM.Embed(ctx, d.EmbedModel, inputs)
	if err != nil {
		return Output{}, err
	}
	q := vecs[0]
	type scored struct {
		doc   suite.Document
		score float64
	}
	ranked := make([]scored, 0, len(c.Documents))
	for i, doc := range c.Documents {
		ranked = append(ranked, scored{doc, cosine(q, vecs[i+1])})
	}
	sort.SliceStable(ranked, func(i, j int) bool { return ranked[i].score > ranked[j].score })
	k := c.TopK()
	if k > len(ranked) {
		k = len(ranked)
	}
	var ctxLines []string
	retrieved := make([]string, 0, k)
	for i := 0; i < k; i++ {
		retrieved = append(retrieved, ranked[i].doc.ID)
		ctxLines = append(ctxLines, fmt.Sprintf("%d. %s", i+1, ranked[i].doc.Text))
	}
	prompt := fmt.Sprintf("Ответь по контексту.\nКонтекст:\n%s\nВопрос: %s", strings.Join(ctxLines, "\n"), c.Query)
	answer, err := d.LLM.Generate(ctx, model, prompt, seed)
	return Output{Answer: answer, Retrieved: retrieved}, err
}

func runKG(ctx context.Context, d Deps, c suite.Case, model string, seed int) (Output, error) {
	if c.KGOperation == nil {
		return Output{}, errors.New("case has no kg_operation")
	}
	params := graphops.Params(c.KGOperation.Params)
	result, err := d.Graph.RunOp(ctx, c.KGOperation.Name, c.Graph, params)
	if err != nil {
		return Output{}, err
	}
	factsJSON, err := json.Marshal(result)
	if err != nil {
		return Output{}, err
	}
	facts := string(factsJSON)
	if isEmpty(result) {
		facts = "в графе нет подходящих фактов"
	}
	prompt := fmt.Sprintf("Ответь по фактам графа (JSON-результат операции %s):\n%s\nВопрос: %s", c.KGOperation.Name, facts, c.Query)
	answer, err := d.LLM.Generate(ctx, model, prompt, seed)
	return Output{Answer: answer, GraphResult: result}, err
}

// isEmpty: пустой результат графа (nil, пустой список или объект). Булевы и числа пустыми не считаются.
func isEmpty(v any) bool {
	switch x := v.(type) {
	case nil:
		return true
	case []any:
		return len(x) == 0
	case map[string]any:
		return len(x) == 0
	}
	return false
}

func cosine(a, b []float64) float64 {
	var dot, na, nb float64
	for i := range a {
		dot += a[i] * b[i]
		na += a[i] * a[i]
		nb += b[i] * b[i]
	}
	if na == 0 || nb == 0 {
		return 0
	}
	return dot / (math.Sqrt(na) * math.Sqrt(nb))
}
