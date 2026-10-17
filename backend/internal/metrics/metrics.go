// Package metrics считает качество ответа и контекста для одного кейса и агрегирует прогон.
// Только детерминированные правила: без LLM-судьи.
package metrics

import (
	"regexp"
	"sort"
	"strings"

	"aieval/internal/suite"
)

// Score — результат оценки одного исполнения кейса.
type Score struct {
	FactRecall    float64  `json:"fact_recall"`
	ForbiddenHits int      `json:"forbidden_hits"`
	Passed        bool     `json:"passed"`
	ContextRecall *float64 `json:"context_recall,omitempty"`
}

// Normalize приводит текст к виду для сравнения: регистр, ё/е, пробелы.
func Normalize(s string) string {
	s = strings.ToLower(s)
	s = strings.ReplaceAll(s, "ё", "е")
	return strings.Join(strings.Fields(s), " ")
}

// MatchAlias ищет алиас в тексте как начало слова (без требования конца слова: стемы работают).
// Слева граница слова обязательна: «несовместимы» не даёт «совместимы».
func MatchAlias(normalizedAnswer, alias string) bool {
	a := Normalize(alias)
	if a == "" {
		return false
	}
	re, err := regexp.Compile(`(?:^|[^\p{L}\p{N}])` + regexp.QuoteMeta(a))
	if err != nil {
		return false
	}
	return re.MatchString(normalizedAnswer)
}

// FactFound — факт найден, если совпал хотя бы один алиас.
func FactFound(normalizedAnswer string, f suite.Fact) bool {
	for _, a := range f.Aliases {
		if MatchAlias(normalizedAnswer, a) {
			return true
		}
	}
	return false
}

// ScoreAnswer считает Fact Recall, Forbidden Hits и Case Pass.
// Pass = все обязательные факты найдены и нет запрещённых (пустой ответ не проходит).
func ScoreAnswer(c suite.Case, answer string) Score {
	norm := Normalize(answer)
	found := 0
	for _, f := range c.RequiredFacts {
		if FactFound(norm, f) {
			found++
		}
	}
	hits := 0
	for _, f := range c.ForbiddenFacts {
		if FactFound(norm, f) {
			hits++
		}
	}
	score := Score{ForbiddenHits: hits}
	if len(c.RequiredFacts) > 0 {
		score.FactRecall = float64(found) / float64(len(c.RequiredFacts))
	}
	score.Passed = strings.TrimSpace(answer) != "" && found == len(c.RequiredFacts) && hits == 0
	return score
}

// ContextRecall — доля эталонных документов, попавших в контекст.
func ContextRecall(evidence, retrieved []string) float64 {
	if len(evidence) == 0 {
		return 0
	}
	in := map[string]bool{}
	for _, r := range retrieved {
		in[r] = true
	}
	hit := 0
	for _, e := range evidence {
		if in[e] {
			hit++
		}
	}
	return float64(hit) / float64(len(evidence))
}

// Aggregate — итоги по одному пайплайну.
type Aggregate struct {
	Total          int     `json:"total"`
	Passed         int     `json:"passed"`
	PassRate       float64 `json:"pass_rate"`
	MeanFactRecall float64 `json:"mean_fact_recall"`
	ForbiddenHits  int     `json:"forbidden_hits"`
	LatencyP50Ms   int64   `json:"latency_p50_ms"`
	LatencyP95Ms   int64   `json:"latency_p95_ms"`
}

// Outcome — результат одного исполнения для агрегации.
type Outcome struct {
	Score     Score
	LatencyMs int64
}

// Summarize агрегирует список исполнений одного пайплайна.
func Summarize(outcomes []Outcome) Aggregate {
	agg := Aggregate{Total: len(outcomes)}
	if len(outcomes) == 0 {
		return agg
	}
	var recall float64
	latencies := make([]int64, 0, len(outcomes))
	for _, o := range outcomes {
		if o.Score.Passed {
			agg.Passed++
		}
		agg.ForbiddenHits += o.Score.ForbiddenHits
		recall += o.Score.FactRecall
		latencies = append(latencies, o.LatencyMs)
	}
	agg.PassRate = float64(agg.Passed) / float64(agg.Total)
	agg.MeanFactRecall = recall / float64(agg.Total)
	sort.Slice(latencies, func(i, j int) bool { return latencies[i] < latencies[j] })
	agg.LatencyP50Ms = percentile(latencies, 0.50)
	agg.LatencyP95Ms = percentile(latencies, 0.95)
	return agg
}

func percentile(sorted []int64, p float64) int64 {
	if len(sorted) == 0 {
		return 0
	}
	idx := int(p*float64(len(sorted))+0.999999) - 1 // nearest-rank
	if idx < 0 {
		idx = 0
	}
	return sorted[idx]
}
