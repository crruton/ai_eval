package suite

import (
	"errors"
	"strings"
	"testing"
)

func TestTemplateIsValid(t *testing.T) {
	s, err := ParseCustom([]byte(Template), "c-test")
	if err != nil {
		t.Fatalf("шаблон должен проходить валидацию: %v", err)
	}
	if len(s.Cases) != 1 || s.ExpectedCaseCount != 1 {
		t.Fatalf("ожидался один кейс, получено %d", len(s.Cases))
	}
	if s.ID != "c-test" {
		t.Fatalf("id должен назначаться сервером, получено %q", s.ID)
	}
}

func TestParseCustomAcceptsAnyCaseCount(t *testing.T) {
	// Встроенный набор фиксирован на 14 кейсов; пользовательский — нет.
	one := []byte(Template)
	if _, err := ParseCustom(one, "c-1"); err != nil {
		t.Fatalf("1 кейс должен проходить: %v", err)
	}
}

func TestParseCustomIgnoresSuiteIDFromFile(t *testing.T) {
	s, err := ParseCustom([]byte("suite_id: kg_rag_14\nexpected_case_count: 14\n"+Template), "c-mine")
	if err != nil {
		t.Fatalf("неожиданная ошибка: %v", err)
	}
	if s.ID != "c-mine" {
		t.Fatalf("suite_id из файла не должен переопределять id, получено %q", s.ID)
	}
	if s.ExpectedCaseCount != 1 {
		t.Fatalf("expected_case_count из файла должен игнорироваться, получено %d", s.ExpectedCaseCount)
	}
}

func TestParseCustomRejectsProblems(t *testing.T) {
	cases := map[string]struct {
		body string
		want string
	}{
		"нет кейсов": {
			body: "cases: []\n",
			want: "нет ни одного кейса",
		},
		"нет evidence": {
			body: strings.Replace(Template, "evidence:\n      documents: [d1]", "evidence:\n      documents: []", 1),
			want: "Context Recall",
		},
		"неизвестная операция графа": {
			body: strings.Replace(Template, "name: get_graph_context", "name: no_such_op", 1),
			want: "неизвестная операция",
		},
		"нет required_facts": {
			body: strings.Replace(Template, "required_facts:\n      - {aliases: [\"Анна Петрова\", \"Петрова\"]}", "required_facts: []", 1),
			want: "нет обязательных фактов",
		},
		"номер меньше 1": {
			body: strings.Replace(Template, "number: 1", "number: 0", 1),
			want: "number должен быть больше 0",
		},
		"дубль номера": {
			body: Template + strings.Replace(strings.Replace(Template, "id: case_01", "id: case_02", 1), "cases:", "", 1),
			want: "number 1",
		},
		"битый YAML": {
			body: "cases: [\n",
			want: "не удалось разобрать",
		},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			_, err := ParseCustom([]byte(tc.body), "c-x")
			if err == nil {
				t.Fatalf("ожидалась ошибка, содержащая %q", tc.want)
			}
			var ve *ValidationError
			msg := err.Error()
			if errors.As(err, &ve) {
				msg = strings.Join(ve.Problems, "; ")
			}
			if !strings.Contains(msg, tc.want) {
				t.Fatalf("ожидалось %q в %q", tc.want, msg)
			}
		})
	}
}

func TestParseCustomRejectsTooLarge(t *testing.T) {
	big := make([]byte, MaxCustomBytes+1)
	if _, err := ParseCustom(big, "c-x"); err == nil {
		t.Fatal("файл больше лимита должен отклоняться")
	}
}

func TestKGMissing(t *testing.T) {
	s, err := ParseCustom([]byte(Template), "c-x")
	if err != nil {
		t.Fatal(err)
	}
	if got := s.KGMissing(nil); len(got) != 0 {
		t.Fatalf("у шаблона есть kg_operation, получено %v", got)
	}
	s.Cases[0].KGOperation = nil
	if got := s.KGMissing([]int{1}); len(got) != 1 || got[0] != 1 {
		t.Fatalf("ожидался кейс 1 без операции, получено %v", got)
	}
	if got := s.KGMissing([]int{99}); len(got) != 0 {
		t.Fatalf("номер вне набора не должен попадать в список, получено %v", got)
	}
}
