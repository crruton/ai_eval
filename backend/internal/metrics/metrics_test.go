package metrics

import (
	"testing"

	"aieval/internal/suite"
)

func caseWith(required, forbidden []string) suite.Case {
	c := suite.Case{}
	for _, r := range required {
		c.RequiredFacts = append(c.RequiredFacts, suite.Fact{Aliases: []string{r}})
	}
	for _, f := range forbidden {
		c.ForbiddenFacts = append(c.ForbiddenFacts, suite.Fact{Aliases: []string{f}, Reason: "r"})
	}
	return c
}

func TestMatchAliasRespectsWordStart(t *testing.T) {
	if MatchAlias(Normalize("техника несовместимы"), "совместим") {
		t.Fatal("alias must not match inside another word")
	}
	if !MatchAlias(Normalize("Несовместимы и т.д."), "несовмест") {
		t.Fatal("stem at word start must match, case-insensitive")
	}
	if !MatchAlias(Normalize("уровень ёлки"), "ЕЛКИ") {
		t.Fatal("ё/е and case must be normalized")
	}
}

func TestScoreAnswerPassRequiresAllFactsAndNoForbidden(t *testing.T) {
	c := caseWith([]string{"Valorian Credit", "Valoria City"}, []string{"Sarah Jenkins"})
	if s := ScoreAnswer(c, "Valorian Credit, Valoria City"); !s.Passed || s.FactRecall != 1 {
		t.Fatalf("full answer must pass: %+v", s)
	}
	if s := ScoreAnswer(c, "Valorian Credit"); s.Passed || s.FactRecall != 0.5 {
		t.Fatalf("partial answer must not pass: %+v", s)
	}
	if s := ScoreAnswer(c, "Valorian Credit, Valoria City, Sarah Jenkins"); s.Passed || s.ForbiddenHits != 1 {
		t.Fatalf("forbidden hit must fail: %+v", s)
	}
	if s := ScoreAnswer(c, "   "); s.Passed {
		t.Fatal("empty answer must not pass")
	}
}

func TestContextRecallAndSummary(t *testing.T) {
	if r := ContextRecall([]string{"d2", "d3"}, []string{"d1", "d2"}); r != 0.5 {
		t.Fatalf("got %v", r)
	}
	agg := Summarize([]Outcome{
		{Score: Score{Passed: true, FactRecall: 1}, LatencyMs: 100},
		{Score: Score{Passed: false, FactRecall: 0.5, ForbiddenHits: 1}, LatencyMs: 300},
	})
	if agg.PassRate != 0.5 || agg.ForbiddenHits != 1 || agg.LatencyP95Ms != 300 {
		t.Fatalf("got %+v", agg)
	}
}
