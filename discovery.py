"""Finding a BUSY Bar on the local network.

Every bar answers ``GET /api/version`` without a password, even with HTTP API
access turned off, so a sweep finds bars that still need to be set up.
Adapted from FiestaBoard's Divoom Pixoo output plugin.
"""

from __future__ import annotations

import ipaddress
import os
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import Any

from src.plugins import OutputHttp

PORT = 80
#: The bar's fixed address on its own USB network.
USB_ADDRESS = "10.0.4.20"
PER_HOST_S = 0.8
TOTAL_S = 10.0
CONCURRENCY = 64
#: The largest network a sweep accepts (a /22 is 1022 hosts).
MAX_PREFIX = 22
#: Where Docker allocates its bridge networks.
_DOCKER_BRIDGES = ipaddress.IPv4Network("172.16.0.0/12")
_ALLOW_ENV = "FIESTABOARD_OUTPUTS_ALLOW_HOSTS"
#: Documentation ranges count as "private" to ``ipaddress`` but hold no devices.
_LAN = tuple(ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def _on_a_lan(network: ipaddress.IPv4Network) -> bool:
    return any(network.subnet_of(lan) for lan in _LAN)


def networks(*, subnet: str | None, hint: str | None, local_ip: str | None) -> list[ipaddress.IPv4Network]:
    """What to search: the network asked for, the /24 of the address the user
    opened FiestaBoard at, then FiestaBoard's own unless that is Docker's.

    Raises:
        ValueError: *subnet* is malformed, not a local network, or too large.
    """
    found: list[ipaddress.IPv4Network] = []
    if subnet:
        network = ipaddress.IPv4Network(subnet.strip(), strict=False)
        if not _on_a_lan(network):
            raise ValueError(f"{network} is not a local network")
        if network.prefixlen < MAX_PREFIX:
            raise ValueError(f"{network} is too large to search; use a /{MAX_PREFIX} or smaller")
        found.append(network)
    for value in (hint, local_ip):
        try:
            address = ipaddress.IPv4Address((value or "").strip())
        except ValueError:
            continue
        if value is local_ip and found and address in _DOCKER_BRIDGES:
            continue
        network = ipaddress.IPv4Network(f"{address}/24", strict=False)
        if _on_a_lan(network) and not any(network.subnet_of(n) for n in found):
            found.append(network)
    return found


def targets(searched: list[ipaddress.IPv4Network]) -> list[tuple[str, int]]:
    """Every address to ask, the bar's USB address first."""
    addresses = [USB_ADDRESS, *(str(ip) for network in searched for ip in network.hosts())]
    return [(ip, PORT) for ip in dict.fromkeys(addresses)]


def device(ip: str, port: int) -> dict[str, Any]:
    host = ip if port == PORT else f"{ip}:{port}"
    where = "USB" if ip == USB_ADDRESS else ip
    return {"ip": ip, "port": port, "host": host, "hostname": "BUSY Bar", "label": f"BUSY Bar at {where}"}


def is_bar_version(body: Any) -> bool:
    """Whether *body* is a bar's ``GET /api/version`` answer."""
    return isinstance(body, dict) and isinstance(body.get("api_semver"), str)


def _probe(http: OutputHttp, ip: str, port: int, per_host_s: float) -> bool:
    try:
        response = http.get(f"http://{ip}:{port}/api/version", timeout=(per_host_s, per_host_s))
        return response.status_code == 200 and is_bar_version(response.json())
    except Exception:  # unreachable, fenced, or not JSON: not a bar
        return False


def sweep(
    http: OutputHttp, asked: list[tuple[str, int]], *, per_host_s: float = PER_HOST_S, total_s: float = TOTAL_S
) -> list[dict[str, Any]]:
    """The bars among *asked* that answered within *total_s*, in order."""
    deadline = time.monotonic() + total_s
    pool = ThreadPoolExecutor(max_workers=CONCURRENCY, thread_name_prefix="busy-bar-sweep")
    pending = {pool.submit(_probe, http, *target, per_host_s): target for target in asked}
    hits = set()
    while pending and (remaining := deadline - time.monotonic()) > 0:
        done, _ = wait(pending, timeout=remaining, return_when=FIRST_COMPLETED)
        hits |= {target for future in done if (target := pending.pop(future)) and future.result()}
    # Probes still on the wire end within their own timeout; nobody waits.
    pool.shutdown(wait=False, cancel_futures=True)
    return [device(*target) for target in asked if target in hits]


def fence_guidance() -> list[str]:
    if not os.environ.get(_ALLOW_ENV, "").strip():
        return []
    return [f"{_ALLOW_ENV} is set, so FiestaBoard only contacts the hosts it lists. Add the bar's address to it."]
