// Package auth — вход по одноразовому коду на почту, сессии в cookie.
// Роли: admin и user (почта из ADMIN_EMAILS становится админом). Почта не проверяется
// как «существующая»: сервис внутренний, попадание в список админов решает роль.
package auth

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"time"
)

// CookieName — cookie с токеном сессии.
const CookieName = "aieval_session"

// Код входа живёт 10 минут, сессия — 30 дней.
const (
	CodeTTL    = 10 * time.Minute
	SessionTTL = 30 * 24 * time.Hour
)

// ErrUnauthorized — нет сессии или она просрочена.
var ErrUnauthorized = errors.New("unauthorized")

// RandomHex возвращает n байт случайности в hex.
func RandomHex(n int) (string, error) {
	b := make([]byte, n)
	if _, err := rand.Read(b); err != nil {
		return "", fmt.Errorf("random: %w", err)
	}
	return hex.EncodeToString(b), nil
}

// NewCode — код из 6 цифр: удобно ввести из письма или консоли (dev).
func NewCode() (string, error) {
	b := make([]byte, 4)
	if _, err := rand.Read(b); err != nil {
		return "", err
	}
	n := uint32(b[0])<<24 | uint32(b[1])<<16 | uint32(b[2])<<8 | uint32(b[3])
	return fmt.Sprintf("%06d", n%1_000_000), nil
}

// Hash — sha256-hex от секрета (кода или токена). В БД хранятся только хеши.
func Hash(s string) string {
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])
}

// IsAdmin — входит ли почта в список админов (регистр не важен).
func IsAdmin(email string, adminEmails []string) bool {
	email = strings.ToLower(strings.TrimSpace(email))
	for _, a := range adminEmails {
		if strings.ToLower(strings.TrimSpace(a)) == email {
			return true
		}
	}
	return false
}

// ParseAdminEmails — список админов из строки через запятую.
func ParseAdminEmails(raw string) []string {
	var out []string
	for _, part := range strings.Split(raw, ",") {
		if p := strings.TrimSpace(part); p != "" {
			out = append(out, p)
		}
	}
	return out
}

// SetSessionCookie пишет cookie с токеном сессии.
func SetSessionCookie(w http.ResponseWriter, token string, secure bool) {
	http.SetCookie(w, &http.Cookie{
		Name:     CookieName,
		Value:    token,
		Path:     "/",
		HttpOnly: true,
		Secure:   secure,
		SameSite: http.SameSiteLaxMode,
		MaxAge:   int(SessionTTL.Seconds()),
	})
}

// ClearSessionCookie — удаление cookie при выходе.
func ClearSessionCookie(w http.ResponseWriter, secure bool) {
	http.SetCookie(w, &http.Cookie{
		Name:     CookieName,
		Value:    "",
		Path:     "/",
		HttpOnly: true,
		Secure:   secure,
		SameSite: http.SameSiteLaxMode,
		MaxAge:   -1,
	})
}

// TokenFromRequest — токен сессии из cookie, иначе из заголовка X-API-Key (для скриптов и CI).
func TokenFromRequest(r *http.Request) string {
	if c, err := r.Cookie(CookieName); err == nil && c.Value != "" {
		return c.Value
	}
	return r.Header.Get("X-API-Key")
}
