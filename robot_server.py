"""
ws_server.py — WebSocket bridge for the Kerambot / Buja 6-DOF HRI
=================================================================
Runs as a daemon thread inside buja_master (via start_in_thread), or
standalone (python3 ws_server.py) for testing without the terminal REPL.
 
The HRI client (connection_manager.py) connects to ws://BOARD_IP:8765.
All robot operations are serialised through motion_lock so the terminal
REPL and the WebSocket never conflict.
 
Emergency-stop responsiveness (v8.2)
------------------------------------
Blocking moves (home/ptp/lin/tool/joint/brake/fault_clear) now run as a
BACKGROUND asyncio task instead of being awaited inline. This keeps each
connection's read loop free to process incoming estop / jog_stop / dio
messages WHILE a move is in flight. An "estop" sets motion_lock.ABORT (which
execute_trajectory polls every waypoint and freezes on) and also commands the
PDO loop to hold the current position immediately. Previously the read loop was
parked for the whole move, so the e-stop button "queued" until the move ended.
 
Protocol note: a blocking move now acks {"msg":"started"} immediately and
sends a second {"...","done":true} message when it completes.
 
Full command reference
----------------------
{"cmd":"connect"}                          bring up / re-init EtherCAT
{"cmd":"brake","on":false}                 false = energise (brake off)
{"cmd":"brake","on":true}                  true  = de-energise (brake on)
{"cmd":"fault_clear"}                      CiA-402 fault clear + reinit
{"cmd":"home"}                             move to 0-deg home
{"cmd":"home2"}                            move to HOME2_COUNTS park pose
{"cmd":"jog","mode":"JOINT","axis":0,"dir":1}   jog one axis (fire-and-forget)
{"cmd":"jog_stop"}                         stop all jogging
{"cmd":"set_mode","mode":"JOINT|CART|TOOL"} change jog frame
{"cmd":"speed","pct":30}                   set speed 1-100%
{"cmd":"ptp","pose":[x,y,z,a,b,c]}        joint-space Cartesian move
{"cmd":"lin","pose":[x,y,z,a,b,c]}        straight-line Cartesian move
{"cmd":"joint","q":[j1..j6]}              direct joint-angle move (deg)
{"cmd":"tool","rel":[x,y,z,a,b,c]}        tool-relative move
{"cmd":"dio","ch":N,"on":true|false}       DIO channel on/off
{"cmd":"estop"}                            stop all jogging immediately
{"cmd":"zones","on":true|false}            arm/disarm restricted zones
{"cmd":"zones"}                            query zone status (boots OFF)
{"cmd":"teach","station":"P3"}             record CURRENT pose into P2..P99
{"cmd":"teach","station":"home"}           step 1: returns confirm_required +
                                           single-use token (20 s expiry)
{"cmd":"teach","station":"home","confirm":TOKEN}  step 2: protected overwrite
{"cmd":"goto","station":"P3"}              move to a taught register (blocking)
{"cmd":"stations"}                         list taught registers
 
Mode note: the HRI sends "BASE" but the engine uses "CART".
_map_mode() converts "BASE" -> "CART" on receipt. State broadcasts
send "CART" as "BASE" via _mode_out() so the HRI display stays consistent.
"""
 
import asyncio
import json
import os
import threading
import time
 
import numpy as np
 
try:
    import websockets
except ImportError:
    raise SystemExit(
        "ws_server needs the 'websockets' package:  sudo pip3 install websockets"
    )
 
import logging
logging.getLogger("websockets").setLevel(logging.CRITICAL)
 
import buja_master as bm
import motion_lock
from kinematics import read_joint_angles, counts_to_angle, fk_display
 
try:
    from safety_zones import ZONES
except Exception:
    ZONES = None
 
try:
    from stations import STATIONS, normalize as _st_normalize
except Exception:
    STATIONS = None
    _st_normalize = None
 
try:
    from dio_control import get_dio
