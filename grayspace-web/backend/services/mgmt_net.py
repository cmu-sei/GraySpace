"""Connections from the server to guests on the management network: direct, or through the SOCKS5
proxy a Proxmox connection names (management_proxy, exported as GRAYSPACE_MGMT_PROXY), for a server
that reaches the cluster only over HTTPS (docs/deployments.md, Reaching management through a tunnel).

SSH (services/ssh_client.py), Prometheus, desktops and port probes connect through here. Ansible
gets the proxy from the deployment's environment file instead (ANSIBLE_SSH_ARGS, control/platform.py).

The SOCKS5 client is RFC 1928's CONNECT without authentication, which is what Ansible's ProxyCommand
(OpenBSD netcat's -X 5) speaks too. The proxy reports a destination it can't reach, or isn't allowed
to, in its reply or by closing the connection; either is an OSError here.
"""
import asyncio
import ipaddress
import socket
from typing import Optional, Tuple
from urllib.parse import urlsplit

SCHEMES = ("socks5",)
REPLIES = {1: "general failure", 2: "not allowed by the proxy's rules", 3: "network unreachable", 4: "host unreachable",
           5: "connection refused", 6: "TTL expired", 7: "command not supported", 8: "address type not supported"}


class ProxyError(OSError):
    pass


def parse(url: str) -> Tuple[str, int]:
    """(host, port) of socks5://host:port; ValueError for anything else."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        raise ValueError(f"'{url}' isn't socks5://host:port")
    if parts.scheme not in SCHEMES or not parts.hostname or not port:
        raise ValueError(f"'{url}' isn't socks5://host:port")
    if parts.username or parts.password:
        raise ValueError("management_proxy: no credentials in the URL (Ansible's netcat can't send them); keep the proxy on the "
                         "server's own address, such as 127.0.0.1")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError(f"'{url}' isn't socks5://host:port")
    return parts.hostname, port


def configured() -> Optional[str]:
    """The deployment's proxy URL, or None: connect directly."""
    from config import settings  # here, so the control plane can import this module without a worker's settings

    return (settings.mgmt_proxy or "").strip() or None


def proxy() -> Optional[Tuple[str, int]]:
    url = configured()
    return parse(url) if url else None


def httpx_proxy() -> Optional[str]:
    """httpx's proxy argument for clients that reach guests (Prometheus); None: direct."""
    p = proxy()
    return f"socks5://{p[0]}:{p[1]}" if p else None


def describe() -> str:
    """For log messages: how guests are reached."""
    p = proxy()
    return f"through the SOCKS5 proxy {p[0]}:{p[1]}" if p else "directly"


def _recv(sock: socket.socket, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ProxyError("The SOCKS5 proxy closed the connection")
        data += chunk
    return data


def _address(host: str) -> bytes:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        name = host.encode("idna")
        if len(name) > 255:
            raise ProxyError(f"Host name too long for SOCKS5: {host}")
        return b"\x03" + bytes([len(name)]) + name
    return (b"\x01" if ip.version == 4 else b"\x04") + ip.packed


def greet(sock: socket.socket) -> None:
    """The SOCKS5 greeting, offering no authentication; ProxyError when the proxy wants one."""
    sock.sendall(b"\x05\x01\x00")
    version, method = _recv(sock, 2)
    if version != 5:
        raise ProxyError("The management proxy doesn't speak SOCKS5")
    if method != 0:
        raise ProxyError("The SOCKS5 proxy wants authentication, which GraySpace doesn't send")


def handshake(sock: socket.socket, host: str, port: int) -> None:
    """Ask the proxy, on a connected socket, to connect to host:port."""
    greet(sock)
    sock.sendall(b"\x05\x01\x00" + _address(host) + port.to_bytes(2, "big"))
    version, reply, _, kind = _recv(sock, 4)
    if version != 5:
        raise ProxyError("The management proxy doesn't speak SOCKS5")
    if reply != 0:
        raise ProxyError(f"The SOCKS5 proxy couldn't connect to {host}:{port}: {REPLIES.get(reply, f'reply {reply}')}")
    if kind == 1:
        _recv(sock, 4 + 2)
    elif kind == 4:
        _recv(sock, 16 + 2)
    elif kind == 3:
        _recv(sock, _recv(sock, 1)[0] + 2)
    else:
        raise ProxyError(f"The SOCKS5 proxy answered an unknown address type {kind}")


def connect(host: str, port: int, timeout: float = 10) -> socket.socket:
    """A blocking socket connected to host:port, through the proxy when there is one. The timeout is
    for connecting; the socket is returned without one."""
    p = proxy()
    sock = socket.create_connection(p or (host, port), timeout=timeout)
    try:
        if p:
            handshake(sock, host, port)
        sock.settimeout(None)
        return sock
    except BaseException:
        sock.close()
        raise


async def connect_async(host: str, port: int, timeout: float = 10) -> socket.socket:
    """connect() off the event loop, for websockets.connect(sock=...)."""
    return await asyncio.wait_for(asyncio.to_thread(connect, host, port, timeout), timeout + 1)


async def answers(host: str, port: int, timeout: float = 5) -> bool:
    """Whether host:port takes a connection. A proxy reports a closed port, or one its rules don't
    allow, in its reply (wstunnel replies only once it has connected), so this holds through one too."""
    def probe() -> bool:
        connect(host, port, timeout).close()
        return True

    try:
        return await asyncio.wait_for(asyncio.to_thread(probe), timeout * 2 + 1)
    except (OSError, asyncio.TimeoutError):
        return False


async def check_proxy(url: str, timeout: float = 5) -> Tuple[bool, str]:
    """For a connection's Test: whether the proxy takes a SOCKS5 greeting without authentication."""
    try:
        host, port = parse(url)
    except ValueError as e:
        return False, str(e)

    def probe() -> None:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            greet(sock)

    try:
        await asyncio.wait_for(asyncio.to_thread(probe), timeout + 1)
    except asyncio.TimeoutError:
        return False, f"The management proxy {host}:{port} didn't answer within {timeout:g}s"
    except OSError as e:
        return False, f"The management proxy {host}:{port}: {e.strerror or e}"
    return True, f"The management proxy {host}:{port} answers SOCKS5"
