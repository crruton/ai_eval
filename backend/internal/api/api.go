// Package api — публичный REST API: аутентификация, команды (тенанты), прогоны, передача данных.
// Эталоны и графы не возвращаются: все данные набора идут через suite-сервис.
// Права: платформенный админ (ADMIN_EMAILS) — админ в любой команде; иначе роль
// из tenant_members. Внутри команды admin управляет составом и данными, user только читает.
package api

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"time"

	"aieval/internal/auth"
	"aieval/internal/clients"
	"aieval/internal/httpx"
	"aieval/internal/pipeline"
	"aieval/internal/store"
)

// MaxImportBytes — предел на размер тела импорта (50 МБ).
const MaxImportBytes = 50 << 20

// ErrForbidden — доступ к команде запрещён.
var ErrForbidden = errors.New("forbidden")

// Server — зависимости и настройки по умолчанию.
type Server struct {
	Store        *store.Store
	Suites       *clients.SuiteClient
	AdminEmails  []string
	SecureCookie bool
	DefaultModel string
	DefaultEmbed string
	DefaultSeed  int
}

// CreateRunRequest — тело POST /v1/runs.
type CreateRunRequest struct {
	TenantID    string   `json:"tenant_id"`
	SuiteID     string   `json:"suite_id"`
	Pipelines   []string `json:"pipelines"`
	CaseNumbers []int    `json:"case_numbers"`
	Repeats     int      `json:"repeats"`
	Model       string   `json:"model"`
	EmbedModel  string   `json:"embed_model"`
	Seed        int      `json:"seed"`
}

// Routes — маршруты API v1. Публичны только /healthz и вход по коду.
func (s *Server) Routes() http.Handler {
	root := http.NewServeMux()

	root.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		httpx.WriteJSON(w, http.StatusOK, map[string]string{"status": "ok"})
	})
	root.HandleFunc("POST /v1/auth/login", s.login)
	root.HandleFunc("POST /v1/auth/logout", s.logout)

	// Защищённая часть: тот же путь, что получил запрос.
	sec := http.NewServeMux()
	sec.HandleFunc("GET /v1/auth/me", s.me)
	sec.HandleFunc("GET /v1/suites", s.listSuites)
	sec.HandleFunc("POST /v1/suites", s.createSuite)
	sec.HandleFunc("DELETE /v1/suites/{id}", s.deleteSuite)
	sec.HandleFunc("GET /v1/suite-template", s.suiteTemplate)
	sec.HandleFunc("GET /v1/runs", s.listRuns)
	sec.HandleFunc("POST /v1/runs", s.createRun)
	sec.HandleFunc("GET /v1/runs/{id}", s.getRun)
	sec.HandleFunc("GET /v1/runs/{id}/results", s.listResults)
	sec.HandleFunc("GET /v1/runs/{id}/results/{resultID}", s.getResult)
	sec.HandleFunc("GET /v1/users", s.listUsers)
	sec.HandleFunc("GET /v1/whitelist", s.listWhitelist)
	sec.HandleFunc("POST /v1/whitelist", s.addWhitelist)
	sec.HandleFunc("DELETE /v1/whitelist/{email}", s.removeWhitelist)

	// Команды: граница доступа к данным.
	sec.HandleFunc("GET /v1/tenants", s.listTenants)
	sec.HandleFunc("POST /v1/tenants", s.createTenant)
	sec.HandleFunc("GET /v1/tenants/{id}/members", s.listMembers)
	sec.HandleFunc("POST /v1/tenants/{id}/members", s.addMember)
	sec.HandleFunc("DELETE /v1/tenants/{id}/members/{email}", s.removeMember)
	sec.HandleFunc("GET /v1/tenants/{id}/export", s.exportTenant)
	sec.HandleFunc("POST /v1/tenants/{id}/import", s.importRuns)

	// Конечные шаблоны выше приоритетнее поддерева /v1/.
	root.Handle("/v1/", s.authMiddleware(sec))
	return root
}

// currentUser — пользователь сессии из контекста.
func currentUser(ctx context.Context) *store.User {
	u, _ := ctx.Value(userKey{}).(*store.User)
	return u
}

type userKey struct{}

