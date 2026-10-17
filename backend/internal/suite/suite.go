// Package suite загружает и валидирует наборы кейсов (suites/<name>/suite.yaml).
// Набор — единственный источник истины: граф, документы и эталон читаются отсюда.
package suite

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"aieval/internal/graphops"

	"gopkg.in/yaml.v3"
)

// ExpectedCaseCount — число кейсов набора по умолчанию (исходные 14).
const ExpectedCaseCount = 14

// Suite — набор кейсов.
type Suite struct {
	ID                string `yaml:"suite_id" json:"id"`
	Version           string `yaml:"version" json:"version"`
	Status            string `yaml:"status" json:"status"`
	ExpectedCaseCount int    `yaml:"expected_case_count" json:"expected_case_count"`
	Cases             []Case `yaml:"cases" json:"cases"`
}

// Case — один кейс: запрос, документы для naive RAG, граф для KG RAG и эталон.
type Case struct {
	ID             string        `yaml:"id" json:"id"`
	Number         int           `yaml:"number" json:"number"`
	Category       string        `yaml:"category" json:"category"`
	Title          string        `yaml:"title" json:"title"`
	Query          string        `yaml:"query" json:"query"`
	NaiveTopK      int           `yaml:"naive_top_k,omitempty" json:"naive_top_k,omitempty"`
	Documents      []Document    `yaml:"documents" json:"documents"`
	Evidence       Evidence      `yaml:"evidence" json:"evidence"`
	Graph          graphops.Spec `yaml:"graph" json:"graph"`
	KGOperation    *Operation    `yaml:"kg_operation,omitempty" json:"kg_operation,omitempty"`
	RequiredFacts  []Fact        `yaml:"required_facts" json:"required_facts"`
	ForbiddenFacts []Fact        `yaml:"forbidden_facts" json:"forbidden_facts"`
}

// Document — текстовый документ кейса.
type Document struct {
	ID   string `yaml:"id" json:"id"`
	Text string `yaml:"text" json:"text"`
}

// Evidence — эталонные документы, которые обязаны попасть в контекст (Context Recall).
type Evidence struct {
	Documents []string `yaml:"documents" json:"documents"`
}

// Operation — графовая операция кейса и её параметры.
type Operation struct {
	Name   string         `yaml:"name" json:"name"`
	Params map[string]any `yaml:"params" json:"params"`
}

// Fact — факт эталона: найден, если совпал хотя бы один алиас.
type Fact struct {
	Aliases []string `yaml:"aliases" json:"aliases"`
	Reason  string   `yaml:"reason,omitempty" json:"reason,omitempty"`
}

// TopK возвращает top_k для naive RAG (по умолчанию 2, как в исходном ноутбуке).
func (c Case) TopK() int {
	if c.NaiveTopK > 0 {
		return c.NaiveTopK
	}
	return 2
}

// Case возвращает кейс по номеру.
func (s *Suite) Case(number int) (Case, bool) {
	for _, c := range s.Cases {
		if c.Number == number {
			return c, true
		}
	}
	return Case{}, false
}

// ValidationError — набор не прошёл валидацию; Problems — все найденные проблемы.
type ValidationError struct {
	Problems []string
}

func (e *ValidationError) Error() string {
	return fmt.Sprintf("suite invalid: %s", strings.Join(e.Problems, "; "))
}

// Load читает и валидирует один файл набора.
func Load(path string) (*Suite, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var s Suite
	if err := yaml.Unmarshal(data, &s); err != nil {
		return nil, fmt.Errorf("%s: %w", path, err)
	}
	if s.ExpectedCaseCount == 0 {
		s.ExpectedCaseCount = ExpectedCaseCount
	}
	if problems := Validate(&s); len(problems) > 0 {
		return nil, &ValidationError{Problems: problems}
	}
	return &s, nil
}

// LoadDir загружает все наборы вида <dir>/<name>/suite.yaml. Ключ карты — suite_id.
func LoadDir(dir string) (map[string]*Suite, error) {
	files, err := filepath.Glob(filepath.Join(dir, "*", "suite.yaml"))
	if err != nil {
		return nil, err
	}
	suites := map[string]*Suite{}
	for _, f := range files {
		s, err := Load(f)
		if err != nil {
			return nil, err
		}
		if _, dup := suites[s.ID]; dup {
			return nil, fmt.Errorf("duplicate suite_id %q", s.ID)
		}
		suites[s.ID] = s
	}
	return suites, nil
}

// Validate проверяет инварианты набора и возвращает список проблем (пустой — валидно).
func Validate(s *Suite) []string {
	var problems []string
	add := func(format string, args ...any) { problems = append(problems, fmt.Sprintf(format, args...)) }

	if s.ID == "" {
		add("suite_id пустой")
	}
	if len(s.Cases) != s.ExpectedCaseCount {
		add("ожидалось %d кейсов, найдено %d", s.ExpectedCaseCount, len(s.Cases))
	}
	seenID := map[string]bool{}
	seenNum := map[int]bool{}
	for _, c := range s.Cases {
		prefix := fmt.Sprintf("кейс %s", c.ID)
		if seenID[c.ID] {
			add("дублирующийся id %q", c.ID)
		}
		seenID[c.ID] = true
		if seenNum[c.Number] {
			add("дублирующийся number %d", c.Number)
		}
		seenNum[c.Number] = true

		if strings.TrimSpace(c.Query) == "" {
			add("%s: пустой запрос", prefix)
		}
		docs := map[string]bool{}
		for _, d := range c.Documents {
			docs[d.ID] = true
		}
		if len(docs) == 0 {
			add("%s: нет документов", prefix)
		}
		if len(c.Evidence.Documents) == 0 {
			add("%s: нет эталонных документов (Context Recall не измеряется)", prefix)
		}
		for _, id := range c.Evidence.Documents {
			if !docs[id] {
				add("%s: эталонный документ %q не найден", prefix, id)
			}
		}
		if len(c.RequiredFacts) == 0 {
			add("%s: нет обязательных фактов", prefix)
		}
		for _, f := range c.RequiredFacts {
			problems = append(problems, checkFact(prefix, "required", f)...)
		}
		for _, f := range c.ForbiddenFacts {
			problems = append(problems, checkFact(prefix, "forbidden", f)...)
			if f.Reason == "" {
				add("%s: запрещённый факт без reason", prefix)
			}
		}
		if c.KGOperation != nil {
			problems = append(problems, checkOperation(prefix, c)...)
		}
	}
	return problems
}

func checkFact(prefix, kind string, f Fact) []string {
	if len(f.Aliases) == 0 {
		return []string{fmt.Sprintf("%s: %s-факт без алиасов", prefix, kind)}
	}
	for _, a := range f.Aliases {
		if strings.TrimSpace(a) == "" {
			return []string{fmt.Sprintf("%s: %s-факт с пустым алиасом", prefix, kind)}
		}
	}
	return nil
}

func checkOperation(prefix string, c Case) []string {
	name := c.KGOperation.Name
	allowed := map[string]bool{}
	for _, n := range graphops.Names() {
		allowed[n] = true
	}
	if !allowed[name] {
		return []string{fmt.Sprintf("%s: неизвестная операция %q", prefix, name)}
	}
	return nil
}
