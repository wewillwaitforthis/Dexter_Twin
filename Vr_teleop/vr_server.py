#!/usr/bin/env python3
"""
vr_server.py  -  move the SO100 arm with a VR controller.

THE BIG PICTURE
    Quest headset  --(JSON: where is the controller?)-->  THIS FILE  --(JSON: joint angles)-->  sim

    1. The headset web page (index.html) sends us the controller position
       about 30 times a second.
    2. We turn "how far did the hand move" into "where should the gripper go".
    3. We ask the IK code (so100_ik.py) which joint angles put the gripper there.
    4. We print the angles and, if asked, send them to the simulation.

HOW TO RUN
    python vr_server.py                         # just print the angles
    python vr_server.py --udp 127.0.0.1:5005    # also send them to the sim
    python vr_server.py --https                 # needed if the Quest connects over Wi-Fi

    No headset? Run   python mock_vr.py   in a second terminal. It pretends to be one.
"""

import argparse
import json
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

# We need our IK code (so100_ik.py + so100_tcp.urdf + assets/).
# Easiest: copy them into THIS folder. Otherwise we also look in a "so100_ik" or "URDF"
# folder next to this one. The first place that has so100_ik.py wins.
THIS_FOLDER = os.path.dirname(os.path.abspath(__file__))
IK_FOLDER = THIS_FOLDER
for place in [THIS_FOLDER,
              os.path.join(THIS_FOLDER, "..", "so100_ik"),
              os.path.join(THIS_FOLDER, "..", "URDF")]:
    if os.path.exists(os.path.join(place, "so100_ik.py")):
        IK_FOLDER = place
        break
sys.path.insert(0, IK_FOLDER)
import so100_ik  # noqa: E402  (this import has to come after the line above)


# =============================================================================
# SETTINGS  (change these to tune how the arm feels)
# =============================================================================

# Where the gripper starts, in meters. The arm reaches toward -Y, and +Z is up.
HOME_POSITION = np.array([0.0, -0.25, 0.10])

# A starting guess for the joint angles (radians), so IK picks a sensible pose.
HOME_ANGLES = {"shoulder_pan": 0.0, "shoulder_lift": 1.5, "elbow_flex": -1.5,
               "wrist_flex": 0.0, "wrist_roll": 0.0, "gripper": 0.0}

# 0.5 means: move your hand 10 cm and the arm moves 5 cm. Smaller = more precise.
HAND_TO_ARM_SCALE = 0.5

# A safety box. The gripper target is never allowed outside it (meters).
#                       x      y      z
SAFE_BOX_MIN = np.array([-0.30, -0.40, 0.01])   # z = 0.01 keeps it above the table
SAFE_BOX_MAX = np.array([0.30, -0.08, 0.35])

# Gripper joint angle (radians) when open and when closed.
# I GUESSED which way is open: check in the sim and swap the numbers if it's backwards.
GRIPPER_OPEN_ANGLE = 1.0
GRIPPER_CLOSED_ANGLE = 0.0

# How many times per second we update the arm.
UPDATES_PER_SECOND = 30


# =============================================================================
# STEP 1: TURN A VR HAND MOVEMENT INTO A ROBOT MOVEMENT
# =============================================================================

def vr_to_robot(vr_move):
    """
    VR and the robot use different directions for x, y and z:

        VR (WebXR):   +x = right   +y = up         -z = forward (away from you)
        Robot (URDF): +z = up      the arm reaches toward -Y

    If you stand BEHIND the robot, looking the way it reaches, then:
        your right   = robot -X
        your forward = robot -Y
        your up      = robot +Z

    So we just shuffle the numbers around (and flip some signs).
    If left/right feels mirrored when you try it, remove the minus sign on robot_x.
    """
    vr_x, vr_y, vr_z = vr_move
    robot_x = -vr_x
    robot_y = vr_z
    robot_z = vr_y
    return np.array([robot_x, robot_y, robot_z])


# =============================================================================
# STEP 2: THE ARM CONTROLLER (remembers where the arm is, and moves it)
# =============================================================================

