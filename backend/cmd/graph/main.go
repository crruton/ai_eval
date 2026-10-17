// graph — сервис детерминированных графовых операций. Без состояния: граф приходит в запросе.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"

	"aieval/internal/config"
	"aieval/internal/graphops"
	"aieval/internal/httpx"
)

type runRequest struct {
	Graph  graphops.Spec   `json:"graph"`
	Params graphops.Params `json:"params"`
}

func main() {
	httpx.MaybeHealthcheck(":8082")
	slog.SetDefault(slog.New(slog.NewJSONHandler(os.Stdout, nil)))

	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		httpx.WriteJSON(w, http.StatusOK, map[string]string{"status": "ok"})
	})
	mux.HandleFunc("GET /v1/ops", func(w http.ResponseWriter, _ *http.Request) {
		httpx.WriteJSON(w, http.StatusOK, map[string]any{"operations": graphops.Names()})
	})
	mux.HandleFunc("POST /v1/ops/{name}", func(w http.ResponseWriter, r *http.Request) {
		var req runRequest
		if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20)).Decode(&req); err != nil {
			httpx.WriteProblem(w, http.StatusBadRequest, "invalid body", err.Error())
			return
		}
		res, err := graphops.Run(r.PathValue("name"), req.Graph, req.Params)
		switch {
		case errors.Is(err, graphops.ErrUnknownOp):
			httpx.WriteProblem(w, http.StatusNotFound, "unknown operation", err.Error())
		case err != nil:
			httpx.WriteProblem(w, http.StatusBadRequest, "bad params", err.Error())
		default:
			httpx.WriteJSON(w, http.StatusOK, map[string]any{"result": res})
		}
	})

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()
	if err := httpx.Serve(ctx, config.Env("LISTEN_ADDR", ":8082"), mux); err != nil {
		slog.Error("serve", "err", err)
		os.Exit(1)
	}
}
