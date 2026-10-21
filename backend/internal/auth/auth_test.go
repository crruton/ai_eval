package auth

import (
	"net/http"
	"strings"
	"testing"
	"time"
)

func TestNewCodeIsSixDigits(t *testing.T) {
	seen := map[string]bool{}
	for i := 0; i < 200; i++ {
		code, err := NewCode()
		if err != nil {
			t.Fatal(err)
		}
		if len(code) != 6 || strings.TrimLeft(code, "0123456789") != "" {
			t.Fatalf("код должен быть из 6 цифр: %q", code)
		}
		seen[code] = true
	}
	if len(seen) < 100 {
		t.Fatalf("коды вырождаются: только %d разных из 200", len(seen))
	}
}

func TestHashIsStableAndDistinct(t *testing.T) {
	a, b := Hash("abc"), Hash("abc")
	if a != b {
		t.Fatal("хеш должен быть детерминированным")
	}
	if a == Hash("abd") {
		t.Fatal("разные входы дают один хеш")
	}
	if len(a) != 64 {
		t.Fatalf("sha256-hex должен быть 64 символа, получено %d", len(a))
	}
}

func TestIsAdminIgnoresCaseAndSpaces(t *testing.T) {
	admins := []string{"Alice@Corp.ru", " bob@corp.ru "}
	if !IsAdmin("alice@corp.ru", admins) {
		t.Error("регистр не должен мешать")
	}
	if !IsAdmin("BOB@corp.ru", admins) {
		t.Error("пробелы в списке и регистр не должны мешать")
	}
	if IsAdmin("carol@corp.ru", admins) {
		t.Error("чужой адрес не должен быть админом")
	}
	if IsAdmin("alice@corp.ru", nil) {
		t.Error("пустой список — никого")
	}
}

func TestParseAdminEmails(t *testing.T) {
	got := ParseAdminEmails(" a@x.ru , b@x.ru ,, ")
	if len(got) != 2 || got[0] != "a@x.ru" || got[1] != "b@x.ru" {
		t.Fatalf("got %v", got)
	}
	if got := ParseAdminEmails("  "); got != nil {
		t.Fatalf("пустая строка должна давать пустой список, got %v", got)
	}
}

func TestRandomHexUniqueAndSized(t *testing.T) {
	seen := map[string]bool{}
	for i := 0; i < 50; i++ {
		s, err := RandomHex(32)
		if err != nil {
			t.Fatal(err)
		}
		if len(s) != 64 {
			t.Fatalf("32 байта — 64 hex-символа, получено %d", len(s))
		}
		if seen[s] {
			t.Fatal("токен повторился")
		}
		seen[s] = true
	}
}

func TestTokenFromRequestPrefersCookieThenHeader(t *testing.T) {
	withCookie := func(token string) *http.Request {
		r, _ := http.NewRequest(http.MethodGet, "/v1/auth/me", nil)
		if token != "" {
			r.Header.Set("Cookie", CookieName+"="+token)
		}
		return r
	}
	if got := TokenFromRequest(withCookie("cookie-token")); got != "cookie-token" {
		t.Fatalf("cookie должен читаться: %q", got)
	}

	r, _ := http.NewRequest(http.MethodGet, "/v1/auth/me", nil)
	r.Header.Set("X-API-Key", "header-token")
	if got := TokenFromRequest(r); got != "header-token" {
		t.Fatalf("заголовок нужен для скриптов: %q", got)
	}
	if got := TokenFromRequest(withCookie("")); got != "" {
		t.Fatalf("без токена должно быть пусто: %q", got)
	}
}

func TestTTLsAreSane(t *testing.T) {
	if CodeTTL != 10*time.Minute {
		t.Fatalf("код входа: %v", CodeTTL)
	}
	if SessionTTL != 30*24*time.Hour {
		t.Fatalf("сессия: %v", SessionTTL)
	}
}
