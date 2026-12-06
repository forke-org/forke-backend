// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"regexp"
	"strings"
)

// The model must back an answer with exact quotes from the sources. These checks run in
// code, so an answer from the model's own memory, or an invented endpoint, never reaches a
// reader even when the model ignores its instructions.

type evidence struct {
	Source int    `json:"source"`
	Quote  string `json:"quote"`
}

var (
	spaces       = regexp.MustCompile(`\s+`)
	markdownMark = regexp.MustCompile("[*_`>#|]+")
	apiPath      = regexp.MustCompile(`/api/[A-Za-z0-9_\-/{}:.]+`)
)

func normalizeText(s string) string {
	s = markdownMark.ReplaceAllString(s, " ")
	s = strings.NewReplacer("“", `"`, "”", `"`, "‘", "'", "’", "'", "–", "-", "—", "-").Replace(s)
	return strings.TrimSpace(spaces.ReplaceAllString(strings.ToLower(s), " "))
}

// verifiedSources returns the source numbers whose quotes really appear in that source.
// Quotes shorter than 12 characters prove nothing and are ignored.
func verifiedSources(proof []evidence, docs []Chunk) map[int]bool {
	ok := map[int]bool{}
	for _, e := range proof {
		if e.Source < 1 || e.Source > len(docs) {
			continue
		}
		quote := normalizeText(e.Quote)
		quote = strings.Trim(quote, ` ."'`)
		if len(quote) < 12 {
			continue
		}
		if strings.Contains(normalizeText(docs[e.Source-1].Title+" "+docs[e.Source-1].Text), quote) {
			ok[e.Source] = true
		}
	}
	return ok
}

// inventedPaths lists API paths in the answer that no source mentions.
func inventedPaths(answer string, docs []Chunk) []string {
	var all strings.Builder
	for _, d := range docs {
		all.WriteString(d.Text)
		all.WriteString("\n")
	}
	corpus := all.String()
	var out []string
	for _, p := range apiPath.FindAllString(answer, -1) {
		p = strings.TrimRight(p, ".,):/")
		if !strings.Contains(corpus, p) {
			out = append(out, p)
		}
	}
	return out
}

// Live service health changes by the minute and no document can answer it, so these
// questions get a fixed pointer to the status page instead of a model's guess.
var statusQuestion = regexp.MustCompile(`(?i)\b(?:is|are)\b.*\b(?:down|up|working|online|offline|broken|operational)\b|\b(?:outage|downtime|incident)s?\b|\b(?:current|live)\s+(?:status|uptime)\b|\bstatus page\b`)

func isStatusQuestion(query string) bool { return statusQuestion.MatchString(query) }

func statusReply() modelAnswer {
	return modelAnswer{
		Answer:    "I can't see live service health from the docs. Check [status.forke.space](https://status.forke.space) for the current status of Forke and Forke Mail, including any ongoing incidents.",
		FollowUps: []string{"How do I get notified about incidents?", "What does Forke Mail do when a send fails?"},
	}
}

var thisPage = regexp.MustCompile(`(?i)\b(?:this|the current|current)\s+(?:page|doc|article|guide|section)\b|\bsummari[sz]e\b|\bon this page\b`)

// withPage puts the reader's current page first when the question is about it.
func withPage(query, page string, docs []Chunk, all []Chunk) []Chunk {
	if page == "" || !thisPage.MatchString(query) {
		return docs
	}
	url := "https://www.forke.space/docs/" + page
	var pageChunks []Chunk
	for _, c := range all {
		if c.URL == url && len(pageChunks) < 3 {
			pageChunks = append(pageChunks, c)
		}
	}
	if len(pageChunks) == 0 {
		return docs
	}
	out := append([]Chunk{}, pageChunks...)
	for _, d := range docs {
		if d.URL != url && len(out) < 6 {
			out = append(out, d)
		}
	}
	return out
}
