"""Read-only inventory and isolated, user-requested measurements of connected WLANs."""
from dataclasses import dataclass
import ipaddress

@dataclass(frozen=True)
class Adapter:
    guid: str
    description: str
    state: int

@dataclass(frozen=True)
class AdapterRow:
    adapter: Adapter
    primary: bool
    current: object = None
    result: object = None
    status: str = ''


def ordered_adapters(devices, primary):
    return sorted(devices, key=lambda d: (d.guid != primary, d.description.casefold(), d.guid))


def eligible_connection(current, approved):
    return bool(current and current.is_open and current.raw in approved and current.bssid)


def identity(current):
    return (current.raw, current.bssid, current.is_open) if current else None


def unique_ipv4(ip, guid, rows):
    """Reject ambiguous source addresses, including duplicate addresses on non-WLAN interfaces."""
    try:
        addr=ipaddress.IPv4Address(ip)
        if addr.is_link_local or addr.is_unspecified or addr.is_loopback: return False
        matches=[g.casefold() for g, a in rows if a==str(addr)]
        return matches == [guid.casefold()]
    except (TypeError, ValueError, AttributeError): return False


class GuardedAdapter:
    """Only the read/measure API is exposed; never connect or change routes."""
    def __init__(self, wlan, primary, original, expected, ip, guard):
        self._wlan=wlan; self._primary=primary; self._original=identity(original)
        self._expected=identity(expected); self._ip=ip; self._guard=guard

    def current(self):
        if identity(self._primary.current())!=self._original or not self._guard(): return None
        c=self._wlan.current()
        return c if identity(c)==self._expected else None

    def ipv4(self):
        return self._ip if self.current() is not None else None
