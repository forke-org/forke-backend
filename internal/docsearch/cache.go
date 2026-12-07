// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"strings"
	"sync"
	"time"
)

// answerCache returns the same answer to the same first question on the same page for a few
// hours, instantly and without a model call. Follow-ups are never cached, and every entry is
// dropped when the corpus changes.
type answerCache struct {
	mu      sync.Mutex
	etag    string
	entries map[string]cacheEntry
}

type cacheEntry struct {
	resp chatResponse
	at   time.Time
}

const cacheTTL = 6 * time.Hour

func newAnswerCache() *answerCache { return &answerCache{entries: map[string]cacheEntry{}} }

func cacheKey(q question) string {
	if len(q.History) > 0 {
		return ""
	}
	// answers differ by currency and language, so each choice gets its own entry
	return strings.Join(strings.Fields(strings.ToLower(strings.Trim(q.Query, " ?!."))), " ") + "|" + q.Page + "|" + currencyFor(q) + "|" + cycleFor(q) + "|" + q.Prefs.Language + "|" + q.Prefs.Product + "|" + q.Prefs.Role
}

func (c *answerCache) get(key, etag string) (chatResponse, bool) {
	if c == nil || key == "" {
		return chatResponse{}, false
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	if etag != c.etag {
		c.entries, c.etag = map[string]cacheEntry{}, etag
		return chatResponse{}, false
	}
	e, ok := c.entries[key]
	if !ok || time.Since(e.at) > cacheTTL {
		return chatResponse{}, false
	}
	return e.resp, true
}

func (c *answerCache) put(key, etag string, resp chatResponse) {
	if c == nil || key == "" || resp.Status != "answer" {
		return
	}
	for _, b := range resp.Blocks {
		if b.Type == "status" || b.Type == "dns_check" {
			return // live readings go stale; ask again each time
		}
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	if etag != c.etag {
		c.entries, c.etag = map[string]cacheEntry{}, etag
	}
	if len(c.entries) >= 1000 {
		for k, e := range c.entries {
			if time.Since(e.at) > cacheTTL/2 {
				delete(c.entries, k)
			}
		}
		if len(c.entries) >= 1000 {
			c.entries = map[string]cacheEntry{}
		}
	}
	c.entries[key] = cacheEntry{resp: resp, at: time.Now()}
}