except Exception as _e_dio:
    print(f"  [WS] dio_control import FAILED: "
          f"{type(_e_dio).__name__}: {_e_dio}")
    get_dio = None
 
try:
    from motion_lock import LOCK as _move_lock
except Exception:
    _move_lock = threading.Lock()
 
HOST      = "0.0.0.0"
PORT      = 8765
STATE_HZ  = 10
MOTION_BCAST_HZ = 2   # state rate while jogging OR a planned move runs
JOG_BCAST_HZ = MOTION_BCAST_HZ   # backward-compat alias
 
_clients  = set()
_bus      = None
_engine   = None
_dio      = None
 
# Pending confirmation for teaching the calibration home over WS.
# Single-use token, short expiry — forces a deliberate two-step action
# (the HRI shows a warning dialog between step 1 and step 2).
_home_teach = {"token": None, "exp": 0.0}
_HOME_TEACH_TTL_S = 20.0
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Mode translation  (HRI "BASE" <-> engine "CART")
# ─────────────────────────────────────────────────────────────────────────────
 
def _map_mode(m: str) -> str:
    """Translate inbound HRI mode string to engine mode string."""
    if not m:
        return "JOINT"
    m = m.upper()
    return "CART" if m == "BASE" else m
 
def _mode_out(m: str) -> str:
    """Translate engine mode string back to HRI mode string for state broadcast."""
    return "BASE" if m == "CART" else m
 
 
# ─────────────────────────────────────────────────────────────────────────────
# State broadcast
# ─────────────────────────────────────────────────────────────────────────────
 
# FK is the most expensive GIL-holding work in the broadcaster (7 matmuls +
# scipy Euler, ~ms). While the GIL is held the SCHED_FIFO PDO loop can stall
# up to sys.getswitchinterval() (5 ms) = missed cycles = a periodic jerk.
# So while motion is active we reuse the last FK result instead of solving.
_fk_cache = {"xyz": [0.0, 0.0, 0.0], "abc": [0.0, 0.0, 0.0], "t": 0.0}
 
 
def _read_state() -> dict:
    bus, engine = _bus, _engine
    if bus is None:
        return {"type": "state", "connected": False,
                "dio": _dio.states() if _dio is not None else []}
    pdo = getattr(bus, "pdo_loop", None)
    try:
        if pdo is not None and pdo.is_running:
            counts = pdo.get_actual_positions()
            q = [counts_to_angle(i, counts[i]) for i in range(bus.n)]
        else:
            q = read_joint_angles(bus)
    except Exception:
        q = [0.0] * 6
    busy = (_move_lock.locked()
            or (engine is not None and engine.is_jogging))
    now = time.monotonic()
    if busy and (now - _fk_cache["t"]) < 1.0:
        # Motion active: reuse cached XYZ/ABC (refreshed at most 1 Hz) so
        # the broadcaster never holds the GIL through an FK solve mid-jog.
        xyz, abc = _fk_cache["xyz"], _fk_cache["abc"]
    else:
        try:
            xyz, abc = fk_display(q)
        except Exception:
            xyz, abc = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
        _fk_cache["xyz"] = [float(v) for v in xyz]
        _fk_cache["abc"] = [float(v) for v in abc]
        _fk_cache["t"]  = now
        xyz, abc = _fk_cache["xyz"], _fk_cache["abc"]
 
    eng_mode = engine.mode if engine is not None else "JOINT"
    return {
        "type":         "state",
        "connected":    True,
        "motion_ready": bool(bus.motion_ready()),
        "moving":       bool(_move_lock.locked()),
        "speed":        (engine._speed_ref.get("pct", 0)
                         if engine is not None else bm.get_speed()),
        "jog_mode":     _mode_out(eng_mode),   # send "BASE" when engine says "CART"
        "jogging":      bool(engine.is_jogging) if engine is not None else False,
        "q":            [round(float(v), 3) for v in q],
        "xyz":          [round(float(v), 2) for v in xyz],
        "abc":          [round(float(v), 2) for v in abc],
        "dio":          _dio.states() if _dio is not None else [],
        "zones_on":     bool(ZONES.enabled) if ZONES is not None else False,
        "zones_n":      len(ZONES) if ZONES is not None else 0,
        "stations":     STATIONS.names() if STATIONS is not None else [],
    }
 
 
