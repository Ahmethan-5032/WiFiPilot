"""Session-local hysteresis and bounded retry state for automatic Wi-Fi selection."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Retry:
    failures: int
    due: float


class SwitchGuard:
    HOLD = 300
    RECENT = 900
    MAX_ENTRIES = 512
    MAX_BACKOFF = 900

    def __init__(self):
        self.retries = {}
        self.last_switch = None

    def allowed(self, raw, now):
        retry = self.retries.get(raw)
        return retry is None or now >= retry.due

    def failure(self, raw, now):
        previous = self.retries.get(raw)
        count = min(6, previous.failures + 1) if previous and now < previous.due + 1800 else 1
        self.retries[raw] = Retry(count, now + min(self.MAX_BACKOFF, 30 * 2 ** (count - 1)))
        if len(self.retries) > self.MAX_ENTRIES:
            del self.retries[min(self.retries, key=lambda k: self.retries[k].due)]

    def success(self, raw):
        self.retries.pop(raw, None)

    def committed(self, now):
        self.last_switch = now

    def holding(self, now, bad):
        return self.last_switch is not None and now - self.last_switch < self.HOLD and bad < 2

    def margin(self, base, now, bad):
        # A degraded connection can be replaced more easily, but still needs evidence.
        if bad >= 2:
            return max(4, base - 3)
        recent = self.last_switch is not None and now - self.last_switch < self.RECENT
        return base + (4 if recent else 2)
