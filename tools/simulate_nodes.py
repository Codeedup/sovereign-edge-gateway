"""Simulate the two ESP32 sensor nodes so the gateway can run without hardware.

Sends the same JSON payloads as ESP-Sketches/node1_final and ESP-Sketches/node2:

- node 1 (environment_node_01): temperature, pressure and humidity to /sensor
- node 2 (sensor_node_02): light to /light, and motion changes to /motion

Uses only the Python standard library, so it runs anywhere Python 3 does.

Examples:
    python tools/simulate_nodes.py
    python tools/simulate_nodes.py --base-url http://localhost:8001 --interval 10
    python tools/simulate_nodes.py --stop-node2-after 60   # node 2 goes quiet, so the stale alert fires
"""

import argparse
import json
import random
import time
import urllib.error
import urllib.request

ENVIRONMENT_DEVICE = "environment_node_01"
SENSOR_NODE_2 = "sensor_node_02"


def post_json(base_url: str, path: str, payload: dict) -> None:
    request = urllib.request.Request(
        base_url.rstrip("/") + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            print(f"POST {path} {response.status} {payload}")
    except urllib.error.URLError as error:
        print(f"POST {path} failed: {error}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--base-url",
        default="http://localhost:8001",
        help="gateway address (default: http://localhost:8001)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=10.0,
        help="seconds between readings, matching the real nodes (default: 10)",
    )
    parser.add_argument(
        "--stop-node2-after",
        type=float,
        default=None,
        help="stop sending node 2 data after this many seconds to test the stale-node alert",
    )
    args = parser.parse_args()

    temperature = 21.5
    pressure = 1013.0
    humidity = 48.0
    lux = 250.0
    motion = False
    next_motion_change = time.monotonic() + random.uniform(20, 40)
    started = time.monotonic()

    print(f"Simulating nodes against {args.base_url} (Ctrl-C to stop)")

    while True:
        temperature = round(min(max(temperature + random.uniform(-0.3, 0.3), 18.0), 26.0), 2)
        pressure = round(pressure + random.uniform(-0.5, 0.5), 2)
        humidity = round(min(max(humidity + random.uniform(-1.0, 1.0), 35.0), 65.0), 2)

        post_json(
            args.base_url,
            "/sensor",
            {
                "device": ENVIRONMENT_DEVICE,
                "temperature": temperature,
                "pressure": pressure,
                "humidity": humidity,
            },
        )

        node2_active = (
            args.stop_node2_after is None
            or time.monotonic() - started < args.stop_node2_after
        )

        if node2_active:
            lux = round(min(max(lux + random.uniform(-40, 40), 5.0), 600.0), 2)
            post_json(args.base_url, "/light", {"device": SENSOR_NODE_2, "lux": lux})

            if time.monotonic() >= next_motion_change:
                motion = not motion
                post_json(args.base_url, "/motion", {"device": SENSOR_NODE_2, "motion": motion})
                next_motion_change = time.monotonic() + random.uniform(20, 40)
        else:
            print("node 2 silent (simulating a dropped node)")

        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