// authMiddleware проверяет сессию по токену (cookie или X-API-Key) и кладёт пользователя в контекст.
func (s *Server) authMiddleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		token := auth.TokenFromRequest(r)
		if token == "" {
			httpx.WriteProblem(w, http.StatusUnauthorized, "unauthorized", "login required")
			return
		}
		user, err := s.Store.GetSession(r.Context(), auth.Hash(token))
		if errors.Is(err, store.ErrNotFound) {
			httpx.WriteProblem(w, http.StatusUnauthorized, "unauthorized", "session expired or invalid")
			return
		}
		if err != nil {
			httpx.WriteProblem(w, http.StatusInternalServerError, "store", "session lookup failed")
			return
		}
		next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), userKey{}, user)))
	})
}

// platformAdmin — входит ли почта в ADMIN_EMAILS.
func (s *Server) platformAdmin(user *store.User) bool {
	return auth.IsAdmin(user.Email, s.AdminEmails)
}

// isAdmin — админ платформы (для белого списка и списка пользователей).
func (s *Server) isAdmin(user *store.User) bool {
	return s.platformAdmin(user)
}

// SeedAdmin создаёт первого администратора из переменных окружения:
// почта в белый список, роль admin, пароль из ADMIN_PASSWORD.
// Выполняется при старте api, поэтому сервис работает без ручного вмешательства.
func (s *Server) SeedAdmin(ctx context.Context, email, password string) error {
	if strings.TrimSpace(email) == "" {
		return nil
	}
	email = strings.TrimSpace(email)
	if err := s.Store.EnsureUser(ctx, email, store.RoleAdmin); err != nil {
		return err
	}
	if err := s.Store.AddAllowedEmail(ctx, email, "seed", "первый администратор"); err != nil {
		return err
	}
	if strings.TrimSpace(password) == "" {
		return nil // без пароля аккаунт создаётся, вход запрещён до установки пароля
	}
	hash, err := store.HashPassword(strings.TrimSpace(password))
	if err != nil {
		return err
	}
	return s.Store.SetPasswordHash(ctx, email, hash)
}

// tenantAccess — роль пользователя в команде. Платформенный админ — админ везде.
// ErrForbidden, если человек не участник команды.
func (s *Server) tenantAccess(ctx context.Context, user *store.User, tenantID string) (string, error) {
	if s.platformAdmin(user) {
		return store.RoleAdmin, nil
	}
	role, err := s.Store.GetTenantRole(ctx, tenantID, user.Email)
	if errors.Is(err, store.ErrNotFound) {
		return "", ErrForbidden
	}
	if err != nil {
		return "", err
	}
	return role, nil
}

/* ---------- Вход ---------- */

