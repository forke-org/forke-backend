package docsearch

import (
	"context"
	"fmt"
	"net"
	"regexp"
	"strings"
	"sync"
	"time"
)

// Live checks that cost nothing but a DNS query or a lookup in the index already in memory.

// ---------------------------------------------------------------- check_domain

// dnsRow is one line of the DNS card: what Forke Mail needs, what the domain has right now.
type dnsRow struct {
	Record   string `json:"record"`
	Name     string `json:"name"`
	Expected string `json:"expected"`
	Found    string `json:"found,omitempty"`
	State    string `json:"state"` // ok, missing, warn, info
	Note     string `json:"note,omitempty"`
}

type dnsResult struct {
	Domain string
	Rows   []dnsRow
	At     time.Time
}

var (
	validDomain = regexp.MustCompile(`^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$`)
	dnsCache    sync.Map // domain -> dnsResult
	resolver    = &net.Resolver{}
)

func cleanDomain(d string) string {
	d = strings.ToLower(strings.TrimSpace(d))
	d = strings.TrimPrefix(strings.TrimPrefix(d, "https://"), "http://")
	if i := strings.IndexAny(d, "/?#"); i >= 0 {
		d = d[:i]
	}
	if at := strings.LastIndex(d, "@"); at >= 0 {
		d = d[at+1:]
	}
	d = strings.TrimSuffix(d, ".")
	if len(d) > 253 || !validDomain.MatchString(d) || net.ParseIP(d) != nil {
		return ""
	}
	return d
}

// checkDomain looks up the SPF, DMARC and MX records Forke Mail's domain guide asks for. DKIM names are
// unique per domain (only the dashboard knows them), so that row points there.
func checkDomain(ctx context.Context, domain string) (dnsResult, error) {
	d := cleanDomain(domain)
	if d == "" {
		return dnsResult{}, fmt.Errorf("not a domain")
	}
	if v, ok := dnsCache.Load(d); ok {
		if r := v.(dnsResult); time.Since(r.At) < 2*time.Minute {
			return r, nil
		}
	}
	ctx, cancel := context.WithTimeout(ctx, 4*time.Second)
	defer cancel()

	var spf, dmarc []string
	var mx []*net.MX
	var wg sync.WaitGroup
	wg.Add(3)
	go func() {
		defer wg.Done()
		txt, _ := resolver.LookupTXT(ctx, d)
		for _, t := range txt {
			if strings.HasPrefix(strings.ToLower(strings.TrimSpace(t)), "v=spf1") {
				spf = append(spf, t)
			}
		}
	}()
	go func() {
		defer wg.Done()
		txt, _ := resolver.LookupTXT(ctx, "_dmarc."+d)
		for _, t := range txt {
			if strings.HasPrefix(strings.ToLower(strings.TrimSpace(t)), "v=dmarc1") {
				dmarc = append(dmarc, t)
			}
		}
	}()
	go func() {
		defer wg.Done()
		mx, _ = resolver.LookupMX(ctx, d)
	}()
	wg.Wait()

	rows := []dnsRow{}
	spfRow := dnsRow{Record: "TXT", Name: "@", Expected: "v=spf1 include:amazonses.com ~all"}
	switch {
	case len(spf) == 0:
		spfRow.State, spfRow.Note = "missing", "No SPF record yet."
	case len(spf) > 1:
		spfRow.State, spfRow.Found, spfRow.Note = "warn", strings.Join(spf, " | "), "There are two SPF records. A domain can only have one: merge them."
	case !strings.Contains(strings.ToLower(spf[0]), "include:amazonses.com"):
		spfRow.State, spfRow.Found, spfRow.Note = "warn", spf[0], "Add include:amazonses.com to this record instead of adding a second one."
	default:
		spfRow.State, spfRow.Found = "ok", spf[0]
	}
	rows = append(rows, spfRow)

	dm := dnsRow{Record: "TXT", Name: "_dmarc", Expected: "v=DMARC1; p=none;"}
	if len(dmarc) == 0 {
		dm.State, dm.Note = "missing", "No DMARC record yet."
	} else {
		dm.State, dm.Found = "ok", dmarc[0]
	}
	rows = append(rows, dm)

	rows = append(rows, dnsRow{Record: "CNAME ×3", Name: "<token>._domainkey", Expected: "<token>.dkim.amazonses.com", State: "info", Note: "The three DKIM names are unique to your domain. Copy them from Domains in your dashboard, which checks them for you."})

	mxRow := dnsRow{Record: "MX", Name: "@", Expected: "Not needed to send", State: "info"}
	if len(mx) > 0 {
		var hosts []string
		for i, m := range mx {
			if i == 3 {
				break
			}
			hosts = append(hosts, strings.TrimSuffix(m.Host, "."))
		}
		mxRow.Found = strings.Join(hosts, ", ")
	}
	rows = append(rows, mxRow)

	r := dnsResult{Domain: d, Rows: rows, At: time.Now()}
	dnsCache.Store(d, r)
	return r, nil
}

func dnsText(r dnsResult) string {
	var b strings.Builder
	fmt.Fprintf(&b, "Live DNS lookup for %s just now.\n", r.Domain)
	for _, row := range r.Rows {
		state := map[string]string{"ok": "found and correct", "missing": "missing", "warn": "needs a fix", "info": "not checked here"}[row.State]
		fmt.Fprintf(&b, "%s record %s: %s.", row.Record, row.Name, state)
		if row.Found != "" {
			fmt.Fprintf(&b, " Found: %s.", row.Found)
		}
		if row.Note != "" {
			b.WriteString(" " + row.Note)
		}
		b.WriteString("\n")
	}
	return b.String()
}

// ---------------------------------------------------------------- explain_error

// errorSources finds the indexed passages that mention an error code, errors reference first.
func (a *agent) errorSources(code string) []source {
	code = strings.ToLower(strings.TrimSpace(code))
	if code == "" || a.index == nil {
		return nil
	}
	snap := a.index.current.Load()
	if snap == nil {
		return nil
	}
	var first, rest []source
	seen := map[string]bool{}
	for _, c := range snap.Chunks {
		if !strings.Contains(c.Text, code) || seen[c.URL+c.Text[:min(40, len(c.Text))]] {
			continue
		}
		seen[c.URL+c.Text[:min(40, len(c.Text))]] = true
		s := source{Title: c.Title, URL: displayURL(c.URL), Text: c.Text}
		if strings.Contains(c.URL, "/errors") || strings.Contains(c.URL, "troubleshooting") {
			first = append(first, s)
		} else {
			rest = append(rest, s)
		}
	}
	out := append(first, rest...)
	if len(out) > 3 {
		out = out[:3]
	}
	return out
}
