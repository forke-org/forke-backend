package docsearch

import (
	"testing"
)

func TestParseRouteKeepsKnownTools(t *testing.T) {
	p, ok := parseRoute("Sure! ```json\n{\"search_query\":\"claim a task\",\"tools\":[{\"tool\":\"open_page\",\"args\":{\"page\":\"forke/claiming\"}},{\"tool\":\"rm_rf\"},{\"tool\":\"open_page\"},{\"tool\":\"get_status\"}]}\n```")
	if !ok || p.Query != "claim a task" {
		t.Fatalf("plan = %+v ok=%v", p, ok)
	}
	if len(p.Steps) != 2 || p.Steps[0].Tool != "open_page" || p.Steps[1].Tool != "get_status" || p.Steps[1].Args == nil {
		t.Fatalf("steps = %+v", p.Steps)
	}
	if _, ok := parseRoute("no json here"); ok {
		t.Fatal("parsed nonsense")
	}
}

func TestMergeStepsPrefersRules(t *testing.T) {
	out := mergeSteps([]routeStep{{Tool: "check_domain", Args: map[string]any{"domain": "a.com"}}}, []routeStep{{Tool: "check_domain", Args: map[string]any{"domain": "b.com"}}, {Tool: "get_status"}})
	if len(out) != 2 || out[0].Args["domain"] != "a.com" {
		t.Fatalf("merged = %+v", out)
	}
}
