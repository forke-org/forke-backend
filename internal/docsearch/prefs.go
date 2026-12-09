// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"regexp"
	"strings"
)

// Reader preferences and option questions. When a question would get a different answer depending
// on something the reader hasn't said (which language, which product, how many emails), the
// assistant asks with tappable options instead of answering every case at once. The common cases
// are caught here, in code, so asking costs nothing; choices are remembered by the panel and sent
// back with every question, so the same thing is never asked twice.

type prefs struct {
	Currency string `json:"currency,omitempty"` // USD or INR
	Cycle    string `json:"cycle,omitempty"`    // monthly or yearly
	Product  string `json:"product,omitempty"`  // forke
	Role     string `json:"role,omitempty"`     // developer or founder
}

// option is one tappable answer to a clarifying question. Choosing it sends Query, and Pref is remembered.
type option struct {
	Label string    `json:"label"`
	Query string    `json:"query"`
	Pref  *prefPair `json:"pref,omitempty"`
}

type prefPair struct {
	Key   string `json:"key"`
	Value string `json:"value"`
}

// clean keeps only known values, so a tampered request can't steer the prompt.
func (p prefs) clean() prefs {
	out := prefs{}
	if c := strings.ToUpper(p.Currency); c == "USD" || c == "INR" {
		out.Currency = c
	}
	if p.Cycle == "monthly" || p.Cycle == "yearly" {
		out.Cycle = p.Cycle
	}
	switch p.Product {
	case "forke":
		out.Product = p.Product
	}
	if p.Role == "developer" || p.Role == "founder" {
		out.Role = p.Role
	}
	return out
}

var (
	paymentIntent = regexp.MustCompile(`(?i)^\W*(how (do|does|will) (i|payment|payments|paying|money) (get paid|work|pay)|how (does|do) (payment|payments|paying) work|how (do|does) money work)\b`)
	roleWords     = regexp.MustCompile(`(?i)\b(developer|dev|founder|owner|post(ing)? (a )?task|claim|bounty|escrow|upi|payout)\b`)
)

func historyText(h []turn) string {
	var b strings.Builder
	for _, t := range h {
		b.WriteString(t.Content)
		b.WriteString("\n")
	}
	return b.String()
}

// askFirst returns a clarifying question with options when the answer depends on something the
// reader hasn't said, or nothing when the question can be answered as it is.
func askFirst(q question) (string, []option) {
	text := q.Query
	context := text + "\n" + historyText(q.History)
	p := q.Prefs

	if paymentIntent.MatchString(text) && !roleWords.MatchString(context) && p.Role == "" {
		return "Are you asking as a developer or a founder?", []option{
			{Label: "Developer (doing tasks)", Query: "How do developers get paid on Forke?", Pref: &prefPair{"role", "developer"}},
			{Label: "Founder (posting tasks)", Query: "How do founders pay for tasks on Forke, and how does escrow work?", Pref: &prefPair{"role", "founder"}},
		}
	}
	return "", nil
}

// currencyFor picks the currency for prices: what the reader asked for, then their saved choice,
// then their country (India sees rupees), then dollars.
func currencyFor(q question) string {
	switch {
	case regexp.MustCompile(`(?i)(₹|\binr\b|rupee)`).MatchString(q.Query):
		return "INR"
	case regexp.MustCompile(`(?i)(\$|\busd\b|dollar)`).MatchString(q.Query):
		return "USD"
	case q.Prefs.Currency != "":
		return q.Prefs.Currency
	case q.Country == "IN":
		return "INR"
	}
	return "USD"
}

func cycleFor(q question) string {
	if regexp.MustCompile(`(?i)\b(year|yearly|annual|annually)\b`).MatchString(q.Query) || q.Prefs.Cycle == "yearly" {
		return "yearly"
	}
	return "monthly"
}

// prefsNote tells the model what the reader has already chosen.
func prefsNote(q question) string {
	var parts []string
	if q.Prefs.Product == "forke" {
		parts = append(parts, "they use Forke for coding tasks")
	}
	if q.Prefs.Role != "" {
		parts = append(parts, "they are a "+q.Prefs.Role)
	}
	return "Reader preferences: " + strings.Join(parts, "; ") + ".\n"
}
