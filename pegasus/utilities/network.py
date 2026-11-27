"""NetworkService: host lookup, public IP, service banners and a bounded port check.

Part of Pegasus service 5 (System and files: host and port checks on the home
network). Consolidates custom_libs/net_functions.py, bin/scan_host_ports and
bin/get_host_protocols.

Changed: scan_host_ports tried all 65,536 ports one by one with a 1 s timeout
(up to 18 hours per host). check_ports scans a given list (default: common
service ports) in parallel, and only hosts on private/loopback networks are
allowed (``PEGASUS_SCAN_ALLOW_PUBLIC=1`` lifts that), because a Pyro5 method
that scans arbitrary hosts would turn the box into a scanner for anyone who
can reach it.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from concurrent.futures import ThreadPoolExecutor

from pegasus.common import BeckService, expose, service_method

COMMON_PORTS = (21, 22, 23, 25, 53, 80, 110, 139, 143, 443, 445, 554, 993, 1883, 3000, 3080, 3081, 3082, 3306,
                5000, 5432, 5440, 6379, 7080, 8000, 8008, 8080, 8443, 8888, 9090, 9110, 11434)


def resolve(host: str) -> str:
    return socket.gethostbyname(host)


def check_scan_target(ip: str) -> None:
    addr = ipaddress.ip_address(ip)
    if os.environ.get("PEGASUS_SCAN_ALLOW_PUBLIC") == "1":
        return
    if not (addr.is_private or addr.is_loopback or addr.is_link_local):
        raise PermissionError(f"[scan_not_allowed] {ip} is not a private address")


def port_open(ip: str, port: int, timeout: float) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex((ip, port)) == 0


@expose
class NetworkService(BeckService):
    object_id = "pegasus.network"

    @service_method
    def resolve(self, host: str) -> dict:
        """Hostname -> IPv4 address."""
        return {"host": host, "ip": resolve(host)}

    @service_method
    def public_ip(self) -> dict:
        """This machine's public IP and location as seen by ipinfo.io."""
        import requests

        resp = requests.get("https://ipinfo.io/json", timeout=10)
        resp.raise_for_status()
        data = resp.json()
        return {k: data.get(k) for k in ("ip", "city", "region", "country", "org")}

    @service_method
    def banner(self, host: str, port: int, timeout: float = 2.0) -> dict:
        """Connect, send CRLF, return the first bytes the service sends (protocol banner)."""
        ip = resolve(host)
        check_scan_target(ip)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                s.connect((ip, int(port)))
                s.sendall(b"\r\n")
                text = s.recv(1024).decode("utf-8", errors="ignore").strip()
            return {"host": host, "ip": ip, "port": port, "open": True, "banner": text}
        except (socket.timeout, ConnectionRefusedError, OSError) as exc:
            return {"host": host, "ip": ip, "port": port, "open": False, "error": type(exc).__name__}

    @service_method
    def check_ports(self, host: str, ports: list[int] | None = None, timeout: float = 0.5,
                    workers: int = 64) -> dict:
        """Which of the given ports (default: common service ports) accept TCP connections."""
        ip = resolve(host)
        check_scan_target(ip)
        targets = sorted({int(p) for p in (ports or COMMON_PORTS) if 0 < int(p) < 65536})
        if len(targets) > 4096:
            raise ValueError("[bad_argument] at most 4096 ports per call")
        with ThreadPoolExecutor(max_workers=max(1, min(workers, 256))) as pool:
            states = list(pool.map(lambda p: port_open(ip, p, timeout), targets))
        return {"host": host, "ip": ip, "open": [p for p, ok in zip(targets, states, strict=True) if ok],
                "checked": len(targets)}