class ArmController:
    """
    "Clutch" control, like lifting a mouse off the desk:
      - While you HOLD the grip button, the arm copies your hand movements.
      - Let go, move your hand somewhere comfy, grab again, and keep going.

    When you press grip we write down two things:
        hand_start = where your hand was
        arm_start  = where the gripper was
    Then on every update:
        new target = arm_start + SCALE * (how far the hand moved since then)

    Only the CHANGE in hand position matters, so we never need to know
    where the headset is compared to the robot.
    """

    def __init__(self, urdf_file):
        # Read the robot description (joint positions, axes and limits) from the URDF.
        self.robot_chain = so100_ik.load_chain(urdf_file)
        self.hand_start = None      # None means "grip is not held"
        self.arm_start = None
        self.go_home()

    def go_home(self):
        """Put the gripper back at HOME_POSITION."""
        angles, error, solved = so100_ik.ik(self.robot_chain, HOME_POSITION, q_init=HOME_ANGLES)
        self.joint_angles = angles             # dict: joint name -> angle in radians
        self.target = HOME_POSITION.copy()     # where the gripper is now (x, y, z)
        self.reachable = solved

    def update(self, msg):
        """Called once per controller message. Moves the arm and returns the result."""

        # --- The B button sends the arm home ---
        if msg["buttons"].get("b"):
            self.go_home()
            self.hand_start = None

        hand_position = np.array(msg["pos"])
        grip_held = msg["grip"] > 0.5      # grip is 0.0 (released) to 1.0 (fully squeezed)

        if grip_held:
            # Grip was JUST pressed: write down where the hand and the arm are right now.
            if self.hand_start is None:
                self.hand_start = hand_position
                self.arm_start = self.target.copy()

            # How far has the hand moved since grip was pressed? (in VR directions)
            hand_moved = hand_position - self.hand_start

            # Turn that into a new gripper target (in robot directions).
            new_target = self.arm_start + HAND_TO_ARM_SCALE * vr_to_robot(hand_moved)

            # Keep the target inside the safety box.
            new_target = np.clip(new_target, SAFE_BOX_MIN, SAFE_BOX_MAX)

            # Ask IK for joint angles. We start from the CURRENT angles and only try once
            # (seeds=1). That makes it fast (about 1 ms) and stops the arm from suddenly
            # flipping to a different pose (elbow up vs elbow down).
            angles, error, solved = so100_ik.ik(self.robot_chain, new_target,
                                                q_init=self.joint_angles, seeds=1)
            if solved:
                self.joint_angles = angles
                self.target = new_target
            # If it's NOT solved (out of reach), we keep the old angles: the arm holds still.
            self.reachable = solved
        else:
            # Grip released: forget the starting points, the arm stays where it is.
            self.hand_start = None

        # --- The trigger closes the gripper (0.0 = not pulled, 1.0 = fully pulled) ---
        trigger = msg["trigger"]
        self.joint_angles["gripper"] = GRIPPER_OPEN_ANGLE + trigger * (GRIPPER_CLOSED_ANGLE - GRIPPER_OPEN_ANGLE)

        return self.make_message(trigger)

    def make_message(self, trigger):
        """Pack the result into a JSON-ready dict for the sim."""
        return {
            "type": "joint_command",
            "target_xyz": [round(v, 4) for v in self.target.tolist()],   # .tolist() = numpy -> plain numbers
            "ik_ok": bool(self.reachable),
            # 6 angles in degrees, in the order Jack's MuJoCo model wants:
            # Rotation, Pitch, Elbow, Wrist_Pitch, Wrist_Roll, Jaw
            "menagerie_deg": [round(a, 2) for a in so100_ik.to_menagerie_deg(self.joint_angles)],
            "gripper": round(trigger, 3),       # 0 = open, 1 = closed
        }


# =============================================================================
# STEP 3: THE WEB SERVER (talks to the headset)
# =============================================================================
# The headset sends messages over HTTP, just like a browser loading a website.
# The newest message is saved here, and the control loop (step 4) picks it up.

