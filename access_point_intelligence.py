"""Conservative same-SSID access-point selection; RF ranks are not speed tests."""
import ctypes as C


def valid_bssid(mac):
    return isinstance(mac, bytes) and len(mac)==6 and mac!=bytes(6) and not mac[0]&1


class BssidList(C.Structure):
    # NDIS_OBJECT_HEADER followed by two ULONG counters and one DOT11_MAC_ADDRESS.
    _fields_=[('type',C.c_uint8),('revision',C.c_uint8),('size',C.c_uint16),
              ('count',C.c_uint32),('total',C.c_uint32),('mac',C.c_uint8*6)]

    @classmethod
    def single(cls, mac):
        if not valid_bssid(mac): raise ValueError('Geçersiz BSSID')
        obj=cls(); obj.type=0x80; obj.revision=1; obj.size=C.sizeof(cls)
        obj.count=obj.total=1; obj.mac[:]=mac
        return obj


def candidates(current, aps, approved, open_names):
    """Only visible, unencrypted APs of the already connected approved SSID."""
    if not current or not current.is_open or current.raw not in approved or current.raw not in open_names or not valid_bssid(current.bssid): return []
    # Reject conflicting privacy indications for the same BSSID.
    blocked={a.bssid for a in aps if a.raw==current.raw and a.privacy}
    found={}
    for a in aps:
        if a.raw!=current.raw or a.privacy or a.bssid in blocked or not valid_bssid(a.bssid) or a.quality<45 or not -100<=a.rssi<=0: continue
        if a.bssid==current.bssid: continue
        if a.bssid not in found or a.rssi>found[a.bssid].rssi: found[a.bssid]=a
    return list(found.values())


def recommendation(current, aps, approved, open_names, rank):
    options=candidates(current,aps,approved,open_names)
    baseline=[a for a in aps if current and a.raw==current.raw and a.bssid==current.bssid and not a.privacy]
    if not baseline or not options: return None
    base=max(baseline,key=rank); best=max(options,key=rank)
    # Require meaningful RF improvement; no predicted internet throughput claim.
    return best if rank(best)>=rank(base)+8 and best.rssi>=base.rssi+5 else None
