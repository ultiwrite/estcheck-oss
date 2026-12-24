import ipaddress
import os


def trusted_proxy_networks() -> list:
    raw = os.environ.get("ESTCHECK_TRUSTED_PROXIES", "").strip()
    if not raw:
        return []
    nets = []
    for part in raw.split(","):
        part = part.strip()
        if part:
            nets.append(ipaddress.ip_network(part, strict=False))
    return nets


def _is_trusted(ip: str, nets) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in n for n in nets)


def resolve_client_ip(peer_ip: str, x_forwarded_for: str | None, nets=None) -> str:
    nets = nets if nets is not None else trusted_proxy_networks()
    if not _is_trusted(peer_ip, nets):
        return peer_ip
    if not x_forwarded_for:
        return peer_ip
    hops = [h.strip() for h in x_forwarded_for.split(",") if h.strip()]
    for hop in reversed(hops):
        if _is_trusted(hop, nets):
            continue
        try:
            ipaddress.ip_address(hop)
        except ValueError:
            return peer_ip
        return hop
    return peer_ip
