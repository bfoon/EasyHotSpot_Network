"""Speed limits by site: one token bucket per device and rule, shared by all of that device's connections
(ten YouTube connections from one phone share one limit, they don't get ten)."""
import asyncio
import time


class Bucket:
    def __init__(self, kbps):
        self.rate = max(1000, int(kbps) * 1000 // 8)          # bytes per second
        self.burst = max(16384, self.rate // 4)                # a quarter second of traffic at once
        self.tokens = self.burst
        self.at = time.monotonic()
        self.used = time.monotonic()

    def set(self, kbps):
        rate = max(1000, int(kbps) * 1000 // 8)
        if rate != self.rate:
            self.rate, self.burst = rate, max(16384, rate // 4)

    async def take(self, n):
        """Spend n bytes.  The bucket may go into debt (a 64 KiB read is never split): the next caller waits it
        off, so over any few seconds the speed is exactly the limit."""
        self.used = time.monotonic()
        while True:
            now = time.monotonic()
            self.tokens = min(self.burst, self.tokens + (now - self.at) * self.rate)
            self.at = now
            if self.tokens > 0:
                self.tokens -= n
                return
            await asyncio.sleep(min(1.0, -self.tokens / self.rate + 0.001))


class Limiter:
    def __init__(self):
        self.buckets = {}

    def bucket(self, client, rule_id, kbps):
        key = (client, rule_id)
        b = self.buckets.get(key)
        if b is None:
            b = self.buckets[key] = Bucket(kbps)
        else:
            b.set(kbps)
        return b

    def tidy(self, idle=300):
        cut = time.monotonic() - idle
        for k in [k for k, b in self.buckets.items() if b.used < cut]:
            del self.buckets[k]
