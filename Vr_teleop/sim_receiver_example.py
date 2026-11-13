#!/usr/bin/env python3
"""
sim_receiver_example.py  -  the simulation's side: receive the angles and use them.

vr_server.py sends a JSON message like this (over UDP) 30 times a second:
    {"type": "joint_command", "target_xyz": [-0.05, -0.3, 0.09], "ik_ok": true,
     "menagerie_deg": [-11.1, -96.0, 97.8, 59.9, 0.0, 57.3], "gripper": 0.0}

This example just prints the angles. To move Jack's MuJoCo arm, copy this loop
into so100_move.py and put the angles into the sim (see the bottom of the loop).

How to run:
    python sim_receiver_example.py              # terminal 1
    python vr_server.py --udp 127.0.0.1:5005    # terminal 2
"""

import json
import socket

PORT = 5005

# Open a UDP "mailbox" on port 5005 and wait for messages.
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.bind(("0.0.0.0", PORT))
print(f"Waiting for angles on port {PORT}...")

while True:
    data, sender = sock.recvfrom(65536)    # wait here until a message arrives
    msg = json.loads(data)                  # turn the JSON text back into a Python dict

    # 6 angles in degrees: Rotation, Pitch, Elbow, Wrist_Pitch, Wrist_Roll, Jaw
    angles = msg["menagerie_deg"]
    note = "" if msg["ik_ok"] else "  (out of reach, arm holding still)"
    print(angles, "gripper:", msg["gripper"], note)

    # --- To drive the MuJoCo sim (a sketch, not tested: adapt it to so100_move.py) ---
    # import numpy as np
    # data.ctrl[:6] = np.radians(angles)    # MuJoCo wants radians
