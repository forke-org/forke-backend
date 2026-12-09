// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"sort"
	"strings"
	"sync"
	"time"
)

// Live, first-party data the assistant can look up: service status. Each is fetched on demand, cached briefly, and rendered two ways: as readable
// text the model can quote, and as structured blocks the server builds itself, so prices,
// limits and parameters in an answer always come from the source, never from the model.

const statusURL = "https://status.forke.space/status.json"

type cached[T any] struct {
	mu      sync.Mutex
	value   T
	fetched time.Time
	ttl     time.Duration
}

type liveData struct {
	client *http.Client
	status cached[map[string]any]
}

func newLiveData(client *http.Client) *liveData {
	d := &liveData{client: client}
	d.status.ttl = 2 * time.Minute
	return d
}

func getJSON(ctx context.Context, client *http.Client, url string, into any) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return err
	}
	req.Header.Set("Accept", "application/json")
	req.Header.Set("User-Agent", "ForkeSearch/1.0")
	res, err := client.Do(req)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusOK {
		return fmt.Errorf("%s: HTTP %d", url, res.StatusCode)
	}
	return json.NewDecoder(io.LimitReader(res.Body, 4<<20)).Decode(into)
}

func load[T any](ctx context.Context, c *cached[T], fetch func(context.Context) (T, error)) (T, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if !c.fetched.IsZero() && time.Since(c.fetched) < c.ttl {
		return c.value, nil
	}
	v, err := fetch(ctx)
	if err != nil {
		if !c.fetched.IsZero() {
			return c.value, nil // keep serving the last good copy
		}
		return v, err
	}
	c.value, c.fetched = v, time.Now()
	return v, nil
}

func str(v any) string {
	s, _ := v.(string)
	return s
}

func anySlice(v any) []any {
	s, _ := v.([]any)
	return s
}

func oneLine(s string) string { return strings.Join(strings.Fields(s), " ") }

// ---------------------------------------------------------------- status

type componentStatus struct {
	Name   string `json:"name"`
	State  string `json:"state"`
	Uptime string `json:"uptime_30d"`
}

func (d *liveData) statusNow(ctx context.Context) ([]componentStatus, error) {
	s, err := load(ctx, &d.status, func(ctx context.Context) (map[string]any, error) {
		var s map[string]any
		return s, getJSON(ctx, d.client, statusURL, &s)
	})
	if err != nil {
		return nil, err
	}
	comps, _ := s["components"].(map[string]any)
	names := make([]string, 0, len(comps))
	for n := range comps {
		names = append(names, n)
	}
	sort.Strings(names)
	var out []componentStatus
	for _, n := range names {
		c, _ := comps[n].(map[string]any)
		days, _ := c["days"].(map[string]any)
		keys := make([]string, 0, len(days))
		for k := range days {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		var checks, ok float64
		state := "operational"
		for i, k := range keys {
			day, _ := days[k].(map[string]any)
			if i >= len(keys)-30 {
				checks += num(day["checks"])
				ok += num(day["operational"])
			}
			if i == len(keys)-1 {
				switch {
				case num(day["down"]) > 0:
					state = "outage today"
				case num(day["degraded"]) > 0:
					state = "degraded today"
				}
			}
		}
		uptime := "n/a"
		if checks > 0 {
			uptime = fmt.Sprintf("%.2f%%", ok/checks*100)
		}
		label := str(c["name"])
		if label == "" {
			label = strings.ToUpper(n[:1]) + n[1:]
		}
		out = append(out, componentStatus{Name: label, State: state, Uptime: uptime})
	}
	return out, nil
}

func num(v any) float64 {
	f, _ := v.(float64)
	return f
}
