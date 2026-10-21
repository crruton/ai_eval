package suite

import (
	"fmt"

	"gopkg.in/yaml.v3"
)

// Ограничения для наборов, которые загружают пользователи.
const (
	MaxCustomCases = 200
	MaxCustomBytes = 2 << 20 // 2 МБ
)

// Template — пример набора для пользователя. Тест проверяет, что он проходит валидацию.
const Template = `# Пример пользовательского набора. Файл можно сохранить как .yaml и загрузить в AI Eval.
#
# Один кейс = один вопрос.
#   documents   — тексты, из которых naive RAG выбирает контекст (top-k по близости);
#   evidence    — id документов, где на самом деле есть ответ (для Context Recall);
#   graph       — граф знаний для kg_rag: узлы и связи;
#   kg_operation — какую операцию графа выполнить (без неё кейс не проходит в kg_rag);
#   required_facts  — что обязано быть в ответе (каждый факт — список вариантов написания);
#   forbidden_facts — чего в ответе быть не должно, с причиной.
cases:
  - id: case_01
    number: 1
    category: пример
    title: Кто руководит отделом закупок
    query: Кто руководит отделом закупок?
    documents:
      - {id: d1, text: "Отделом закупок с 2024 года руководит Анна Петрова."}
      - {id: d2, text: "Склад компании находится на северной окраине города."}
      - {id: d3, text: "Отдел маркетинга возглавляет Иван Сидоров."}
    evidence:
      documents: [d1]
    graph:
      edges:
        - {source: "Отдел закупок", target: "Анна Петрова", relation: led_by}
        - {source: "Отдел маркетинга", target: "Иван Сидоров", relation: led_by}
    kg_operation:
      name: get_graph_context
      params: {start_node: "Отдел закупок", hops: 1}
    required_facts:
      - {aliases: ["Анна Петрова", "Петрова"]}
    forbidden_facts:
      - {aliases: ["Иван Сидоров"], reason: "руководитель другого отдела"}
`

// ParseCustom разбирает набор, который загрузил пользователь (YAML или JSON), и проверяет его
// теми же правилами, что встроенные наборы. Количество кейсов не фиксировано: от 1 до MaxCustomCases.
// id назначает сервер, поэтому поле suite_id из файла игнорируется.
func ParseCustom(data []byte, id string) (*Suite, error) {
	if len(data) > MaxCustomBytes {
		return nil, fmt.Errorf("файл больше %d байт", MaxCustomBytes)
	}
	var s Suite
	if err := yaml.Unmarshal(data, &s); err != nil {
		return nil, fmt.Errorf("не удалось разобрать файл: %w", err)
	}
	s.ID = id
	s.ExpectedCaseCount = len(s.Cases)

	var problems []string
	switch {
	case len(s.Cases) == 0:
		problems = append(problems, "в наборе нет ни одного кейса (раздел cases)")
	case len(s.Cases) > MaxCustomCases:
		problems = append(problems, fmt.Sprintf("кейсов больше %d", MaxCustomCases))
	}
	for _, c := range s.Cases {
		if c.Number < 1 {
			problems = append(problems, fmt.Sprintf("кейс %q: number должен быть больше 0", c.ID))
		}
	}
	problems = append(problems, Validate(&s)...)
	if len(problems) > 0 {
		return nil, &ValidationError{Problems: problems}
	}
	return &s, nil
}

// KGMissing возвращает номера кейсов из numbers (или всех, если список пуст), у которых нет kg_operation.
// Такие кейсы не могут пройти в kg_rag.
func (s *Suite) KGMissing(numbers []int) []int {
	want := map[int]bool{}
	for _, n := range numbers {
		want[n] = true
	}
	var missing []int
	for _, c := range s.Cases {
		if (len(want) == 0 || want[c.Number]) && c.KGOperation == nil {
			missing = append(missing, c.Number)
		}
	}
	return missing
}