// login — вход по почте и паролю. Почта должна быть в белом списке,
// пароль сверяется с bcrypt-хешем. Роль определяется ADMIN_EMAILS.
func (s *Server) login(w http.ResponseWriter, r *http.Request) {
	var req struct {
		Email    string `json:"email"`
		Password string `json:"password"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20)).Decode(&req); err != nil {
		httpx.WriteProblem(w, http.StatusBadRequest, "invalid body", err.Error())
		return
	}
	email := strings.TrimSpace(req.Email)
	if email == "" || req.Password == "" {
		httpx.WriteProblem(w, http.StatusBadRequest, "validation", "email and password are required")
		return
	}

	allowed, err := s.Store.IsAllowedEmail(r.Context(), email)
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	if !allowed {
		// не отличаем «нет в списке» от «неверный пароль»: не подсказываем перебор
		httpx.WriteProblem(w, http.StatusUnauthorized, "invalid credentials", "check email and password")
		return
	}

	user, hash, err := s.Store.GetUserByEmail(r.Context(), email)
	if errors.Is(err, store.ErrNotFound) {
		// в белом списке, но первый вход: пароль ещё не задан
		httpx.WriteProblem(w, http.StatusUnauthorized, "no password", "ask an admin to set your password")
		return
	}
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	if len(hash) == 0 || !store.CheckPassword(hash, req.Password) {
		httpx.WriteProblem(w, http.StatusUnauthorized, "invalid credentials", "check email and password")
		return
	}

	role := store.RoleUser
	if s.platformAdmin(user) {
		role = store.RoleAdmin
	}
	if err := s.Store.EnsureUser(r.Context(), email, role); err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	token, err := auth.RandomHex(32)
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "random", err.Error())
		return
	}
	expires := time.Now().Add(auth.SessionTTL)
	if err := s.Store.SaveSession(r.Context(), auth.Hash(token), email, role, expires); err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	auth.SetSessionCookie(w, token, s.SecureCookie)
	httpx.WriteJSON(w, http.StatusOK, map[string]any{
		"email": email, "role": role, "expires_at": expires,
		"platform_admin": s.platformAdmin(user),
	})
}

func (s *Server) logout(w http.ResponseWriter, r *http.Request) {
	if token := auth.TokenFromRequest(r); token != "" {
		_ = s.Store.DeleteSession(r.Context(), auth.Hash(token))
	}
	auth.ClearSessionCookie(w, s.SecureCookie)
	httpx.WriteJSON(w, http.StatusOK, map[string]string{"status": "ok"})
}

/* ---------- Белый список ---------- */

func (s *Server) listWhitelist(w http.ResponseWriter, r *http.Request) {
	if !s.isAdmin(currentUser(r.Context())) {
		httpx.WriteProblem(w, http.StatusForbidden, "forbidden", "admin only")
		return
	}
	list, err := s.Store.ListAllowedEmails(r.Context())
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	httpx.WriteJSON(w, http.StatusOK, list)
}

func (s *Server) addWhitelist(w http.ResponseWriter, r *http.Request) {
	if !s.isAdmin(currentUser(r.Context())) {
		httpx.WriteProblem(w, http.StatusForbidden, "forbidden", "admin only")
		return
	}
	var req struct {
		Email    string `json:"email"`
		Password string `json:"password"`
		Note     string `json:"note"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20)).Decode(&req); err != nil {
		httpx.WriteProblem(w, http.StatusBadRequest, "invalid body", err.Error())
		return
	}
	email := strings.TrimSpace(req.Email)
	if email == "" {
		httpx.WriteProblem(w, http.StatusBadRequest, "validation", "email is required")
		return
	}
	// Почта в списке — только право входить; пароль задаётся здесь же, чтобы
	// новый человек мог войти сразу, без второго шага админом.
	if err := s.Store.AddAllowedEmail(r.Context(), email, currentUser(r.Context()).Email, req.Note); err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	if req.Password != "" {
		if err := s.Store.EnsureUser(r.Context(), email, store.RoleUser); err != nil {
			httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
			return
		}
		hash, err := store.HashPassword(req.Password)
		if err != nil {
			httpx.WriteProblem(w, http.StatusInternalServerError, "hash", err.Error())
			return
		}
		if err := s.Store.SetPasswordHash(r.Context(), email, hash); err != nil {
			httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
			return
		}
	}
	httpx.WriteJSON(w, http.StatusCreated, map[string]any{"email": email})
}

func (s *Server) removeWhitelist(w http.ResponseWriter, r *http.Request) {
	if !s.isAdmin(currentUser(r.Context())) {
		httpx.WriteProblem(w, http.StatusForbidden, "forbidden", "admin only")
		return
	}
	err := s.Store.RemoveAllowedEmail(r.Context(), r.PathValue("email"))
	if errors.Is(err, store.ErrNotFound) {
		httpx.WriteProblem(w, http.StatusNotFound, "not found", "email")
		return
	}
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	httpx.WriteJSON(w, http.StatusOK, map[string]string{"status": "removed"})
}

func (s *Server) me(w http.ResponseWriter, r *http.Request) {
	user := currentUser(r.Context())
	httpx.WriteJSON(w, http.StatusOK, map[string]any{
		"email": user.Email, "role": user.Role,
		"platform_admin": s.platformAdmin(user),
	})
}

func (s *Server) listUsers(w http.ResponseWriter, r *http.Request) {
	if !s.platformAdmin(currentUser(r.Context())) {
		httpx.WriteProblem(w, http.StatusForbidden, "forbidden", "platform admin only")
		return
	}
	users, err := s.Store.ListUsersWithTenants(r.Context())
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	httpx.WriteJSON(w, http.StatusOK, users)
}

/* ---------- Команды (тенанты) ---------- */

