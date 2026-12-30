"""Print live readings from a Water Grip."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from datetime import datetime

from .client import Reading, WaterGrip, find


def _format(reading: Reading, first_volume: int, as_json: bool) -> str:
    now = datetime.now().astimezone()
    if as_json:
        return json.dumps(
            {
                "time": now.isoformat(timespec="milliseconds"),
                "total_volume": reading.total_volume,
                **asdict(reading.live),
            }
        )
    return (
        f"{now:%H:%M:%S}  {reading.flow:8.1f} L/h  {reading.flow_lpm:6.2f} L/min  "
        f"{reading.water_temperature:5.2f} °C  total {reading.total_volume} L  "
        f"session {reading.total_volume - first_volume} L"
    )


async def _run(args: argparse.Namespace) -> int:
    print("Looking for a Water Grip. Press its button to wake it.", file=sys.stderr)
    device = await find(serial=args.serial, timeout=args.timeout)
    if device is None:
        print("No Water Grip found. Is the Quandify app still connected to it?", file=sys.stderr)
        return 1
    print(f"Connecting to {device.name}", file=sys.stderr)
    first_volume = None
    count = 0
    async with WaterGrip(device) as grip:
        async for reading in grip.stream(args.interval):
            if first_volume is None:
                first_volume = reading.total_volume
            print(_format(reading, first_volume, args.json), flush=True)
            count += 1
            if count == args.count:
                break
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="quandify-ble", description=__doc__)
    parser.add_argument("--serial", help="only connect to this serial number")
    parser.add_argument("--interval", type=float, default=1, help="seconds between readings")
    parser.add_argument("--count", type=int, help="stop after this many readings")
    parser.add_argument("--timeout", type=float, default=60, help="seconds to search")
    parser.add_argument("--json", action="store_true", help="print one JSON object per line")
    try:
        sys.exit(asyncio.run(_run(parser.parse_args())))
    except (ConnectionError, TimeoutError) as err:
        sys.exit(f"Connection lost: {err or 'the Water Grip stopped responding'}")
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
