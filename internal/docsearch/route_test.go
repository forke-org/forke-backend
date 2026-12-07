package docsearch

import (
	"strings"
	"testing"
)

func TestParseRouteKeepsKnownTools(t *testing.T) {
	p, ok := parseRoute("Sure! ```json\n{\"search_query\":\"verify domain dns\",\"tools\":[{\"tool\":\"open_page\",\"args\":{\"page\":\"mail/domains\"}},{\"tool\":\"rm_rf\"},{\"tool\":\"open_page\"},{\"tool\":\"get_status\"}]}\n```")
	if !ok || p.Query != "verify domain dns" {
		t.Fatalf("plan = %+v ok=%v", p, ok)
	}
	if len(p.Steps) != 2 || p.Steps[0].Tool != "open_page" || p.Steps[1].Tool != "get_status" || p.Steps[1].Args == nil {
		t.Fatalf("steps = %+v", p.Steps)
	}
	if _, ok := parseRoute("no json here"); ok {
		t.Fatal("parsed nonsense")
	}
}

func TestRuleSteps(t *testing.T) {
	s := ruleSteps("I get from_domain_not_verified when sending")
	if len(s) != 1 || s[0].Tool != "explain_error" || s[0].Args["code"] != "from_domain_not_verified" {
		t.Fatalf("error rule = %+v", s)
	}
	s = ruleSteps("why isn't acme.io verifying? I added the DNS records")
	if len(s) != 1 || s[0].Tool != "check_domain" || s[0].Args["domain"] != "acme.io" {
		t.Fatalf("domain rule = %+v", s)
	}
	if s := ruleSteps("how do I verify a domain on mail.forke.space?"); len(s) != 0 {
		t.Fatalf("forke's own domain picked: %+v", s)
	}
	if s := ruleSteps("what does snake_case mean in python"); len(s) != 0 {
		t.Fatalf("unknown code picked: %+v", s)
	}
}

func TestCleanDomain(t *testing.T) {
	for in, want := range map[string]string{
		"https://Acme.com/path": "acme.com",
		"hi@acme.co.uk":         "acme.co.uk",
		"acme.com.":             "acme.com",
		"127.0.0.1":             "",
		"localhost":             "",
		"bad domain.com":        "",
	} {
		if got := cleanDomain(in); got != want {
			t.Errorf("cleanDomain(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestMergeStepsPrefersRules(t *testing.T) {
	out := mergeSteps([]routeStep{{Tool: "check_domain", Args: map[string]any{"domain": "a.com"}}}, []routeStep{{Tool: "check_domain", Args: map[string]any{"domain": "b.com"}}, {Tool: "get_status"}})
	if len(out) != 2 || out[0].Args["domain"] != "a.com" {
		t.Fatalf("merged = %+v", out)
	}
}

func TestDNSText(t *testing.T) {
	txt := dnsText(dnsResult{Domain: "acme.com", Rows: []dnsRow{{Record: "TXT", Name: "@", State: "warn", Found: "v=spf1 -all", Note: "Add include:amazonses.com."}}})
	if !strings.Contains(txt, "acme.com") || !strings.Contains(txt, "needs a fix") || !strings.Contains(txt, "v=spf1 -all") {
		t.Fatal(txt)
	}
}

func TestConnectingAnAIAppDoesNotAskForALanguage(t *testing.T) {
	if q, _ := askFirst(question{Query: "how do i connect forke mail to cursor?"}); q != "" {
		t.Fatalf("asked %q", q)
	}
	if q, _ := askFirst(question{Query: "how do i connect forke mail to my backend?"}); q == "" {
		t.Fatal("backend question should still ask for a language")
	}
}