# Human-readable completion text sent to the HRI, keyed by move label.
_DONE_TEXT = {
    "lin":   "Cartesian straight-line move finished",
    "ptp":   "PTP Cartesian move finished",
    "joint": "Joint move finished",
    "tool":  "Tool move finished",
    "home":  "Home move finished",
    "home2": "Home2 (park) move finished",
    "brake": "Brake command finished",
    "fault_clear": "Fault clear finished",
}
 
 
def _done_message(cmd, ok) -> str:
    if cmd and _st_normalize is not None and _st_normalize(str(cmd)) == str(cmd) \
            and str(cmd) != "home":
        txt = f"Position {cmd} reached"
    else:
        txt = _DONE_TEXT.get(cmd, "Move finished")
    if ok is False:
        txt += " — HALTED (e-stop / fault before target)"
    return txt
 
 
async def _broadcast_state():
    was_jogging = False
    was_moving  = False
    while True:
        jogging = _engine is not None and _engine.is_jogging
        moving  = _move_lock.locked()
        if was_moving and not moving and _clients:
            # v9.6: a blocking move (terminal REPL, pendant or WS) just
            # finished — the motion lock released. Tell every HRI client
            # WHICH move it was, whether the target was reached, and the
            # reached pose. Sent AFTER the lock releases, so it never
            # competes with the waypoint executor for the GIL.
            m_cmd, m_ok = motion_lock.consume_last_move()
            st = _read_state()
            st["type"]    = "event"
            st["event"]   = "move_done"
            st["cmd"]     = m_cmd                    # "lin"/"ptp"/"joint"/...
            st["ok"]      = m_ok                     # True/False/None
            st["message"] = _done_message(m_cmd, m_ok)
            msg = json.dumps(st)
            await asyncio.gather(
                *[_safe_send(c, msg) for c in list(_clients)],
                return_exceptions=True,
            )
        was_moving = moving
        # v9.5: radio silence extended to planned moves. The broadcaster's
        # state read (FK once/second + JSON + send) holds the GIL mid-move,
        # can make the 20 Hz waypoint executor miss its 5 ms margin, and
        # shows up as a periodic jerk — same mechanism as the old HRI jog
        # jerk, same cure.
        if _clients and not jogging and not moving:
            # RADIO SILENCE while jogging: any periodic Python work on the
            # board (state read + JSON + send) momentarily holds the GIL,
            # stalls the 1 kHz PDO loop and shows up as a periodic jerk.
            # While a jog is held we send NOTHING — making the HRI jog path
            # computationally identical to the (smooth) terminal jog path.
            # The first broadcast after release refreshes the display.
            msg = json.dumps(_read_state())
            await asyncio.gather(
                *[_safe_send(c, msg) for c in list(_clients)],
                return_exceptions=True,
            )
        if was_jogging and not (jogging or moving):
            # Jog just ended — resume fast so the display catches up quickly.
            await asyncio.sleep(0.05)
        else:
            busy = jogging or _move_lock.locked()
            await asyncio.sleep(1.0 / (MOTION_BCAST_HZ if busy else STATE_HZ))
        was_jogging = jogging
 
 
async def _safe_send(ws, msg: str):
    try:
        await ws.send(msg)
    except Exception:
        _clients.discard(ws)
 
 
# ─────────────────────────────────────────────────────────────────────────────
# EtherCAT connect helper  (called in a worker thread)
# ─────────────────────────────────────────────────────────────────────────────
 
