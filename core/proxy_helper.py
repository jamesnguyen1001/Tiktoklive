"""Per-profile Proxy parsing (HTTP & SOCKS5 with auth), Local Proxy Forwarder, and tester.

Zero third-party dependencies (Python 3 stdlib only).
"""

from __future__ import annotations

import base64
import json
import socket
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass


@dataclass
class ParsedProxy:
    scheme: str
    host: str
    port: int
    username: str = ""
    password: str = ""

    @property
    def is_socks5(self) -> bool:
        return self.scheme == "socks5"

    @property
    def has_auth(self) -> bool:
        return bool(self.username or self.password)

    @property
    def canonical_str(self) -> str:
        if self.has_auth:
            return f"{self.scheme}://{self.username}:{self.password}@{self.host}:{self.port}"
        return f"{self.scheme}://{self.host}:{self.port}"

    @property
    def display_short(self) -> str:
        suffix = " [auth]" if self.has_auth else ""
        return f"{self.scheme}://{self.host}:{self.port}{suffix}"


def parse_proxy(raw: str, default_scheme: str = "http") -> ParsedProxy | None:
    """Parse common proxy formats:
    - ip:port
    - ip:port:user:pass
    - user:pass@ip:port
    - http://ip:port:user:pass  /  socks5://ip:port:user:pass
    - http://user:pass@ip:port  /  socks5://user:pass@ip:port
    """
    text = (raw or "").strip()
    if not text:
        return None

    scheme = (default_scheme or "http").strip().lower()
    if "://" in text:
        sch, rest = text.split("://", 1)
        sch_l = sch.strip().lower()
        if sch_l in ("socks", "socks5", "socks5h"):
            scheme = "socks5"
        elif sch_l in ("http", "https"):
            scheme = "http"
        else:
            return None
        text = rest

    text = text.rstrip("/")
    username = ""
    password = ""

    if "@" in text:
        auth_part, host_port = text.rsplit("@", 1)
        if ":" in auth_part:
            username, password = auth_part.split(":", 1)
        else:
            username = auth_part
        parts = host_port.rsplit(":", 1)
        if len(parts) != 2 or not parts[1].isdigit():
            return None
        host, port = parts[0].strip(), int(parts[1])
    else:
        colon_parts = text.split(":")
        if len(colon_parts) == 2 and colon_parts[1].isdigit():
            host, port = colon_parts[0].strip(), int(colon_parts[1])
        elif len(colon_parts) == 4 and colon_parts[1].isdigit():
            host = colon_parts[0].strip()
            port = int(colon_parts[1])
            username = colon_parts[2]
            password = colon_parts[3]
        else:
            return None

    if not host or not (1 <= port <= 65535):
        return None
    return ParsedProxy(scheme=scheme, host=host, port=port, username=username, password=password)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise OSError("SOCKS5 connection closed prematurely")
        buf.extend(chunk)
    return bytes(buf)


def open_socks5_tunnel(
    target: ParsedProxy,
    dest_host: str,
    dest_port: int,
    timeout: float = 10.0,
) -> socket.socket:
    """Open a TCP tunnel to (dest_host, dest_port) through an upstream SOCKS5 proxy (RFC 1928 / RFC 1929)."""
    sock = socket.create_connection((target.host, target.port), timeout=timeout)
    try:
        sock.settimeout(timeout)
        methods = bytes([0x00, 0x02]) if target.has_auth else bytes([0x00])
        sock.sendall(bytes([0x05, len(methods)]) + methods)
        ver, method = _recv_exact(sock, 2)
        if ver != 0x05:
            raise OSError(f"Invalid SOCKS5 version byte: {ver:#x}")
        if method == 0xFF:
            raise OSError("SOCKS5 proxy rejected authentication methods")
        if method == 0x02:
            u = target.username.encode("utf-8")
            p = target.password.encode("utf-8")
            sock.sendall(bytes([0x01, len(u)]) + u + bytes([len(p)]) + p)
            aver, status = _recv_exact(sock, 2)
            if aver != 0x01 or status != 0x00:
                raise OSError("SOCKS5 username/password authentication failed")

        host_bytes = dest_host.encode("idna")
        req = bytes([0x05, 0x01, 0x00, 0x03, len(host_bytes)]) + host_bytes + struct.pack("!H", int(dest_port))
        sock.sendall(req)
        hdr = _recv_exact(sock, 4)
        if hdr[1] != 0x00:
            raise OSError(f"SOCKS5 CONNECT failed (reply code {hdr[1]})")
        atyp = hdr[3]
        if atyp == 0x01:
            _recv_exact(sock, 4 + 2)
        elif atyp == 0x03:
            alen = _recv_exact(sock, 1)[0]
            _recv_exact(sock, alen + 2)
        elif atyp == 0x04:
            _recv_exact(sock, 16 + 2)
        else:
            raise OSError(f"Unsupported SOCKS5 address type: {atyp}")
        return sock
    except Exception:
        try:
            sock.close()
        except OSError:
            pass
        raise


