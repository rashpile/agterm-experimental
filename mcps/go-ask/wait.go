package main

import (
	"context"
	"time"
)

// The optional wait of ask and answer (wait_seconds). maxWait bounds a whole call: a voice client
// is known to take a call of about 31 seconds, and nothing longer was tried. answerPoll is how
// often a waiting call checks the request; each check reads the journal and runs agtermctl tree.
// settleTime is how long a result that can turn into another one by itself has to hold, see settled.
const (
	maxWait    = 30 * time.Second
	answerPoll = 500 * time.Millisecond
	settleTime = 3 * time.Second
)

// waitDuration is wait_seconds held within 0 to maxWait.
func waitDuration(seconds int) time.Duration {
	return time.Duration(min(max(seconds, 0), int(maxWait/time.Second))) * time.Second
}

// askDeadline is when the wait of an ask that started at start and sent its text at sent ends.
func askDeadline(start, sent time.Time, wait time.Duration) time.Time {
	end := sent.Add(wait)
	if limit := start.Add(maxWait); end.After(limit) {
		return limit
	}
	return end
}

// settled says whether res ends a wait at now (Unix milliseconds, as sentAt). pending and running
// don't. Two other results can be gone a moment later, so they have to hold for settleTime:
//   - lost right after the send: the running turn stopped while ask was typing, and the message's
//     own prompt record is not in the journal yet;
//   - the result of the turn the message was queued into: Claude may be about to run the message as
//     a turn of its own.
func settled(res requestResult, sentAt, now int64) bool {
	switch {
	case res.State == statePending || res.State == stateRunning:
		return false
	case res.State == stateLost:
		return now-sentAt >= settleTime.Milliseconds()
	case res.HostTurn:
		return now-res.FinishedAt >= settleTime.Milliseconds()
	}
	return true
}

// awaitAnswer checks request id until its result settles or deadline passes, and returns the last
// result; a deadline that is not in the future makes it one check. It holds no lock, so other
// calls go on meanwhile. The error is a failed check's, or the context's when it is cancelled
// during the wait.
func (s *server) awaitAnswer(ctx context.Context, id string, deadline time.Time) (answerOut, error) {
	out, ok, err := s.checkAnswer(ctx, id)
	for err == nil && !ok {
		left := time.Until(deadline)
		if left <= 0 {
			break
		}
		t := time.NewTimer(min(answerPoll, left))
		select {
		case <-ctx.Done():
			t.Stop()
			return answerOut{}, ctx.Err()
		case <-t.C:
		}
		// The deadline bounds the check too, so a hanging agtermctl cannot stretch the wait. A
		// check it cut short read no tree: only a settled result from the journal counts then.
		checkCtx, cancel := context.WithDeadline(ctx, deadline)
		next, nextOK, nextErr := s.checkAnswer(checkCtx, id)
		cut := checkCtx.Err() != nil
		cancel()
		if ctx.Err() != nil {
			return answerOut{}, ctx.Err()
		}
		if cut && nextErr == nil && !nextOK {
			break
		}
		out, ok, err = next, nextOK, nextErr
	}
	return out, err
}
