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

// Live, first-party data the assistant can look up: Forke Mail plans, the Mail API spec and
// service status. Each is fetched on demand, cached briefly, and rendered two ways: as readable
// text the model can quote, and as structured blocks the server builds itself, so prices,
// limits and parameters in an answer always come from the source, never from the model.

const (
	pricingURL = "https://mail.forke.space/api/public/pricing"
	openAPIURL = "https://mail.forke.space/openapi.json"
	statusURL  = "https://status.forke.space/status.json"
)

type plan struct {
	ID               string `json:"id"`
	Name             string `json:"name"`
	Paid             bool   `json:"paid"`
	SelfServe        bool   `json:"self_serve"`
	MonthlyEmails    int    `json:"monthly_emails"`
	DailyLimit       int    `json:"daily_limit"`
	MaxContacts      int    `json:"max_contacts"`
	MaxDomains       int    `json:"max_domains"`
	MaxTeamMembers   int    `json:"max_team_members"`
	MaxWebhooks      int    `json:"max_webhooks"`
	RetentionDays    int    `json:"retention_days"`
	OverageAllowed   bool   `json:"overage_allowed"`
	OverageUSDCents  int    `json:"overage_usd_per_1k_cents"`
	OverageINRPaise  int    `json:"overage_inr_per_1k_paise"`
	MonthlyUSDCents  int    `json:"monthly_usd_cents"`
	YearlyUSDCents   int    `json:"yearly_usd_cents"`
	MonthlyINRPaise  int    `json:"monthly_inr_base_paise"`
	YearlyINRPaise   int    `json:"yearly_inr_base_paise"`
	DedicatedIPUSD   int    `json:"dedicated_ip_usd_cents"`
	DedicatedIPINR   int    `json:"dedicated_ip_inr_base_paise"`
	DedicatedIPAvail bool   `json:"dedicated_ip_eligible"`
}

type pricing struct {
	Plans []plan `json:"plans"`
}

type cached[T any] struct {
	mu      sync.Mutex
	value   T
	fetched time.Time
	ttl     time.Duration
}

type liveData struct {
	client  *http.Client
	pricing cached[*pricing]
	spec    cached[map[string]any]
	status  cached[map[string]any]
}

