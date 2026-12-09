package docsearch

import (
	"context"
	"encoding/json"
	"fmt"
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

const routePrompt = `You route questions for the Forke docs assistant. Forke is a marketplace for paid coding tasks. Reply with JSON only:
{"search_query":"<standalone search query, under 15 words>","tools":[{"tool":"<name>","args":{...}}]}

Tools (pick 0 to 3, only ones that clearly help):
- open_page {"page":"forke/claiming"} a whole guide, when the reader wants step by step. Pages: forke/quickstart-developers, forke/quickstart-founders, forke/claiming, forke/submitting, forke/review-pipeline, forke/payouts, forke/escrow, forke/posting-tasks
- get_status {} outages, "is it down"

Search always runs; don't list search_docs. Use the conversation to resolve "it", "that" and follow-ups.`

var allowedRoute = map[string]bool{"open_page": true, "get_status": true}

// ruleSteps returns the tools the question settles by itself; none today.
func ruleSteps(q string) []routeStep {
	return nil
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
