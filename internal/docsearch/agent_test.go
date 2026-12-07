// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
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
	{Title: "Send with Node.js", URL: "https://www.forke.space/docs/mail/send-with-nodejs", Text: "Send an email from Node.js with fetch.\n```js\nconst res = await fetch('https://mail.forke.space/api/transactional', {\n  method: 'POST',\n})\n```\n| Record | Type |\n| DKIM | CNAME |"},
}

func TestFinishKeepsVerifiedAndDropsInvented(t *testing.T) {
	a := &agent{live: newLiveData(http.DefaultClient)}
	good := a.finish(context.Background(), agentReply{}, fin(t, `{"blocks":[
		{"type":"markdown","text":"Use fetch from Node.js [1]."},
		{"type":"code","language":"js","code":"const res = await fetch('https://mail.forke.space/api/transactional', {\n  method: 'POST',\n})"},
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

func TestFinishBuildsLiveBlocksFromData(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"plans":[{"id":"free","name":"Hobby","monthly_emails":3000,"daily_limit":100,"max_contacts":1000,"max_domains":3,"max_team_members":1,"retention_days":30},
		{"id":"pro","name":"Team","paid":true,"monthly_emails":60000,"max_contacts":15000,"max_domains":20,"max_team_members":5,"retention_days":60,"overage_allowed":true,"overage_usd_per_1k_cents":70,"overage_inr_per_1k_paise":7000,"monthly_usd_cents":1500,"monthly_inr_base_paise":150000,"yearly_usd_cents":15000,"yearly_inr_base_paise":1500000}]}`))
	}))
	defer srv.Close()
	live := newLiveData(srv.Client())
	live.pricing.value, live.pricing.fetched = nil, time.Time{}
	plans := []plan{}
	if err := getJSON(context.Background(), srv.Client(), srv.URL, &pricing{Plans: plans}); err != nil {
		t.Fatal(err)
	}
	var p pricing
	_ = getJSON(context.Background(), srv.Client(), srv.URL, &p)
	live.pricing.value, live.pricing.fetched = &p, time.Now()

	a := &agent{live: live}
	reply := a.finish(context.Background(), agentReply{q: question{Query: "plans", Country: "IN"}}, fin(t, `{"blocks":[
		{"type":"markdown","text":"Here are the plans, the Team plan is 9 dollars."},
		{"type":"pricing","currency":"INR"},
		{"type":"plan_recommendation","monthly_emails":65000},
		{"type":"cost_chart"}
	]}`), nil)
	if reply.Status != "answer" {
		t.Fatalf("status = %s", reply.Status)
	}
	for _, b := range reply.Blocks {
		if b.Type == "markdown" {
			t.Fatal("unverified prose kept next to live data")
		}
	}
	if reply.Blocks[0].Type != "pricing" || reply.Blocks[0].Plans[1].Price != "₹1,500" {
		t.Fatalf("pricing block = %+v", reply.Blocks[0])
	}
	if len(reply.Blocks[0].Variants["USD-yearly"]) != 2 || len(reply.Blocks[0].Raw) != 2 {
		t.Fatal("pricing block should carry every currency and cycle, and raw plans for the slider")
	}
	if rec := reply.Blocks[1]; rec.Plans[0].Name != "Team" || rec.Plans[0].Price != "₹1,850" {
		t.Fatalf("65k emails should be Team with 5k extra: %+v", rec.Plans[0])
	}
	if reply.Blocks[2].Type != "chart" || len(reply.Blocks[2].Series) != 2 {
		t.Fatalf("chart = %+v", reply.Blocks[2])
	}
}

func TestDisplayURLHidesMachineFiles(t *testing.T) {
	if displayURL("https://mail.forke.space/llms.txt") != "https://www.forke.space/docs/mail" {
		t.Fatal("llms.txt shown as a source")
	}
	if pageURL("mail/send-with-nodejs") != "https://www.forke.space/docs/mail/send-with-nodejs" || pageURL("https://evil.example/docs") != "" {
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
	steps := stepsFromText("1. Open **Settings**.\n2. Name it **Forke Mail** and paste:\n\n```text\nhttps://mail.forke.space/mcp\n```\n\n3. Press **Connect**.")
	if len(steps) != 3 || !strings.Contains(steps[1].Detail, "https://mail.forke.space/mcp") {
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
		{URL: "https://www.forke.space/docs/mail/send-with-nodejs", Text: "Intro\n```ts\nconst a = 1\nconst b = 2\n```\n### Next step\nMore words here that overlap"},
		{URL: "https://www.forke.space/docs/mail/send-with-nodejs", Text: "More words here that overlap\n```bash\nnpm i forke\n```\nend"},
	}})
	reply := agentReply{query: "show me the node code", Blocks: []block{{Type: "markdown", Text: "x"}}, Citations: []citation{{SourceURL: "https://www.forke.space/docs/mail/send-with-nodejs", Title: "Node"}}}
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
	got := dedupeBlocks([]block{{Type: "pricing", Currency: "USD"}, {Type: "markdown", Text: "a"}, {Type: "pricing", Currency: "USD"}, {Type: "pricing", Currency: "USD", Title: "Best fit"}, {Type: "markdown", Text: "a"}})
	if len(got) != 3 {
		t.Fatalf("%d blocks", len(got))
	}
}

