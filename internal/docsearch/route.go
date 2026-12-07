package docsearch

import (
	"context"
	"encoding/json"
	"fmt"
	"regexp"
	"strings"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/aws/aws-sdk-go-v2/service/bedrockruntime"
	"github.com/aws/aws-sdk-go-v2/service/bedrockruntime/types"
)

// The decider. A small, cheap model (Nova Micro) reads the question once and picks the search query and
// the live tools to run; code runs them all at once; the writer model then answers in one pass with
// everything in front of it, instead of spending a round of its own (and resending every source) to ask
// for each tool. Rules in code decide first and cost nothing; the decider fills in what they can't.

type routeStep struct {
	Tool string         `json:"tool"`
	Args map[string]any `json:"args"`
}

type routePlan struct {
	Query string      `json:"search_query"`
	Steps []routeStep `json:"tools"`
}

const routePrompt = `You route questions for the Forke docs assistant. Forke is a marketplace for paid coding tasks; Forke Mail is its email API. Reply with JSON only:
{"search_query":"<standalone search query, under 15 words>","tools":[{"tool":"<name>","args":{...}}]}

Tools (pick 0 to 3, only ones that clearly help):
- open_page {"page":"mail/domains"} a whole guide, when the reader wants code, a language guide or step by step. Pages: mail/quickstart, mail/send-with-<nodejs|python|php|go|ruby|curl|nextjs>, mail/domains, mail/api-keys, mail/webhooks, mail/templates, mail/troubleshooting, mail/test-mode, agents/quickstart, agents/claude-code, agents/cursor, agents/chatgpt, agents/cli, forke/claiming, forke/payouts, forke/escrow, forke/posting-tasks
- get_pricing {"currency":"INR|USD"} prices, plans, limits
- recommend_plan {"monthly_emails":N} when a volume is given
- get_endpoint {"method":"POST","path":"/api/...","query":"words"} API fields, parameters, responses
- get_status {} outages, "is it down"
- check_domain {"domain":"example.com"} when the reader names their own domain and asks about DNS, SPF, DMARC or verification
- explain_error {"code":"from_domain_not_verified"} when the question contains an error code or HTTP error

Search always runs; don't list search_docs. Use the conversation to resolve "it", "that" and follow-ups.`

var allowedRoute = map[string]bool{"open_page": true, "get_pricing": true, "recommend_plan": true, "get_endpoint": true, "get_status": true, "check_domain": true, "explain_error": true}

// rules that need no model: an error code or a named domain picks its tool outright
var (
	errorCode   = regexp.MustCompile(`\b[a-z]+(?:_[a-z]+){1,5}\b`)
	domainName  = regexp.MustCompile(`(?i)\b((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24})\b`)
	dnsIntent   = regexp.MustCompile(`(?i)\b(dns|spf|dkim|dmarc|mx|verif\w*|records?|check my domain|domain (isn't|is not|not) (working|verifying|verified))\b`)
	knownErrors = map[string]bool{}
)

func init() {
	for _, c := range []string{"invalid_api_key", "missing_api_key", "insufficient_scope", "not_found", "invalid_to", "invalid_from_address", "invalid_subject", "missing_body", "from_domain_not_verified", "recipient_suppressed", "idempotency_key_reused", "workspace_sending_paused", "trial_quota_exceeded", "daily_limit_reached", "monthly_limit_reached", "rate_limited", "internal_error", "validation_error", "invalid_request"} {
		knownErrors[c] = true
	}
}

// ruleSteps returns the tools the question settles by itself.
func ruleSteps(q string) []routeStep {
	var steps []routeStep
	for _, c := range errorCode.FindAllString(strings.ToLower(q), -1) {
		if knownErrors[c] {
			steps = append(steps, routeStep{Tool: "explain_error", Args: map[string]any{"code": c}})
			break
		}
	}
	if dnsIntent.MatchString(q) {
		if d := ownDomain(q); d != "" {
			steps = append(steps, routeStep{Tool: "check_domain", Args: map[string]any{"domain": d}})
		}
	}
	return steps
}

// ownDomain finds a reader's domain in the question, skipping Forke's own and common examples.
func ownDomain(q string) string {
	for _, m := range domainName.FindAllString(q, -1) {
		d := strings.ToLower(strings.TrimSuffix(m, "."))
		if strings.HasSuffix(d, "forke.space") || strings.HasSuffix(d, "amazonses.com") || d == "example.com" || strings.HasSuffix(d, ".example.com") {
			continue
		}
		if strings.Count(d, ".") >= 1 && !strings.ContainsAny(d, "_") {
			return d
		}
	}
	return ""
}

// route asks the decider for a plan. ok is false when it fails; the writer then works the old way.
func (a *agent) route(ctx context.Context, q question) (routePlan, bool) {
	if a.rewrite == "" || a.client == nil {
		return routePlan{}, false
	}
	var convo strings.Builder
	for _, t := range q.History[max(0, len(q.History)-4):] {
		fmt.Fprintf(&convo, "%s: %s\n", t.Role, firstRunes(t.Content, 300))
	}
	if q.Page != "" {
		fmt.Fprintf(&convo, "(reader is on docs/%s)\n", q.Page)
	}
	out, err := a.client.Converse(ctx, &bedrockruntime.ConverseInput{
		ModelId:         aws.String(a.rewrite),
		System:          []types.SystemContentBlock{&types.SystemContentBlockMemberText{Value: routePrompt}},
		Messages:        []types.Message{{Role: types.ConversationRoleUser, Content: []types.ContentBlock{&types.ContentBlockMemberText{Value: convo.String() + "Question: " + q.Query}}}},
		InferenceConfig: &types.InferenceConfiguration{MaxTokens: aws.Int32(220), Temperature: aws.Float32(0)},
	})
	if err != nil {
		return routePlan{}, false
	}
	m, ok := out.Output.(*types.ConverseOutputMemberMessage)
	if !ok {
		return routePlan{}, false
	}
	var text string
	for _, c := range m.Value.Content {
		if t, ok := c.(*types.ContentBlockMemberText); ok {
			text += t.Value
		}
	}
	return parseRoute(text)
}

// parseRoute reads the decider's JSON, keeping only known tools and at most three of them.
func parseRoute(text string) (routePlan, bool) {
	start, end := strings.Index(text, "{"), strings.LastIndex(text, "}")
	if start < 0 || end <= start {
		return routePlan{}, false
	}
	var p routePlan
	if err := json.Unmarshal([]byte(text[start:end+1]), &p); err != nil {
		return routePlan{}, false
	}
	p.Query = strings.Trim(strings.TrimSpace(p.Query), `"`)
	if len(p.Query) > 200 {
		p.Query = ""
	}
	var kept []routeStep
	seen := map[string]bool{}
	for _, s := range p.Steps {
		if !allowedRoute[s.Tool] || seen[s.Tool] || len(kept) == 3 {
			continue
		}
		if s.Args == nil {
			s.Args = map[string]any{}
		}
		seen[s.Tool] = true
		kept = append(kept, s)
	}
	p.Steps = kept
	return p, true
}

// mergeSteps puts the rule-picked tools first and drops the decider's duplicates.
func mergeSteps(rules, model []routeStep) []routeStep {
	seen := map[string]bool{}
	var out []routeStep
	for _, s := range append(rules, model...) {
		if seen[s.Tool] || len(out) == 4 {
			continue
		}
		seen[s.Tool] = true
		out = append(out, s)
	}
	return out
}
