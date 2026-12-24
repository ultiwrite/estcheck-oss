import http.client
import ipaddress
import socket
import ssl
import urllib.parse

MAX_REDIRECTS = 3
ALLOWED_PORTS = {443}


class UnsafeTargetError(Exception):
    pass


class PinnedResponse:
    def __init__(self, status_code, text, headers, url):
        self.status_code = status_code
        self.text = text
        self.headers = headers
        self.url = url
        self.is_redirect = status_code in (301, 302, 303, 307, 308)


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, ip, sni_host, port, timeout, context):
        super().__init__(ip, port, timeout=timeout, context=context)
        self._sni_host = sni_host

    def connect(self):
        sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self._sni_host)


def is_public_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified)


def validate_host(host: str) -> str:
    if not host or "%" in host or "@" in host or any(ord(c) > 127 for c in host):
        raise UnsafeTargetError(f"unsafe host: {host!r}")
    try:
        host.encode("idna")
    except Exception as e:
        raise UnsafeTargetError(f"non-idna host: {host!r}: {e}")
    return host.lower()


def resolve_public_ips(host: str) -> list:
    host = validate_host(host)
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise UnsafeTargetError(f"cannot resolve {host}: {e}")
    ips = sorted({info[4][0] for info in infos})
    bad = [ip for ip in ips if not is_public_ip(ip)]
    if bad:
        raise UnsafeTargetError(f"{host} resolves to non-public address(es): {bad}")
    if not ips:
        raise UnsafeTargetError(f"{host} resolved to no addresses")
    return ips


def _pinned_request(url: str, headers: dict, timeout: float) -> PinnedResponse:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise UnsafeTargetError(f"non-https scheme refused: {url}")
    if parsed.username or parsed.password:
        raise UnsafeTargetError(f"userinfo in URL refused: {url}")
    host = validate_host(parsed.hostname or "")
    port = parsed.port or 443
    if port not in ALLOWED_PORTS:
        raise UnsafeTargetError(f"nonstandard port refused: {port}")
    ips = resolve_public_ips(host)
    ip = ips[0]
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    ctx = ssl.create_default_context()
    conn = PinnedHTTPSConnection(ip, host, port, timeout, ctx)
    try:
        conn.request("GET", path, headers={"Host": host, "Accept": "*/*", **headers})
        resp = conn.getresponse()
        body = resp.read()
        text = body.decode("utf-8", errors="replace")
        return PinnedResponse(resp.status, text, dict(resp.getheaders()), url)
    finally:
        conn.close()


def safe_get(url: str, headers=None, timeout=20) -> PinnedResponse:
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        resp = _pinned_request(current, headers or {}, timeout)
        if resp.is_redirect:
            location = resp.headers.get("Location") or resp.headers.get("location")
            if not location:
                return resp
            current = urllib.parse.urljoin(current, location)
            continue
        return resp
    raise UnsafeTargetError(f"redirect limit exceeded for {url}")
