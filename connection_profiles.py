"""Connection profiles: fixed safety bounds, user-editable scoring weights."""
from dataclasses import dataclass

METRICS = ('İndirme', 'Sinyal', 'HTTPS gecikmesi', 'HTTPS sapması', 'HTTPS başarısı')
DEFAULT_WEIGHTS = (45, 15, 15, 10, 15)
CUSTOM = 'Özel'

@dataclass(frozen=True)
class Policy:
    scan: int
    compare: int
    health: int
    margin: int
    limit: int
    idle_mbps: float
    candidates: int = 3

# Existing modes retain their policies. New presets never relax approval checks.
POLICIES = {
    'Dengeli': Policy(60, 900, 60, 8, 240, .5),
    'Performans': Policy(30, 600, 30, 6, 480, 1.0, 4),
    'Kararlılık': Policy(90, 1800, 45, 12, 120, .25),
    'Yazılım': Policy(60, 1200, 45, 12, 168, .25),
    'Oyun': Policy(90, 1800, 45, 15, 120, .1, 2),
    'Video': Policy(60, 1200, 60, 12, 192, .25),
    'Düşük veri': Policy(120, 3600, 120, 15, 48, .1, 2),
    CUSTOM: Policy(60, 900, 60, 12, 120, .25),
}
WEIGHTS = {
    'Dengeli': DEFAULT_WEIGHTS,
    'Performans': (65,10,10,5,10),
    'Kararlılık': (15,10,25,25,25),
    'Yazılım': (25,10,25,15,25),
    'Oyun': (10,10,30,25,25),
    'Video': (40,15,10,10,25),
    'Düşük veri': (15,20,15,15,35),
}
MODES = tuple(POLICIES)

def validate_weights(values):
    if not isinstance(values,(tuple,list)) or len(values)!=5 or any(type(x) is not int or not 0<=x<=100 for x in values) or sum(values)!=100:
        raise ValueError('Beş tam sayı ağırlığı 0–100 arasında olmalı ve toplamı 100 olmalı.')
    return tuple(values)

def weights_for(mode, custom=DEFAULT_WEIGHTS):
    return validate_weights(custom) if mode==CUSTOM else WEIGHTS.get(mode,DEFAULT_WEIGHTS)

def score_mode(mode, custom=DEFAULT_WEIGHTS):
    return weights_for(mode,custom) if mode==CUSTOM else mode
