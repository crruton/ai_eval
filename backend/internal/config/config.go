// Package config — чтение настроек из переменных окружения (12-factor).
package config

import (
	"fmt"
	"os"
	"strconv"
	"time"
)

// Env возвращает переменную окружения или значение по умолчанию.
// Для секретов дефолтов нет: используйте Require.
func Env(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}

// Require возвращает обязательную переменную окружения или завершает процесс с ошибкой.
// Секреты (пароли, DSN) в проде приходят из Vault через окружение; см. arch_docs/security/secrets.md.
func Require(key string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	fmt.Fprintf(os.Stderr, "missing required environment variable %s (see arch_docs/security/secrets.md)\n", key)
	os.Exit(1)
	return ""
}

// EnvInt — целое значение из переменной или умолчание.
func EnvInt(key string, def int) int {
	n, err := strconv.Atoi(os.Getenv(key))
	if err != nil {
		return def
	}
	return n
}

// EnvDuration — длительность из переменной (например 2s) или умолчание.
func EnvDuration(key string, def time.Duration) time.Duration {
	if d, err := time.ParseDuration(os.Getenv(key)); err == nil {
		return d
	}
	return def
}