func (s *Server) listTenants(w http.ResponseWriter, r *http.Request) {
	tenants, err := s.Store.ListTenants(r.Context(), currentUser(r.Context()).Email)
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	if tenants == nil {
		tenants = []store.Tenant{}
	}
	httpx.WriteJSON(w, http.StatusOK, tenants)
}

func (s *Server) createTenant(w http.ResponseWriter, r *http.Request) {
	var req struct {
		Name string `json:"name"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20)).Decode(&req); err != nil {
		httpx.WriteProblem(w, http.StatusBadRequest, "invalid body", err.Error())
		return
	}
	name := strings.TrimSpace(req.Name)
	if name == "" {
		httpx.WriteProblem(w, http.StatusBadRequest, "validation", "name is required")
		return
	}
	id, err := s.Store.CreateTenant(r.Context(), name, currentUser(r.Context()).Email)
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	httpx.WriteJSON(w, http.StatusCreated, map[string]any{"id": id, "name": name, "my_role": store.RoleAdmin})
}

func (s *Server) listMembers(w http.ResponseWriter, r *http.Request) {
	tenantID := r.PathValue("id")
	if _, err := s.tenantAccess(r.Context(), currentUser(r.Context()), tenantID); err != nil {
		writeTenantErr(w, err)
		return
	}
	members, err := s.Store.ListMembers(r.Context(), tenantID)
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	if members == nil {
		members = []store.Member{}
	}
	httpx.WriteJSON(w, http.StatusOK, members)
}

func (s *Server) addMember(w http.ResponseWriter, r *http.Request) {
	tenantID := r.PathValue("id")
	role, err := s.tenantAccess(r.Context(), currentUser(r.Context()), tenantID)
	if err != nil {
		writeTenantErr(w, err)
		return
	}
	if role != store.RoleAdmin {
		httpx.WriteProblem(w, http.StatusForbidden, "forbidden", "tenant admin only")
		return
	}
	var req struct {
		Email string `json:"email"`
		Role  string `json:"role"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20)).Decode(&req); err != nil {
		httpx.WriteProblem(w, http.StatusBadRequest, "invalid body", err.Error())
		return
	}
	if strings.TrimSpace(req.Email) == "" {
		httpx.WriteProblem(w, http.StatusBadRequest, "validation", "email is required")
		return
	}
	if req.Role != store.RoleAdmin && req.Role != store.RoleUser {
		req.Role = store.RoleUser
	}
	if err := s.Store.AddMember(r.Context(), tenantID, strings.TrimSpace(req.Email), req.Role); err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	httpx.WriteJSON(w, http.StatusCreated, map[string]any{"email": req.Email, "role": req.Role})
}

func (s *Server) removeMember(w http.ResponseWriter, r *http.Request) {
	tenantID := r.PathValue("id")
	role, err := s.tenantAccess(r.Context(), currentUser(r.Context()), tenantID)
	if err != nil {
		writeTenantErr(w, err)
		return
	}
	if role != store.RoleAdmin {
		httpx.WriteProblem(w, http.StatusForbidden, "forbidden", "tenant admin only")
		return
	}
	err = s.Store.RemoveMember(r.Context(), tenantID, r.PathValue("email"))
	switch {
	case errors.Is(err, store.ErrNotFound):
		httpx.WriteProblem(w, http.StatusNotFound, "not found", "member")
	case errors.Is(err, store.ErrLastAdmin):
		httpx.WriteProblem(w, http.StatusConflict, "conflict", "cannot remove the last admin")
	case err != nil:
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
	default:
		httpx.WriteJSON(w, http.StatusOK, map[string]string{"status": "removed"})
	}
}

// writeTenantErr — единая запись ошибок доступа к команде.
// Чужая команда даёт 404, а не 403: не подтверждаем её существование.
func writeTenantErr(w http.ResponseWriter, err error) {
	switch {
	case errors.Is(err, ErrForbidden), errors.Is(err, store.ErrNotFound):
		httpx.WriteProblem(w, http.StatusNotFound, "not found", "tenant")
	default:
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
	}
}

/* ---------- Передача данных ---------- */

