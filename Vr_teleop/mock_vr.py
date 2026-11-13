#!/usr/bin/env python3
"""
mock_vr.py  -  pretend to be the Quest controller, so you can test without a headset.

It sends vr_server.py the SAME kind of message that index.html sends:
  - grip is held the whole time, so the arm follows the "hand",
  - the "hand" moves in a 20 cm circle,
  - the trigger switches between pulled and released every 3 seconds.

How to run (with vr_server.py already running in another terminal):
    python mock_vr.py
    python mock_vr.py --seconds 10
    python mock_vr.py --url https://127.0.0.1:8000     # if the server uses --https
"""

import argparse
import json
import math
import ssl
import time
import urllib.request

parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://127.0.0.1:8000")
parser.add_argument("--seconds", type=float, default=20)
args = parser.parse_args()

# Our server's https certificate is self-made, so skip checking it (fine for local testing).
no_cert_check = ssl._create_unverified_context()

start_time = time.time()
count = 0

while time.time() - start_time < args.seconds:
    t = time.time() - start_time    # seconds since we started

    # A fake hand position (meters, VR directions: +x right, +y up, -z forward).
    # It starts at chest height (1.2 m) and 40 cm in front, then goes around a circle.
    x = 0.10 * math.sin(t)
    y = 1.2
    z = -0.4 + 0.10 * (math.cos(t) - 1)

    # Trigger: released for 3 seconds, pulled for 3 seconds, and so on.
    trigger = 1.0 if int(t / 3) % 2 == 1 else 0.0

    message = {
        "type": "vr_controller",
        "pos": [x, y, z],
        "trigger": trigger,
        "grip": 1.0,
        "buttons": {"a": False, "b": False},
    }

    # Send it to the server, the same way the headset does (an HTTP POST to /vr).
    request = urllib.request.Request(args.url + "/vr", data=json.dumps(message).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(request, context=no_cert_check, timeout=5).close()
    except OSError as err:
        print(f"Can't reach the server at {args.url} ({err}).")
        print("Is vr_server.py running in ANOTHER terminal? Start it first, wait for")
        print("'Waiting for the controller...', then run mock_vr.py again.")
        raise SystemExit(1)

    count += 1
    time.sleep(1 / 30)     # 30 messages per second, like the headset

print(f"Sent {count} fake controller messages.")
