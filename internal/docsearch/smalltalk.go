// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"regexp"
	"strings"
)

// Greetings, thanks and "what can you do" never need the docs, so they are answered
// without retrieval or a model call. Ported from the Python pipeline's smalltalk check.
var smalltalkPattern = regexp.MustCompile(`(?i)^(?:` +
	`hi|hello|hey|hii+|heyy+|hola|namaste|` +
	`good (?:morning|afternoon|evening)|` +
	`thanks|thank you|thx|ty|` +
	`bye|goodbye|see you|` +
	`help|who are you|what are you|` +
	`what can you (?:do|help(?: me)? with)|` +
	`how can you help(?: me)?` +
	`)(?: (?:forke|bot|assistant))?$`)

var smalltalkPunctuation = regexp.MustCompile("[!?.,:;\"'`~]+")

func isSmalltalk(query string) bool {
	normalized := strings.Join(strings.Fields(smalltalkPunctuation.ReplaceAllString(query, " ")), " ")
	return normalized != "" && smalltalkPattern.MatchString(normalized)
}

func smalltalkReply(query string) modelAnswer {
	lower := strings.ToLower(query)
	answer := "Hi! I answer questions about Forke and Forke Mail from the published docs, and link the pages I used. Ask me how to do something, what a limit is, or how a feature works."
	switch {
	case strings.Contains(lower, "thank") || lower == "ty" || lower == "thx":
		answer = "Happy to help. Ask me anything else about Forke or Forke Mail."
	case strings.HasPrefix(lower, "bye") || strings.HasPrefix(lower, "goodbye") || strings.HasPrefix(lower, "see you"):
		answer = "Bye! The docs are here whenever you need them."
	}
	return modelAnswer{Answer: answer, FollowUps: []string{
		"How do I send my first email with Forke Mail?",
		"How do I claim a task on Forke?",
		"How do I connect my AI app to Forke Mail?",
	}}
}
