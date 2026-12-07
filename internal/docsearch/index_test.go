// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"

	"golang.org/x/time/rate"
)

const corpusFixture = "# Forke public knowledge corpus\n\n### Mail\n- URL: https://www.forke.space/docs/forke-mail\n\nUse the CLI to send email.\n\n---\n\n## More details\n\nKeep this section.\n\n---\n\n## 4. Engineering Articles\n\n### News\n- URL: https://www.forke.space/blogs/news\n\nNew feature.\n\n---\n\n## Public product pages and policies\n\nSource: https://www.forke.space/privacy\nType: public page\n\n# Privacy\n\nPublic policy.\n"

type fakeProvider struct {
	fail  bool
	calls int
}

func (p *fakeProvider) Embed(context.Context, string) ([]float32, error) {
	p.calls++
	if p.fail {
		return nil, errors.New("temporary embedding failure")
	}
	return []float32{1, 0}, nil
}
func (*fakeProvider) answer(context.Context, question, []Chunk) (modelAnswer, error) {
	return modelAnswer{Answer: "The Forke Mail CLI can send email.", Citations: []int{1, 99}, Evidence: []evidence{{Source: 1, Quote: "Install the Forke Mail CLI"}}}, nil
}

func TestParseCorpus(t *testing.T) {
	chunks, err := ParseCorpus(corpusFixture)
	if err != nil || len(chunks) != 3 {
		t.Fatalf("got %d chunks: %v", len(chunks), err)
	}
	if !strings.Contains(chunks[0].Text, "Keep this section") || strings.Contains(chunks[0].Text, "Engineering Articles") {
		t.Fatal("incorrect article boundary")
	}
	if chunks[2].Title != "Privacy" {
		t.Errorf("title = %q", chunks[2].Title)
	}
}

func TestRefreshRetriesFailedVersion(t *testing.T) {
	version, body := `"1"`, corpusFixture
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("ETag", version)
		w.Header().Set("Content-Type", "text/plain")
		if r.Header.Get("If-None-Match") == version {
			w.WriteHeader(304)
			return
		}
		_, _ = w.Write([]byte(body))
	}))
	defer server.Close()
	p := &fakeProvider{}
	path := filepath.Join(t.TempDir(), "snapshot.json")
	index, err := NewIndex(server.URL, path, "test", server.Client(), p)
	if err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	if err := index.Refresh(ctx); err != nil {
		t.Fatal(err)
	}
	if err := index.Refresh(ctx); err != nil || p.calls != 3 {
		t.Fatalf("unchanged refresh: %d calls, %v", p.calls, err)
	}
	version = `"2"`
	body = strings.Replace(body, "New feature.", "Edited feature.", 1)
	p.fail = true
	if err := index.Refresh(ctx); err == nil || index.current.Load().ETag != `"1"` {
		t.Fatal("failed refresh replaced the current index")
	}
	p.fail = false
	if err := index.Refresh(ctx); err != nil {
		t.Fatal(err)
	}
	reopened, err := NewIndex(server.URL, path, "test", server.Client(), p)
	if err != nil || reopened.current.Load().ETag != version || p.calls != 5 {
		t.Fatalf("retry did not persist the new snapshot: %v, %d calls", err, p.calls)
	}
}

func TestSearchEndpoint(t *testing.T) {
	p := &fakeProvider{}
	index := &Index{provider: p}
	index.current.Store(&snapshot{Chunks: []Chunk{{
		Title: "Forke Mail CLI", URL: "https://www.forke.space/docs/forke-mail-cli",
		Text: "Install the Forke Mail CLI", Vector: []float32{1, 0},
	}}})
	handler := &endpoint{
		index: index, assistant: fakeResponder{}, cache: newAnswerCache(), token: "test-token", inFlight: make(chan struct{}, 1),
		budget: rate.NewLimiter(rate.Inf, 1), sustained: rate.NewLimiter(rate.Inf, 1),
	}
	for _, tc := range []struct {
		token, body string
		status      int
	}{
		{"", `{"query":"Install the CLI"}`, http.StatusUnauthorized},
		{"test-token", `{"query":"Install the CLI"} {}`, http.StatusBadRequest},
		{"test-token", `{"query":"Install the CLI"}`, http.StatusOK},
	} {
		recorder := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/api/v1/docs/search", strings.NewReader(tc.body))
		req.Header.Set("Authorization", "Bearer "+tc.token)
		handler.ServeHTTP(recorder, req)
		if recorder.Code != tc.status {
			t.Errorf("got %d, want %d: %s", recorder.Code, tc.status, recorder.Body)
		}
		if tc.status == http.StatusOK {
			var result chatResponse
			if err := json.Unmarshal(recorder.Body.Bytes(), &result); err != nil || len(result.Citations) != 1 || len(result.Blocks) != 1 || len(result.ID) != 24 {
				t.Fatalf("invalid cited answer: %s", recorder.Body)
			}
		}
	}
}

type fakeResponder struct{}

func (fakeResponder) run(_ context.Context, _ question, progress func(string)) (agentReply, error) {
	progress("Searching the docs")
	return agentReply{Status: "answer", Text: "Install it with brew.", Blocks: []block{{Type: "markdown", Text: "Install it with brew."}},
		Citations: []citation{{Title: "CLI", SourceURL: "https://www.forke.space/docs/agents/cli", Number: 1}}}, nil
}

func TestSearchEndpointStreams(t *testing.T) {
	index := &Index{provider: &fakeProvider{}}
	index.current.Store(&snapshot{ETag: `"1"`, Chunks: []Chunk{{Title: "CLI", URL: "https://www.forke.space/docs/agents/cli", Text: "x", Vector: []float32{1, 0}}}})
	handler := &endpoint{index: index, assistant: fakeResponder{}, cache: newAnswerCache(), token: "test-token", inFlight: make(chan struct{}, 1),
		budget: rate.NewLimiter(rate.Inf, 1), sustained: rate.NewLimiter(rate.Inf, 1)}
	ask := func() []string {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/api/v1/docs/search", strings.NewReader(`{"query":"Install the CLI"}`))
		req.Header.Set("Authorization", "Bearer test-token")
		req.Header.Set("Accept", "application/x-ndjson")
		handler.ServeHTTP(rec, req)
		return strings.Split(strings.TrimSpace(rec.Body.String()), "\n")
	}
	lines := ask()
	if len(lines) != 2 || !strings.Contains(lines[0], `"type":"progress"`) || !strings.Contains(lines[1], `"type":"answer"`) {
		t.Fatalf("stream = %q", lines)
	}
	if again := ask(); len(again) != 1 || !strings.Contains(again[0], `"type":"answer"`) {
		t.Fatalf("second ask should come from the cache with no progress: %q", again)
	}
}
