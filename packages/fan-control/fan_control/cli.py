"""Sidecar CLI — send commands to a running fan_control TUI instance."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from .socket_server import SOCKET_PATH


# Canonical actions (must match handlers registered by FanControlApp).
# m15 R2 hardware has fan1 (left/processor/CPU) and fan3 (right/video/GPU) —
# there is no fan2. fan2_* remain as deprecated aliases for old clients.
CANONICAL_ACTIONS = {
    "status",
    "fan1_off",
    "fan1_max",
    "fan3_off",
    "fan3_max",
    "all_off",
    "all_max",
    "balance",
    "panic",
    "cpu_state",
    "turbo_on",
    "turbo_off",
    "cpu_cap",
    "cpu_cool",
    "cpu_full",
    "adaptive_status",
    "adaptive_start",
    "adaptive_stop",
}

ALIASES = {
    # fan2 never existed on this hardware — it always meant the right fan.
    "fan2_off": "fan3_off",
    "fan2_max": "fan3_max",
    # Friendly names.
    "cpu_off": "fan1_off",
    "cpu_max": "fan1_max",
    "gpu_off": "fan3_off",
    "gpu_max": "fan3_max",
    "video_off": "fan3_off",
    "video_max": "fan3_max",
    "processor_off": "fan1_off",
    "processor_max": "fan1_max",
}


def resolve_action(action: str) -> str:
    """Resolve a CLI action (or alias) to the canonical socket action."""
    return ALIASES.get(action, action)


async def send(action: str, **params: str) -> None:
    action = resolve_action(action)
    if not SOCKET_PATH.exists():
        print("fan_control TUI not running — start it with ./run.sh", file=sys.stderr)
        sys.exit(1)

    try:
        reader, writer = await asyncio.open_unix_connection(str(SOCKET_PATH))
    except (ConnectionRefusedError, FileNotFoundError):
        print("fan_control TUI not running — start it with ./run.sh", file=sys.stderr)
        sys.exit(1)

    payload = json.dumps({"action": action, "params": params}) + "\n"
    writer.write(payload.encode())
    await writer.drain()

    data = await reader.read(4096)
    response = json.loads(data.decode())
    writer.close()
    await writer.wait_closed()

    if response.get("ok"):
        result = response.get("result")
        if result is not None:
            print(result)
    else:
        print(f"error: {response.get('error')}", file=sys.stderr)
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="fan-cli", description="Control fans via a running fan_control TUI"
    )
    sub = parser.add_subparsers(dest="action")

    def add(name: str, desc: str, **kw: str):
        sub.add_parser(name, description=desc)

    add("status", "Show current fan state")
    add("fan1_off", "Turn left/CPU fan off")
    add("fan1_max", "Set left/CPU fan to maximum")
    add("fan3_off", "Turn right/GPU fan off")
    add("fan3_max", "Set right/GPU fan to maximum")
    add("all_off", "Turn all fans off")
    add("all_max", "Set all fans to maximum")
    add("balance", "Return fans to auto/balanced mode")
    add("panic", "Emergency off — all fans disabled")
    add("cpu_state", "Show CPU clock/power state")
    add("turbo_on", "Enable turbo boost (more heat)")
    add("turbo_off", "Disable turbo boost (less heat)")
    add("cpu_cool", "Cool mode: turbo off + CPU capped at 50%")
    add("cpu_full", "Full speed: turbo on + CPU uncapped")
    for alias, target in sorted(ALIASES.items()):
        sub.add_parser(alias, description=f"Alias for {target}").set_defaults(
            action=target
        )
    cap = sub.add_parser("cpu_cap", description="Set CPU performance cap (10-100%)")
    cap.add_argument("pct", type=int, help="cap percentage, e.g. 60")

    # Adaptive controller commands
    add("adaptive_status", "Show adaptive controller state")
    add("adaptive_start", "Start adaptive controller with saved config")
    add("adaptive_stop", "Stop adaptive controller")

    args = parser.parse_args()
    if not args.action:
        parser.print_help()
        sys.exit(1)

    params = {}
    if args.action == "cpu_cap":
        params = {"pct": args.pct}

    asyncio.run(send(args.action, **params))


if __name__ == "__main__":
    main()