def _do_connect() -> tuple:
    global _bus, _engine
    with _move_lock:
        try:
            if _bus is not None and _bus.is_connected():
                return True, "already connected"
            logger = bm._NullLogger()
            if _bus is None:
                _bus = bm._try_connect(logger)
                if _bus is None:
                    return False, "ethercat bring-up failed (check cable/power)"
                _engine = bm._make_engine(_bus)
                _engine.resume()
                return True, "connected"
            # bus exists but link dropped -> in-process re-init
            if _bus.reinit_ethercat():
                try:
                    from config import WRAP_NORMALIZE_ON_BOOT
                except ImportError:
                    WRAP_NORMALIZE_ON_BOOT = True
                if WRAP_NORMALIZE_ON_BOOT:
                    try:
                        from kinematics import normalize_encoder_windows
                        normalize_encoder_windows(_bus)
                    except Exception:
                        pass
                return True, "reconnected"
            return False, "reinit failed"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Blocking command runner  (long operations run in a thread pool)
# ─────────────────────────────────────────────────────────────────────────────
 
def _run_blocking(cmd: str, data: dict) -> tuple:
    bus, engine = _bus, _engine
    if bus is None:
        return False, "not connected"
    with _move_lock:
        if engine is not None:
            engine.pause()
        try:
            if cmd == "brake":
                if data.get("on", True):
                    bus.brake_on()
                else:
                    bus.brake_off_csp()
 
            elif cmd == "fault_clear":
                _ok_fc = bus.fault_clear_pdo(verbose=True)
                if _ok_fc:
                    # v10.4: drives may have power-cycled (multiturn lost)
                    # — stale window offsets + a move = full extra
                    # revolution into the hard stop. Re-pick windows now.
                    try:
                        from kinematics import normalize_encoder_windows
                        normalize_encoder_windows(bus)
                    except Exception:
                        pass
 
            elif cmd == "home":
                bm.move_to_home(bus)
 
            elif cmd == "home2":
                bm.move_to_home2(bus)
 
            elif cmd == "ptp":
                p = data["pose"]
                bm.execute_cartesian_move(
                    bus, np.array(p[:3]), np.array(p[3:6]), cartesian=False)
 
            elif cmd == "lin":
                p = data["pose"]
                bm.execute_cartesian_move(
                    bus, np.array(p[:3]), np.array(p[3:6]), cartesian=True)
 
            elif cmd == "joint":
                bm.execute_joint_move(bus, list(data["q"]))
 
            elif cmd == "tool":
                r = data["rel"]
                bm.execute_tool_move(bus, np.array(r[:3]), np.array(r[3:6]))
 
            elif cmd == "goto":
                bm.move_to_station(bus, str(data["station"]))
 
            else:
                return False, f"unknown blocking cmd {cmd!r}"
 
            return True, cmd
 
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"
 
        finally:
            if engine is not None:
                engine.resume()
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Background blocking-command task
# ─────────────────────────────────────────────────────────────────────────────
 
async def _run_blocking_task(ws, cmd, data):
    """Run a blocking move off the read loop so estop / jog_stop / dio stay
    responsive while it executes. Sends a final {"done": true} when finished."""
    ok, msg = await asyncio.to_thread(_run_blocking, cmd, data)
    _lbl = cmd
    if cmd == "goto" and _st_normalize is not None:
        _lbl = _st_normalize(str(data.get("station", ""))) or cmd
    try:
        await _safe_send(ws, json.dumps(
            {"type": "ack" if ok else "error",
             "cmd": cmd, "msg": msg,
             "message": _done_message(_lbl, None) if ok else msg,
             "done": True}))
    except Exception:
        pass
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Per-message dispatch
# ─────────────────────────────────────────────────────────────────────────────
 
_BLOCKING_CMDS = frozenset(
    {"brake", "fault_clear", "home", "home2", "ptp", "lin", "joint", "tool",
     "goto"}
)
 
