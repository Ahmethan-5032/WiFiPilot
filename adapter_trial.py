"""Opt-in, one-shot secondary WLAN discovery; no route or primary WLAN writes."""
from dataclasses import replace
import math
from speed_intelligence import common_speeds
from multi_adapter import identity

DISCONNECTED = 4


def pick_candidate(networks, approved, original, allowed, minimum=45):
    """Select only a currently visible approved open SSID from WLAN.scan."""
    candidates = [n for n in networks if n.raw in approved and n.raw != original.raw
                  and not n.connected and minimum <= n.signal <= 100 and allowed(n.raw)]
    return min(candidates, key=lambda n: (-n.signal, n.raw), default=None)


def comparison(base, alternate, score, margin):
    if (base is None or alternate is None or base.score is None or alternate.score is None
            or base.failure >= .5 or alternate.failure >= .5):
        return None
    shared = common_speeds(base.server_samples, alternate.server_samples)
    if shared is None or not all(math.isfinite(v) and v > 0 for v in shared):
        return None
    a, b = (score(replace(r, mbps=v)) for r, v in zip((base, alternate), shared))
    if a is None or b is None: return None
    return round(b-a, 1), b-a >= margin


class TrialToken:
    """Check cancellation and primary association throughout the secondary request."""
    def __init__(self, stop, cancel, primary, original, pending):
        self.stop, self.cancel, self.primary = stop, cancel, primary
        self.original, self.pending = identity(original), pending

    def is_set(self):
        return (self.stop.is_set() or self.cancel.is_set() or self.pending()
                or identity(self.primary.current()) != self.original)

    def wait(self, seconds):
        if self.is_set(): return True
        return self.cancel.wait(seconds) or self.is_set()