// exportTenant — выгрузка команды целиком: прогоны и результаты в JSON.
// Доступно любому участнику: это данные его команды.
func (s *Server) exportTenant(w http.ResponseWriter, r *http.Request) {
	tenantID := r.PathValue("id")
	if _, err := s.tenantAccess(r.Context(), currentUser(r.Context()), tenantID); err != nil {
		writeTenantErr(w, err)
		return
	}
	bundle, err := s.Store.ExportTenant(r.Context(), tenantID)
	if errors.Is(err, store.ErrNotFound) {
		httpx.WriteProblem(w, http.StatusNotFound, "not found", "tenant")
		return
	}
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Content-Disposition", fmt.Sprintf(`attachment; filename="aieval-%s.json"`, tenantID))
	w.WriteHeader(http.StatusOK)
	_ = json.NewEncoder(w).Encode(bundle)
}

// importRuns — загрузка ранее выгруженного бандла в команду. Только админ команды:
// импорт создаёт прогоны от её имени. Модели не запускаются.
func (s *Server) importRuns(w http.ResponseWriter, r *http.Request) {
	tenantID := r.PathValue("id")
	role, err := s.tenantAccess(r.Context(), currentUser(r.Context()), tenantID)
	if err != nil {
		writeTenantErr(w, err)
		return
	}
	if role != store.RoleAdmin {
		httpx.WriteProblem(w, http.StatusForbidden, "forbidden", "tenant admin only")
		return
	}
	if exists, err := s.Store.TenantExists(r.Context(), tenantID); err != nil || !exists {
		httpx.WriteProblem(w, http.StatusNotFound, "not found", "tenant")
		return
	}

	var bundle store.TransferBundle
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, MaxImportBytes)).Decode(&bundle); err != nil {
		httpx.WriteProblem(w, http.StatusBadRequest, "invalid body", err.Error())
		return
	}
	if bundle.Version != 1 {
		httpx.WriteProblem(w, http.StatusBadRequest, "validation", "unsupported bundle version")
		return
	}
	if len(bundle.Runs) == 0 {
		httpx.WriteProblem(w, http.StatusBadRequest, "validation", "bundle has no runs")
		return
	}
	for _, tr := range bundle.Runs {
		if tr.ID == "" || tr.SuiteID == "" {
			httpx.WriteProblem(w, http.StatusBadRequest, "validation", "each run needs id and suite_id")
			return
		}
	}

	report, err := s.Store.ImportRuns(r.Context(), tenantID, &bundle)
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	httpx.WriteJSON(w, http.StatusOK, report)
}

/* ---------- Прогоны ---------- */

func (s *Server) createRun(w http.ResponseWriter, r *http.Request) {
	var req CreateRunRequest
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20)).Decode(&req); err != nil {
		httpx.WriteProblem(w, http.StatusBadRequest, "invalid body", err.Error())
		return
	}
	if req.SuiteID == "" {
		httpx.WriteProblem(w, http.StatusBadRequest, "validation", "suite_id is required")
		return
	}
	if req.TenantID == "" {
		httpx.WriteProblem(w, http.StatusBadRequest, "validation", "tenant_id is required")
		return
	}
	if _, err := s.tenantAccess(r.Context(), currentUser(r.Context()), req.TenantID); err != nil {
		writeTenantErr(w, err)
		return
	}
	if len(req.Pipelines) == 0 {
		req.Pipelines = pipeline.Known
	}
	for _, p := range req.Pipelines {
		if !contains(pipeline.Known, p) {
			httpx.WriteProblem(w, http.StatusBadRequest, "validation", fmt.Sprintf("unknown pipeline %q", p))
			return
		}
	}
	if req.Repeats == 0 {
		req.Repeats = 1
	}
	if req.Repeats < 1 || req.Repeats > 10 {
		httpx.WriteProblem(w, http.StatusBadRequest, "validation", "repeats must be in 1..10")
		return
	}
	if req.Model == "" {
		req.Model = s.DefaultModel
	}
	if req.EmbedModel == "" {
		req.EmbedModel = s.DefaultEmbed
	}
	if req.Seed == 0 {
		req.Seed = s.DefaultSeed
	}

	suiteDef, err := s.resolveSuite(r.Context(), req.SuiteID, req.TenantID)
	switch {
	case errors.Is(err, errSuiteNotFound):
		httpx.WriteProblem(w, http.StatusNotFound, "suite not found", req.SuiteID)
		return
	case errors.Is(err, errSuiteOtherTeam):
		httpx.WriteProblem(w, http.StatusForbidden, "forbidden", "набор принадлежит другой команде")
		return
	case err != nil:
		httpx.WriteProblem(w, http.StatusBadGateway, "suite service unavailable", err.Error())
		return
	}
	for _, n := range req.CaseNumbers {
		if _, ok := suiteDef.Case(n); !ok {
			httpx.WriteProblem(w, http.StatusBadRequest, "validation", fmt.Sprintf("case %d not in suite", n))
			return
		}
	}
	if contains(req.Pipelines, pipeline.KG) {
		if missing := suiteDef.KGMissing(req.CaseNumbers); len(missing) > 0 {
			httpx.WriteProblem(w, http.StatusBadRequest, "validation", fmt.Sprintf(
				"у кейсов %v нет kg_operation: для kg_rag её нужно задать в наборе, либо запустите только naive_rag", missing))
			return
		}
	}

	user := currentUser(r.Context())
	id, err := s.Store.CreateRun(r.Context(), store.Run{
		TenantID: req.TenantID, SuiteID: req.SuiteID, OwnerEmail: user.Email, Pipelines: req.Pipelines,
		CaseNumbers: req.CaseNumbers, Model: req.Model, EmbedModel: req.EmbedModel,
		Repeats: req.Repeats, Seed: req.Seed,
	})
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	httpx.WriteJSON(w, http.StatusAccepted, map[string]any{
		"id": id, "status": "queued", "links": map[string]string{"self": "/v1/runs/" + id},
	})
}

