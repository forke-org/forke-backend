// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"crypto/sha256"
	"fmt"
	"net/url"
	"regexp"
	"slices"
	"strings"
)

var sectionBoundary = regexp.MustCompile("(?m)^---\\n\\n## (?:[0-9]+\\. |Public product pages and policies)")

var boundary = regexp.MustCompile("(?m)^(?:### ([^\\n]+)\\n- URL: (https://[^\\s]+)|Source: (https://[^\\s]+)\\nType: ([^\\n]+))")

type Chunk struct {
	ID     string    `json:"id"`
	Title  string    `json:"title"`
	URL    string    `json:"url"`
	Text   string    `json:"text"`
	Vector []float32 `json:"vector"`
}

func officialURL(raw string) bool {
	u, err := url.Parse(raw)
	return err == nil && u.Scheme == "https" && u.User == nil && slices.Contains(
		[]string{"www.forke.space", "forke.space", "mail.forke.space", "status.forke.space"}, u.Host)
}

func ParseCorpus(text string) ([]Chunk, error) {
	text = strings.ReplaceAll(text, "\r\n", "\n")
	matches := boundary.FindAllStringSubmatchIndex(text, -1)
	var chunks []Chunk
	seen := map[string]bool{}
	for i, m := range matches {
		title, source := "", ""
		if m[2] >= 0 {
			title, source = text[m[2]:m[3]], text[m[4]:m[5]]
		} else {
			source, title = text[m[6]:m[7]], text[m[8]:m[9]]
		}
		if !officialURL(source) || seen[source] {
			continue
		}
		seen[source] = true
		end := len(text)
		if i+1 < len(matches) {
			end = matches[i+1][0]
		}
		body := text[m[1]:end]
		if match := sectionBoundary.FindStringIndex(body); match != nil {
			body = body[:match[0]]
		}
		if at := strings.Index(body, "\nSource: "+source); at >= 0 {
			body = body[:at]
		}
		body = strings.TrimSpace(body)
		if title == "public page" {
			if line, _, _ := strings.Cut(body, "\n"); strings.HasPrefix(line, "# ") {
				title = strings.TrimPrefix(line, "# ")
			}
		}
		rs := []rune(body)
		for start := 0; start < len(rs); {
			stop := min(start+2400, len(rs))
			if stop < len(rs) {
				for split := stop; split > start+1600; split-- {
					if rs[split-1] == '\n' {
						stop = split
						break
					}
				}
			}
			block := strings.TrimSpace(string(rs[start:stop]))
			if block != "" {
				chunks = append(chunks, Chunk{
					ID:    fmt.Sprintf("%x", sha256.Sum256([]byte(source+"\n"+title+"\n"+block))),
					Title: title, URL: source, Text: block,
				})
			}
			if stop == len(rs) {
				break
			}
			start = stop - 240
		}
	}
	if len(chunks) == 0 {
		return nil, fmt.Errorf("no public documents in corpus")
	}
	return chunks, nil
}
