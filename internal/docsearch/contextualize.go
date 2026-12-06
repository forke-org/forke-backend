// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"regexp"
	"strings"
)

// Follow-ups like "how much is it?" or "and for Business?" carry no topic of their own, so
// retrieval adds the recent conversation to them. Self-contained questions are searched as
// they are, so an old topic never drags the results off course. Ported from the Python
// pipeline's query contextualizer.
var (
	referencePattern = regexp.MustCompile(`(?i)\b(?:it|that|this|they|them|those|these|its|their|there)\b`)
	followUpPattern  = regexp.MustCompile(`(?i)^(?:and|also|or|what about|how about|what if|how much|does|do|is|are|can)\b`)
)

func contextualize(query string, history []turn) string {
	if len(history) == 0 {
		return query
	}
	short := len(strings.Fields(query)) <= 8
	if !referencePattern.MatchString(query) && !(short && followUpPattern.MatchString(strings.TrimSpace(query))) {
		return query
	}
	var context []string
	for _, t := range history[max(0, len(history)-4):] {
		if content := strings.TrimSpace(t.Content); content != "" {
			context = append(context, firstRunes(content, 400))
		}
	}
	if len(context) == 0 {
		return query
	}
	return query + "\nConversation context: " + strings.Join(context, " ")
}

func firstRunes(s string, n int) string {
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[:n])
}
