// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"context"
	"log"
	"time"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/aws/aws-sdk-go-v2/service/freetier"
	"github.com/jackc/pgx/v5/pgxpool"
)

// The admin app reads these two tables (shared database) for its AI Assistant page.
// docs_search_events: one row per question, without anything that identifies the reader.
// docs_search_state: a single row with the index and AWS account status.
const schema = `
CREATE TABLE IF NOT EXISTS docs_search_events (
	id            BIGSERIAL PRIMARY KEY,
	created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
	status        TEXT NOT NULL,
	model         TEXT NOT NULL DEFAULT '',
	input_tokens  INTEGER NOT NULL DEFAULT 0,
	output_tokens INTEGER NOT NULL DEFAULT 0,
	latency_ms    INTEGER NOT NULL DEFAULT 0,
	question      TEXT NOT NULL DEFAULT '',
	page          TEXT NOT NULL DEFAULT '',
	sources       TEXT[] NOT NULL DEFAULT '{}',
	turns         INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS docs_search_events_created_at ON docs_search_events (created_at DESC);
CREATE TABLE IF NOT EXISTS docs_search_state (
	id                INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
	ready             BOOLEAN NOT NULL DEFAULT false,
	chunks            INTEGER NOT NULL DEFAULT 0,
	pages             INTEGER NOT NULL DEFAULT 0,
	corpus_etag       TEXT NOT NULL DEFAULT '',
	refreshed_at      TIMESTAMPTZ,
	refresh_error     TEXT NOT NULL DEFAULT '',
	refresh_error_at  TIMESTAMPTZ,
	models            TEXT NOT NULL DEFAULT '',
	plan_type         TEXT NOT NULL DEFAULT '',
	plan_status       TEXT NOT NULL DEFAULT '',
	credits_usd       NUMERIC(12,4),
	plan_expires_at   TIMESTAMPTZ,
	plan_checked_at   TIMESTAMPTZ,
	plan_error        TEXT NOT NULL DEFAULT '',
	updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO docs_search_state (id) VALUES (1) ON CONFLICT (id) DO NOTHING;
ALTER TABLE docs_search_events ADD COLUMN IF NOT EXISTS event_key TEXT NOT NULL DEFAULT '';
ALTER TABLE docs_search_events ADD COLUMN IF NOT EXISTS feedback SMALLINT NOT NULL DEFAULT 0;
ALTER TABLE docs_search_events ADD COLUMN IF NOT EXISTS cached BOOLEAN NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS docs_search_events_event_key ON docs_search_events (event_key) WHERE event_key <> '';`

type event struct {
	at                  time.Time
	status, model       string
	inTokens, outTokens int
	latency             time.Duration
	question, page      string
	sources             []string
	turns               int
	key                 string // returned to the reader so a thumbs up or down can find this row
	cached              bool
}

// store records questions and status for the admin page. A nil store, or one whose
// database is unavailable, records nothing and never blocks or fails a request.
type store struct {
	pool   *pgxpool.Pool
	events chan event
}

func newStore(ctx context.Context, pool *pgxpool.Pool) *store {
	if pool == nil {
		return nil
	}
	setup, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	if _, err := pool.Exec(setup, schema); err != nil {
		log.Printf("docs search stats disabled: %v", err)
		return nil
	}
	s := &store{pool: pool, events: make(chan event, 256)}
	go s.writeLoop(ctx)
	return s
}

func (s *store) record(e event) {
	if s == nil {
		return
	}
	e.at = time.Now()
	if e.sources == nil {
		e.sources = []string{} // NULL would break the NOT NULL column
	}
	if r := []rune(e.question); len(r) > 300 {
		e.question = string(r[:300])
	}
	select {
	case s.events <- e:
	default: // the admin page can miss an event; a reader never waits for it
	}
}

