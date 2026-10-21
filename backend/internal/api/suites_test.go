package api

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"aieval/internal/store"
	"aieval/internal/suite"
)

func TestSuiteTemplateIsDownloadableAndValid(t *testing.T) {
	s := &Server{}
	rec := httptest.NewRecorder()
	s.suiteTemplate(rec, httptest.NewRequest(http.MethodGet, "/v1/suite-template", nil))

	if rec.Code != http.StatusOK {
		t.Fatalf("статус %d", rec.Code)
	}
	if cd := rec.Header().Get("Content-Disposition"); !strings.Contains(cd, "attachment") {
		t.Fatalf("шаблон должен скачиваться, Content-Disposition=%q", cd)
	}
	if _, err := suite.ParseCustom(rec.Body.Bytes(), "c-check"); err != nil {
		t.Fatalf("шаблон из API не проходит проверку: %v", err)
	}
}

func TestCustomItemKGReady(t *testing.T) {
	now := time.Now()
	cases := []struct {
		name      string
		count, kg int
		want      bool
	}{
		{"все кейсы с операцией", 3, 3, true},
		{"часть без операции", 3, 2, false},
		{"пустой набор", 0, 0, false},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			item := customItem(store.CustomSuite{
				ID: "c-1", TenantID: "t", CaseCount: c.count, KGCases: c.kg, CreatedAt: now,
			})
			if item.KGReady != c.want {
				t.Fatalf("kg_ready=%v, ожидалось %v", item.KGReady, c.want)
			}
			if item.Source != "custom" {
				t.Fatalf("source=%q", item.Source)
			}
		})
	}
}
