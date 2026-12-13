"""Read-only IPv4 health inspection and explicitly requested DNS-cache flush."""
from dataclasses import dataclass
import ipaddress
import json
import uuid

@dataclass(frozen=True)
class Config:
    dhcp: str
    addresses: tuple
    gateways: tuple
    dns: tuple
    adapter_status: str


def config_command(guid):
    guid=str(uuid.UUID(guid))
    script = ("$ErrorActionPreference='Stop'; $a=Get-NetAdapter -IncludeHidden | Where-Object { "
        "[guid]$_.InterfaceGuid -eq [guid]'"+guid+"' }; if(@($a).Count -ne 1){throw 'Adapter not found'}; "
        "$i=Get-NetIPInterface -InterfaceIndex $a.ifIndex -AddressFamily IPv4; "
        "$ips=@(Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
        "Where-Object {$_.AddressState -eq 'Preferred'} | Select-Object -ExpandProperty IPAddress); "
        "$gw=@(Get-NetRoute -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty NextHop -Unique); "
        "$dns=@((Get-DnsClientServerAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4).ServerAddresses); "
        "[pscustomobject]@{dhcp=$i.Dhcp.ToString();addresses=$ips;gateways=$gw;dns=$dns;adapter_status=$a.Status.ToString()} | ConvertTo-Json -Compress")
    return ['powershell.exe','-NoProfile','-NonInteractive','-Command',script]


def parse_config(raw):
    d=json.loads(raw)
    if not isinstance(d,dict): raise ValueError('Geçersiz yapılandırma')
    def ips(key):
        vals=d[key]
        if not isinstance(vals,list) or len(vals)>64: raise ValueError('Geçersiz IPv4 listesi')
        return tuple(sorted(set(str(ipaddress.IPv4Address(v)) for v in vals)))
    if d['dhcp'] not in ('Enabled','Disabled'): raise ValueError('DHCP durumu belirsiz')
    if not isinstance(d['adapter_status'],str) or len(d['adapter_status'])>80: raise ValueError('Adaptör durumu geçersiz')
    return Config(d['dhcp'],ips('addresses'),ips('gateways'),ips('dns'),d['adapter_status'])


def read_config(guid,run):
    r=run(config_command(guid),15)
    if r.returncode: raise RuntimeError('Windows IPv4 yapılandırması okunamadı.')
    return parse_config(r.stdout)


def usable(ip):
    a=ipaddress.IPv4Address(ip)
    return not (a.is_link_local or a.is_unspecified or a.is_loopback or a.is_multicast or a==ipaddress.IPv4Address('255.255.255.255'))


def report(config, connected, active=None, gateway=None, https=None, http=None):
    """None means untested/unknown, never a failed probe."""
    lines=['WiFiPilot | IPv4 ağ sağlık raporu',f'Adaptör: {config.adapter_status}',
        'Wi-Fi: '+('Bağlı' if connected else 'Bağlı değil'),
        'DHCP: '+('Açık' if config.dhcp=='Enabled' else 'Kapalı (statik yapılandırma olabilir)'),
        'IPv4: '+(', '.join(config.addresses) or 'Yok'),
        'Varsayılan IPv4 ağ geçitleri: '+(', '.join(config.gateways) or 'Yok'),
        'Yapılandırılmış IPv4 DNS: '+(', '.join(config.dns) or 'Yok')]
    findings=[]
    if not connected: findings.append('Wi-Fi bağlantısı yok; izinli ağa Windows üzerinden bağlan.')
    elif not any(usable(a) for a in config.addresses):
        findings.append('Kullanılabilir IPv4 yok; DHCP veya statik IP ayarlarını kontrol et.')
    if connected and not any(usable(a) for a in config.gateways): findings.append('IPv4 varsayılan ağ geçidi yok; IPv6 erişimi ayrıca mümkün olabilir.')
    if connected and not any(usable(a) for a in config.dns): findings.append('IPv4 DNS listesi boş; IPv6 DNS veya başka çözümleyici olabilir.')
    if gateway is not None:
        target,echo=gateway
        lines.append(f'Ağ geçidi ICMP ({target}): '+(f'{echo.rtt:.0f} ms' if echo.success else f'Yanıt doğrulanamadı (kod {echo.status}); ICMP engellenebilir.'))
    else: lines.append('Ağ geçidi ICMP: Ölçülmedi')
    if active is not None:
        lines.append('Aktif test: '+active)
    if https is not None and https.success:
        lines.append(f'HTTPS 204 doğrulandı; sistem DNS süresi {https.dns_ms:.1f} ms (önbellek etkileyebilir).')
    elif active=='Tamamlandı':
        from network_diagnostics import portal_state
        findings.append(portal_state(False,http))
        findings.append('HTTPS başarısızlığı tek başına DNS arızası kanıtı değildir.')
    if not findings: findings.append('Yapılandırmada belirgin IPv4 sorunu saptanmadı; tüm servislerin çalıştığı anlamına gelmez.')
    return '\n'.join(lines+['','Bulgular:']+['- '+x for x in findings]+['','Sadece IPv4 yapılandırması incelenir; ağ ayarları değiştirilmez.'])


def flush_dns(run, authorized=False):
    if authorized is not True: raise PermissionError('Açık kullanıcı onayı gerekli.')
    r=run(['ipconfig.exe','/flushdns'],12)
    return r.returncode==0