// checkRunAccess — доступ к прогону через членство в его команде.
func (s *Server) checkRunAccess(w http.ResponseWriter, r *http.Request, run *store.Run) bool {
	if _, err := s.tenantAccess(r.Context(), currentUser(r.Context()), run.TenantID); err != nil {
		httpx.WriteProblem(w, http.StatusNotFound, "not found", "run")
		return false
	}
	return true
}

func (s *Server) getRun(w http.ResponseWriter, r *http.Request) {
	run, err := s.Store.GetRun(r.Context(), r.PathValue("id"))
	if writeStoreErr(w, err) {
		return
	}
	if !s.checkRunAccess(w, r, run) {
		return
	}
	httpx.WriteJSON(w, http.StatusOK, run)
}

func (s *Server) listRuns(w http.ResponseWriter, r *http.Request) {
	user := currentUser(r.Context())
	runs, err := s.Store.ListRuns(r.Context(), user.Email, r.URL.Query().Get("tenant_id"), s.platformAdmin(user), 200)
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	if runs == nil {
		runs = []store.Run{}
	}
	httpx.WriteJSON(w, http.StatusOK, runs)
}

func (s *Server) listResults(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	run, err := s.Store.GetRun(r.Context(), id)
	if writeStoreErr(w, err) {
		return
	}
	if !s.checkRunAccess(w, r, run) {
		return
	}
	res, err := s.Store.ListResults(r.Context(), id, r.URL.Query().Get("pipeline"))
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
		return
	}
	if res == nil {
		res = []store.Result{}
	}
	httpx.WriteJSON(w, http.StatusOK, res)
}

func (s *Server) getResult(w http.ResponseWriter, r *http.Request) {
	runID := r.PathValue("id")
	run, err := s.Store.GetRun(r.Context(), runID)
	if writeStoreErr(w, err) {
		return
	}
	if !s.checkRunAccess(w, r, run) {
		return
	}
	res, err := s.Store.GetResult(r.Context(), runID, r.PathValue("resultID"))
	if writeStoreErr(w, err) {
		return
	}
	httpx.WriteJSON(w, http.StatusOK, res)
}

// writeStoreErr пишет ошибку и возвращает true, если err не nil.
func writeStoreErr(w http.ResponseWriter, err error) bool {
	switch {
	case err == nil:
		return false
	case errors.Is(err, store.ErrNotFound):
		httpx.WriteProblem(w, http.StatusNotFound, "not found", err.Error())
	default:
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", err.Error())
	}
	return true
}

func contains(list []string, v string) bool {
	for _, x := range list {
		if x == v {
			return true
		}
	}
	return false
}
