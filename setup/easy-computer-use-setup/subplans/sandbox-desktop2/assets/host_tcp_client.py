"""Fast persistent TCP client for Windows Sandbox Desktop 2."""
import base64
import json
import os
import socket
import time
import uuid

BASE = os.path.dirname(os.path.abspath(__file__))
IPC = os.path.join(BASE, "ipc")
ENDPOINT_PATH = os.path.join(IPC, "tcp_endpoint.json")
SHOT_DIR = os.path.join(IPC, "shots")


class Desktop2TcpClient:
    def __init__(self, endpoint_path=ENDPOINT_PATH, timeout=20.0):
        with open(endpoint_path, "r", encoding="utf-8-sig") as f:
            self.ep = json.load(f)
        self.timeout = timeout
        self.sock = None
        self.rfile = None
        self.wfile = None
        self.connected_ip = None

    def connect(self):
        last_err = None
        for ip in self.ep.get("ips", []):
            try:
                s = socket.create_connection((ip, int(self.ep["port"])), timeout=5.0)
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                s.settimeout(self.timeout)
                rfile = s.makefile("r", encoding="utf-8", newline="\n")
                wfile = s.makefile("w", encoding="utf-8", newline="\n")
                wfile.write(json.dumps({"token": self.ep["token"]}) + "\n")
                wfile.flush()
                ack = json.loads(rfile.readline())
                if not ack.get("ok"):
                    raise RuntimeError(f"auth failed: {ack}")
                self.sock, self.rfile, self.wfile, self.connected_ip = s, rfile, wfile, ip
                return ack
            except Exception as exc:
                last_err = exc
        raise RuntimeError(f"Cannot connect to sandbox TCP bridge: {last_err}")

    def rpc(self, method, params=None):
        req_id = f"{int(time.time()*1000)}-{uuid.uuid4().hex[:6]}"
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        self.wfile.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.wfile.flush()
        line = self.rfile.readline()
        if not line:
            raise ConnectionError("TCP bridge closed connection")
        return json.loads(line)

    def call_tool(self, name, arguments):
        return self.rpc("tools/call", {"name": name, "arguments": arguments})

    def close(self):
        for obj in (self.rfile, self.wfile, self.sock):
            try:
                if obj is not None:
                    obj.close()
            except Exception:
                pass


def save_images(res, prefix="shot", out_dir=SHOT_DIR):
    os.makedirs(out_dir, exist_ok=True)
    saved = []
    for idx, item in enumerate((res.get("result") or {}).get("content") or []):
        if item.get("type") == "image" and item.get("data"):
            ext = "png" if "png" in item.get("mimeType", "image/jpeg") else "jpg"
            out = os.path.join(out_dir, f"{prefix}-{int(time.time()*1000)}-{idx}.{ext}")
            with open(out, "wb") as f:
                f.write(base64.b64decode(item["data"]))
            item["data"] = f"<saved:{out}>"
            saved.append(out)
    return saved
