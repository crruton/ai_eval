package api

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strings"
	"time"
	"unicode/utf8"

	"aieval/internal/clients"
	"aieval/internal/httpx"
	"aieval/internal/store"
	"aieval/internal/suite"
)

// SuiteItem — строка списка наборов: встроенный (source=builtin) или пользовательский (source=custom).
type SuiteItem struct {
	ID         string `json:"id"`
	Name       string `json:"name"`
	Source     string `json:"source"`
	TenantID   string `json:"tenant_id,omitempty"`
	OwnerEmail string `json:"owner_email,omitempty"`
	CaseCount  int    `json:"case_count"`
	// KGReady — у всех кейсов есть kg_operation, значит прогон kg_rag возможен.
	KGReady   bool       `json:"kg_ready"`
	CreatedAt *time.Time `json:"created_at,omitempty"`
}

var (
	errSuiteNotFound  = errors.New("suite not found")
	errSuiteOtherTeam = errors.New("suite belongs to another team")
)

const maxSuiteNameLen = 120

// listSuites возвращает встроенные наборы и наборы команд пользователя. ?tenant_id= оставляет
// пользовательские наборы только одной команды.
func (s *Server) listSuites(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	user := currentUser(ctx)
	builtin, err := s.Suites.ListSuites(ctx)
	if err != nil {
		httpx.WriteProblem(w, http.StatusBadGateway, "suite service unavailable", err.Error())
		return
	}
	custom, err := s.Store.ListCustomSuites(ctx, user.Email, s.platformAdmin(user))
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", "list custom suites failed")
		return
	}
	tenantFilter := r.URL.Query().Get("tenant_id")

	items := []SuiteItem{}
	for _, b := range builtin {
		items = append(items, SuiteItem{ID: b.ID, Name: b.ID, Source: "builtin", CaseCount: b.CaseCount, KGReady: true})
	}
	for _, c := range custom {
		if tenantFilter != "" && c.TenantID != tenantFilter {
			continue
		}
		items = append(items, customItem(c))
	}
	httpx.WriteJSON(w, http.StatusOK, items)
}

func customItem(c store.CustomSuite) SuiteItem {
	created := c.CreatedAt
	return SuiteItem{
		ID: c.ID, Name: c.Name, Source: "custom", TenantID: c.TenantID, OwnerEmail: c.OwnerEmail,
		CaseCount: c.CaseCount, KGReady: c.CaseCount > 0 && c.KGCases == c.CaseCount, CreatedAt: &created,
	}
}

// createSuite принимает набор (YAML или JSON) и сохраняет его в команде. Проверка — те же правила, что у встроенных.
func (s *Server) createSuite(w http.ResponseWriter, r *http.Request) {
	var req struct {
		TenantID string `json:"tenant_id"`
		Name     string `json:"name"`
		Content  string `json:"content"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, suite.MaxCustomBytes+64<<10)).Decode(&req); err != nil {
		httpx.WriteProblem(w, http.StatusBadRequest, "invalid body", "набор слишком большой или запрос повреждён")
		return
	}
	if req.TenantID == "" {
		httpx.WriteProblem(w, http.StatusBadRequest, "validation", "выберите команду")
		return
	}
	user := currentUser(r.Context())
	if _, err := s.tenantAccess(r.Context(), user, req.TenantID); err != nil {
		writeTenantErr(w, err)
		return
	}
	name := strings.TrimSpace(req.Name)
	if name == "" || utf8.RuneCountInString(name) > maxSuiteNameLen {
		httpx.WriteProblem(w, http.StatusBadRequest, "validation", "укажите название набора (до 120 символов)")
		return
	}
	if strings.TrimSpace(req.Content) == "" {
		httpx.WriteProblem(w, http.StatusBadRequest, "validation", "вставьте содержимое набора или выберите файл")
		return
	}
	id, err := store.NewCustomSuiteID()
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "random", "не удалось создать id набора")
		return
	}
	def, err := suite.ParseCustom([]byte(req.Content), id)
	if err != nil {
		var ve *suite.ValidationError
		if errors.As(err, &ve) {
			httpx.WriteJSON(w, http.StatusUnprocessableEntity, map[string]any{
				"title":    "набор не прошёл проверку",
				"detail":   "исправьте ошибки и загрузите снова",
				"problems": ve.Problems,
			})
			return
		}
		httpx.WriteProblem(w, http.StatusBadRequest, "invalid suite", err.Error())
		return
	}
	body, err := json.Marshal(def)
	if err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "marshal", "не удалось сохранить набор")
		return
	}
	kg := 0
	for _, c := range def.Cases {
		if c.KGOperation != nil {
			kg++
		}
	}
	meta := store.CustomSuite{
		ID: id, TenantID: req.TenantID, OwnerEmail: user.Email, Name: name,
		CaseCount: len(def.Cases), KGCases: kg,
	}
	if err := s.Store.CreateCustomSuite(r.Context(), meta, body); err != nil {
		httpx.WriteProblem(w, http.StatusInternalServerError, "store", "не удалось сохранить набор")
		return
	}
	stored := meta
	stored.CreatedAt = time.Now()
	httpx.WriteJSON(w, http.StatusCreated, customItem(stored))
}

// deleteSuite удаляет пользовательский набор. Может владелец набора или администратор команды.
func (s *Server) deleteSuite(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if !store.IsCustomSuiteID(id) {
		httpx.WriteProblem(w, http.StatusBadRequest, "forbidden", "встроенные наборы нельзя удалить")
		return
	}
	user := currentUser(r.Context())
	meta, _, err := s.Store.GetCustomSuite(r.Context(), id)
	if writeStoreErr(w, err) {
		return
	}
	role, err := s.tenantAccess(r.Context(), user, meta.TenantID)
	if err != nil {
		writeTenantErr(w, err)
		return
	}
	if role != store.RoleAdmin && meta.OwnerEmail != user.Email {
		httpx.WriteProblem(w, http.StatusForbidden, "forbidden", "удалить набор может его автор или администратор команды")
		return
	}
	if writeStoreErr(w, s.Store.DeleteCustomSuite(r.Context(), id)) {
		return
	}
	httpx.WriteJSON(w, http.StatusOK, map[string]string{"status": "ok"})
}

// suiteTemplate отдаёт пример набора для скачивания.
func (s *Server) suiteTemplate(w http.ResponseWriter, _ *http.Request) {
	w.Header().Set("Content-Type", "text/yaml; charset=utf-8")
	w.Header().Set("Content-Disposition", `attachment; filename="suite-template.yaml"`)
	_, _ = io.WriteString(w, suite.Template)
}

// resolveSuite возвращает набор для прогона. Пользовательский набор доступен только своей команде.
func (s *Server) resolveSuite(ctx context.Context, id, tenantID string) (*suite.Suite, error) {
	if store.IsCustomSuiteID(id) {
		meta, body, err := s.Store.GetCustomSuite(ctx, id)
		if errors.Is(err, store.ErrNotFound) {
			return nil, errSuiteNotFound
		}
		if err != nil {
			return nil, err
		}
		if meta.TenantID != tenantID {
			return nil, errSuiteOtherTeam
		}
		var def suite.Suite
		if err := json.Unmarshal(body, &def); err != nil {
			return nil, err
		}
		return &def, nil
	}
	def, err := s.Suites.GetSuite(ctx, id)
	if errors.Is(err, clients.ErrNotFound) {
		return nil, errSuiteNotFound
	}
	return def, err
}
