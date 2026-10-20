package main

import "net/http"

// noCache запрещает кэшировать статику без перепроверки (Last-Modified + 304 остаются).
func noCache(h http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-cache")
		h.ServeHTTP(w, r)
	})
}
