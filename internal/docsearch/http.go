// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"context"
	"crypto/rand"
	"crypto/subtle"
	"encoding/hex"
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

type turn struct {
	Role    string `json:"role"`
	Content string `json:"content"`
}

type question struct {
	Query   string `json:"query"`
	History []turn `json:"history"`
	Page    string `json:"page"`
	Prefs   prefs  `json:"prefs"`
	Country string `json:"-"` // two-letter code from the edge, used only to pick a currency
}

var pagePattern = regexp.MustCompile(`^[a-z0-9/-]{0,120}$`)

type endpoint struct {
	index     *Index
	assistant responder
	cache     *answerCache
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
	ID            string     `json:"id,omitempty"`
	Status        string     `json:"status"`
	Answer        string     `json:"answer"`
	Blocks        []block    `json:"blocks,omitempty"`
	Clarification string     `json:"clarification_question"`
	Options       []option   `json:"options,omitempty"`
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
	e.index, e.cache = index, newAnswerCache()
	e.assistant = &agent{
		client:  provider.Client,
		chat:    provider.Chat,
		rewrite: env("DOCS_SEARCH_REWRITE_MODEL", "amazon.nova-micro-v1:0"),
		index:   index,
		live:    newLiveData(&http.Client{Timeout: 10 * time.Second}),
	}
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
	track := func(status string, reply modelAnswer, citations []citation, key string, cached bool) {
		sources := make([]string, 0, len(citations))
		for _, c := range citations {
			sources = append(sources, c.SourceURL)
		}
		e.stats.record(event{status: status, model: reply.Model, inTokens: reply.InputTokens, outTokens: reply.OutputTokens,
			latency: time.Since(began), question: query, page: input.Page, sources: sources, turns: len(input.History), key: key, cached: cached})
	}
	key := newEventKey()
	stream := strings.Contains(r.Header.Get("Accept"), "application/x-ndjson")
	flusher, _ := w.(http.Flusher)
	if stream {
		w.Header().Set("Content-Type", "application/x-ndjson; charset=utf-8")
		w.Header().Set("X-Accel-Buffering", "no")
		w.WriteHeader(http.StatusOK)
	}
	emit := func(v any) {
		_ = json.NewEncoder(w).Encode(v)
		if flusher != nil {
			flusher.Flush()
		}
	}
	// send writes the final response: one JSON object, or the last line of a stream.
	send := func(resp chatResponse) {
		resp.ID = key
		if resp.Citations == nil {
			resp.Citations = []citation{}
		}
		if stream {
			emit(struct {
				Type string `json:"type"`
				chatResponse
			}{"answer", resp})
			return
		}
		write(http.StatusOK, resp)
	}
	failWith := func(status int, message string) {
		if stream {
			emit(map[string]string{"type": "error", "error": message})
			return
		}
		fail(status, message)
	}
	progress := func(text string) {
		if stream {
			emit(map[string]string{"type": "progress", "text": text})
		}
	}

	input.Prefs = input.Prefs.clean()
	if c := strings.ToUpper(strings.TrimSpace(r.Header.Get("X-Forke-Country"))); len(c) == 2 {
		input.Country = c
	}
	// Questions whose answer depends on something the reader hasn't said get options first: no model call.
	if ask, opts := askFirst(input); ask != "" {
		track("clarify", modelAnswer{Model: "rules"}, nil, key, false)
		send(chatResponse{Status: "clarify", Clarification: ask, Options: opts})
		return
	}
	if isSmalltalk(query) {
		reply := smalltalkReply(query)
		track("smalltalk", modelAnswer{}, nil, key, false)
		send(chatResponse{Status: "answer", Answer: reply.Answer, Blocks: []block{{Type: "markdown", Text: reply.Answer}}, FollowUps: reply.FollowUps})
		return
	}
	etag := ""
	if snap := e.index.current.Load(); snap != nil {
		etag = snap.ETag
	}
	ckey := cacheKey(input)
	if hit, ok := e.cache.get(ckey, etag); ok {
		track(hit.Status, modelAnswer{}, hit.Citations, key, true)
		send(hit)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 45*time.Second)
	defer cancel()
	reply, err := e.assistant.run(ctx, input, progress)
	usage := modelAnswer{Model: reply.Model, InputTokens: reply.InputTokens, OutputTokens: reply.OutputTokens}
	if err != nil {
		log.Printf("docs search answer failed: %v", err)
		track("error", usage, nil, key, false)
		failWith(http.StatusServiceUnavailable, "search_unavailable")
		return
	}
	log.Printf("docs search answered with %s: %d input tokens, %d output tokens", reply.Model, reply.InputTokens, reply.OutputTokens)
	resp := chatResponse{Status: reply.Status, Answer: reply.Text, Blocks: reply.Blocks, Clarification: reply.Clarification, Options: reply.Options, Citations: reply.Citations, FollowUps: reply.FollowUps}
	if resp.Status != "answer" {
		resp.Blocks, resp.Answer, resp.Citations = nil, "", nil
	}
	track(resp.Status, usage, resp.Citations, key, false)
	e.cache.put(ckey, etag, resp)
	send(resp)
}

// responder answers a question; the agent in production, a fake in tests.
type responder interface {
	run(context.Context, question, func(string)) (agentReply, error)
}

func newEventKey() string {
	b := make([]byte, 12)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

// FeedbackHandler records a reader's thumbs up or down on an answer.
func (e *endpoint) FeedbackHandler() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		if subtle.ConstantTimeCompare([]byte(r.Header.Get("Authorization")), []byte("Bearer "+e.token)) != 1 {
			http.Error(w, "unauthorized", http.StatusUnauthorized)
			return
		}
		var in struct {
			ID      string `json:"id"`
			Helpful bool   `json:"helpful"`
		}
		r.Body = http.MaxBytesReader(w, r.Body, 1024)
		if err := json.NewDecoder(r.Body).Decode(&in); err != nil || len(in.ID) != 24 {
			http.Error(w, "invalid", http.StatusBadRequest)
			return
		}
		value := -1
		if in.Helpful {
			value = 1
		}
		e.stats.feedback(r.Context(), in.ID, value)
		w.WriteHeader(http.StatusNoContent)
	})
}

// SamplesHandler returns a language guide's code examples, so the panel can switch an answer's code to
// another language without asking the model again.
func (e *endpoint) SamplesHandler() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		if subtle.ConstantTimeCompare([]byte(r.Header.Get("Authorization")), []byte("Bearer "+e.token)) != 1 {
			http.Error(w, `{"error":"unauthorized"}`, http.StatusUnauthorized)
			return
		}
		l, ok := languageByID(r.URL.Query().Get("lang"))
		if !ok || !e.index.Ready() {
			http.Error(w, `{"error":"unknown"}`, http.StatusNotFound)
			return
		}
		page := "https://www.forke.space/docs/mail/send-with-" + l.ID
		type sample struct {
			Language string `json:"language"`
			Code     string `json:"code"`
			Title    string `json:"title,omitempty"`
		}
		var out []sample
		for _, s := range codeBlocks(e.index.pageText(page)) {
			if s.Lang != "" && s.Lang != "text" {
				out = append(out, sample{Language: s.Lang, Code: s.Code, Title: s.File})
			}
		}
		w.Header().Set("Cache-Control", "public, max-age=600")
		_ = json.NewEncoder(w).Encode(map[string]any{"language": l.ID, "label": l.Label, "page": page, "samples": out})
	})
}
