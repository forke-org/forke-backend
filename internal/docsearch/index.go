// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"sync/atomic"
)

const maxCorpusBytes = 8 << 20

type embeddingProvider interface {
	Embed(context.Context, string) ([]float32, error)
}

type snapshot struct {
	Model  string  `json:"model"`
	ETag   string  `json:"etag"`
	Chunks []Chunk `json:"chunks"`
}

type Index struct {
	corpus, path, model string
	client              *http.Client
	provider            embeddingProvider
	current             atomic.Pointer[snapshot]
}

func NewIndex(corpus, path, model string, client *http.Client, provider embeddingProvider) (*Index, error) {
	index := &Index{corpus: corpus, path: path, model: model, client: client, provider: provider}
	data, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return index, nil
	}
	if err != nil {
		return nil, err
	}
	var saved snapshot
	if err := json.Unmarshal(data, &saved); err != nil {
		return nil, err
	}
	if saved.Model == model && len(saved.Chunks) > 0 {
		index.current.Store(&saved)
	}
	return index, nil
}

func (i *Index) Ready() bool { return i.current.Load() != nil }

// Refresh is called by a single scheduler. Publish the ETag and vectors together
// only after every embedding and the atomic disk replacement succeed.
func (i *Index) Refresh(ctx context.Context) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, i.corpus, nil)
	if err != nil {
		return err
	}
	last := i.current.Load()
	if last != nil && last.ETag != "" {
		req.Header.Set("If-None-Match", last.ETag)
	}
	req.Header.Set("Accept", "text/plain")
	req.Header.Set("User-Agent", "ForkeSearch/1.0")
	res, err := i.client.Do(req)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	if res.StatusCode == http.StatusNotModified && last != nil {
		return nil
	}
	if res.StatusCode != http.StatusOK || !strings.HasPrefix(res.Header.Get("Content-Type"), "text/plain") {
		return fmt.Errorf("invalid corpus response: HTTP %d", res.StatusCode)
	}
	data, err := io.ReadAll(io.LimitReader(res.Body, maxCorpusBytes+1))
	if err != nil {
		return err
	}
	if len(data) > maxCorpusBytes {
		return fmt.Errorf("corpus exceeds size limit")
	}
	chunks, err := ParseCorpus(string(data))
	if err != nil {
		return err
	}
	cache := map[string][]float32{}
	if last != nil {
		if len(chunks)*2 < len(last.Chunks) {
			return fmt.Errorf("corpus unexpectedly lost over half its chunks")
		}
		for _, c := range last.Chunks {
			cache[c.ID] = c.Vector
		}
	}
	for n, c := range chunks {
		vec := cache[c.ID]
		if len(vec) == 0 {
			vec, err = i.provider.Embed(ctx, c.Title+"\n"+c.Text)
			if err != nil {
				return fmt.Errorf("embed %s: %w", c.URL, err)
			}
			cache[c.ID] = vec
		}
		chunks[n].Vector = vec
	}
	next := &snapshot{Model: i.model, ETag: res.Header.Get("ETag"), Chunks: chunks}
	if err := save(i.path, next); err != nil {
		return err
	}
	i.current.Store(next)
	return nil
}

func save(path string, data *snapshot) error {
	dir := filepath.Dir(path)
	if err := os.MkdirAll(dir, 0700); err != nil {
		return err
	}
	file, err := os.CreateTemp(dir, ".forke-index-*")
	if err != nil {
		return err
	}
	defer os.Remove(file.Name())
	defer file.Close()
	if err := json.NewEncoder(file).Encode(data); err != nil {
		return err
	}
	if err := file.Sync(); err != nil {
		return err
	}
	if err := file.Close(); err != nil {
		return err
	}
	return os.Rename(file.Name(), path)
}

var wordPattern = regexp.MustCompile(`[\pL\pN_]{2,}`)

func terms(text string) map[string]int {
	out := map[string]int{}
	for _, token := range wordPattern.FindAllString(strings.ToLower(text), -1) {
		out[token]++
	}
	return out
}

func dot(a, b []float32) float64 {
	if len(a) != len(b) {
		return 0
	}
	var value float64
	for j, x := range a {
		value += float64(x * b[j])
	}
	return value
}