newest_message = None
message_lock = threading.Lock()   # stops two threads using newest_message at the same time


class WebHandler(BaseHTTPRequestHandler):

    def do_GET(self):
        """The headset asks for the page: send it index.html."""
        with open(os.path.join(THIS_FOLDER, "index.html"), "rb") as f:
            page = f.read()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self):
        """The headset sends a controller message: save it."""
        global newest_message
        length = int(self.headers.get("Content-Length", 0))
        try:
            msg = json.loads(self.rfile.read(length))
        except json.JSONDecodeError:
            self.send_error(400, "not valid JSON")
            return
        with message_lock:
            newest_message = msg
        self.send_response(204)    # 204 = "got it, nothing to send back"
        self.end_headers()

    def log_message(self, *args):
        pass    # don't print a line for every request (30 per second is too many)


# =============================================================================
# STEP 4: THE CONTROL LOOP (runs forever, 30 times a second)
# =============================================================================

def control_loop(arm, udp_address):
    udp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    last_handled = None
    last_print_time = 0

    while True:
        with message_lock:
            msg = newest_message

        # Only do work if a NEW message has arrived since last time.
        if msg is not None and msg is not last_handled:
            last_handled = msg
            result = arm.update(msg)

            # Send the result to the sim. UDP = a quick "fire and forget" network message.
            # If one gets lost it doesn't matter, because the next one comes 1/30 s later.
            if udp_address:
                udp_socket.sendto(json.dumps(result).encode(), udp_address)

            # Print a status line 5 times a second (not 30, so you can read it).
            if time.time() - last_print_time > 0.2:
                last_print_time = time.time()
                moving = "MOVING" if arm.hand_start is not None else "idle  "
                status = "OK" if result["ik_ok"] else "OUT OF REACH (holding still)"
                print(f"[{moving}] target={result['target_xyz']}  {status}  "
                      f"angles={result['menagerie_deg']}  gripper={result['gripper']}", flush=True)

        time.sleep(1 / UPDATES_PER_SECOND)


# =============================================================================
# START EVERYTHING
# =============================================================================

def main():
    parser = argparse.ArgumentParser(description="Move the SO100 arm with a VR controller.")
    parser.add_argument("--urdf", default=os.path.join(IK_FOLDER, "so100_tcp.urdf"))
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--udp", help="where to send angles, e.g. 127.0.0.1:5005")
    parser.add_argument("--https", action="store_true", help="use https (Quest over Wi-Fi)")
    args = parser.parse_args()

    # "127.0.0.1:5005" -> ("127.0.0.1", 5005)
    udp_address = None
    if args.udp:
        host, port = args.udp.split(":")
        udp_address = (host, int(port))

    arm = ArmController(args.urdf)

    # Run the control loop in the background ("daemon" = it stops when the program stops).
    threading.Thread(target=control_loop, args=(arm, udp_address), daemon=True).start()

    # Start the web server. 0.0.0.0 means "accept connections from other devices too".
    server = ThreadingHTTPServer(("0.0.0.0", args.port), WebHandler)

    # The Quest only allows VR on secure (https) pages, or on "localhost" (USB cable + adb reverse).
    # For Wi-Fi we make a self-signed certificate. The Quest warns once; tap Advanced -> Proceed.
    if args.https:
        cert = os.path.join(THIS_FOLDER, "cert.pem")
        key = os.path.join(THIS_FOLDER, "key.pem")
        if not os.path.exists(cert):
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "365",
                            "-keyout", key, "-out", cert, "-subj", "/CN=dextertwin"], check=True)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)

    scheme = "https" if args.https else "http"
    print(f"Server running. On the Quest open {scheme}://<this laptop's IP>:{args.port}")
    print(f"(With a USB cable and 'adb reverse tcp:{args.port} tcp:{args.port}', open {scheme}://localhost:{args.port})")
    if udp_address:
        print(f"Sending angles to the sim at {args.udp}")
    print("Waiting for the controller... (Ctrl+C to stop)")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