async def _handle(ws, data: dict):
    cmd    = data.get("cmd")
    engine = _engine
    bus    = _bus
 
    # ── fast non-blocking commands ───────────────────────────────────────────
 
    if cmd == "jog":
        if bus is None or engine is None:
            return {"type": "error", "msg": "not connected"}
        if not bus.motion_ready():
            return {"type": "error", "msg": "brakes on — run brake off first"}
        mode = _map_mode(data.get("mode", "JOINT"))
        if mode != engine.mode:
            engine.set_mode(mode)
        # State-switch model: latch the jog until an explicit jog_stop.
        # The 1 kHz PDO loop integrates velocity locally, so WiFi latency
        # and packet timing can no longer appear in the motion.
        engine.jog(int(data["axis"]), int(data.get("dir", 1)), latch=True)
        return None   # high-rate: no ack
 
    if cmd in ("jog_stop", "estop"):
        if cmd == "estop":
            motion_lock.ABORT.set()            # interrupt any running move
        if engine is not None:
            engine.stop()                      # stop jogging
        if cmd == "estop" and bus is not None: # freeze drives immediately too
            pdo = getattr(bus, "pdo_loop", None)
            if pdo is not None and pdo.is_running:
                try:
                    pdo.set_targets(pdo.get_last_commands(), interp_steps=1)
                except Exception:
                    pass
        return {"type": "ack", "cmd": cmd}
 
    if cmd == "zones":
        # {"cmd":"zones","on":true|false} arm/disarm enforcement,
        # {"cmd":"zones"} query. Zones always boot OFF; this (or the CLI
        # 'zone on') is the deliberate arming action.
        if ZONES is None:
            return {"type": "error", "msg": "safety_zones module unavailable"}
        if "on" in data:
            if data["on"]:
                ZONES.enable()
            else:
                ZONES.disable()
        return {"type": "ack", "cmd": cmd,
                "on": bool(ZONES.enabled), "n": len(ZONES)}
 
    if cmd == "set_mode":
        if engine is not None:
            engine.set_mode(_map_mode(data.get("mode", "JOINT")))
        return {"type": "ack", "cmd": cmd}
 
    if cmd == "speed":
        pct = max(1, min(100, int(data["pct"])))
        # Write the SAME dict the running jog engine reads. buja_master is
        # imported here under its module name but ALSO runs as __main__, so
        # bm._speed is a different object from the engine's __main__._speed;
        # bm.set_speed() alone never reaches the engine.
        if engine is not None:
            engine._speed_ref["pct"] = pct
        bm.set_speed(pct)
        return {"type": "ack", "cmd": cmd}
 
    if cmd == "dio":
        global _dio
        if _dio is None and get_dio is not None:
            # Lazy retry: startup init may have failed (RPMsg device not
            # bound yet, etc). Surface the REAL error, not a generic msg.
            try:
                _dio = get_dio()
                _dio.all_idle()
            except Exception as e:
                _dio = None
                return {"type": "error",
                        "msg": f"DIO init failed: {type(e).__name__}: {e}"}
        if _dio is None:
            return {"type": "error",
                    "msg": "DIO unavailable — dio_control import failed, "
                           "see server terminal at startup"}
        try:
            if "led" in data:
                # Raw firmware LED access (bypasses the channel map):
                # {"cmd":"dio","led":N,"on":b} or {"cmd":"dio","led":N,"toggle":true}
                if data.get("toggle"):
                    st = _dio.toggle_raw(int(data["led"]))
                else:
                    st = _dio.set_raw(int(data["led"]),
                                      bool(data.get("on", False)))
                return {"type": "ack", "cmd": cmd,
                        "led": int(data["led"]), "state": bool(st)}
            ch = int(data["ch"])
            if data.get("toggle"):
                st = _dio.toggle(ch)          # flip and report new state
            else:
                st = _dio.set(ch, bool(data.get("on", False)))
            return {"type": "ack", "cmd": cmd, "ch": ch, "state": bool(st)}
        except Exception as e:
            return {"type": "error", "msg": f"DIO error: {e}"}
 
    # ── EtherCAT connect ──────────────────────────────────────────────────────
 
    if cmd == "connect":
        if _move_lock.locked():
            return {"type": "error", "msg": "busy — a move is running"}
        ok, msg = await asyncio.to_thread(_do_connect)
        return {"type": "ack" if ok else "error", "cmd": cmd, "msg": msg}
 
    # ── position registers (teach / stations) ─────────────────────────────
 
    if cmd == "teach":
        # Record the CURRENT robot position into a register. Instant (no
        # motion). 'home' is refused here by design — the calibration home
        # can only be re-taught from the robot terminal with CONFIRM.
        if STATIONS is None:
            return {"type": "error", "msg": "stations module unavailable"}
        if bus is None:
            return {"type": "error", "msg": "not connected"}
        if _move_lock.locked():
            return {"type": "error",
                    "msg": "busy — cannot teach while a move is running"}
        name = str(data.get("station", ""))
        if _st_normalize is not None and _st_normalize(name) == "home":
            # SAFETY PATH for the calibration home: never a one-tap write.
            # Step 1 (no/invalid token): issue a single-use challenge token
            #   with the position that WOULD be recorded, so the operator
            #   confirms knowingly. Nothing is written.
            # Step 2 (valid, unexpired token): perform the protected teach.
            import secrets
            now = time.monotonic()
            tok = data.get("confirm")
            if (tok and _home_teach["token"]
                    and tok == _home_teach["token"]
                    and now <= _home_teach["exp"]):
                _home_teach["token"] = None            # single use
                ok, msg = bm.teach_station(bus, "home", allow_home=True)
                return {"type": "ack" if ok else "error", "cmd": cmd,
                        "station": "home", "msg": msg,
                        "stations": STATIONS.names()}
            if tok:   # wrong or expired token — restart the flow
                _home_teach["token"] = None
                return {"type": "error", "cmd": cmd, "station": "home",
                        "msg": "home-teach confirmation expired or invalid — "
                               "request it again"}
            try:
                _q_now = _read_state().get("q")
            except Exception:
                _q_now = None
            _home_teach["token"] = secrets.token_hex(4)
            _home_teach["exp"]   = now + _HOME_TEACH_TTL_S
            return {"type": "ack", "cmd": cmd, "station": "home",
                    "confirm_required": True,
                    "confirm_token": _home_teach["token"],
                    "expires_s": _HOME_TEACH_TTL_S,
                    "q": ([round(float(v), 3) for v in _q_now]
                          if _q_now is not None else None),
                    "msg": "'home' is the calibration reference used by ALL "
                           "calculations. Confirm within "
                           f"{_HOME_TEACH_TTL_S:.0f} s to overwrite it with "
                           "the CURRENT position."}
        ok, msg = bm.teach_station(bus, name, allow_home=False)
        return {"type": "ack" if ok else "error", "cmd": cmd,
                "station": (_st_normalize(name) if _st_normalize else name),
                "msg": msg, "stations": STATIONS.names()}
 
    if cmd == "stations":
        if STATIONS is None:
            return {"type": "error", "msg": "stations module unavailable"}
        return {"type": "ack", "cmd": cmd, "stations": STATIONS.names()}
 
    # ── blocking motion / brake / fault clear ─────────────────────────────────
 
    if cmd in _BLOCKING_CMDS:
        if _move_lock.locked():
            return {"type": "error", "msg": "busy — a move is already running"}
        if cmd == "goto":
            # Validate the register BEFORE dispatch so an untaught / bad
            # name is an immediate error, not a false "done" ack.
            if STATIONS is None or _st_normalize is None:
                return {"type": "error", "msg": "stations module unavailable"}
            _n = _st_normalize(str(data.get("station", "")))
            if _n is None:
                return {"type": "error",
                        "msg": f"invalid register {data.get('station')!r} — "
                               f"use P2..P99"}
            if _n not in ("home", "P2") and not STATIONS.has(_n):
                return {"type": "error",
                        "msg": f"{_n} is not taught — drive there and use "
                               f"teach first"}
            data = dict(data); data["station"] = _n
        # Run in the background so the read loop stays free to process
        # estop / jog_stop / dio while the move is in flight. A second
        # {"done": true} message is sent when the move finishes.
        asyncio.create_task(_run_blocking_task(ws, cmd, data))
        return {"type": "ack", "cmd": cmd, "msg": "started"}
 
    return {"type": "error", "msg": f"unknown cmd {cmd!r}"}
 
 
