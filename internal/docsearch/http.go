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
	"regexp"
	"strings"
	"time"
	"unicode/utf8"

	awsconfig "github.com/aws/aws-sdk-go-v2/config"
	"github.com/aws/aws-sdk-go-v2/service/bedrockruntime"
	"github.com/aws/aws-sdk-go-v2/service/freetier"
	"github.com/jackc/pgx/v5/pgxpool"
	"golang.org/x/time/rate"
)

const corpusURL = "https://www.forke.space/helper-rag.txt"

type answerProvider interface {
	answer(context.Context, question, []Chunk) (modelAnswer, error)
}

type turn struct {
	Role    string `json:"role"`
	Content string `json:"content"`
}

type question struct {
	Query   string `json:"query"`
	History []turn `json:"history"`
	Page    string `json:"page"`
}

var pagePattern = regexp.MustCompile(`^[a-z0-9/-]{0,120}$`)

type endpoint struct {
	index     *Index
	model     answerProvider
	token     string
	budget    *rate.Limiter
	inFlight  chan struct{}
	sustained *rate.Limiter
	stats     *store
}

type citation struct {
	Title     string `json:"title"`
	SourceURL string `json:"source_url"`
	Heading   string `json:"heading"`
	Number    int    `json:"number"`
}

type chatResponse struct {
	Status        string     `json:"status"`
	Answer        string     `json:"answer"`
	Clarification string     `json:"clarification_question"`
	Citations     []citation `json:"citations"`
	FollowUps     []string   `json:"follow_ups,omitempty"`
}

func env(key, fallback string) string {
	if value := os.Getenv(key); value != "" {
		return value
	}
	return fallback
}

// Start leaves the rest of the backend available if the feature is disabled
// or its optional configuration, corpus, or Bedrock credentials are unavailable.
// pool may be nil; then nothing is recorded for the admin page.
func Start(ctx context.Context, pool *pgxpool.Pool) http.Handler {
	if os.Getenv("DOCS_SEARCH_ENABLED") != "true" {
		return nil
	}
	token := os.Getenv("DOCS_SEARCH_TOKEN")
	if len(token) < 32 {
		log.Print("docs search disabled: configure DOCS_SEARCH_TOKEN")
		return nil
	}
	e := &endpoint{token: token, budget: rate.NewLimiter(rate.Every(2*time.Second), 4), inFlight: make(chan struct{}, 3), sustained: rate.NewLimiter(rate.Every(time.Minute), 20)}
	cfg, err := awsconfig.LoadDefaultConfig(ctx, awsconfig.WithRegion(env("DOCS_SEARCH_AWS_REGION", "us-east-1")))
	if err != nil {
		log.Printf("docs search AWS configuration failed: %v", err)
		return nil
	}
	provider := Bedrock{
		Client:         bedrockruntime.NewFromConfig(cfg),
		EmbeddingModel: "amazon.titan-embed-text-v2:0",
		Chat:           newModelPool(strings.Fields(env("DOCS_SEARCH_CHAT_MODELS", env("DOCS_SEARCH_CHAT_MODEL", "amazon.nova-lite-v1:0 amazon.nova-micro-v1:0")))),
	}
	index, err := NewIndex(corpusURL, env("DOCS_SEARCH_INDEX", "/var/lib/forke-backend/docs-search/index.json"),
		cfg.Region+":"+provider.EmbeddingModel+":512:v1",
		&http.Client{Timeout: 20 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}, provider)
	if err != nil {
		log.Printf("docs search index failed: %v", err)
		return nil
	}
	e.stats = newStore(ctx, pool)
	go refreshLoop(ctx, index, e.stats, provider.Chat.models)
	go e.stats.planLoop(ctx, freetier.NewFromConfig(cfg))
	e.index, e.model = index, provider
	return e
}

