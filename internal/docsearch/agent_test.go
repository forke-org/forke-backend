// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"testing"
)

func fin(t *testing.T, raw string) finalInput {
	t.Helper()
	var f finalInput
	if err := json.Unmarshal([]byte(raw), &f); err != nil {
		t.Fatal(err)
	}
	return f
}

var testSources = []source{
	{Title: "Send with Node.js", URL: "https://www.forke.space/docs/forke/submitting", Text: "Send an email from Node.js with fetch.\n```js\nconst res = await fetch('https://api.forke.space/v1/tasks', {\n  method: 'POST',\n})\n```\n| Record | Type |\n| DKIM | CNAME |"},
}

func TestFinishKeepsVerifiedAndDropsInvented(t *testing.T) {
	a := &agent{live: newLiveData(http.DefaultClient)}
	good := a.finish(context.Background(), agentReply{}, fin(t, `{"blocks":[
		{"type":"markdown","text":"Use fetch from Node.js [1]."},
		{"type":"code","language":"js","code":"const res = await fetch('https://api.forke.space/v1/tasks', {\n  method: 'POST',\n})"},
		{"type":"table","columns":["Record","Type"],"rows":[["DKIM","CNAME"]]},
		{"type":"code","language":"js","code":"await forke.sms.send({ to: '+91...' })\nconsole.log('made up line here')"}
	],"citations":[1],"evidence":[{"source":1,"quote":"Send an email from Node.js with fetch."}]}`), testSources)
	if good.Status != "answer" || len(good.Citations) != 1 {
		t.Fatalf("status %s, citations %v", good.Status, good.Citations)
	}
	var kinds []string
	for _, b := range good.Blocks {
		kinds = append(kinds, b.Type)
	}
	if strings.Join(kinds, ",") != "markdown,code,table" {
		t.Fatalf("blocks = %v (the invented code block must be dropped)", kinds)
	}

	noQuote := a.finish(context.Background(), agentReply{}, fin(t, `{"blocks":[{"type":"markdown","text":"Canberra."}],"evidence":[{"source":1,"quote":"Canberra is the capital of Australia."}]}`), testSources)
	if noQuote.Status != "abstain" || len(noQuote.Blocks) != 0 {
		t.Fatalf("unverified answer kept: %+v", noQuote)
	}

	invented := a.finish(context.Background(), agentReply{}, fin(t, `{"blocks":[{"type":"markdown","text":"Call POST /api/sms to text people."}],"citations":[1],"evidence":[{"source":1,"quote":"Send an email from Node.js with fetch."}]}`), testSources)
	if invented.Status == "answer" {
		t.Fatal("answer naming an unknown API path was kept")
	}

	clarify := a.finish(context.Background(), agentReply{}, fin(t, `{"blocks":[],"clarification_question":"Do you mean the CLI or a domain?"}`), testSources)
	if clarify.Status != "clarify" {
		t.Fatalf("status = %s", clarify.Status)
	}
}

func TestDisplayURLHidesMachineFiles(t *testing.T) {
	if displayURL("https://status.forke.space/llms.txt") != "https://status.forke.space" {
		t.Fatal("llms.txt shown as a source")
	}
	if pageURL("forke/claiming") != "https://www.forke.space/docs/forke/claiming" || pageURL("https://evil.example/docs") != "" {
		t.Fatal("pageURL")
	}
}

func TestNormalizeFinalAcceptsStringNumbers(t *testing.T) {
	args := map[string]any{"citations": []any{"1", 2.0, "[3]", "x"}, "evidence": []any{map[string]any{"source": "2", "quote": "q"}},
		"blocks": []any{map[string]any{"type": "plan_recommendation", "monthly_emails": "65,000"}}}
	raw, _ := json.Marshal(normalizeFinal(args))
	var f finalInput
	if err := json.Unmarshal(raw, &f); err != nil {
		t.Fatal(err)
	}
	if len(f.Citations) != 3 || f.Citations[2] != 3 || f.Evidence[0].Source != 2 || f.Blocks[0].Emails != 65000 {
		t.Fatalf("%+v", f)
	}
}

func TestStepsKeepTheirCode(t *testing.T) {
	steps := stepsFromText("1. Open **Settings**.\n2. Name it **Forke** and paste:\n\n```text\nhttps://www.forke.space/docs\n```\n\n3. Press **Connect**.")
	if len(steps) != 3 || !strings.Contains(steps[1].Detail, "https://www.forke.space/docs") {
		t.Fatalf("%+v", steps)
	}
	idx := indexSources([]source{{Title: "Test mode", Text: "Test keys run every request for real but never deliver email."}})
	if ok, hits := idx.support("No, test API keys do not deliver email."); !ok || len(topSources(hits)) != 1 {
		t.Fatalf("short supported answer gets no source: %v %v", ok, hits)
	}
	if ok, _ := idx.support("The capital of Australia is Canberra."); ok {
		t.Fatal("outside knowledge passed")
	}
}

func TestAttachMissingCode(t *testing.T) {
	if !wantsCode.MatchString("can u tell me code by code") || !wantsCode.MatchString("I'm using Node.js") || wantsCode.MatchString("how much does it cost?") {
		t.Fatal("wantsCode")
	}
	if !wantsEndpoint.MatchString("What fields does the send endpoint accept?") {
		t.Fatal("wantsEndpoint")
	}
	idx := &Index{}
	idx.current.Store(&snapshot{Chunks: []Chunk{
		{URL: "https://www.forke.space/docs/forke/submitting", Text: "Intro\n```ts\nconst a = 1\nconst b = 2\n```\n### Next step\nMore words here that overlap"},
		{URL: "https://www.forke.space/docs/forke/submitting", Text: "More words here that overlap\n```bash\nnpm i forke\n```\nend"},
	}})
	reply := agentReply{query: "show me the node code", Blocks: []block{{Type: "markdown", Text: "x"}}, Citations: []citation{{SourceURL: "https://www.forke.space/docs/forke/submitting", Title: "Node"}}}
	(&agent{index: idx}).attachMissing(context.Background(), &reply, nil)
	if len(reply.Blocks) != 3 || reply.Blocks[1].Code != "const a = 1\nconst b = 2" || reply.Blocks[2].Code != "npm i forke" {
		t.Fatalf("%+v", reply.Blocks)
	}
	// text that starts inside a code block yields a block with no language, which is never attached
	for _, got := range codeBlocks("const x = 1\n```\n### Heading\nprose\n```js\nreal()\n```") {
		if got.Lang != "" && strings.Contains(got.Code, "Heading") {
			t.Fatalf("prose taken as %s code: %q", got.Lang, got.Code)
		}
	}
}

func TestDedupeBlocks(t *testing.T) {
	got := dedupeBlocks([]block{{Type: "status"}, {Type: "markdown", Text: "a"}, {Type: "status"}, {Type: "markdown", Text: "b"}, {Type: "markdown", Text: "a"}})
	if len(got) != 3 {
		t.Fatalf("%d blocks", len(got))
	}
}
