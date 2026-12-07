// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"regexp"
	"sort"
	"strings"
)

// Automatic grounding: the model's own wording must be traceable to what the tools returned.
// Each sentence is broken into overlapping 3-word phrases; a sentence is supported when most of
// its phrases appear in the sources. This doesn't depend on the model citing or quoting
// anything, so an answer from its own memory ("the capital of Australia is Canberra") or an
// invented feature has nothing to match and is dropped.

var (
	sentenceEnd = regexp.MustCompile(`(?:[.!?](?:\s|$))|\n+`)
	wordRe      = regexp.MustCompile(`[\pL\pN_@./:#$+-]+`)
	citeMarker  = regexp.MustCompile(`\[\d{1,2}\]`)
	linkTarget  = regexp.MustCompile(`\]\([^)]*\)`)
)

func words(s string) []string {
	s = citeMarker.ReplaceAllString(s, " ")
	s = linkTarget.ReplaceAllString(s, "]")
	s = normalizeText(s)
	var out []string
	for _, w := range wordRe.FindAllString(s, -1) {
		for _, part := range strings.Split(w, "-") {
			if part = strings.Trim(part, ".:/"); part != "" {
				out = append(out, part)
			}
		}
	}
	return out
}

func shingles(ws []string) []string {
	if len(ws) < 3 {
		return nil
	}
	out := make([]string, 0, len(ws)-2)
	for i := 0; i+2 < len(ws); i++ {
		out = append(out, ws[i]+" "+ws[i+1]+" "+ws[i+2])
	}
	return out
}

// sourceIndex holds every 3-word phrase (with the sources containing it) and every word in the sources.
type sourceIndex struct {
	phrases map[string][]int
	vocab   map[string]bool
	perDoc  []map[string]bool // each source's words, to credit sources for short answers
}

func indexSources(sources []source) sourceIndex {
	idx := sourceIndex{phrases: map[string][]int{}, vocab: map[string]bool{}, perDoc: make([]map[string]bool, len(sources))}
	for i, s := range sources {
		ws := words(s.Title + " " + s.Text)
		idx.perDoc[i] = map[string]bool{}
		for _, w := range ws {
			idx.vocab[stem(w)] = true
			idx.perDoc[i][stem(w)] = true
		}
		for _, sh := range shingles(ws) {
			list := idx.phrases[sh]
			if len(list) == 0 || list[len(list)-1] != i+1 {
				idx.phrases[sh] = append(list, i+1)
			}
		}
	}
	return idx
}

var stopwords = map[string]bool{}

func init() {
	for _, w := range strings.Fields("a an the and or but if then than so to of in on at by for from with without into onto over under about as is are was were be been being it its it's this that these those there here you your yours we our us they them their i me my can could will would should may might must do does did done have has had not no yes also just only very more most less few any all each every some such what which who whom whose when where why how up out off down use using used get gets got make makes made one two three first next then once follow follows following step steps below above need needs want like help sure simply easily quickly way ways process guide instructions example examples option options available able allow allows set setup account basically here's let's i'm you'll you're it's") {
		stopwords[w] = true
	}
}

// stem folds simple plurals and verb endings so "emails"/"email" and "verified"/"verify" match.
func stem(w string) string {
	for _, suf := range []string{"ing", "ied", "ies", "ed", "es", "s"} {
		if len(w) > len(suf)+3 && strings.HasSuffix(w, suf) {
			return strings.TrimSuffix(w, suf)
		}
	}
	return w
}

// support reports whether text is grounded, and how many of its phrases each source backs.
// A sentence is supported when nearly all of its content words occur in the sources and either
// some of its phrasing matches or it is short. Sentences under 4 words ("Here's how:") aren't judged.
func (idx sourceIndex) support(text string) (bool, map[int]int) {
	hits := map[int]int{}
	judged, ok := 0, 0
	for _, sentence := range sentenceEnd.Split(text, -1) {
		ws := words(sentence)
		if len(ws) < 4 {
			continue
		}
		content, known := 0, 0
		for _, w := range ws {
			if stopwords[w] || len(w) < 3 {
				continue
			}
			content++
			if idx.vocab[stem(w)] {
				known++
				for n, doc := range idx.perDoc {
					if doc[stem(w)] {
						hits[n+1]++
					}
				}
			}
		}
		sh := shingles(ws)
		matched := 0
		for _, p := range sh {
			if srcs, found := idx.phrases[p]; found {
				matched++
				for _, n := range srcs {
					hits[n]++
				}
			}
		}
		judged++
		wordsOK := content == 0 || known*100 >= content*75
		phrasingOK := content <= 8 || matched*100 >= len(sh)*20
		if wordsOK && phrasingOK {
			ok++
		}
	}
	return judged == 0 || ok*10 >= judged*7, hits
}

// topSources lists the sources that back a meaningful share of the answer, best first.
func topSources(hits map[int]int) []int {
	total := 0
	for _, h := range hits {
		total += h
	}
	var out []int
	best := 0
	for n, h := range hits {
		if h > hits[best] || best == 0 {
			best = n
		}
		if h*10 >= total*2 || h >= 6 {
			out = append(out, n)
		}
	}
	if len(out) == 0 && best > 0 && hits[best] > 0 {
		out = append(out, best) // the best match always counts, however spread the support is
	}
	sort.Slice(out, func(i, j int) bool {
		return hits[out[i]] > hits[out[j]] || (hits[out[i]] == hits[out[j]] && out[i] < out[j])
	})
	if len(out) > 4 {
		out = out[:4]
	}
	return out
}

var numbered = regexp.MustCompile(`^\s*(?:\d+[.)]|[-*•])\s+`)

// stepsFromText turns "1. Do this\n2. Do that" into steps, for models that put a list in text.
// Lines between numbered items (a code block, a note) stay with the step above them.
func stepsFromText(text string) []step {
	var out []step
	inFence := false
	for _, line := range strings.Split(text, "\n") {
		if strings.HasPrefix(strings.TrimSpace(line), "```") {
			inFence = !inFence
		}
		if !inFence && numbered.MatchString(line) && !strings.HasPrefix(strings.TrimSpace(line), "```") {
			item := strings.TrimSpace(numbered.ReplaceAllString(line, ""))
			title, detail, found := strings.Cut(item, ": ")
			if !found || len(title) > 60 {
				title, detail = item, ""
			}
			out = append(out, step{Title: strings.Trim(title, "*"), Detail: detail})
			continue
		}
		if len(out) == 0 {
			continue
		}
		last := &out[len(out)-1]
		if strings.TrimSpace(line) == "" && !inFence {
			if last.Detail != "" {
				last.Detail += "\n"
			}
			continue
		}
		if last.Detail != "" {
			last.Detail += "\n"
		}
		last.Detail += line
	}
	for i := range out {
		out[i].Detail = strings.TrimSpace(out[i].Detail)
	}
	return out
}