func (i *Index) Find(ctx context.Context, query string, limit int) ([]Chunk, error) {
	s := i.current.Load()
	if s == nil {
		return nil, fmt.Errorf("index is warming up")
	}
	vector, err := i.provider.Embed(ctx, query)
	if err != nil {
		return nil, err
	}
	queryTerms := terms(query)
	type score struct {
		at             int
		dense, lexical float64
	}
	scores := make([]score, len(s.Chunks))
	documentFrequency := map[string]int{}
	tokens := make([]map[string]int, len(s.Chunks))
	for n, c := range s.Chunks {
		tokens[n] = terms(c.Title + " " + c.Text)
		for term := range queryTerms {
			if tokens[n][term] > 0 {
				documentFrequency[term]++
			}
		}
	}
	for n, c := range s.Chunks {
		var lexical float64
		for term := range queryTerms {
			frequency := float64(tokens[n][term])
			lexical += math.Log(1+float64(len(s.Chunks))/float64(1+documentFrequency[term])) * frequency / (frequency + 1.2)
		}
		scores[n] = score{n, dot(vector, c.Vector), lexical}
	}
	rank := map[int]float64{}
	slices.SortStableFunc(scores, func(a, b score) int { return compare(b.dense, a.dense) })
	for n, s := range scores {
		rank[s.at] += 1 / float64(60+n+1)
	}
	slices.SortStableFunc(scores, func(a, b score) int { return compare(b.lexical, a.lexical) })
	for n, s := range scores {
		if s.lexical > 0 {
			rank[s.at] += 1 / float64(60+n+1)
		}
	}
	slices.SortStableFunc(scores, func(a, b score) int { return compare(rank[b.at], rank[a.at]) })
	results := make([]Chunk, 0, limit)
	seen := map[string]int{}
	for _, sco := range scores {
		chunk := s.Chunks[sco.at]
		if seen[chunk.URL] >= 2 {
			continue
		}
		seen[chunk.URL]++
		results = append(results, chunk)
		if len(results) == limit {
			break
		}
	}
	return results, nil
}

func compare(a, b float64) int {
	if a < b {
		return -1
	}
	if a > b {
		return 1
	}
	return 0
}

// pageChunks returns a page's chunks in reading order.
func (i *Index) pageChunks(url string) []Chunk {
	s := i.current.Load()
	if s == nil {
		return nil
	}
	var out []Chunk
	for _, c := range s.Chunks {
		if c.URL == url {
			out = append(out, c)
		}
	}
	return out
}

type pageRef struct{ Title, URL string }

// pages lists every page whose URL starts with prefix (all pages for an empty prefix).
func (i *Index) pages(prefix string) []pageRef {
	s := i.current.Load()
	if s == nil {
		return nil
	}
	seen := map[string]bool{}
	var out []pageRef
	for _, c := range s.Chunks {
		if seen[c.URL] || (prefix != "" && !strings.HasPrefix(c.URL, prefix)) {
			continue
		}
		seen[c.URL] = true
		out = append(out, pageRef{c.Title, c.URL})
	}
	if len(out) > 120 {
		out = out[:120]
	}
	return out
}

// pageText rebuilds a page from its overlapping chunks, in order, so code fences can be read from the top.
func (i *Index) pageText(url string) string {
	chunks := i.pageChunks(url)
	if len(chunks) == 0 {
		return ""
	}
	text := chunks[0].Text
	for _, c := range chunks[1:] {
		// chunks overlap by a few hundred characters; find where this one's start sits in the text so far
		probe := c.Text
		if len(probe) > 80 {
			probe = probe[:80]
		}
		tail := text
		if len(tail) > 1200 {
			tail = tail[len(tail)-1200:]
		}
		if at := strings.Index(tail, probe); at >= 0 {
			text = text[:len(text)-len(tail)+at] + c.Text
		} else {
			text += "\n" + c.Text
		}
	}
	return text
}

type codeSample struct{ Lang, Code, File string }

// codeBlocks returns a page's fenced code blocks in order, reading fences from the top so an opening
// fence is never paired with the wrong closing one.
func codeBlocks(text string) []codeSample {
	var out []codeSample
	var cur []string
	lang, in := "", false
	for _, line := range strings.Split(text, "\n") {
		t := strings.TrimSpace(line)
		if strings.HasPrefix(t, "```") {
			if !in {
				in, lang, cur = true, strings.TrimSpace(strings.TrimPrefix(t, "```")), nil
				continue
			}
			in = false
			code := strings.TrimSpace(strings.Join(cur, "\n"))
			if code != "" {
				// a fence can name a file after the language ("```bash .env"); keep just the language
				name, file, _ := strings.Cut(strings.TrimSpace(lang), " ")
				out = append(out, codeSample{Lang: name, Code: code, File: strings.TrimSpace(file)})
			}
			continue
		}
		if in {
			cur = append(cur, line)
		}
	}
	return out
}
