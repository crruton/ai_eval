// runner — worker: берёт прогоны из очереди Postgres и исполняет их.
// Масштабируется репликами: docker compose up --scale runner=N (SKIP LOCKED исключает двойную обработку).
package main

import (
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"os"
	"os/signal"
	"syscall"
	"time"

	"aieval/internal/clients"
	"aieval/internal/config"
	"aieval/internal/llm"
	"aieval/internal/pipeline"
	"aieval/internal/runner"
	"aieval/internal/store"
	"aieval/internal/suite"
)

func main() {
	slog.SetDefault(slog.New(slog.NewJSONHandler(os.Stdout, nil)))

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	st, err := store.Open(ctx, config.Require("DATABASE_URL"))
	if err != nil {
		slog.Error("db connect", "err", err)
		os.Exit(1)
	}
	defer st.Close()

	suites := clients.NewSuiteClient(config.Env("SUITE_URL", "http://suite:8081"))
	graph := clients.NewGraphClient(config.Env("GRAPH_URL", "http://graph:8082"))
	ollama := llm.New(config.Env("OLLAMA_URL", "http://ollama:11434"))
	pollEvery := config.EnvDuration("POLL_INTERVAL", 2*time.Second)

	slog.Info("worker started")
	for ctx.Err() == nil {
		run, err := st.ClaimRun(ctx)
		if err != nil {
			slog.Error("claim", "err", err)
			sleep(ctx, pollEvery)
			continue
		}
		if run == nil {
			sleep(ctx, pollEvery)
			continue
		}
		process(ctx, st, suites, graph, ollama, run)
	}
	slog.Info("worker stopped")
}

func process(ctx context.Context, st *store.Store, suites *clients.SuiteClient, graph *clients.GraphClient, ollama *llm.Client, run *store.Run) {
	log := slog.With("run_id", run.ID, "suite", run.SuiteID)
	def, err := loadSuite(ctx, st, suites, run.SuiteID)
	if err != nil {
		log.Error("suite fetch", "err", err)
		_ = st.FailRun(ctx, run.ID, err.Error())
		return
	}
	deps := pipeline.Deps{LLM: ollama, Graph: graph, EmbedModel: run.EmbedModel}
	summary, err := runner.Execute(ctx, st, run, def, deps)
	if err != nil {
		log.Error("run failed", "err", err)
		_ = st.FailRun(context.WithoutCancel(ctx), run.ID, err.Error())
		return
	}
	if err := st.FinishRun(context.WithoutCancel(ctx), run.ID, summary); err != nil {
		log.Error("finish", "err", err)
		return
	}
	log.Info("run done", "summary", summary)
}

// loadSuite берёт пользовательский набор из Postgres, встроенный — из suite-сервиса.
func loadSuite(ctx context.Context, st *store.Store, suites *clients.SuiteClient, id string) (*suite.Suite, error) {
	if !store.IsCustomSuiteID(id) {
		return suites.GetSuite(ctx, id)
	}
	_, body, err := st.GetCustomSuite(ctx, id)
	if err != nil {
		return nil, fmt.Errorf("custom suite %s: %w", id, err)
	}
	var def suite.Suite
	if err := json.Unmarshal(body, &def); err != nil {
		return nil, fmt.Errorf("custom suite %s: decode: %w", id, err)
	}
	return &def, nil
}

func sleep(ctx context.Context, d time.Duration) {
	select {
	case <-ctx.Done():
	case <-time.After(d):
	}
}
