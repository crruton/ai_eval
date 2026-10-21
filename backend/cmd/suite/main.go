// suite — сервис каталога наборов кейсов (внутренний: возвращает эталоны).
package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"syscall"

	"aieval/internal/config"
	"aieval/internal/httpx"
	"aieval/internal/suite"
)

func main() {
	httpx.MaybeHealthcheck(":8081")
	logger := slog.New(slog.NewJSONHandler(os.Stdout, nil))
	slog.SetDefault(logger)

	suites, err := suite.LoadDir(config.Env("SUITES_DIR", "/suites"))
	if err != nil {
		slog.Error("load suites", "err", err)
		os.Exit(1)
	}
	slog.Info("suites loaded", "count", len(suites))

	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		httpx.WriteJSON(w, http.StatusOK, map[string]string{"status": "ok"})
	})

	mux.HandleFunc("GET /v1/suites", func(w http.ResponseWriter, _ *http.Request) {
		type item struct {
			ID        string `json:"id"`
			Version   string `json:"version"`
			Status    string `json:"status"`
			CaseCount int    `json:"case_count"`
		}
		out := []item{}
		for _, s := range suites {
			out = append(out, item{s.ID, s.Version, s.Status, len(s.Cases)})
		}
		httpx.WriteJSON(w, http.StatusOK, out)
	})

	mux.HandleFunc("GET /v1/suites/{id}", func(w http.ResponseWriter, r *http.Request) {
		s, ok := suites[r.PathValue("id")]
		if !ok {
			httpx.WriteProblem(w, http.StatusNotFound, "suite not found", r.PathValue("id"))
			return
		}
		httpx.WriteJSON(w, http.StatusOK, s)
	})

	mux.HandleFunc("GET /v1/suites/{id}/cases/{number}", func(w http.ResponseWriter, r *http.Request) {
		s, ok := suites[r.PathValue("id")]
		if !ok {
			httpx.WriteProblem(w, http.StatusNotFound, "suite not found", r.PathValue("id"))
			return
		}
		n, err := strconv.Atoi(r.PathValue("number"))
		if err != nil {
			httpx.WriteProblem(w, http.StatusBadRequest, "bad case number", err.Error())
			return
		}
		c, ok := s.Case(n)
		if !ok {
			httpx.WriteProblem(w, http.StatusNotFound, "case not found", r.PathValue("number"))
			return
		}
		httpx.WriteJSON(w, http.StatusOK, c)
	})

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()
	if err := httpx.Serve(ctx, config.Env("LISTEN_ADDR", ":8081"), mux); err != nil && !errors.Is(err, context.Canceled) {
		slog.Error("serve", "err", err)
		os.Exit(1)
	}
}
