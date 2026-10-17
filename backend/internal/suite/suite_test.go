package suite

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

const realSuite = "../../../ai/suites/kg_rag_14/suite.yaml"

func TestRealSuiteIsValidAndComplete(t *testing.T) {
	s, err := Load(realSuite)
	if err != nil {
		t.Fatalf("real suite must load: %v", err)
	}
	if len(s.Cases) != 14 {
		t.Fatalf("want 14 cases, got %d", len(s.Cases))
	}
	for n := 1; n <= 14; n++ {
		c, ok := s.Case(n)
		if !ok {
			t.Fatalf("case %d missing", n)
		}
		if c.KGOperation == nil && n != 0 {
			t.Errorf("case %d has no kg_operation", n)
		}
	}
}

func TestValidateReportsAllProblems(t *testing.T) {
	bad := &Suite{ID: "x", ExpectedCaseCount: 2, Cases: []Case{
		{ID: "a", Number: 1, Query: "", RequiredFacts: nil},
		{ID: "a", Number: 1, Query: "q", Documents: []Document{{ID: "d1", Text: "t"}},
			Evidence:       Evidence{Documents: []string{"missing"}},
			RequiredFacts:  []Fact{{Aliases: []string{"x"}}},
			ForbiddenFacts: []Fact{{Aliases: []string{"y"}}}, // без reason
			KGOperation:    &Operation{Name: "no_such_op"},
		},
	}}
	problems := strings.Join(Validate(bad), "\n")
	for _, want := range []string{
		"пустой запрос",
		"дублирующийся id",
		"дублирующийся number",
		"эталонный документ \"missing\"",
		"без reason",
		"неизвестная операция",
	} {
		if !strings.Contains(problems, want) {
			t.Errorf("expected problem %q in:\n%s", want, problems)
		}
	}
}

func TestLoadRejectsBrokenFile(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "suite.yaml")
	if err := os.WriteFile(path, []byte("suite_id: x\nexpected_case_count: 1\ncases: []\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	_, err := Load(path)
	var ve *ValidationError
	if !errors.As(err, &ve) {
		t.Fatalf("want ValidationError, got %v", err)
	}
}
