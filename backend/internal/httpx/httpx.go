// Package httpx — общая HTTP-обвязка сервисов: JSON, ошибки RFC 7807, graceful shutdown, healthcheck.
package httpx

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"time"
)

// WriteJSON пишет ответ в JSON.
func WriteJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

// WriteProblem пишет ошибку в формате application/problem+json (RFC 7807).
func WriteProblem(w http.ResponseWriter, status int, title, detail string) {
	w.Header().Set("Content-Type", "application/problem+json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(map[string]any{
		"type":   "about:blank",
		"title":  title,
		"status": status,
		"detail": detail,
	})
}

// Serve запускает сервер и гасит его при отмене ctx (SIGTERM из Docker).
func Serve(ctx context.Context, addr string, h http.Handler) error {
	srv := &http.Server{Addr: addr, Handler: h, ReadHeaderTimeout: 5 * time.Second}
	errCh := make(chan error, 1)
	go func() { errCh <- srv.ListenAndServe() }()
	slog.Info("listening", "addr", addr)
	select {
	case err := <-errCh:
		if errors.Is(err, http.ErrServerClosed) {
			return nil
		}
		return err
	case <-ctx.Done():
		shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		return srv.Shutdown(shutdownCtx)
	}
}

// HealthcheckArg — аргумент, по которому бинарник делает проверку здоровья и выходит.
// Нужен, потому что базовый образ distroless не содержит curl.
const HealthcheckArg = "healthcheck"

// MaybeHealthcheck: если бинарник запущен с `healthcheck`, проверяет /healthz по адресу
// LISTEN_ADDR и завершает процесс. Вызывается в начале main.
func MaybeHealthcheck(defaultAddr string) {
	if len(os.Args) < 2 || os.Args[1] != HealthcheckArg {
		return
	}
	addr := os.Getenv("LISTEN_ADDR")
	if addr == "" {
		addr = defaultAddr
	}
	client := http.Client{Timeout: 2 * time.Second}
	resp, err := client.Get(fmt.Sprintf("http://127.0.0.1%s/healthz", addr))
	if err != nil || resp.StatusCode != http.StatusOK {
		os.Exit(1)
	}
	os.Exit(0)
}