# ─────────────────────────────────────────────────────────────────────────────
# WebSocket connection handler
# ─────────────────────────────────────────────────────────────────────────────
 
async def _serve(ws):
    _clients.add(ws)
    try:
        # Send current state immediately on connect
        await ws.send(json.dumps(_read_state()))
        async for raw in ws:
            try:
                data = json.loads(raw)
            except Exception:
                await ws.send(json.dumps({"type": "error", "msg": "bad json"}))
                continue
            try:
                reply = await _handle(ws, data)
            except Exception as e:
                reply = {"type": "error", "msg": f"{type(e).__name__}: {e}"}
            if reply is not None:
                await ws.send(json.dumps(reply))
    finally:
        _clients.discard(ws)
        # Safety: if the jogging client disconnects, stop the robot
        if _engine is not None:
            _engine.stop()
 
 
# ─────────────────────────────────────────────────────────────────────────────
# asyncio entry point
# ─────────────────────────────────────────────────────────────────────────────
 
async def _amain():
    print(f"  [WS] serving on ws://{HOST}:{PORT}")
    async with websockets.serve(_serve, HOST, PORT):
        await _broadcast_state()
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Public API used by buja_master
# ─────────────────────────────────────────────────────────────────────────────
 
def attach(bus, engine):
    """Point the bridge at an already-connected bus/engine.
    Call this when embedding inside buja_master (shares lifecycle)."""
    global _bus, _engine
    _bus    = bus
    _engine = engine
 
 
