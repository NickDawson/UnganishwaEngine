"""Approximate visitor country without persisting or sending IPs to third parties."""
from functools import lru_cache
from pathlib import Path
import ipaddress
import os
import re


def trusted_peer(address):
    try:
        peer = ipaddress.ip_address(address)
        networks = [ipaddress.ip_network(value.strip()) for value in
                    os.environ.get('GEO_TRUSTED_PROXY_CIDRS', '').split(',') if value.strip()]
        return any(peer in network for network in networks)
    except ValueError:
        return False


@lru_cache(maxsize=1)
def bundled_database():
    import geoip2fast
    path = Path(geoip2fast.__file__).with_name('geoip2fast-ipv6.dat.gz')
    return geoip2fast.GeoIP2Fast(geoip2fast_data_file=str(path))


def visitor_country(request, *, bundled=False):
    peer = request.remote_addr or ''
    if trusted_peer(peer):
        if os.environ.get('GEO_COUNTRY_HEADER') == 'CF-IPCountry':
            code = request.headers.get('CF-IPCountry', '').upper()
            if re.fullmatch('[A-Z]{2}', code) and code not in ('XX', 'T1'):
                return code
        # Only follow a forwarding chain through explicitly trusted proxies.
        chain = [part.strip() for part in request.headers.get('X-Forwarded-For', '').split(',') if part.strip()]
        while chain and trusted_peer(peer):
            peer = chain.pop()
    path = os.environ.get('GEOIP_DATABASE_PATH', '').strip()
    try:
        if not ipaddress.ip_address(peer).is_global:
            return 'Unknown'
        if not path:
            if not bundled:
                return 'Unknown'
            code = bundled_database().lookup(peer).country_code
            return code if re.fullmatch('[A-Z]{2}', code) else 'Unknown'
        import geoip2.database
        import geoip2.errors
        with geoip2.database.Reader(path) as reader:
            return reader.country(peer).country.iso_code or 'Unknown'
    except (ImportError, OSError, ValueError):
        return 'Unknown'
    except Exception:
        # Missing/corrupt records must never stop a page request.
        return 'Unknown'
