"""本地 DNS 转 DoH 中继：所有上游请求强制通过本地 HTTP 代理并校验代理链。

特性：
1. 仅监听 127.0.0.1:1054（UDP），使用 SO_EXCLUSIVEADDRUSE 防止多实例冲突。
2. 每次建立上游 TLS 隧道前，通过 Clash 本地控制 API 核实真实连接链非 DIRECT/REJECT。
3. 线程安全复用已验证的 HTTPS Keep-Alive 连接，降低浏览器并发 DNS 查询延迟。
4. 失败时返回标准 DNS SERVFAIL，绝不回退本地或运营商 DNS。
5. 严格脱敏，兼容 pythonw.exe 无控制台运行。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import socketserver
import ssl
import sys
import threading
import time
from pathlib import Path
from typing import Any

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from fix_clash_dns_tun import api_call, read_controller_from_yaml  # noqa: E402

HOST = "127.0.0.1"
PORT = 1054
DEFAULT_PROXY_PORT = 7890
DOH_IP = "1.1.1.1"
DOH_HOST = "cloudflare-dns.com"
DOH_PORT = 443
MAX_POOL_SIZE = 8  # 浏览器多标签并发解析时保留更多热连接；不改变失败 SERVFAIL、不回退国内 DNS 的红线
IDLE_TIMEOUT_SEC = 25.0
MAX_CONN_AGE_SEC = 300.0
MAX_CONN_USES = 80
REQUEST_TIMEOUT_SEC = 6.0


def _read_clash_local_config(clash_dir: Path) -> tuple[str, str, int]:
    """读取本机控制接口、密钥（仅内存）与本地混合代理端口。"""
    cfg_path = clash_dir / "config.yaml"
    ctrl, secret = read_controller_from_yaml(cfg_path)
    proxy_port = DEFAULT_PROXY_PORT
    if cfg_path.exists():
        for line in cfg_path.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if s.startswith("mixed-port:"):
                val = s.split(":", 1)[1].strip().strip("'\"")
                if val.isdigit() and 1 <= int(val) <= 65535:
                    proxy_port = int(val)
                    break
    return ctrl, secret, proxy_port


def _read_until(sock: socket.socket, marker: bytes, limit: int = 16384) -> tuple[bytes, bytes]:
    """从 socket 读取直到出现 marker，返回 (含 marker 的头部, 多读的余量)。"""
    buf = bytearray()
    while True:
        idx = buf.find(marker)
        if idx != -1:
            end = idx + len(marker)
            return bytes(buf[:end]), bytes(buf[end:])
        if len(buf) >= limit:
            raise OSError("HTTP 响应头超限")
        chunk = sock.recv(4096)
        if not chunk:
            raise OSError("代理连接中断")
        buf.extend(chunk)


def _read_exact(sock: socket.socket, buf: bytearray, n: int) -> bytes:
    """结合已有缓冲读取恰好 n 字节。"""
    while len(buf) < n:
        chunk = sock.recv(min(65536, max(4096, n - len(buf))))
        if not chunk:
            raise OSError("DoH 响应提前结束")
        buf.extend(chunk)
    out = bytes(buf[:n])
    del buf[:n]
    return out


def _read_line(sock: socket.socket, buf: bytearray, limit: int = 4096) -> bytes:
    while True:
        idx = buf.find(b"\r\n")
        if idx != -1:
            line = bytes(buf[:idx])
            del buf[: idx + 2]
            return line
        if len(buf) >= limit:
            raise OSError("chunked 长度行超限")
        chunk = sock.recv(4096)
        if not chunk:
            raise OSError("chunked 响应提前结束")
        buf.extend(chunk)


def _read_http_response(sock: socket.socket) -> tuple[int, bytes, bool]:
    """读取单次 HTTP/1.1 响应，返回 (status, body, keep_alive)。"""
    header_bytes, rest = _read_until(sock, b"\r\n\r\n")
    lines = header_bytes[:-4].split(b"\r\n")
    if not lines:
        raise OSError("DoH 空响应")
    parts = lines[0].split(None, 2)
    if len(parts) < 2 or not parts[1].isdigit():
        raise OSError("DoH 状态行无效")
    status = int(parts[1])
    headers: dict[str, str] = {}
    for raw in lines[1:]:
        if b":" in raw:
            k, v = raw.split(b":", 1)
            headers[k.decode("latin1").strip().lower()] = v.decode("latin1").strip()

    keep_alive = headers.get("connection", "").lower() != "close"
    if parts[0].upper() == b"HTTP/1.0" and headers.get("connection", "").lower() != "keep-alive":
        keep_alive = False

    buf = bytearray(rest)
    if "chunked" in headers.get("transfer-encoding", "").lower():
        chunks = bytearray()
        while True:
            size_line = _read_line(sock, buf).split(b";", 1)[0].strip()
            size = int(size_line, 16)
            if size == 0:
                while _read_line(sock, buf):
                    pass
                break
            chunks.extend(_read_exact(sock, buf, size))
            if _read_exact(sock, buf, 2) != b"\r\n":
                raise OSError("chunked 分隔符无效")
            if len(chunks) > 65536:
                raise OSError("DoH 响应过大")
        return status, bytes(chunks), keep_alive

    if "content-length" in headers:
        length = int(headers["content-length"])
        if length < 0 or length > 65536:
            raise OSError("DoH Content-Length 异常")
        return status, _read_exact(sock, buf, length), keep_alive

    # 无长度字段时读到连接关闭
    while len(buf) < 65536:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf.extend(chunk)
    return status, bytes(buf), False


def _make_servfail(packet: bytes) -> bytes:
    """构造标准 DNS SERVFAIL 响应，绝不携带应答数据或回退。"""
    if len(packet) < 12:
        return b""
    # 保留原始 ID、RD 位（bit 0），置 QR=1、RCODE=2 (SERVFAIL)，清空 ANCOUNT/NSCOUNT/ARCOUNT。
    flags_hi = (packet[2] | 0x80) & 0x81
    flags_lo = 0x82
    return packet[:2] + bytes([flags_hi, flags_lo]) + packet[4:6] + b"\x00\x00\x00\x00\x00\x00" + packet[12:]


class _PooledTunnel:
    def __init__(self, tls_sock: ssl.SSLSocket, raw_sock: socket.socket) -> None:
        self.tls = tls_sock
        self.raw = raw_sock
        now = time.monotonic()
        self.created_at = now
        self.last_used = now
        self.uses = 0

    def reusable(self) -> bool:
        now = time.monotonic()
        return (
            self.uses < MAX_CONN_USES
            and (now - self.last_used) < IDLE_TIMEOUT_SEC
            and (now - self.created_at) < MAX_CONN_AGE_SEC
        )

    def close(self) -> None:
        for s in (self.tls, self.raw):
            try:
                s.close()
            except OSError:
                pass


class ProxyDoHClient:
    """线程安全、强制经由 Clash 非直连代理链的 DoH 客户端。"""

    def __init__(self, clash_dir: Path | None = None) -> None:
        self._clash_dir = clash_dir or (Path.home() / ".config" / "clash")
        self._ssl_ctx = ssl.create_default_context()
        self._lock = threading.Lock()
        self._pool: list[_PooledTunnel] = []
        self._ctrl = ""
        self._secret = ""
        self._proxy_port = DEFAULT_PROXY_PORT
        self._cfg_loaded_at = 0.0

    def _get_config(self, force_reload: bool = False) -> tuple[str, str, int]:
        now = time.monotonic()
        with self._lock:
            if not force_reload and self._ctrl and (now - self._cfg_loaded_at) < 30.0:
                return self._ctrl, self._secret, self._proxy_port
        ctrl, secret, proxy_port = _read_clash_local_config(self._clash_dir)
        with self._lock:
            self._ctrl, self._secret, self._proxy_port = ctrl, secret, proxy_port
            self._cfg_loaded_at = now
        return ctrl, secret, proxy_port

    def _verify_proxy_chain(self, source_port: str) -> None:
        ctrl, secret, _ = self._get_config()
        for attempt in range(2):
            if not ctrl or ctrl.rsplit(":", 1)[0] not in ("localhost", "127.0.0.1"):
                if attempt == 0:
                    ctrl, secret, _ = self._get_config(force_reload=True)
                    continue
                raise OSError("无法验证本机控制接口")
            try:
                for _ in range(12):
                    _, raw = api_call(ctrl, secret, "/connections", timeout=2.0)
                    conns = json.loads(raw).get("connections", []) or []
                    found = [c for c in conns if str(c.get("metadata", {}).get("sourcePort")) == source_port]
                    if found:
                        chains = found[0].get("chains", []) or []
                        if not chains or "DIRECT" in chains or "REJECT" in chains:
                            raise OSError("DNS 路径不是代理")
                        return
                    time.sleep(0.05)
                raise OSError("无法确认 DNS 代理路径")
            except OSError:
                raise
            except Exception:
                if attempt == 0:
                    ctrl, secret, _ = self._get_config(force_reload=True)
                    continue
                raise OSError("查询 Clash 连接链失败")

    def _open_tunnel(self) -> _PooledTunnel:
        _, _, proxy_port = self._get_config()
        raw_sock: socket.socket | None = None
        try:
            try:
                raw_sock = socket.create_connection(("127.0.0.1", proxy_port), timeout=REQUEST_TIMEOUT_SEC)
            except OSError:
                _, _, proxy_port = self._get_config(force_reload=True)
                raw_sock = socket.create_connection(("127.0.0.1", proxy_port), timeout=REQUEST_TIMEOUT_SEC)
            raw_sock.settimeout(REQUEST_TIMEOUT_SEC)
            raw_sock.sendall(
                f"CONNECT {DOH_IP}:{DOH_PORT} HTTP/1.1\r\nHost: {DOH_IP}:{DOH_PORT}\r\n\r\n".encode("ascii")
            )
            header_bytes, _ = _read_until(raw_sock, b"\r\n\r\n", limit=8192)
            status_line = header_bytes.split(b"\r\n", 1)[0]
            if b" 200 " not in status_line:
                raise OSError("代理拒绝连接")
            # 在发送任何 DNS 查询之前，核实当前连接链确实经过代理节点而非 DIRECT/REJECT。
            self._verify_proxy_chain(str(raw_sock.getsockname()[1]))
            tls_sock = self._ssl_ctx.wrap_socket(raw_sock, server_hostname=DOH_HOST)
            tls_sock.settimeout(REQUEST_TIMEOUT_SEC)
            return _PooledTunnel(tls_sock, raw_sock)
        except Exception:
            if raw_sock is not None:
                try:
                    raw_sock.close()
                except OSError:
                    pass
            raise

    def _pop_tunnel(self) -> tuple[_PooledTunnel | None, bool]:
        stale: list[_PooledTunnel] = []
        chosen: _PooledTunnel | None = None
        with self._lock:
            while self._pool:
                cand = self._pool.pop()
                if cand.reusable():
                    chosen = cand
                    break
                stale.append(cand)
        for item in stale:
            item.close()
        return chosen, chosen is not None

    def _release_tunnel(self, tunnel: _PooledTunnel, keep_alive: bool) -> None:
        if not keep_alive or not tunnel.reusable():
            tunnel.close()
            return
        tunnel.last_used = time.monotonic()
        discard: _PooledTunnel | None = None
        with self._lock:
            if len(self._pool) < MAX_POOL_SIZE:
                self._pool.append(tunnel)
            else:
                discard = tunnel
        if discard is not None:
            discard.close()

    def query(self, packet: bytes) -> bytes:
        if len(packet) < 12 or len(packet) > 4096:
            raise OSError("DNS 请求包长度无效")
        req = (
            b"POST /dns-query HTTP/1.1\r\n"
            + f"Host: {DOH_HOST}\r\n".encode("ascii")
            + b"Content-Type: application/dns-message\r\n"
            + b"Accept: application/dns-message\r\n"
            + b"Connection: keep-alive\r\n"
            + f"Content-Length: {len(packet)}\r\n\r\n".encode("ascii")
            + packet
        )

        # 复用连接失败时仅重建重试一次；新建连接失败立即抛错返回 SERVFAIL。
        last_err: Exception | None = None
        for attempt in range(2):
            tunnel, reused = self._pop_tunnel()
            if tunnel is None:
                tunnel = self._open_tunnel()
                reused = False
            try:
                tunnel.tls.settimeout(REQUEST_TIMEOUT_SEC)
                tunnel.tls.sendall(req)
                status, data, keep_alive = _read_http_response(tunnel.tls)
                tunnel.uses += 1
                if status != 200 or len(data) < 12 or data[:2] != packet[:2]:
                    self._release_tunnel(tunnel, False)
                    raise OSError(f"DoH 响应异常 status={status}")
                self._release_tunnel(tunnel, keep_alive)
                return data
            except Exception as exc:
                tunnel.close()
                last_err = exc
                if not reused or attempt == 1:
                    raise
        raise last_err or OSError("DoH 查询失败")

    def close_all(self) -> None:
        with self._lock:
            items = self._pool[:]
            self._pool.clear()
        for item in items:
            item.close()


class RelayServer(socketserver.ThreadingUDPServer):
    allow_reuse_address = False
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], handler_cls: type[socketserver.BaseRequestHandler], client: ProxyDoHClient) -> None:
        self.doh_client = client
        super().__init__(server_address, handler_cls)

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request: Any, client_address: Any) -> None:
        # 避免无控制台模式下向 None stderr 输出或因对端关闭 UDP 端口产生噪音。
        return


class RelayHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        packet, sock = self.request
        server: RelayServer = self.server  # type: ignore[assignment]
        try:
            resp = server.doh_client.query(packet)
            sock.sendto(resp, self.client_address)
        except Exception:
            # 绝不使用本地网络或运营商 DNS 回退，失败时返回 SERVFAIL。
            fail = _make_servfail(packet)
            if fail:
                try:
                    sock.sendto(fail, self.client_address)
                except OSError:
                    pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="本地 DNS 转 DoH 代理中继")
    parser.add_argument("--host", default=HOST)
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args(argv)

    client = ProxyDoHClient()
    try:
        with RelayServer((args.host, args.port), RelayHandler, client) as server:
            server.serve_forever()
    except OSError:
        return 1
    finally:
        client.close_all()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
