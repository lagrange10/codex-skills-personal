"""Stdio MCP server exposing DeskDive inside Windows Sandbox Desktop 2 over TCP."""
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
from host_tcp_client import Desktop2TcpClient, ENDPOINT_PATH

SCHEMA_PATH = os.path.join(BASE, "bin", "deskdive_tools_schema.json")
_client = None


def read_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def get_client():
    global _client
    if _client is not None:
        return _client
    if not os.path.exists(ENDPOINT_PATH):
        raise RuntimeError(
            "Windows Sandbox Desktop 2 is not running yet (missing ipc/tcp_endpoint.json). "
            "Launch desktop2.wsb first."
        )
    c = Desktop2TcpClient(ENDPOINT_PATH, timeout=25.0)
    c.connect()
    _client = c
    return _client


def reset_client():
    global _client
    if _client is not None:
        _client.close()
        _client = None


def rpc_with_retry(method, params=None):
    for attempt in range(2):
        try:
            return get_client().rpc(method, params)
        except (ConnectionError, OSError, BrokenPipeError):
            reset_client()
            if attempt == 1:
                raise


def load_tools():
    tools = [
        {
            "name": "desktop2_status",
            "description": "Check Windows Sandbox Desktop 2 TCP bridge connectivity and DeskDive status.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "desktop2_launch",
            "description": "Launch an executable inside Windows Sandbox Desktop 2 (does not steal host Desktop 1 focus).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "file": {"type": "string", "description": "Executable name or path inside Sandbox"},
                    "args": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["file"],
                "additionalProperties": False,
            },
        },
    ]
    if os.path.exists(SCHEMA_PATH):
        for t in read_json(SCHEMA_PATH):
            item = dict(t)
            item["description"] = "[Sandbox Desktop 2] " + item.get("description", "")
            tools.append(item)
    return tools


def reply(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        mid = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}

        if method == "initialize":
            reply({
                "jsonrpc": "2.0",
                "id": mid,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "sandbox-desktop2", "version": "0.2.0"},
                },
            })
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            reply({"jsonrpc": "2.0", "id": mid, "result": {"tools": load_tools()}})
        elif method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments") or {}
            try:
                if name == "desktop2_status":
                    info = {"endpoint": read_json(ENDPOINT_PATH) if os.path.exists(ENDPOINT_PATH) else None}
                    try:
                        info["ping"] = rpc_with_retry("__bridge_ping")
                    except Exception as pe:
                        info["ping_error"] = str(pe)
                    reply({
                        "jsonrpc": "2.0",
                        "id": mid,
                        "result": {"content": [{"type": "text", "text": json.dumps(info, ensure_ascii=False, indent=2)}]},
                    })
                elif name == "desktop2_launch":
                    r = rpc_with_retry("__bridge_launch", arguments)
                    reply({
                        "jsonrpc": "2.0",
                        "id": mid,
                        "result": {"content": [{"type": "text", "text": json.dumps(r.get("result", r), ensure_ascii=False)}]},
                    })
                else:
                    r = rpc_with_retry("tools/call", {"name": name, "arguments": arguments})
                    if "error" in r:
                        reply({"jsonrpc": "2.0", "id": mid, "error": r["error"]})
                    else:
                        reply({"jsonrpc": "2.0", "id": mid, "result": r["result"]})
            except Exception as exc:
                reply({
                    "jsonrpc": "2.0",
                    "id": mid,
                    "result": {
                        "isError": True,
                        "content": [{"type": "text", "text": f"Sandbox Desktop 2 error: {exc}"}],
                    },
                })
        elif mid is not None:
            reply({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}})


if __name__ == "__main__":
    main()
