import argparse
import subprocess
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="USB iPad agent prototype")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("devices")
    screenshot = commands.add_parser("screenshot")
    screenshot.add_argument("output", type=Path)
    tap = commands.add_parser("tap")
    tap.add_argument("x", type=int)
    tap.add_argument("y", type=int)
    args = parser.parse_args()

    if args.command == "devices":
        command = ["usbmux", "list"]
    elif args.command == "screenshot":
        command = ["developer", "dvt", "screenshot", str(args.output)]
    else:
        if not (0 <= args.x <= 65535 and 0 <= args.y <= 65535):
            parser.error("tap coordinates must be between 0 and 65535")
        command = ["developer", "core-device", "universal-hid-service", "tap", str(args.x), str(args.y)]
    return subprocess.call([sys.executable, "-m", "pymobiledevice3", *command])


if __name__ == "__main__":
    sys.exit(main())