func TestCustomPlansShowAsCustom(t *testing.T) {
	plans := []plan{{ID: "pro", Name: "Team", SelfServe: true, Paid: true, MonthlyEmails: 60000, MaxContacts: 15000, MonthlyUSDCents: 1500}, {ID: "enterprise", Name: "Enterprise", Paid: true}}
	cards := planCards(plans, "USD", "monthly")
	if cards[1].Price != "Custom" || cards[1].Emails != "Custom volume" {
		t.Fatalf("%+v", cards[1])
	}
	if p, _, ok := recommend(plans, 1000, 0, "USD"); !ok || p.ID != "pro" {
		t.Fatal("recommended a custom plan")
	}
	if len(costChart(plans, "USD", 100000)) != 1 || !strings.Contains(pricingText(plans), "Enterprise: custom") {
		t.Fatal("custom plan charted or priced at zero")
	}
}

func TestAskFirstAndPreferences(t *testing.T) {
	cases := []struct {
		q    question
		asks bool
	}{
		{question{Query: "how do I connect forke mail to my backend?"}, true},
		{question{Query: "how do I connect forke mail to my node backend?"}, false},
		{question{Query: "how do I connect forke mail to my backend?", Prefs: prefs{Language: "python"}}, false},
		{question{Query: "can you show me example code", History: []turn{{Role: "user", Content: "I use Django"}}}, false},
		{question{Query: "how do I set it up"}, true},
		{question{Query: "how do I set up the CLI"}, false},
		{question{Query: "which plan should I pick?"}, true},
		{question{Query: "which plan for 50k emails?"}, false},
		{question{Query: "how do I get paid?"}, true},
		{question{Query: "how do I verify my domain?"}, false},
		{question{Query: "can u tell me the forke pricings"}, false},
	}
	for _, c := range cases {
		ask, opts := askFirst(c.q)
		if (ask != "") != c.asks || (ask != "" && len(opts) < 2) {
			t.Errorf("%q: asked %q with %d options", c.q.Query, ask, len(opts))
		}
	}
	if currencyFor(question{Query: "pricing", Country: "IN"}) != "INR" || currencyFor(question{Query: "pricing in dollars", Country: "IN"}) != "USD" ||
		currencyFor(question{Query: "pricing", Country: "US", Prefs: prefs{Currency: "INR"}}) != "INR" || currencyFor(question{Query: "pricing"}) != "USD" {
		t.Fatal("currencyFor")
	}
	if (prefs{Language: "cobol", Currency: "eur", Role: "admin"}).clean() != (prefs{}) {
		t.Fatal("unknown preferences kept")
	}
	if languageIn("I'm on Express") != "express" || languageIn("using node") != "nodejs" {
		t.Fatal("languageIn")
	}
}

func TestVolumeIn(t *testing.T) {
	cases := map[string]int{
		"Roughly how many emails do you send a month? about 40k emails a month": 40000,
		"we send 25,000 emails":     25000,
		"1.5 million mails":         1500000,
		"2 lakh emails":             200000,
		"$150 a month plan":         0,
		"3 domains and 2 seats":     0,
		"which plan should i pick?": 0,
	}
	for q, want := range cases {
		if got := volumeIn(q); got != want {
			t.Errorf("volumeIn(%q) = %d, want %d", q, got, want)
		}
	}
}

func TestFinishAddsBestFitForStatedVolume(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"plans":[{"id":"free","name":"Hobby","monthly_emails":3000,"daily_limit":100,"max_contacts":1000,"max_domains":3,"max_team_members":1,"retention_days":30},
		{"id":"pro","name":"Team","paid":true,"monthly_emails":60000,"max_contacts":15000,"max_domains":20,"max_team_members":5,"retention_days":60,"overage_allowed":true,"overage_usd_per_1k_cents":70,"overage_inr_per_1k_paise":7000,"monthly_usd_cents":1500,"monthly_inr_base_paise":150000,"yearly_usd_cents":15000,"yearly_inr_base_paise":1500000}]}`))
	}))
	defer srv.Close()
	live := newLiveData(srv.Client())
	live.pricing.value, live.pricing.fetched = nil, time.Time{}
	plans := []plan{}
	if err := getJSON(context.Background(), srv.Client(), srv.URL, &pricing{Plans: plans}); err != nil {
		t.Fatal(err)
	}
	var p pricing
	_ = getJSON(context.Background(), srv.Client(), srv.URL, &p)
	live.pricing.value, live.pricing.fetched = &p, time.Now()

	a := &agent{live: live}
	reply := a.finish(context.Background(), agentReply{q: question{Query: "Roughly how many emails do you send a month? about 40k emails a month"}}, fin(t, `{"blocks":[{"type":"pricing"}]}`), nil)
	var types []string
	for _, b := range reply.Blocks {
		types = append(types, b.Type+"/"+b.Title)
	}
	if len(reply.Blocks) != 2 || reply.Blocks[0].Emails != 40000 {
		t.Fatalf("blocks = %v", types)
	}
	// a recommendation the model sent without a number takes the stated one
	reply = a.finish(context.Background(), agentReply{q: question{Query: "about 40k emails a month"}}, fin(t, `{"blocks":[{"type":"plan_recommendation"}]}`), nil)
	if len(reply.Blocks) != 1 || reply.Blocks[0].Emails != 40000 {
		t.Fatalf("zero-volume recommendation not filled: %+v", reply.Blocks)
	}
}
