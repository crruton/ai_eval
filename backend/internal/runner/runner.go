// Package runner — оркестратор прогона: кейсы × пайплайны × повторы, оценка и сводка.
package runner

import (
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"sort"
	"time"

	"aieval/internal/metrics"
	"aieval/internal/pipeline"
	"aieval/internal/store"
	"aieval/internal/suite"
)

// Summary — итоги прогона, сохраняется в runs.summary.
type Summary struct {
	Pipelines map[string]metrics.Aggregate `json:"pipelines"`
	// UpliftPassRate = pass_rate(kg_rag) − pass_rate(naive_rag); задаётся, если оба пайплайна в прогоне.
	UpliftPassRate *float64 `json:"uplift_pass_rate,omitempty"`
}

// Execute прогоняет все кейсы набора и сохраняет результаты. Возвращает сводку.
func Execute(ctx context.Context, st *store.Store, run *store.Run, s *suite.Suite, deps pipeline.Deps) (Summary, error) {
	cases := selectCases(s, run.CaseNumbers)
	outcomes := map[string][]metrics.Outcome{}

	for _, c := range cases {
		for _, p := range run.Pipelines {
			for rep := 1; rep <= run.Repeats; rep++ {
				if err := ctx.Err(); err != nil {
					return Summary{}, err
				}
				res, outcome := executeOne(ctx, deps, run, c, p, rep)
				if err := st.InsertResult(ctx, run.ID, res); err != nil {
					return Summary{}, fmt.Errorf("save result: %w", err)
				}
				outcomes[p] = append(outcomes[p], outcome)
			}
		}
	}
	return summarize(outcomes), nil
}

// executeOne выполняет один исполнение. Ошибка пайплайна не останавливает прогон:
// она фиксируется в результате и считается неудачей.
func executeOne(ctx context.Context, deps pipeline.Deps, run *store.Run, c suite.Case, p string, rep int) (store.Result, metrics.Outcome) {
	start := time.Now()
	out, err := pipeline.Run(ctx, p, deps, c, run.Model, run.Seed)
	latency := time.Since(start).Milliseconds()

	res := store.Result{CaseNumber: c.Number, Pipeline: p, RepeatIdx: rep, LatencyMs: latency}
	if err != nil {
		slog.Warn("pipeline failed", "case", c.Number, "pipeline", p, "err", err)
		res.Error = err.Error()
		return res, metrics.Outcome{LatencyMs: latency}
	}
	score := metrics.ScoreAnswer(c, out.Answer)
	res.Answer = out.Answer
	res.FactRecall = score.FactRecall
	res.ForbiddenHits = score.ForbiddenHits
	res.Passed = score.Passed
	if p == pipeline.Naive {
		cr := metrics.ContextRecall(c.Evidence.Documents, out.Retrieved)
		score.ContextRecall = &cr
		res.ContextRecall = &cr
		res.Retrieved, _ = json.Marshal(out.Retrieved)
	}
	if out.GraphResult != nil {
		res.GraphResult, _ = json.Marshal(out.GraphResult)
	}
	return res, metrics.Outcome{Score: score, LatencyMs: latency}
}

func summarize(outcomes map[string][]metrics.Outcome) Summary {
	sum := Summary{Pipelines: map[string]metrics.Aggregate{}}
	for p, os := range outcomes {
		sum.Pipelines[p] = metrics.Summarize(os)
	}
	naive, okN := sum.Pipelines[pipeline.Naive]
	kg, okK := sum.Pipelines[pipeline.KG]
	if okN && okK {
		u := kg.PassRate - naive.PassRate
		sum.UpliftPassRate = &u
	}
	return sum
}

func selectCases(s *suite.Suite, numbers []int) []suite.Case {
	want := map[int]bool{}
	for _, n := range numbers {
		want[n] = true
	}
	var out []suite.Case
	for _, c := range s.Cases {
		if len(want) == 0 || want[c.Number] {
			out = append(out, c)
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Number < out[j].Number })
	return out
}
