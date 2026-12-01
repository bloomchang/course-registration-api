"""Thread-safe sliding-window audit limit, shared across student URLs."""

import math
import time
from collections import deque
from threading import Lock

from fastapi import HTTPException, Request

from security import Credentials, token_identity


class SlidingWindowLimiter:
    def __init__(self, limit=10, window=60, clock=time.monotonic):
        self.limit = limit
        self.window = window
        self.clock = clock
        self.requests = {}
        self.lock = Lock()

    def check(self, key):
        with self.lock:
            now = self.clock()
            # Also prune inactive callers, keeping memory bounded by active callers.
            for caller in list(self.requests):
                timestamps = self.requests[caller]
                while timestamps and timestamps[0] <= now - self.window:
                    timestamps.popleft()
                if not timestamps:
                    del self.requests[caller]
            timestamps = self.requests.setdefault(key, deque())
            if len(timestamps) >= self.limit:
                retry = max(1, math.ceil(timestamps[0] + self.window - now))
                raise HTTPException(
                    429,
                    "Audit rate limit exceeded",
                    headers={"Retry-After": str(retry)},
                )
            timestamps.append(now)


def limit_audit(request: Request, credentials: Credentials):
    if credentials is not None:
        key = ("subject", token_identity(request, credentials)["sub"])
    else:
        key = ("ip", request.client.host if request.client else "unknown")
    request.app.state.audit_limiter.check(key)