func refreshLoop(ctx context.Context, index *Index, stats *store, models []string) {
	for {
		refreshCtx, cancel := context.WithTimeout(ctx, 12*time.Minute)
		err := index.Refresh(refreshCtx)
		cancel()
		if ctx.Err() == nil {
			stats.indexState(ctx, index.current.Load(), models, err)
		}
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
	if r.Method == http.MethodGet {
		write(http.StatusOK, map[string]bool{"ready": e.index.Ready()})
		return
	}
	if !e.index.Ready() {
		fail(http.StatusServiceUnavailable, "search_unavailable")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, 24576)
	var input question
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(&input); err != nil || !errors.Is(dec.Decode(new(any)), io.EOF) {
		fail(http.StatusBadRequest, "invalid_query")
		return
	}
	input.Query = strings.TrimSpace(input.Query)
	query := input.Query
	if utf8.RuneCountInString(query) < 2 || utf8.RuneCountInString(query) > 600 || len(input.History) > 8 || !pagePattern.MatchString(input.Page) {
		fail(http.StatusBadRequest, "invalid_query")
		return
	}
	for _, turn := range input.History {
		if (turn.Role != "user" && turn.Role != "assistant") || len(strings.TrimSpace(turn.Content)) == 0 || utf8.RuneCountInString(turn.Content) > 2000 {
			fail(http.StatusBadRequest, "invalid_query")
			return
		}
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
	began := time.Now()
	track := func(status string, reply modelAnswer, citations []citation) {
		sources := make([]string, 0, len(citations))
		for _, c := range citations {
			sources = append(sources, c.SourceURL)
		}
		e.stats.record(event{status: status, model: reply.Model, inTokens: reply.InputTokens, outTokens: reply.OutputTokens,
			latency: time.Since(began), question: query, page: input.Page, sources: sources, turns: len(input.History)})
	}
	if isStatusQuestion(query) {
		reply := statusReply()
		track("status", modelAnswer{}, nil)
		write(http.StatusOK, chatResponse{Status: "answer", Answer: reply.Answer, Citations: []citation{}, FollowUps: reply.FollowUps})
		return
	}
	if isSmalltalk(query) {
		reply := smalltalkReply(query)
		track("smalltalk", modelAnswer{}, nil)
		write(http.StatusOK, chatResponse{Status: "answer", Answer: reply.Answer, Citations: []citation{}, FollowUps: reply.FollowUps})
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 28*time.Second)
	defer cancel()
	retrievalQuery := contextualize(query, input.History)
	docs, err := e.index.Find(ctx, retrievalQuery, 6)
	if err == nil {
		if snap := e.index.current.Load(); snap != nil {
			docs = withPage(query, input.Page, docs, snap.Chunks)
		}
	}
	if err != nil {
		log.Printf("docs search retrieval failed: %v", err)
		track("error", modelAnswer{}, nil)
		fail(http.StatusServiceUnavailable, "search_unavailable")
		return
	}
	reply, err := e.model.answer(ctx, input, docs)
	if err != nil {
		log.Printf("docs search answer failed: %v", err)
		track("error", reply, nil)
		fail(http.StatusServiceUnavailable, "search_unavailable")
		return
	}
	log.Printf("docs search answered with %s: %d input tokens, %d output tokens", reply.Model, reply.InputTokens, reply.OutputTokens)
	// Only sources the model quoted word for word count, and an answer naming an API path that
	// no source mentions is dropped: the model may not fill gaps from its own memory.
	proven := verifiedSources(reply.Evidence, docs)
	citations := make([]citation, 0, len(docs))
	seenURL := map[string]bool{}
	for _, n := range reply.Citations {
		if n < 1 || n > len(docs) || !proven[n] {
			continue
		}
		doc := docs[n-1]
		if seenURL[doc.URL] {
			continue
		}
		seenURL[doc.URL] = true
		citations = append(citations, citation{Title: doc.Title, SourceURL: doc.URL, Number: n})
	}
	if len(citations) == 0 {
		for n := range proven {
			if doc := docs[n-1]; !seenURL[doc.URL] {
				seenURL[doc.URL] = true
				citations = append(citations, citation{Title: doc.Title, SourceURL: doc.URL, Number: n})
			}
		}
	}
	if invented := inventedPaths(reply.Answer, docs); len(invented) > 0 {
		log.Printf("docs search dropped an answer naming unknown paths %v", invented)
		citations = citations[:0]
	}
	answer := strings.TrimSpace(reply.Answer)
	if clarify := strings.TrimSpace(reply.Clarification); answer == "" && clarify != "" {
		track("clarify", reply, nil)
		write(http.StatusOK, chatResponse{Status: "clarify", Clarification: firstRunes(clarify, 300), Citations: []citation{}})
		return
	}
	if answer == "" || len(citations) == 0 {
		track("abstain", reply, nil)
		write(http.StatusOK, chatResponse{Status: "abstain", Citations: []citation{}})
		return
	}
	track("answer", reply, citations)
	write(http.StatusOK, chatResponse{Status: "answer", Answer: answer, Citations: citations, FollowUps: reply.FollowUps})
}
