// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"fmt"
	"regexp"
	"strconv"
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
	Language string `json:"language,omitempty"` // a language guide id, such as nodejs
	Product  string `json:"product,omitempty"`  // mail, cli, agents or forke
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

type language struct {
	ID, Label string
	match     *regexp.Regexp
}

// The language guides at /docs/mail/send-with-<id>, most asked first.
var languages = []language{
	{"nodejs", "Node.js", regexp.MustCompile(`(?i)\b(node(\.?js)?|javascript|typescript|js|ts)\b`)},
	{"python", "Python", regexp.MustCompile(`(?i)\b(python|py)\b`)},
	{"nextjs", "Next.js", regexp.MustCompile(`(?i)\bnext\.?js\b`)},
	{"php", "PHP", regexp.MustCompile(`(?i)\bphp\b`)},
	{"go", "Go", regexp.MustCompile(`(?i)\b(golang|go lang|in go)\b`)},
	{"curl", "cURL", regexp.MustCompile(`(?i)\b(curl|http api|rest)\b`)},
	{"express", "Express", regexp.MustCompile(`(?i)\bexpress(\.?js)?\b`)},
	{"django", "Django", regexp.MustCompile(`(?i)\bdjango\b`)},
	{"laravel", "Laravel", regexp.MustCompile(`(?i)\blaravel\b`)},
	{"ruby", "Ruby", regexp.MustCompile(`(?i)\bruby\b`)},
	{"rails", "Rails", regexp.MustCompile(`(?i)\brails\b`)},
	{"java", "Java", regexp.MustCompile(`(?i)\bjava\b`)},
	{"dotnet", ".NET", regexp.MustCompile(`(?i)(\.net|\bc#|\bcsharp|\bdotnet)\b`)},
	{"rust", "Rust", regexp.MustCompile(`(?i)\brust\b`)},
}

func languageByID(id string) (language, bool) {
	for _, l := range languages {
		if l.ID == id {
			return l, true
		}
	}
	return language{}, false
}

// languageIn finds a language named in the text (framework names before the language they run on).
func languageIn(text string) string {
	for _, id := range []string{"nextjs", "express", "django", "laravel", "rails"} {
		if l, _ := languageByID(id); l.match.MatchString(text) {
			return id
		}
	}
	for _, l := range languages {
		if l.match.MatchString(text) {
			return l.ID
		}
	}
	return ""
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
	if _, ok := languageByID(p.Language); ok {
		out.Language = p.Language
	}
	switch p.Product {
	case "mail", "cli", "agents", "forke":
		out.Product = p.Product
	}
	if p.Role == "developer" || p.Role == "founder" {
		out.Role = p.Role
	}
	return out
}

var (
	codeIntent   = regexp.MustCompile(`(?i)\b(code|example|snippet|sample|integrat\w*|backend|sdk|library|in my (app|site|project|server)|from my (app|site|project|server)|connect forke mail to)\b`)
	setupIntent  = regexp.MustCompile(`(?i)^\W*(how (do|can|should) i |help me |i want to |let'?s )?(set( it)? up|setup|get started|start|begin|onboard)\b\W*$`)
	productWords = regexp.MustCompile(`(?i)\b(mail|email|forke|cli|terminal|claude|chatgpt|cursor|mcp|agent|task|bounty|bounties|domain|api)\b`)
	planIntent   = regexp.MustCompile(`(?i)\b((which|what|best|right|cheapest) plan|plan (should|for me|do i need|to (pick|choose|get))|recommend\w* (a |me a )?plan)\b`)
	hasNumber    = regexp.MustCompile(`\d`)
	// connecting an AI app or editor is about MCP, not a backend language
	aiAppWords    = regexp.MustCompile(`(?i)\b(mcp|claude|chatgpt|cursor|vs ?code|windsurf|copilot|ai app|agent|editor|connector)\b`)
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

	if codeIntent.MatchString(text) && !aiAppWords.MatchString(text) && languageIn(context) == "" && p.Language == "" {
		var opts []option
		for _, l := range languages[:6] {
			opts = append(opts, option{Label: l.Label, Query: fmt.Sprintf("%s (using %s)", strings.TrimRight(text, "?. "), l.Label), Pref: &prefPair{"language", l.ID}})
		}
		return "Which language is your backend in?", opts
	}
	if setupIntent.MatchString(text) && !productWords.MatchString(context) && p.Product == "" {
		return "What would you like to set up?", []option{
			{Label: "Forke Mail (sending email)", Query: "How do I set up Forke Mail and send my first email?", Pref: &prefPair{"product", "mail"}},
			{Label: "The forke-mail CLI", Query: "How do I install and set up the Forke Mail CLI?", Pref: &prefPair{"product", "cli"}},
			{Label: "Claude, ChatGPT or Cursor", Query: "How do I connect my AI app to Forke Mail?", Pref: &prefPair{"product", "agents"}},
			{Label: "Forke (coding tasks)", Query: "How do I get started on Forke as a developer?", Pref: &prefPair{"product", "forke"}},
		}
	}
	if planIntent.MatchString(text) && !hasNumber.MatchString(text) {
		return "Roughly how many emails do you send a month?", []option{
			{Label: "Under 3,000", Query: "Which plan fits 3,000 emails a month?"},
			{Label: "About 20,000", Query: "Which plan fits 20,000 emails a month?"},
			{Label: "About 60,000", Query: "Which plan fits 60,000 emails a month?"},
			{Label: "200,000 or more", Query: "Which plan fits 200,000 emails a month?"},
		}
	}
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
	if l, ok := languageByID(q.Prefs.Language); ok {
		parts = append(parts, "their backend is "+l.Label+" (answer in it, from /docs/mail/send-with-"+l.ID+")")
	}
	parts = append(parts, "show prices in "+currencyFor(q))
	switch q.Prefs.Product {
	case "mail":
		parts = append(parts, "they use Forke Mail")
	case "cli":
		parts = append(parts, "they use the forke-mail CLI")
	case "agents":
		parts = append(parts, "they use an AI app with the MCP server")
	case "forke":
		parts = append(parts, "they use Forke for coding tasks")
	}
	if q.Prefs.Role != "" {
		parts = append(parts, "they are a "+q.Prefs.Role)
	}
	return "Reader preferences: " + strings.Join(parts, "; ") + ".\n"
}

// volumeWords finds a monthly email volume: "40k", "40,000 emails", "1.5 million", "2 lakh".
var volumeWords = regexp.MustCompile(`(?i)(\d+(?:[.,]\d+)*)\s*(k|thousand|m|mn|million|lakh|lac)?\b\s*(emails?|mails?|messages?|sends?)?`)

// volumeIn reads the email volume a reader stated, or 0 when there isn't a clear one.
func volumeIn(text string) int {
	best := 0
	for _, m := range volumeWords.FindAllStringSubmatch(text, -1) {
		unit, tail := strings.ToLower(m[2]), m[3]
		if unit == "" && tail == "" {
			continue // a bare number could be anything
		}
		raw := m[1]
		if unit == "" {
			raw = strings.ReplaceAll(raw, ",", "")
		} else {
			raw = strings.ReplaceAll(raw, ",", ".")
		}
		n, err := strconv.ParseFloat(raw, 64)
		if err != nil || n <= 0 {
			continue
		}
		switch unit {
		case "k", "thousand":
			n *= 1_000
		case "m", "mn", "million":
			n *= 1_000_000
		case "lakh", "lac":
			n *= 100_000
		}
		if n >= 100 && n <= 100_000_000 && int(n) > best {
			best = int(n)
		}
	}
	return best
}
