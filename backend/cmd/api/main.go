// api — публичный REST API сервиса AI Eval.
package main

import (
	"context"
	"errors"
	"log/slog"
	"os"
	"os/signal"
	"syscall"
	"time"

	"aieval/internal/api"
	"aieval/internal/auth"
	"aieval/internal/clients"
	"aieval/internal/config"
	"aieval/internal/httpx"
	"aieval/internal/store"
)

func main() {
	httpx.MaybeHealthcheck(":8080")
	slog.SetDefault(slog.New(slog.NewJSONHandler(os.Stdout, nil)))

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	connectCtx, cancel := context.WithTimeout(ctx, 60*time.Second)
	defer cancel()
	st, err := store.Open(connectCtx, config.Require("DATABASE_URL"))
	if err != nil {
		slog.Error("db connect", "err", err)
		os.Exit(1)
	}
	defer st.Close()
	if err := st.Migrate(connectCtx); err != nil {
		slog.Error("migrate", "err", err)
		os.Exit(1)
	}

	srv := &api.Server{
		Store:        st,
		Suites:       clients.NewSuiteClient(config.Env("SUITE_URL", "http://suite:8081")),
		AdminEmails:  auth.ParseAdminEmails(config.Env("ADMIN_EMAILS", "")),
		SecureCookie: config.Env("SECURE_COOKIE", "false") == "true",
		DefaultModel: config.Env("LLM_MODEL", "qwen2.5:3b"),
		DefaultEmbed: config.Env("EMBED_MODEL", "all-minilm"),
		DefaultSeed:  config.EnvInt("DEFAULT_SEED", 42),
	}

	// Первый администратор: ADMIN_EMAIL + ADMIN_PASSWORD из окружения.
	// Пароль не хранится в репозитории и не пишется в образ — только в БД (bcrypt).
	if err := srv.SeedAdmin(connectCtx,
		config.Env("ADMIN_EMAIL", ""), config.Env("ADMIN_PASSWORD", "")); err != nil {
		slog.Error("seed admin", "err", err)
		os.Exit(1)
	}
	if err := httpx.Serve(ctx, config.Env("LISTEN_ADDR", ":8080"), srv.Routes()); err != nil && !errors.Is(err, context.Canceled) {
		slog.Error("serve", "err", err)
		os.Exit(1)
	}
}
