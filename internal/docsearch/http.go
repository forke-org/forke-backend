// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net/http"
	"os"
	"strings"
	"time"
	"unicode/utf8"

	awsconfig "github.com/aws/aws-sdk-go-v2/config"
	"github.com/aws/aws-sdk-go-v2/service/bedrockruntime"
	"golang.org/x/time/rate"
)

const corpusURL = "https://www.forke.space/helper-rag.txt"

type answerProvider interface {
	answer(context.Context, string, []Chunk) (modelAnswer, error)
}

type endpoint struct {
	index     *Index
	model     answerProvider
	token     string
	budget    *rate.Limiter
	inFlight  chan struct{}
	sustained *rate.Limiter
}

type citation struct {
	Title string `json:"title"`
	URL   string `json:"url"`
}

func env(key, fallback string) string {
	if value := os.Getenv(key); value != "" {
		return value
	}
	return fallback
}

// Start leaves the rest of the backend available if the feature is disabled
// or its optional configuration, corpus, or Bedrock credentials are unavailable.
func Start(ctx context.Context) http.Handler {
	if os.Getenv("DOCS_SEARCH_ENABLED") != "true" {
		return nil
	}
	token := os.Getenv("DOCS_SEARCH_TOKEN")
	if len(token) < 32 {
		log.Print("docs search disabled: configure DOCS_SEARCH_TOKEN")
		return nil
	}
	cfg, err := awsconfig.LoadDefaultConfig(ctx, awsconfig.WithRegion(env("DOCS_SEARCH_AWS_REGION", "us-east-1")))
	if err != nil {
		log.Printf("docs search AWS configuration failed: %v", err)
		return nil
	}
	provider := Bedrock{
		Client:         bedrockruntime.NewFromConfig(cfg),
		EmbeddingModel: "amazon.titan-embed-text-v2:0",
		ChatModel:      env("DOCS_SEARCH_CHAT_MODEL", "amazon.nova-lite-v1:0"),
	}
	index, err := NewIndex(corpusURL, env("DOCS_SEARCH_INDEX", "/var/lib/forke-backend/docs-search/index.json"),
		cfg.Region+":"+provider.EmbeddingModel+":512:v1",
		&http.Client{Timeout: 20 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}, provider)
	if err != nil {
		log.Printf("docs search index failed: %v", err)
		return nil
	}
	go refreshLoop(ctx, index)
	return &endpoint{index: index, model: provider, token: token, budget: rate.NewLimiter(rate.Every(2*time.Second), 4), inFlight: make(chan struct{}, 3), sustained: rate.NewLimiter(rate.Every(time.Minute), 20)}
}

func refreshLoop(ctx context.Context, index *Index) {
	for {
		refreshCtx, cancel := context.WithTimeout(ctx, 12*time.Minute)
		err := index.Refresh(refreshCtx)
		cancel()
		delay := time.Hour
		if err != nil && ctx.Err() == nil {
			log.Printf("docs search refresh failed: %v", err)
			delay = 5 * time.Minute
		}
		timer := time.NewTimer(delay)
		select {
		case <-ctx.Done():
			timer.Stop()
			return
		case <-timer.C:
		}
	}
}

func (e *endpoint) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	write := func(status int, value any) {
		w.WriteHeader(status)
		_ = json.NewEncoder(w).Encode(value)
	}
	fail := func(status int, message string) { write(status, map[string]string{"error": message}) }
	if subtle.ConstantTimeCompare([]byte(r.Header.Get("Authorization")), []byte("Bearer "+e.token)) != 1 {
		fail(http.StatusUnauthorized, "unauthorized")
		return
	}
	if !e.index.Ready() {
		fail(http.StatusServiceUnavailable, "search_unavailable")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, 8192)
	var input struct {
		Query string `json:"query"`
	}
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(&input); err != nil || !errors.Is(dec.Decode(new(any)), io.EOF) {
		fail(http.StatusBadRequest, "invalid_query")
		return
	}
	query := strings.TrimSpace(input.Query)
	if utf8.RuneCountInString(query) < 3 || utf8.RuneCountInString(query) > 600 {
		fail(http.StatusBadRequest, "invalid_query")
		return
	}
	select {
	case e.inFlight <- struct{}{}:
		defer func() { <-e.inFlight }()
	default:
		fail(http.StatusTooManyRequests, "search_busy")
		return
	}
	if !e.budget.Allow() || !e.sustained.Allow() {
		fail(http.StatusTooManyRequests, "search_busy")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 12*time.Second)
	defer cancel()
	docs, err := e.index.Find(ctx, query, 6)
	if err != nil {
		log.Printf("docs search retrieval failed: %v", err)
		fail(http.StatusServiceUnavailable, "search_unavailable")
		return
	}
	reply, err := e.model.answer(ctx, query, docs)
	if err != nil {
		log.Printf("docs search answer failed: %v", err)
		fail(http.StatusServiceUnavailable, "search_unavailable")
		return
	}
	citations := make([]citation, 0, len(docs))
	seen := map[string]bool{}
	for _, n := range reply.Citations {
		if n < 1 || n > len(docs) {
			continue
		}
		doc := docs[n-1]
		if seen[doc.URL] {
			continue
		}
		seen[doc.URL] = true
		citations = append(citations, citation{doc.Title, doc.URL})
	}
	answer := strings.TrimSpace(reply.Answer)
	if answer == "" || len(citations) == 0 {
		write(http.StatusOK, map[string]any{"answer": "", "citations": []citation{}})
		return
	}
	write(http.StatusOK, map[string]any{"answer": answer, "citations": citations})
}