func newLiveData(client *http.Client) *liveData {
	d := &liveData{client: client}
	d.pricing.ttl, d.spec.ttl, d.status.ttl = 10*time.Minute, time.Hour, 2*time.Minute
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

func (d *liveData) plans(ctx context.Context) ([]plan, error) {
	p, err := load(ctx, &d.pricing, func(ctx context.Context) (*pricing, error) {
		var p pricing
		if err := getJSON(ctx, d.client, pricingURL, &p); err != nil {
			return nil, err
		}
		if len(p.Plans) == 0 {
			return nil, fmt.Errorf("pricing has no plans")
		}
		return &p, nil
	})
	if err != nil {
		return nil, err
	}
	return p.Plans, nil
}

// ---------------------------------------------------------------- money

func money(currency string, minor int) string {
	if currency == "INR" {
		return "₹" + groupDigits(minor/100)
	}
	if minor%100 == 0 {
		return "$" + groupDigits(minor/100)
	}
	return fmt.Sprintf("$%s.%02d", groupDigits(minor/100), minor%100)
}

func groupDigits(n int) string {
	s := fmt.Sprint(n)
	if n < 0 {
		return "-" + groupDigits(-n)
	}
	var out []string
	for len(s) > 3 {
		out = append([]string{s[len(s)-3:]}, out...)
		s = s[:len(s)-3]
	}
	return strings.Join(append([]string{s}, out...), ",")
}

func normCurrency(c string) string {
	if strings.EqualFold(strings.TrimSpace(c), "INR") {
		return "INR"
	}
	return "USD"
}

func (p plan) price(currency, cycle string) int {
	switch {
	case currency == "INR" && cycle == "yearly":
		return p.YearlyINRPaise
	case currency == "INR":
		return p.MonthlyINRPaise
	case cycle == "yearly":
		return p.YearlyUSDCents
	default:
		return p.MonthlyUSDCents
	}
}

// custom plans (Enterprise) have no self-serve allowance or price; they are arranged with the team.
func (p plan) custom() bool { return !p.SelfServe && p.MonthlyEmails == 0 }

func (p plan) overage(currency string) int {
	if currency == "INR" {
		return p.OverageINRPaise
	}
	return p.OverageUSDCents
}

// pricingText is what the model reads and quotes.
func pricingText(plans []plan) string {
	var b strings.Builder
	b.WriteString("Forke Mail plans (live from mail.forke.space). One allowance covers transactional email and broadcasts.\n")
	for _, p := range plans {
		if p.custom() {
			fmt.Fprintf(&b, "- %s: custom volume, limits and price, by talking to the team at support@forke.space.\n", p.Name)
			continue
		}
		fmt.Fprintf(&b, "- %s: %s emails a month", p.Name, groupDigits(p.MonthlyEmails))
		if p.DailyLimit > 0 {
			fmt.Fprintf(&b, " (%s a day)", groupDigits(p.DailyLimit))
		}
		if p.Paid {
			fmt.Fprintf(&b, ", %s or %s a month, %s or %s a year", money("USD", p.MonthlyUSDCents), money("INR", p.MonthlyINRPaise), money("USD", p.YearlyUSDCents), money("INR", p.YearlyINRPaise))
		} else {
			b.WriteString(", free")
		}
		fmt.Fprintf(&b, ", %s contacts, %s domains, %s webhooks, %d team seats, %d days of data", groupDigits(p.MaxContacts), groupDigits(p.MaxDomains), groupDigits(p.MaxWebhooks), p.MaxTeamMembers, p.RetentionDays)
		if p.OverageAllowed {
			fmt.Fprintf(&b, ", extra emails %s (%s) per 1,000", money("USD", p.OverageUSDCents), money("INR", p.OverageINRPaise))
		}
		if p.DedicatedIPAvail && p.DedicatedIPUSD > 0 {
			fmt.Fprintf(&b, ", dedicated IP %s (%s) a month", money("USD", p.DedicatedIPUSD), money("INR", p.DedicatedIPINR))
		}
		b.WriteString(".\n")
	}
	return b.String()
}

type planCard struct {
	ID         string   `json:"id"`
	Name       string   `json:"name"`
	Price      string   `json:"price"`
	Period     string   `json:"period"`
	Emails     string   `json:"emails"`
	Highlights []string `json:"highlights"`
	Popular    bool     `json:"popular,omitempty"`
}

func planCards(plans []plan, currency, cycle string) []planCard {
	period := "a month"
	if cycle == "yearly" {
		period = "a year"
	}
	out := make([]planCard, 0, len(plans))
	for _, p := range plans {
		if p.custom() {
			out = append(out, planCard{ID: p.ID, Name: p.Name, Price: "Custom", Period: "talk to us", Emails: "Custom volume",
				Highlights: []string{"Volume, limits and retention set for you", "Dedicated IPs and onboarding help", "Write to support@forke.space"}})
			continue
		}
		price := "Free"
		per := "forever"
		if p.Paid {
			price, per = money(currency, p.price(currency, cycle)), period
		}
		emails := groupDigits(p.MonthlyEmails) + " emails a month"
		h := []string{groupDigits(p.MaxContacts) + " contacts", groupDigits(p.MaxDomains) + " sending domains", fmt.Sprintf("%d team seat%s", p.MaxTeamMembers, plural(p.MaxTeamMembers)), fmt.Sprintf("%d-day data retention", p.RetentionDays)}
		if p.DailyLimit > 0 {
			h = append([]string{groupDigits(p.DailyLimit) + " emails a day"}, h...)
		}
		if p.OverageAllowed {
			h = append(h, "Extra emails "+money(currency, p.overage(currency))+" per 1,000")
		}
		out = append(out, planCard{ID: p.ID, Name: p.Name, Price: price, Period: per, Emails: emails, Highlights: h, Popular: p.ID == "pro"})
	}
	return out
}

func plural(n int) string {
	if n == 1 {
		return ""
	}
	return "s"
}

// recommend finds the cheapest plan for a monthly volume and contact count, counting extra emails.
func recommend(plans []plan, emails, contacts int, currency string) (plan, int, bool) {
	var best plan
	bestCost, found := 0, false
	for _, p := range plans {
		if p.custom() || contacts > p.MaxContacts {
			continue
		}
		cost := p.price(currency, "monthly")
		if emails > p.MonthlyEmails {
			if !p.OverageAllowed || emails > p.MonthlyEmails*6/5 { // top-ups are capped at 20% of the plan
				continue
			}
			cost += (emails - p.MonthlyEmails + 999) / 1000 * p.overage(currency)
		}
		if !found || cost < bestCost {
			best, bestCost, found = p, cost, true
		}
	}
	return best, bestCost, found
}

type chartSeries struct {
	Name   string       `json:"name"`
	Points [][2]float64 `json:"points"`
}

// costChart is each plan's monthly cost (with top-ups, within its cap) across volumes.
func costChart(plans []plan, currency string, maxEmails int) []chartSeries {
	if maxEmails <= 0 {
		maxEmails = 200000
	}
	step := maxEmails / 20
	var out []chartSeries
	for _, p := range plans {
		if p.custom() {
			continue
		}
		s := chartSeries{Name: p.Name}
		for v := 0; v <= maxEmails; v += step {
			if v > p.MonthlyEmails && (!p.OverageAllowed || v > p.MonthlyEmails*6/5) {
				break
			}
			cost := p.price(currency, "monthly")
			if v > p.MonthlyEmails {
				cost += (v - p.MonthlyEmails + 999) / 1000 * p.overage(currency)
			}
			s.Points = append(s.Points, [2]float64{float64(v), float64(cost) / 100})
		}
		if len(s.Points) > 0 {
			out = append(out, s)
		}
	}
	return out
}

// ---------------------------------------------------------------- API spec

type param struct {
	Name        string `json:"name"`
	In          string `json:"in"`
	Type        string `json:"type"`
	Required    bool   `json:"required"`
	Description string `json:"description"`
}

type endpointCard struct {
	Method    string   `json:"method"`
	Path      string   `json:"path"`
	Summary   string   `json:"summary"`
	Params    []param  `json:"params"`
	Example   string   `json:"example,omitempty"`
	Responses []string `json:"responses"`
	DocsURL   string   `json:"docs_url,omitempty"`
}

func (d *liveData) specDoc(ctx context.Context) (map[string]any, error) {
	return load(ctx, &d.spec, func(ctx context.Context) (map[string]any, error) {
		var s map[string]any
		if err := getJSON(ctx, d.client, openAPIURL, &s); err != nil {
			return nil, err
		}
		if _, ok := s["paths"].(map[string]any); !ok {
			return nil, fmt.Errorf("openapi spec has no paths")
		}
		return s, nil
	})
}

var methods = []string{"get", "post", "put", "patch", "delete"}

// findEndpoints matches by exact method and path first, then by words in the path or summary.
func findEndpoints(spec map[string]any, method, path, query string) []endpointCard {
	paths, _ := spec["paths"].(map[string]any)
	method, path = strings.ToLower(strings.TrimSpace(method)), strings.TrimSpace(path)
	words := strings.Fields(strings.ToLower(query + " " + path))
	type scored struct {
		card  endpointCard
		score int
	}
	var all []scored
	keys := make([]string, 0, len(paths))
	for k := range paths {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, p := range keys {
		ops, _ := paths[p].(map[string]any)
		for _, m := range methods {
			op, ok := ops[m].(map[string]any)
			if !ok {
				continue
			}
			score := 0
			if path != "" && strings.EqualFold(p, path) {
				score += 100
				if method == "" || method == m {
					score += 50
				}
			}
			if method != "" && method == m {
				score += 5
			}
			text := strings.ToLower(p + " " + str(op["summary"]) + " " + str(op["description"]))
			for _, w := range words {
				if len(w) > 2 && strings.Contains(text, w) {
					score += 3
				}
			}
			if score > 0 {
				all = append(all, scored{endpointFrom(spec, m, p, op), score})
			}
		}
	}
	sort.SliceStable(all, func(i, j int) bool { return all[i].score > all[j].score })
	var out []endpointCard
	for i, s := range all {
		if i == 3 || (i > 0 && s.score < all[0].score/3) {
			break
		}
		out = append(out, s.card)
	}
	return out
}

func endpointFrom(spec map[string]any, method, path string, op map[string]any) endpointCard {
	c := endpointCard{Method: strings.ToUpper(method), Path: path, Summary: str(op["summary"])}
	for _, raw := range anySlice(op["parameters"]) {
		p, _ := deref(spec, raw).(map[string]any)
		if p == nil {
			continue
		}
		schema, _ := deref(spec, p["schema"]).(map[string]any)
		c.Params = append(c.Params, param{Name: str(p["name"]), In: str(p["in"]), Type: str(schema["type"]), Required: p["required"] == true, Description: oneLine(str(p["description"]))})
	}
	if body, ok := deref(spec, op["requestBody"]).(map[string]any); ok {
		content, _ := body["content"].(map[string]any)
		if js, ok := content["application/json"].(map[string]any); ok {
			schema, _ := deref(spec, js["schema"]).(map[string]any)
			required := map[string]bool{}
			for _, r := range anySlice(schema["required"]) {
				required[str(r)] = true
			}
			props, _ := schema["properties"].(map[string]any)
			names := make([]string, 0, len(props))
			for n := range props {
				names = append(names, n)
			}
			sort.Slice(names, func(i, j int) bool {
				if required[names[i]] != required[names[j]] {
					return required[names[i]]
				}
				return names[i] < names[j]
			})
			for _, n := range names {
				ps, _ := deref(spec, props[n]).(map[string]any)
				c.Params = append(c.Params, param{Name: n, In: "body", Type: str(ps["type"]), Required: required[n], Description: oneLine(str(ps["description"]))})
			}
			if ex, ok := js["example"]; ok {
				if b, err := json.MarshalIndent(ex, "", "  "); err == nil {
					c.Example = string(b)
				}
			}
		}
	}
	responses, _ := op["responses"].(map[string]any)
	codes := make([]string, 0, len(responses))
	for code := range responses {
		codes = append(codes, code)
	}
	sort.Strings(codes)
	for _, code := range codes {
		r, _ := deref(spec, responses[code]).(map[string]any)
		c.Responses = append(c.Responses, strings.TrimSpace(code+" "+oneLine(str(r["description"]))))
	}
	return c
}

func endpointText(c endpointCard) string {
	var b strings.Builder
	fmt.Fprintf(&b, "%s %s: %s\n", c.Method, c.Path, c.Summary)
	for _, p := range c.Params {
		req := "optional"
		if p.Required {
			req = "required"
		}
		fmt.Fprintf(&b, "- %s (%s, %s, %s): %s\n", p.Name, p.In, p.Type, req, p.Description)
	}
	if len(c.Responses) > 0 {
		fmt.Fprintf(&b, "Responses: %s\n", strings.Join(c.Responses, "; "))
	}
	if c.Example != "" {
		fmt.Fprintf(&b, "Example body:\n%s\n", c.Example)
	}
	return b.String()
}

func deref(spec map[string]any, v any) any {
	m, ok := v.(map[string]any)
	if !ok {
		return v
	}
	ref, ok := m["$ref"].(string)
	if !ok || !strings.HasPrefix(ref, "#/") {
		return v
	}
	var cur any = spec
	for _, part := range strings.Split(strings.TrimPrefix(ref, "#/"), "/") {
		mm, ok := cur.(map[string]any)
		if !ok {
			return v
		}
		cur = mm[part]
	}
	return cur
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

// planRaw is one plan's numbers for the panel's volume slider (prices in cents or paise).
type planRaw struct {
	ID       string `json:"id"`
	Name     string `json:"name"`
	Emails   int    `json:"emails"`
	Contacts int    `json:"contacts"`
	USDMonth int    `json:"usd_month"`
	INRMonth int    `json:"inr_month"`
	USDExtra int    `json:"usd_extra"`
	INRExtra int    `json:"inr_extra"`
	ExtraOK  bool   `json:"extra_ok"`
	Custom   bool   `json:"custom,omitempty"`
}

func rawPlans(plans []plan) []planRaw {
	out := make([]planRaw, 0, len(plans))
	for _, p := range plans {
		out = append(out, planRaw{ID: p.ID, Name: p.Name, Emails: p.MonthlyEmails, Contacts: p.MaxContacts, USDMonth: p.MonthlyUSDCents, INRMonth: p.MonthlyINRPaise,
			USDExtra: p.OverageUSDCents, INRExtra: p.OverageINRPaise, ExtraOK: p.OverageAllowed, Custom: p.custom()})
	}
	return out
}

// planVariants is every currency and billing cycle, keyed "USD-monthly", so switching needs no new question.
func planVariants(plans []plan) map[string][]planCard {
	out := map[string][]planCard{}
	for _, cur := range []string{"USD", "INR"} {
		for _, cycle := range []string{"monthly", "yearly"} {
			out[cur+"-"+cycle] = planCards(plans, cur, cycle)
		}
	}
	return out
}
