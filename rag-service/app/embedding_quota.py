"""One Gemini embedding budget shared by both sync workers and interactive requests."""

import math
import time
from collections import deque
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from threading import Lock

from fastapi import HTTPException


def retry_after(response):
    """Return seconds from Retry-After or Gemini RetryInfo, without logging the body."""
    waits = []
    header = response.headers.get("Retry-After", "")
    try:
        waits.append(float(header))
    except (ValueError, TypeError):
        try:
            waits.append((parsedate_to_datetime(header) - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            pass
    try:
        for detail in response.json()["error"]["details"]:
            if isinstance(detail, dict) and "retryDelay" in detail:
                waits.append(float(str(detail["retryDelay"]).removesuffix("s")))
    except (KeyError, TypeError, ValueError):
        pass
    return max((v for v in waits if math.isfinite(v) and v > 0), default=None)


class EmbeddingBudget:
    def __init__(self, rpm, reserve, *, clock=time.monotonic, sleep=time.sleep):
        if not 0 <= reserve < rpm:
            raise ValueError("Gemini embedding RPM must be positive and exceed the query reserve")
        self.rpm = rpm
        self.background = rpm - reserve
        self.clock = clock
        self.sleep = sleep
        self.lock = Lock()
        self.all_inputs = deque()
        self.sync_inputs = deque()
        self.next_sync = self.resume_at = 0.0

    def acquire(self, count, *, interactive=False):
        # Count all inputs, even for a batched compatibility API request. Never
        # refund a failed attempt: upstream accounting may include it.
        if not 1 <= count <= (self.rpm if interactive else self.background):
            raise ValueError("Embedding batch exceeds request budget")
        while True:
            with self.lock:
                now = self.clock()
                ready = self.resume_at
                windows = [(self.all_inputs, self.rpm)]
                if not interactive:
                    ready = max(ready, self.next_sync)
                    windows.append((self.sync_inputs, self.background))
                for events, limit in windows:
                    while events and events[0] + 60 <= now:
                        events.popleft()
                    excess = len(events) + count - limit
                    if excess > 0:
                        ready = max(ready, events[excess - 1] + 60)
                if ready <= now:
                    self.all_inputs.extend([now] * count)
                    if not interactive:
                        self.sync_inputs.extend([now] * count)
                        self.next_sync = now + 60 * count / self.background
                    return
                # Use existing full-text retrieval during cooldown. Don't hold
                # a user request or a sync worker through a prolonged outage.
                if interactive or ready - now > 65:
                    raise HTTPException(503, "Embedding quota temporarily unavailable")
            self.sleep(ready - now)

    def pause(self, seconds):
        with self.lock:
            self.resume_at = max(self.resume_at, self.clock() + seconds)
