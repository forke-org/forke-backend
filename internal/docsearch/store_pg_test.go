// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"context"
	"errors"
	"os"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

// Runs only with DOCS_SEARCH_TEST_DATABASE_URL set to a throwaway database.
func TestStoreRecordsEventsAndState(t *testing.T) {
	url := os.Getenv("DOCS_SEARCH_TEST_DATABASE_URL")
	if url == "" {
		t.Skip("DOCS_SEARCH_TEST_DATABASE_URL not set")
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	pool, err := pgxpool.New(ctx, url)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	_, _ = pool.Exec(ctx, `DROP TABLE IF EXISTS docs_search_events, docs_search_state`)
	s := newStore(ctx, pool)
	if s == nil {
		t.Fatal("store not created")
	}
	if newStore(ctx, pool) == nil {
		t.Fatal("schema setup is not repeatable")
	}
	s.record(event{status: "answer", model: "amazon.nova-lite-v1:0", inTokens: 4100, outTokens: 380, latency: 1200 * time.Millisecond,
		question: "How do I verify a domain?", page: "forke/github", sources: []string{"https://www.forke.space/docs/forke/github"}, turns: 2})
	s.record(event{status: "abstain", question: "What is the capital of Australia?"})
	s.indexState(ctx, &snapshot{ETag: `"abc"`, Chunks: []Chunk{{URL: "a"}, {URL: "a"}, {URL: "b"}}}, []string{"m1", "m2"}, nil)
	s.indexState(ctx, nil, nil, errors.New("corpus timed out"))

	deadline := time.Now().Add(5 * time.Second)
	var n int
	for time.Now().Before(deadline) {
		_ = pool.QueryRow(ctx, `SELECT count(*) FROM docs_search_events`).Scan(&n)
		if n == 2 {
			break
		}
		time.Sleep(50 * time.Millisecond)
	}
	if n != 2 {
		t.Fatalf("events = %d", n)
	}
	var tokens, latency int
	var sources []string
	if err := pool.QueryRow(ctx, `SELECT input_tokens, latency_ms, sources FROM docs_search_events WHERE status = 'answer'`).Scan(&tokens, &latency, &sources); err != nil || tokens != 4100 || latency != 1200 || len(sources) != 1 {
		t.Fatalf("answer row: %d %d %v %v", tokens, latency, sources, err)
	}
	var ready bool
	var chunks, pages int
	var models, refreshErr string
	if err := pool.QueryRow(ctx, `SELECT ready, chunks, pages, models, refresh_error FROM docs_search_state WHERE id = 1`).Scan(&ready, &chunks, &pages, &models, &refreshErr); err != nil {
		t.Fatal(err)
	}
	if !ready || chunks != 3 || pages != 2 || models != "m1 m2" || refreshErr != "corpus timed out" {
		t.Fatalf("state: %v %d %d %q %q", ready, chunks, pages, models, refreshErr)
	}
}