def start_in_thread(bus, engine):
    """
    Start the WS server as a daemon thread sharing buja_master's bus + engine.
    This is the normal call path — buja_master.main() calls this after
    EtherCAT comes up.  The thread owns nothing: buja_master handles
    connect / brake_on / disconnect.  motion_lock serialises moves.
    """
    global _bus, _engine, _dio
    attach(bus, engine)
    if get_dio is not None and _dio is None:
        try:
            _dio = get_dio()
            _dio.all_idle()
        except Exception as e:
            print(f"  [WS] DIO unavailable: {e}")
            _dio = None
    t = threading.Thread(
        target=lambda: asyncio.run(_amain()),
        daemon=True,
        name="ws_server",
    )
    t.start()
    return t
 
 
# ─────────────────────────────────────────────────────────────────────────────
# Standalone entry point  (python3 ws_server.py)
# ─────────────────────────────────────────────────────────────────────────────
 
def main():
    global _bus, _engine, _dio
 
    try:
        os.sched_setaffinity(0, {0})
        print("  [WS][RT] Main pinned to core 0 (EtherCAT 1 kHz loop on core 1).")
    except Exception as e:
        print(f"  [WS][RT] affinity pin failed: {e}")
 
    logger = bm._NullLogger()
 
    if get_dio is not None:
        try:
            _dio = get_dio()
            _dio.all_idle()
        except Exception as e:
            print(f"  [WS] DIO unavailable: {e}")
            _dio = None
 
    _bus = bm._try_connect(logger)
    if _bus is None:
        print("  [WS] No EtherCAT — use the HRI CONNECT button once the cable is up.")
    else:
        _engine = bm._make_engine(_bus)
        _engine.resume()
 
    try:
        asyncio.run(_amain())
    except KeyboardInterrupt:
        pass
    finally:
        if _engine is not None:
            _engine.shutdown()
        if _bus is not None:
            try:
                _bus.brake_on(verbose=True)
            except Exception:
                pass
            try:
                _bus.disconnect()
            except Exception:
                pass
 
 
if __name__ == "__main__":
    main()