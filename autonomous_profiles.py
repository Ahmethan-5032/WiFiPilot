"""Session-only, debounced profile selection. Never changes a network itself."""
from application_intelligence import match_rules, recommend
from connection_profiles import MODES

INTERVAL = 15
DWELL = 30
COOLDOWN = 120
MAX_GAP = 45

class ProfileEngine:
    def __init__(self, baseline='Dengeli'):
        self.enabled = False
        self.baseline = baseline
        self.last_change = None
        self.reset()

    def reset(self):
        self.candidate = None
        self.first = self.last = None
        self.count = 0

    def configure(self, enabled, baseline):
        if baseline not in MODES: raise ValueError('Geçersiz profil')
        self.enabled = bool(enabled)
        self.baseline = baseline
        self.last_change = None
        self.reset()

    def observe(self, names, rules, current, now):
        if not self.enabled or names is None:
            self.reset(); return None
        matches = match_rules(names, rules)
        target = recommend(matches) if matches else self.baseline
        if target is None or target == current:
            self.reset(); return None
        if self.candidate != target or self.last is None or now < self.last or now-self.last > MAX_GAP:
            self.reset(); self.candidate = target; self.first = now
        if self.last is None or now-self.last >= INTERVAL:
            self.count += 1; self.last = now
        if self.count < 3 or now-self.first < DWELL: return None
        if self.last_change is not None and now-self.last_change < COOLDOWN: return None
        return target

    def committed(self, now):
        self.last_change = now
        self.reset()

    def confirmed(self, names, rules, target):
        if not self.enabled or names is None: return False
        matches = match_rules(names, rules)
        return (recommend(matches) if matches else self.baseline) == target
