// Copyright (c) 2026 Forke Inc. (https://www.forke.space/)
package docsearch

import (
	"errors"
	"slices"
	"sync"
	"time"

	"github.com/aws/aws-sdk-go-v2/service/bedrockruntime/types"
)

// modelPool tries chat models in order and benches one that fails: briefly when it is
// throttled, for an hour when this account cannot use it. Healthy models go first, then
// benched ones in the order they recover, so a request still has a chance when all are
// benched. Ported from the Python pipeline's Groq key cooldowns.
type modelPool struct {
	models       []string
	throttled    time.Duration
	unauthorized time.Duration
	now          func() time.Time

	mu    sync.Mutex
	until map[string]time.Time
}

func newModelPool(models []string) *modelPool {
	return &modelPool{models: models, throttled: time.Minute, unauthorized: time.Hour, now: time.Now, until: map[string]time.Time{}}
}

func (p *modelPool) order() []string {
	p.mu.Lock()
	defer p.mu.Unlock()
	now := p.now()
	var healthy, benched []string
	for _, m := range p.models {
		if p.until[m].After(now) {
			benched = append(benched, m)
		} else {
			healthy = append(healthy, m)
		}
	}
	slices.SortStableFunc(benched, func(a, b string) int { return p.until[a].Compare(p.until[b]) })
	return append(healthy, benched...)
}

func (p *modelPool) succeeded(model string) {
	p.mu.Lock()
	delete(p.until, model)
	p.mu.Unlock()
}

// failed benches the model when the error says retrying it soon is pointless.
func (p *modelPool) failed(model string, err error) {
	var bench time.Duration
	var throttled *types.ThrottlingException
	var quota *types.ServiceQuotaExceededException
	var notReady *types.ModelNotReadyException
	var denied *types.AccessDeniedException
	var missing *types.ResourceNotFoundException
	var unavailable *types.ServiceUnavailableException
	switch {
	case errors.As(err, &throttled), errors.As(err, &quota), errors.As(err, &notReady), errors.As(err, &unavailable):
		bench = p.throttled
	case errors.As(err, &denied), errors.As(err, &missing):
		bench = p.unauthorized
	}
	if bench > 0 {
		p.mu.Lock()
		if until := p.now().Add(bench); until.After(p.until[model]) {
			p.until[model] = until
		}
		p.mu.Unlock()
	}
}