class LocalAuthProxyForwarder:
    """Local HTTP proxy on 127.0.0.1:<port> bridging Electron/Chromium to HTTP+Auth or SOCKS5."""

    def __init__(self, target: ParsedProxy, local_port: int = 0) -> None:
        self.target = target
        self.local_port = local_port
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def auth_header_bytes(self) -> bytes:
        token = base64.b64encode(f"{self.target.username}:{self.target.password}".encode("utf-8"))
        return b"Proxy-Authorization: Basic " + token + b"\r\n"

    def start(self) -> int:
        if self._sock is not None:
            return self.local_port
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", self.local_port))
        sock.listen(64)
        sock.settimeout(0.5)
        self.local_port = sock.getsockname()[1]
        self._sock = sock
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._accept_loop,
            name=f"ProxyFwd-{self.local_port}",
            daemon=True,
        )
        self._thread.start()
        return self.local_port

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _accept_loop(self) -> None:
        while not self._stop.is_set() and self._sock is not None:
            try:
                client, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(client,), daemon=True).start()

    @staticmethod
    def _pipe(src: socket.socket, dst: socket.socket) -> None:
        try:
            while True:
                data = src.recv(16384)
                if not data:
                    break
                dst.sendall(data)
        except OSError:
            pass
        finally:
            try:
                dst.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    def _handle_client(self, client: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            client.settimeout(15.0)
            raw = bytearray()
            while b"\r\n\r\n" not in raw and len(raw) < 65536:
                chunk = client.recv(4096)
                if not chunk:
                    return
                raw.extend(chunk)
            sep = raw.find(b"\r\n\r\n")
            if sep == -1:
                return
            header_block = bytes(raw[:sep])
            extra_body = bytes(raw[sep + 4 :])
            lines = header_block.split(b"\r\n")
            req_line = lines[0].decode("latin1", errors="ignore")
            parts = req_line.split(" ")
            if len(parts) < 2:
                return
            method = parts[0].upper()
            target_url = parts[1]
            http_ver = parts[2] if len(parts) >= 3 else "HTTP/1.1"

            if self.target.is_socks5:
                if method == "CONNECT":
                    host_p, _, port_s = target_url.rpartition(":")
                    dest_host = host_p or target_url
                    dest_port = int(port_s) if port_s.isdigit() else 443
                    upstream = open_socks5_tunnel(self.target, dest_host, dest_port)
                    client.sendall(f"{http_ver} 200 Connection Established\r\n\r\n".encode("latin1"))
                    if extra_body:
                        upstream.sendall(extra_body)
                else:
                    parsed = urllib.parse.urlparse(target_url)
                    dest_host = parsed.hostname or ""
                    dest_port = parsed.port or (443 if parsed.scheme == "https" else 80)
                    if not dest_host:
                        for ln in lines[1:]:
                            if ln.lower().startswith(b"host:"):
                                hv = ln.split(b":", 1)[1].strip().decode("latin1")
                                if ":" in hv:
                                    h, p = hv.rsplit(":", 1)
                                    dest_host, dest_port = h, int(p) if p.isdigit() else 80
                                else:
                                    dest_host = hv
                                break
                    upstream = open_socks5_tunnel(self.target, dest_host, dest_port)
                    path = parsed.path or "/"
                    if parsed.query:
                        path = f"{path}?{parsed.query}"
                    clean_hdrs = [
                        ln
                        for ln in lines[1:]
                        if not ln.lower().startswith((b"proxy-connection:", b"proxy-authorization:"))
                    ]
                    out = (
                        f"{method} {path} {http_ver}\r\n".encode("latin1")
                        + b"\r\n".join(clean_hdrs)
                        + b"\r\n\r\n"
                        + extra_body
                    )
                    upstream.sendall(out)
            else:
                upstream = socket.create_connection((self.target.host, self.target.port), timeout=15.0)
                clean_hdrs = [
                    ln for ln in lines[1:] if not ln.lower().startswith(b"proxy-authorization:")
                ]
                out = lines[0] + b"\r\n"
                if clean_hdrs:
                    out += b"\r\n".join(clean_hdrs) + b"\r\n"
                if self.target.has_auth:
                    out += self.auth_header_bytes
                out += b"\r\n" + extra_body
                upstream.sendall(out)

            client.settimeout(None)
            upstream.settimeout(None)
            t1 = threading.Thread(target=self._pipe, args=(client, upstream), daemon=True)
            t2 = threading.Thread(target=self._pipe, args=(upstream, client), daemon=True)
            t1.start()
            t2.start()
            t1.join()
            t2.join()
        except OSError:
            try:
                client.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            except OSError:
                pass
        finally:
            for s in (client, upstream):
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass


_forwarders: dict[int, tuple[str, LocalAuthProxyForwarder]] = {}
_fwd_lock = threading.Lock()


def ensure_chromium_proxy_arg(profile_id: int, raw_proxy: str) -> str | None:
    """Return value for --proxy-server=... for a profile, starting a local forwarder if needed."""
    parsed = parse_proxy(raw_proxy)
    with _fwd_lock:
        if parsed is None:
            old = _forwarders.pop(profile_id, None)
            if old:
                old[1].stop()
            return None

        if not parsed.has_auth and not parsed.is_socks5:
            old = _forwarders.pop(profile_id, None)
            if old:
                old[1].stop()
            return f"{parsed.scheme}://{parsed.host}:{parsed.port}"

        canon = parsed.canonical_str
        existing = _forwarders.get(profile_id)
        if existing and existing[0] == canon:
            return f"http://127.0.0.1:{existing[1].local_port}"
        if existing:
            existing[1].stop()

        fwd = LocalAuthProxyForwarder(parsed)
        port = fwd.start()
        _forwarders[profile_id] = (canon, fwd)
        return f"http://127.0.0.1:{port}"


def stop_proxy_forwarder(profile_id: int) -> None:
    with _fwd_lock:
        old = _forwarders.pop(profile_id, None)
        if old:
            old[1].stop()


def stop_all_proxy_forwarders() -> None:
    with _fwd_lock:
        for _, fwd in list(_forwarders.values()):
            fwd.stop()
        _forwarders.clear()


def _probe_via_parsed(parsed: ParsedProxy, timeout: float = 8.0) -> tuple[bool, str]:
    fwd: LocalAuthProxyForwarder | None = None
    try:
        if parsed.is_socks5 or parsed.has_auth:
            fwd = LocalAuthProxyForwarder(parsed)
            local_port = fwd.start()
            proxy_url = f"http://127.0.0.1:{local_port}"
        else:
            proxy_url = f"{parsed.scheme}://{parsed.host}:{parsed.port}"

        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
        )
        t0 = time.perf_counter()
        try:
            with opener.open(
                "http://ip-api.com/json/?fields=status,message,countryCode,query,isp",
                timeout=timeout,
            ) as resp:
                ms = int((time.perf_counter() - t0) * 1000)
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                if data.get("status") == "success":
                    proto = "SOCKS5" if parsed.is_socks5 else "HTTP"
                    return (
                        True,
                        f"Proxy {proto} sống: {data.get('query', '?')} ({data.get('countryCode', '')}) - {data.get('isp', '')} [{ms}ms]",
                    )
        except Exception:
            with opener.open("https://api.ipify.org?format=json", timeout=timeout) as resp:
                ms = int((time.perf_counter() - t0) * 1000)
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                proto = "SOCKS5" if parsed.is_socks5 else "HTTP"
                return True, f"Proxy {proto} sống: {data.get('ip', '?')} [{ms}ms]"
        return False, "Proxy không phản hồi hợp lệ."
    except Exception as exc:
        return False, f"Không kết nối được Proxy ({exc})"
    finally:
        if fwd is not None:
            fwd.stop()


def check_proxy_connection(raw_proxy: str, timeout: float = 8.0) -> tuple[bool, str, str | None]:
    """Test proxy connectivity. Auto-retries as SOCKS5 if scheme was omitted and HTTP fails."""
    text = (raw_proxy or "").strip()
    parsed = parse_proxy(text)
    if parsed is None:
        return (
            False,
            "Định dạng proxy không hợp lệ (vd: ip:port:user:pass hoặc socks5://ip:port:user:pass)",
            None,
        )
    ok, msg = _probe_via_parsed(parsed, timeout=timeout)
    if ok:
        return True, msg, parsed.canonical_str
    if "://" not in text and not parsed.is_socks5:
        socks_parsed = parse_proxy(text, default_scheme="socks5")
        if socks_parsed is not None:
            ok2, msg2 = _probe_via_parsed(socks_parsed, timeout=timeout)
            if ok2:
                return True, msg2, socks_parsed.canonical_str
    return False, msg, None