func (s *store) writeLoop(ctx context.Context) {
	purge := time.NewTicker(24 * time.Hour)
	defer purge.Stop()
	s.purge(ctx)
	for {
		select {
		case <-ctx.Done():
			return
		case <-purge.C:
			s.purge(ctx)
		case e := <-s.events:
			write, cancel := context.WithTimeout(ctx, 5*time.Second)
			_, err := s.pool.Exec(write, `INSERT INTO docs_search_events
				(created_at, status, model, input_tokens, output_tokens, latency_ms, question, page, sources, turns, event_key, cached)
				VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)`,
				e.at, e.status, e.model, e.inTokens, e.outTokens, int(e.latency.Milliseconds()), e.question, e.page, e.sources, e.turns, e.key, e.cached)
			cancel()
			if err != nil {
				log.Printf("docs search event not recorded: %v", err)
			}
		}
	}
}

// purge keeps 90 days of history and drops question text after 30.
func (s *store) purge(ctx context.Context) {
	c, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	_, _ = s.pool.Exec(c, `DELETE FROM docs_search_events WHERE created_at < now() - interval '90 days'`)
	_, _ = s.pool.Exec(c, `UPDATE docs_search_events SET question = '' WHERE question <> '' AND created_at < now() - interval '30 days'`)
}

func (s *store) indexState(ctx context.Context, snap *snapshot, models []string, refreshErr error) {
	if s == nil {
		return
	}
	c, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	var err error
	if refreshErr != nil {
		_, err = s.pool.Exec(c, `UPDATE docs_search_state SET refresh_error = $1, refresh_error_at = now(), updated_at = now() WHERE id = 1`, refreshErr.Error())
	} else if snap != nil {
		pages := map[string]bool{}
		for _, chunk := range snap.Chunks {
			pages[chunk.URL] = true
		}
		_, err = s.pool.Exec(c, `UPDATE docs_search_state SET ready = true, chunks = $1, pages = $2, corpus_etag = $3,
			refreshed_at = now(), refresh_error = '', models = $4, updated_at = now() WHERE id = 1`,
			len(snap.Chunks), len(pages), snap.ETag, joinModels(models))
	}
	if err != nil {
		log.Printf("docs search state not recorded: %v", err)
	}
}

// planLoop records the AWS Free plan state every hour, so the admin page can warn before
// credits run out or if the account ever leaves the Free plan.
func (s *store) planLoop(ctx context.Context, client *freetier.Client) {
	if s == nil || client == nil {
		return
	}
	for {
		c, cancel := context.WithTimeout(ctx, 15*time.Second)
		out, err := client.GetAccountPlanState(c, &freetier.GetAccountPlanStateInput{})
		if err != nil {
			_, _ = s.pool.Exec(c, `UPDATE docs_search_state SET plan_error = $1, plan_checked_at = now() WHERE id = 1`, err.Error())
		} else {
			var credits *float64
			if out.AccountPlanRemainingCredits != nil {
				credits = aws.Float64(out.AccountPlanRemainingCredits.Amount)
			}
			_, _ = s.pool.Exec(c, `UPDATE docs_search_state SET plan_type = $1, plan_status = $2, credits_usd = $3,
				plan_expires_at = $4, plan_checked_at = now(), plan_error = '' WHERE id = 1`,
				string(out.AccountPlanType), string(out.AccountPlanStatus), credits, out.AccountPlanExpirationDate)
		}
		cancel()
		timer := time.NewTimer(time.Hour)
		select {
		case <-ctx.Done():
			timer.Stop()
			return
		case <-timer.C:
		}
	}
}

func joinModels(models []string) string {
	out := ""
	for i, m := range models {
		if i > 0 {
			out += " "
		}
		out += m
	}
	return out
}

// feedback stores a reader's thumbs up (1) or down (-1) on an answer. Writes can arrive before
// the event row lands (it is written in the background), so it retries briefly.
func (s *store) feedback(ctx context.Context, key string, value int) {
	if s == nil || key == "" {
		return
	}
	go func() {
		for attempt := 0; attempt < 5; attempt++ {
			c, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			tag, err := s.pool.Exec(c, `UPDATE docs_search_events SET feedback = $1 WHERE event_key = $2`, value, key)
			cancel()
			if err == nil && tag.RowsAffected() > 0 {
				return
			}
			time.Sleep(time.Second)
		}
	}()
}
