import argparse
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

from freefall.mcp import Bridge, build
from freefall.server import socket_path


parser = argparse.ArgumentParser()
parser.add_argument("--home", required=True, help="Freefall installation directory")
ROOT = Path(parser.parse_args().home).resolve()
CLIENT = ROOT / "build" / "release" / "freefall-windows.exe"
NO_WINDOW = subprocess.CREATE_NO_WINDOW
bridge = Bridge()
server = build(bridge=bridge)
brain = None
client = None
target = None
port = None


def stop_process(process):
    if process and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


async def disconnect():
    global client, target
    if client and client.poll() is None:
        try:
            await asyncio.wait_for(bridge.call("stop"), timeout=2)
        except Exception:
            pass
    stop_process(client)
    client = None
    target = None


async def start_brain():
    global brain, port
    if brain and brain.poll() is None:
        return
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    os.environ["FREEFALL_PORT"] = str(port)
    brain = subprocess.Popen(
        [sys.executable, "-B", "-m", "freefall.cli", "serve", "--port", str(port), "--decider", "local"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )
    for _ in range(100):
        if brain.poll() is not None:
            raise RuntimeError(f"Freefall brain exited ({brain.returncode})")
        conn = await bridge._open_windows(socket_path(port))
        if conn:
            _, writer, _ = conn
            writer.close()
            await writer.wait_closed()
            return
        await asyncio.sleep(0.1)
    stop_process(brain)
    raise RuntimeError("Freefall brain did not start")


async def attached():
    conn = await bridge._open_windows(socket_path(port))
    if not conn:
        return False
    reader, writer, token = conn
    try:
        writer.write((json.dumps({"op": "tasks", "token": token}) + "\n").encode())
        await writer.drain()
        result = json.loads(await asyncio.wait_for(reader.readline(), timeout=2))
        return "value" in result
    finally:
        writer.close()
        await writer.wait_closed()


@server.tool()
async def freefall_select_app(app: str) -> dict:
    """Connect Freefall to one running Windows application by executable name, e.g. notepad.exe.

    Only that application's windows are captured and controlled in background mode.
    Headless confirmations are denied. Press Esc twice to stop the session.
    """
    global client, target
    app = app.strip()
    if not app or len(app) > 128 or any(c in app for c in "\\/:"):
        raise ValueError("Use a running application's executable name, without a path")
    await disconnect()
    await start_brain()
    client = subprocess.Popen(
        [str(CLIENT), "--brain", f"ws://127.0.0.1:{port}/v1/session", "--mode", "background", "--private", app, "--listen"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=NO_WINDOW,
    )
    for _ in range(100):
        if client.poll() is not None:
            message = client.stderr.read().decode(errors="replace").strip()[-1000:]
            client = None
            raise RuntimeError(message or "Freefall client exited")
        if await attached():
            target = app
            return {"target": target, "mode": "background", "scope": "selected application only"}
        await asyncio.sleep(0.1)
    await disconnect()
    raise RuntimeError("Freefall client did not connect")


@server.tool()
async def freefall_disconnect_app() -> dict:
    """Stop the selected application's Freefall session."""
    await disconnect()
    return {"disconnected": True}


@server.tool()
async def freefall_connection_status() -> dict:
    """Report the active Freefall Windows application session."""
    return {"target": target if client and client.poll() is None else None, "mode": "background"}


try:
    server.run()
finally:
    stop_process(client)
    stop_process(brain)
