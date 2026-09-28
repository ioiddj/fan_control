"""Unix socket server for remote fan control — interfaces with the running TUI."""

from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path
from typing import Callable

SOCKET_PATH = Path.home() / ".config" / "fan_control" / "fan_control.sock"


class CommandHandler:
    """Callback type: receives a parsed command dict, returns a response dict."""

    def __init__(self):
        self._actions: dict[str, Callable] = {}

    def register(self, name: str, fn: Callable) -> None:
        self._actions[name] = fn

    async def handle(self, raw: str) -> dict:
        try:
            cmd = json.loads(raw)
            action = cmd.get("action")
            if action not in self._actions:
                return {"error": f"unknown action: {action}"}
            result = self._actions[action](**cmd.get("params", {}))
            return {"ok": True, "result": result}
        except json.JSONDecodeError:
            return {"error": "invalid json"}
        except Exception as e:
            return {"error": str(e)}


async def serve(handler: CommandHandler) -> None:
    """Start the unix socket server. Blocks until stopped."""
    SOCKET_PATH.parent.mkdir(parents=True, exist_ok=True)
    if SOCKET_PATH.exists():
        SOCKET_PATH.unlink()

    server = await asyncio.start_unix_server(
        lambda r, w: _connection(r, w, handler),
        path=str(SOCKET_PATH),
    )
    # 0666 so a non-root CLI can talk to it. The socket carries fan control, so
    # this is worth stating plainly rather than leaving as a magic constant.
    os.chmod(SOCKET_PATH, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP
             | stat.S_IWGRP | stat.S_IROTH | stat.S_IWOTH)

    async with server:
        await server.serve_forever()


async def _connection(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    handler: CommandHandler,
) -> None:
    writer.get_extra_info("peername")
    try:
        while True:
            data = await reader.read(4096)
            if not data:
                break
            raw = data.decode().strip()
            if not raw:
                continue
            response = await handler.handle(raw)
            resp_json = json.dumps(response) + "\n"
            writer.write(resp_json.encode())
            await writer.drain()
    except (ConnectionResetError, asyncio.IncompleteReadError):
        pass
    finally:
        writer.close()
        await writer.wait_closed()
