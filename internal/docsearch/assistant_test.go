// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"errors"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/aws/aws-sdk-go-v2/service/bedrockruntime/types"
)

func TestSmalltalk(t *testing.T) {
	for _, q := range []string{"hi", "Hello!", "thanks", "thank you forke", "what can you help me with?", "  hey   bot "} {
		if !isSmalltalk(q) {
			t.Errorf("%q should be smalltalk", q)
		}
	}
	for _, q := range []string{"hi, how do I verify a domain?", "help me send an email", "thanks for the CLI, how do I log in?", ""} {
		if isSmalltalk(q) {
			t.Errorf("%q should go to the docs", q)
		}
	}
}

func TestContextualize(t *testing.T) {
	history := []turn{{Role: "user", Content: "What does the Team plan include?"}, {Role: "assistant", Content: "Team includes 60,000 emails a month."}}
	if got := contextualize("How much is it?", history); !strings.Contains(got, "Team plan") {
		t.Errorf("follow-up lost its topic: %q", got)
	}
	if got := contextualize("and for Business?", history); !strings.Contains(got, "Team plan") {
		t.Errorf("short follow-up lost its topic: %q", got)
	}
	self := "How do I verify a domain for Forke Mail?"
	if got := contextualize(self, history); got != self {
		t.Errorf("self-contained question changed: %q", got)
	}
	if got := contextualize("How much is it?", nil); got != "How much is it?" {
		t.Errorf("first question changed: %q", got)
	}
}

func TestModelPoolBenchesFailingModels(t *testing.T) {
	now := time.Unix(1000, 0)
	pool := newModelPool([]string{"a", "b", "c"})
	pool.now = func() time.Time { return now }

	pool.failed("a", &types.ThrottlingException{})
	pool.failed("b", &types.AccessDeniedException{})
	pool.failed("c", errors.New("timeout")) // transient: not benched
	if got := pool.order(); !slices.Equal(got, []string{"c", "a", "b"}) {
		t.Fatalf("order = %v", got)
	}
	now = now.Add(2 * time.Minute) // throttling over, access still denied
	if got := pool.order(); !slices.Equal(got, []string{"a", "c", "b"}) {
		t.Fatalf("after cooldown = %v", got)
	}
	pool.succeeded("b")
	if got := pool.order(); !slices.Equal(got, []string{"a", "b", "c"}) {
		t.Fatalf("after success = %v", got)
	}
}

func TestDecodeAnswer(t *testing.T) {
	got, err := decodeAnswer("Here you go:\n```json\n{\"answer\":\"Use **Send** [1]\",\"citations\":[1],\"follow_ups\":[\"Next?\"],\"clarification_question\":\"\"}\n```")
	if err != nil || got.Answer != "Use **Send** [1]" || len(got.Citations) != 1 || len(got.FollowUps) != 1 {
		t.Fatalf("got %+v, %v", got, err)
	}
	if _, err := decodeAnswer("no json here"); err == nil {
		t.Fatal("expected an error")
	}
}

func TestGroundingChecks(t *testing.T) {
	docs := []Chunk{
		{Title: "Webhooks", URL: "https://www.forke.space/docs/mail/webhooks", Text: "Every webhook carries a **Webhook-Signature** header.\nVerify it with your signing secret. Send with `POST /api/transactional`."},
		{Title: "Domains", URL: "https://www.forke.space/docs/mail/domains", Text: "Add the DKIM records at your DNS provider."},
	}
	got := verifiedSources([]evidence{
		{Source: 1, Quote: "Every webhook carries a Webhook-Signature header."}, // markdown stripped, still matches
		{Source: 2, Quote: "Canberra is the capital of Australia."},             // not in the source
		{Source: 9, Quote: "Add the DKIM records at your DNS provider."},        // no such source
		{Source: 2, Quote: "DKIM"},                                              // too short to prove anything
	}, docs)
	if !got[1] || got[2] || len(got) != 1 {
		t.Fatalf("verified = %v", got)
	}
	if bad := inventedPaths("Call `POST /api/sms` to send texts.", docs); len(bad) != 1 || bad[0] != "/api/sms" {
		t.Fatalf("invented = %v", bad)
	}
	if bad := inventedPaths("Send with POST /api/transactional.", docs); len(bad) != 0 {
		t.Fatalf("documented path flagged: %v", bad)
	}
	for _, q := range []string{"Is Forke Mail down right now?", "Is there an outage?", "what is the current status of forke"} {
		if !isStatusQuestion(q) {
			t.Errorf("%q should go to the status page", q)
		}
	}
	for _, q := range []string{"How do I check if my domain is verified?", "What is a status code 422?"} {
		if isStatusQuestion(q) {
			t.Errorf("%q is a docs question", q)
		}
	}
	all := append(docs, Chunk{Title: "Pagination", URL: "https://www.forke.space/docs/mail/api/pagination", Text: "Use cursors."})
	if out := withPage("Summarise this page", "mail/domains", all[2:], all); out[0].URL != docs[1].URL {
		t.Fatalf("current page not first: %v", out[0].URL)
	}
	if out := withPage("How do cursors work?", "mail/domains", all[2:], all); out[0].URL != all[2].URL {
		t.Fatal("page added to an unrelated question")
	}
}
