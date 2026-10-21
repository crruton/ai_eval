// web — фронтенд сервиса: раздаёт статику (встроенную в бинарник) и проксирует
// /v1/ и /healthz на api-сервис, чтобы браузер работал с одним origin.
package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/signal"
	"strings"
	"syscall"

	"aieval/internal/config"
	"aieval/internal/httpx"
)

// Статика читается с диска из STATIC_DIR (в образе — /static, исходники — frontend/).
// Раньше использовался go:embed из cmd/web/static: это дублировало frontend и не давало
// держать SPA отдельной папкой репозитория.
func main() {
	httpx.MaybeHealthcheck(":8080")
	slog.SetDefault(slog.New(slog.NewJSONHandler(os.Stdout, nil)))

	apiURL, err := url.Parse(config.Env("API_URL", "http://api:8080"))
	if err != nil {
		slog.Error("bad API_URL", "err", err)
		os.Exit(1)
	}
	proxy := httputil.NewSingleHostReverseProxy(apiURL)

	staticDir := config.Env("STATIC_DIR", "/static")
	if info, err := os.Stat(staticDir); err != nil || !info.IsDir() {
		slog.Error("STATIC_DIR is not a directory", "dir", staticDir, "err", err)
		os.Exit(1)
	}
	// no-cache: браузер всегда перепроверяет статику, иначе после обновления видна старая версия интерфейса.
	fileServer := noCache(http.FileServer(http.Dir(staticDir)))

	mux := http.NewServeMux()

	// API и healthz проксируются в api-сервис; cookie работает через один origin.
	mux.Handle("/v1/", proxy)
	mux.HandleFunc("/healthz", proxy.ServeHTTP)
	mux.Handle("/app.css", fileServer)
	mux.Handle("/app.js", fileServer)
	mux.Handle("/features.js", fileServer)

	// Исходники документации (arch_docs/*.md) для страницы руководства /docs.html.
	// Отдаются только чтение, каталог монтируется read-only; без DOCS_DIR страница руководства не работает.
	if docsDir := config.Env("DOCS_DIR", ""); docsDir != "" {
		if info, err := os.Stat(docsDir); err != nil || !info.IsDir() {
			slog.Error("DOCS_DIR is not a directory", "dir", docsDir, "err", err)
			os.Exit(1)
		}
		mux.Handle("/content/", http.StripPrefix("/content/", noCache(http.FileServer(http.Dir(docsDir)))))
	}
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		// SPA: всё, что похоже на маршрут, а не на файл, отдаём как index.html.
		if r.URL.Path != "/" && !strings.Contains(r.URL.Path, ".") {
			r.URL.Path = "/"
		}
		fileServer.ServeHTTP(w, r)
	})

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()
	if err := httpx.Serve(ctx, config.Env("LISTEN_ADDR", ":8080"), mux); err != nil && !errors.Is(err, context.Canceled) {
		slog.Error("serve", "err", err)
		os.Exit(1)
	}
}
