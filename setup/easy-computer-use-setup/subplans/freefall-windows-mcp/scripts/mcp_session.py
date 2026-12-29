import base64
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading


def read_messages(stream, messages):
    for line in stream:
        messages.put(line)
    messages.put(None)


class Session:
    def __init__(self):
        config = json.loads(subprocess.check_output(
            ["codex", "mcp", "get", "freefall", "--json"], encoding="utf-8", timeout=20
        ))
        transport = config.get("transport") or {}
        if not config.get("enabled") or transport.get("type") != "stdio":
            raise RuntimeError("The registered freefall MCP must be enabled and use stdio")
        env = os.environ.copy()
        env.update(transport.get("env") or {})
        env["PYTHONIOENCODING"] = "utf-8"
        self.process = subprocess.Popen(
            [transport["command"], *(transport.get("args") or [])],
            cwd=transport.get("cwd") or None,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sys.stderr,
            encoding="utf-8",
            bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.messages = queue.Queue()
        threading.Thread(target=read_messages, args=(self.process.stdout, self.messages), daemon=True).start()
        self.next_id = 0

    def request(self, method, params=None):
        self.next_id += 1
        message = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            message["params"] = params
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.process.stdin.flush()
        while True:
            line = self.messages.get(timeout=120)
            if line is None:
                raise RuntimeError("Freefall MCP exited before responding")
            response = json.loads(line)
            if response.get("id") == self.next_id:
                if "error" in response:
                    raise RuntimeError(response["error"].get("message", "MCP request failed"))
                return response.get("result", {})

    def start(self):
        result = self.request("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "freefall-session", "version": "1.0.0"},
        })
        self.process.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        self.process.stdin.flush()
        return result

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=5)


def save_images(result):
    for item in result.get("content", []):
        if item.get("type") != "image":
            continue
        mime = item.get("mimeType", "")
        suffix = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}.get(mime, ".bin")
        with tempfile.NamedTemporaryFile(prefix="freefall-observe-", suffix=suffix, delete=False) as output:
            output.write(base64.b64decode(item.pop("data"), validate=True))
            item["path"] = output.name
    return result


def main():
    session = Session()
    try:
        session.start()
        print(json.dumps({"ready": True, "server": "freefall"}), flush=True)
        for line in sys.stdin:
            try:
                request = json.loads(line)
                if request.get("quit"):
                    break
                if request.get("list"):
                    result = session.request("tools/list")
                else:
                    result = session.request("tools/call", {
                        "name": request["tool"],
                        "arguments": request.get("args", {}),
                    })
                    result = save_images(result)
                print(json.dumps(result, ensure_ascii=False), flush=True)
            except (KeyError, TypeError, ValueError, RuntimeError, queue.Empty) as exc:
                print(json.dumps({"error": str(exc)}, ensure_ascii=False), flush=True)
    finally:
        session.close()


if __name__ == "__main__":
    main()
