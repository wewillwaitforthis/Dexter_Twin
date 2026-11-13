# Dextertwin VR teleop

Move your hand with a Meta Quest controller, and the SO100 arm follows.

```
index.html (Quest Browser)  --JSON-->  vr_server.py (laptop)  --JSON-->  sim_receiver_example.py (sim)
  "where is the controller?"             runs the IK                       "here are the joint angles"
                                    ^
                           mock_vr.py (fake headset for testing)
```

Python needs only **numpy**. `vr_server.py` uses `../so100_ik/so100_ik.py`, so keep the two folders next to each other:

```
vr_teleop/   index.html  vr_server.py  mock_vr.py  sim_receiver_example.py
so100_ik/    so100_ik.py  so100_tcp.urdf  assets/
```

## Reading the code

Read the files in this order. Each one starts with a comment saying what it does, and is split into numbered steps.

1. **`mock_vr.py`** (60 lines): the simplest one. It shows exactly what a controller message looks like.
2. **`index.html`**: the real headset version of the same thing.
3. **`vr_server.py`**: the brain. Read the SETTINGS first, then STEP 1 to STEP 4.
4. **`sim_receiver_example.py`**: what the sim does with the result.

## Controls

| Right controller | What the arm does |
|---|---|
| Hold **grip** (side button) | Arm copies your hand. Let go to stop (like lifting a mouse off the desk) |
| **Trigger** | Closes the gripper (half pull = half closed) |
| **B** | Arm goes back home |

## 1. Test without a headset

Three terminals, all in `vr_teleop/`:

```bash
python sim_receiver_example.py              # 1. pretend sim: prints the angles it receives
python vr_server.py --udp 127.0.0.1:5005    # 2. the server
python mock_vr.py                           # 3. fake controller: moves in a circle, squeezes the trigger
```

The server prints lines like:

```
[MOVING] target=[-0.048, -0.314, 0.1]  OK  angles=[-10.13, -95.72, 96.44, 55.81, 0.0, 57.3]  gripper=0.0
```

**Debugging tip:** in VS Code, put a breakpoint inside `ArmController.update()` in `vr_server.py`, run it with the debugger, then start `mock_vr.py`. You can watch `hand_moved` and `new_target` change on every message.

## 2. Use the real Quest

The Quest only allows VR on `https://` pages or on `localhost`. Pick one:

**A. USB cable (easiest).** Turn on developer mode on the Quest, plug it in, then run:

```bash
adb reverse tcp:8000 tcp:8000
python vr_server.py --udp 127.0.0.1:5005
```
In the Quest Browser, open `http://localhost:8000` and press **Enter VR** (or **Enter passthrough** to see the real robot).

**B. Wi-Fi.** Put the laptop and the Quest on the same network (campus Wi-Fi may block this, but a phone hotspot works). Then run:

```bash
python vr_server.py --https --udp 127.0.0.1:5005
```
Open `https://<laptop IP>:8000`. The Quest warns about the certificate once: tap *Advanced → Proceed*.

Once you are inside VR you can't see the page, so watch the server terminal.

## The two JSON messages

Headset → server (`index.html` and `mock_vr.py` send this):

```json
{"type": "vr_controller", "pos": [0.1, 1.2, -0.4], "trigger": 0.0, "grip": 1.0,
 "buttons": {"a": false, "b": false}}
```

Server → sim (`vr_server.py` sends this, over UDP):

```json
{"type": "joint_command", "target_xyz": [-0.048, -0.314, 0.1], "ik_ok": true,
 "menagerie_deg": [-10.13, -95.72, 96.44, 55.81, 0.0, 57.3], "gripper": 0.0}
```

`menagerie_deg` has 6 angles in the order Jack's MuJoCo model uses: Rotation, Pitch, Elbow, Wrist_Pitch, Wrist_Roll, Jaw. This format is a proposal, so agree on it with Jack.

## Things to tune (SETTINGS at the top of `vr_server.py`)

- `GRIPPER_OPEN_ANGLE / GRIPPER_CLOSED_ANGLE`: I guessed which one is open. Check in the sim.
- `HAND_TO_ARM_SCALE`: 0.5 means 10 cm of hand movement gives 5 cm of arm movement.
- `SAFE_BOX_MIN / MAX`: the gripper target never leaves this box.
- If left and right feel mirrored, remove the minus sign in `vr_to_robot()`.

## Next steps

- **Wrist twist → wrist_roll**: also send the controller's orientation (`pose.transform.orientation`).
- **Hand tracking**: a comment in `index.html` shows where to read finger joints. A thumb-to-index pinch could replace the trigger.
