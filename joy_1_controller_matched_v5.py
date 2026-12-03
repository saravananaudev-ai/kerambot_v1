import sys
import json
import asyncio
import threading
import serial
import re
import time
from datetime import datetime

# PyQt6 Imports
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QLineEdit, QGroupBox, QTextEdit, QGridLayout,
    QFrame
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QObject, pyqtSlot
from PyQt6.QtGui import QFont, QColor, QTextCursor

import websockets

# ============================================================
# WEBSOCKET CLIENT THREAD
# ============================================================
class RobotWebsocketClient(QObject):
    """
    Joystick-side equivalent of controller_page.py's WSClient.
    Startup is acknowledged in sequence; normal RX and TX then run concurrently.
    """
    log_signal = pyqtSignal(str)
    connection_status_signal = pyqtSignal(bool)
    state_signal = pyqtSignal(dict)
    ack_signal = pyqtSignal(dict)

    def __init__(self, uri="ws://192.168.1.200:8765"):
        super().__init__()
        self.uri = uri
        self.loop = None
        self.cmd_queue = None
        self.is_running = False
        self.is_connected = False       # WebSocket + startup sequence completed
        self.arm_connected = False      # EtherCAT/arm state reported by server
        self.motion_ready = False
        self.ws_thread = None

    def start(self):
        if self.is_running:
            self.log_signal.emit("⚠️ Robot connection is already running.")
            return
        self.is_running = True
        self.ws_thread = threading.Thread(
            target=self._run_event_loop, name="RobotWebSocket", daemon=True
        )
        self.ws_thread.start()

    def _run_event_loop(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.cmd_queue = asyncio.Queue()
        try:
            self.loop.run_until_complete(self._async_main())
        finally:
            try:
                pending = asyncio.all_tasks(self.loop)
                for task in pending:
                    task.cancel()
                if pending:
                    self.loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True)
                    )
            except Exception:
                pass
            self.loop.close()
            self.loop = None
            self.cmd_queue = None

    async def _execute_startup_sequence(self, ws):
        """Use the same initialization order as controller_page.py.

        The controller page releases the brakes during startup and waits for
        the brake command's final ``done`` acknowledgement before setting mode.
        Keep this sequence serialized so jog commands cannot race initialization.
        """
        commands = [
            ({"cmd": "connect"}, "connect", "Initializing EtherCAT / arm connection..."),
            ({"cmd": "fault_clear"}, "fault_clear", "Clearing robot faults..."),
            ({"cmd": "brake", "on": False}, "brake", "Releasing robot brakes..."),
            ({"cmd": "set_mode", "mode": "JOINT"}, "set_mode", "Setting JOINT mode..."),
        ]

        for payload, expected_cmd, description in commands:
            completed = False
            max_attempts = 3

            for attempt in range(1, max_attempts + 1):
                if not self.is_running:
                    return False

                self.log_signal.emit(f"🔄 {description} (attempt {attempt}/{max_attempts})")
                self.log_signal.emit(f"📤 {json.dumps(payload)}")
                if expected_cmd == "brake":
                    # The backend's final brake ACK often omits the `on` field;
                    # retain the requested state so the ACK handler can resolve it.
                    self.pending_brake = False
                await ws.send(json.dumps(payload))

                deadline = asyncio.get_running_loop().time() + 5.0
                while self.is_running and asyncio.get_running_loop().time() < deadline:
                    remaining = max(0.1, deadline - asyncio.get_running_loop().time())
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                        data = json.loads(raw)
                    except asyncio.TimeoutError:
                        break
                    except (json.JSONDecodeError, TypeError) as exc:
                        self.log_signal.emit(f"⚠️ Invalid startup response: {exc}")
                        continue

                    # The backend emits both `state` and `event` packets
                    # with connected/motion_ready fields. Consume either.
                    if any(key in data for key in ("connected", "ecat_state", "motion_ready")):
                        self._update_connection_state(data)
                        self.state_signal.emit(data)

                    if data.get("type") in ("state", "event"):
                        continue

                    if data.get("type") == "error":
                        self.ack_signal.emit(data)
                        self.log_signal.emit(
                            f"❌ Startup command {expected_cmd} rejected: {data.get('msg', data)}"
                        )
                        # A backend error is not an ACK timeout. Do not keep
                        # sending the same command indefinitely.
                        return False

                    self.ack_signal.emit(data)
                    if data.get("cmd") != expected_cmd:
                        continue

                    success = (
                        data.get("type") == "ack"
                        or data.get("status") == "success"
                    )
                    if success:
                        # Controller page waits for `done=True` for operations
                        # that execute asynchronously (fault clear and brake).
                        if expected_cmd in ("fault_clear", "brake") and data.get("done") is not True:
                            # The ACK was already forwarded above. `started` is
                            # intermediate; wait for the final done=True packet.
                            continue

                        if expected_cmd == "brake":
                            # Brake `on=False` means released.
                            self.pending_brake = False
                            self.brake_locked = False

                        self.log_signal.emit(f"✅ {expected_cmd} acknowledged.")
                        completed = True
                        break

                    self.log_signal.emit(
                        f"❌ {expected_cmd} rejected: {data.get('msg', data)}"
                    )
                    return False

                if completed:
                    break

                if attempt < max_attempts:
                    self.log_signal.emit(
                        f"⏳ No ACK for {expected_cmd}; retrying in 1 second..."
                    )
                    await asyncio.sleep(1.0)

            if not completed:
                self.log_signal.emit(
                    f"❌ Startup stopped: no successful ACK for {expected_cmd}."
                )
                return False

        # Startup included the controller_page.py brake-off command.
        self.brake_locked = False
        self.pending_brake = None
        self.log_signal.emit(
            "✅ Startup complete. Brake release acknowledged; verify arm status "
            "before jogging."
        )
        return self.is_running

    def _update_connection_state(self, data):
        # Server state schema can vary; only update fields it actually sends.
        if "connected" in data:
            self.arm_connected = bool(data.get("connected"))
        elif "ecat_state" in data:
            self.arm_connected = str(data.get("ecat_state")).lower() not in (
                "disconnected", "offline", "fault", "error"
            )
        if "motion_ready" in data:
            self.motion_ready = bool(data.get("motion_ready"))

    async def _async_main(self):
        while self.is_running:
            self.log_signal.emit(f"Connecting WS -> {self.uri}")
            try:
                async with websockets.connect(
                    self.uri, ping_interval=5, ping_timeout=5, close_timeout=2
                ) as ws:
                    self.log_signal.emit("✅ WebSocket transport connected.")

                    startup_ok = await self._execute_startup_sequence(ws)
                    if not startup_ok or not self.is_running:
                        if self.is_running:
                            self.log_signal.emit(
                                "❌ Robot initialization failed. Connection attempt stopped; "
                                "check the backend/arm and press Connect to retry."
                            )
                            self.is_running = False
                        break

                    self.is_connected = True
                    self.connection_status_signal.emit(True)
                    self.brake_locked = False
                    self.pending_brake = None
                    # RobotWebsocketClient runs in its own worker thread and must
                    # never access MainWindow widgets directly. Notify the GUI
                    # through the queued Qt signal instead.
                    self.state_signal.emit({"_brake_locked": False, "_startup_complete": True})
                    self.log_signal.emit(
                        "✅ Robot session initialized. Brake is RELEASED (controller_page startup sequence)."
                    )

                    receiver = asyncio.create_task(self._receive_loop(ws))
                    try:
                        while self.is_running and self.is_connected:
                            try:
                                command = await asyncio.wait_for(
                                    self.cmd_queue.get(), timeout=0.25
                                )
                            except asyncio.TimeoutError:
                                if receiver.done():
                                    err = receiver.exception()
                                    if err:
                                        raise err
                                    raise ConnectionError("Server receive loop stopped")
                                continue

                            if command == "QUIT":
                                self.log_signal.emit(
                                    "🛑 Disconnecting: stopping jog and locking brake..."
                                )
                                await ws.send(json.dumps({"cmd": "jog_stop"}))
                                await ws.send(json.dumps({"cmd": "brake", "on": True}))
                                await asyncio.sleep(0.3)
                                self.is_running = False
                                break

                            await ws.send(json.dumps(command))
                            self.log_signal.emit(f"📤 Send Command: {json.dumps(command)}")
                            self.cmd_queue.task_done()
                    finally:
                        receiver.cancel()
                        await asyncio.gather(receiver, return_exceptions=True)

            except Exception as exc:
                self.log_signal.emit(f"❌ WebSocket/robot connection error: {exc}")
                if self.is_running:
                    self.log_signal.emit("⏳ Reconnecting in 3 seconds...")
                    await asyncio.sleep(3.0)
            finally:
                if self.is_connected:
                    self.is_connected = False
                    self.arm_connected = False
                    self.motion_ready = False
                    self.brake_locked = True
                    self.pending_brake = None
                    self.connection_status_signal.emit(False)

        self.is_connected = False
        self.arm_connected = False
        self.motion_ready = False
        self.is_running = False
        self.connection_status_signal.emit(False)

    async def _receive_loop(self, ws):
        try:
            async for message in ws:
                try:
                    data = json.loads(message)
                except (json.JSONDecodeError, TypeError):
                    self.log_signal.emit(f"⚠️ Invalid server message: {message!r}")
                    continue

                # Backend status may arrive as `type=event`, not only `state`.
                if any(key in data for key in ("connected", "ecat_state", "motion_ready")):
                    self._update_connection_state(data)
                    self.state_signal.emit(data)

                if data.get("type") == "error":
                    self.log_signal.emit(f"❌ Server Error: {data.get('msg', data)}")
                    self.ack_signal.emit(data)
                else:
                    self.ack_signal.emit(data)
                    if data.get("type") not in ("state", "event"):
                        self.log_signal.emit(f"📥 Receive ACK: {message.strip()}")
        except asyncio.CancelledError:
            raise

    def send_command(self, cmd_dict):
        if not self.is_connected or self.loop is None or self.cmd_queue is None:
            self.log_signal.emit(
                f"⚠️ Command not sent; robot session is not ready: {cmd_dict}"
            )
            return False
        try:
            self.loop.call_soon_threadsafe(self.cmd_queue.put_nowait, cmd_dict)
            return True
        except Exception as exc:
            self.log_signal.emit(f"❌ Failed to queue command: {exc}")
            return False

    def stop(self):
        if not self.is_running:
            return
        if self.is_connected and self.loop and self.cmd_queue:
            try:
                self.loop.call_soon_threadsafe(
                    self.cmd_queue.put_nowait, "QUIT"
                )
            except Exception:
                self.is_running = False
        else:
            self.is_running = False
        if self.ws_thread and self.ws_thread.is_alive():
            self.ws_thread.join(timeout=3.0)


# ============================================================
# SERIAL PORT THREAD
# ============================================================
class SerialReader(QThread):
    log_signal = pyqtSignal(str)
    connection_status_signal = pyqtSignal(bool)
    data_received_signal = pyqtSignal(tuple, tuple) # (axes), (buttons)
    raw_data_signal = pyqtSignal(str)

    def __init__(self, port="/dev/ttyUSB0", baudrate=115200):
        super().__init__()
        self.port = port
        self.baudrate = baudrate
        self.is_running = False
        self.serial_conn = None
        
        # Robust regex capturing trailing rest of the string into group 7 for variable button counts
        self.regex = re.compile(
            r"X1:(-?\d+)\s+Y1:(-?\d+)\s+X2:(-?\d+)\s+Y2:(-?\d+)\s+X3:(-?\d+)\s+Y3:(-?\d+)\s+Buttons:\s*(.*)"
        )

    def run(self):
        self.is_running = True
        
        while self.is_running:
            self.log_signal.emit(f"Opening Serial Port {self.port} at {self.baudrate} baud...")
            
            try:
                self.serial_conn = serial.Serial(self.port, self.baudrate, timeout=1.0)
                self.connection_status_signal.emit(True)
                self.log_signal.emit("✅ Serial Connected")
            except Exception as e:
                self.log_signal.emit(f"❌ Serial Error: {str(e)}. Retrying in 3s...")
                self.connection_status_signal.emit(False)
                # Auto-reconnect loop
                for _ in range(30):
                    if not self.is_running: return
                    time.sleep(0.1)
                continue

            # Read loop while connected
            while self.is_running:
                try:
                    if self.serial_conn.in_waiting > 0:
                        line = self.serial_conn.readline().decode('utf-8', errors='ignore').strip()
                        if line:
                            self.raw_data_signal.emit(line)
                            match = self.regex.search(line)
                            if match:
                                axes = tuple(map(int, match.groups()[:6]))
                                buttons_str = match.group(7).strip()
                                buttons = tuple(map(int, buttons_str.split()))
                                self.data_received_signal.emit(axes, buttons)
                except serial.SerialException as e:
                    self.log_signal.emit(f"❌ Serial Read Error (Disconnected): {str(e)}")
                    break
                except Exception:
                    pass

            if self.serial_conn and self.serial_conn.is_open:
                self.serial_conn.close()
                self.serial_conn = None
                
            self.connection_status_signal.emit(False)
            
            # Wait 3 seconds before attempting auto-reconnect
            if self.is_running:
                self.log_signal.emit("⚠️ Serial disconnected. Retrying in 3s...")
                for _ in range(30):
                    if not self.is_running: break
                    time.sleep(0.1)

    def stop(self):
        self.is_running = False
        self.wait(2000)


# ============================================================
# MAIN WINDOW GUI
# ============================================================
class MainWindow(QMainWindow):
    DO_CLIMB_DIRECTION = 0
    DO_CLIMB_HOLD = 1
    DO_DIO_2 = 2
    DO_EMG = 3
    DO_CUTTER = 4
    DO_TRACK_RIGHT = 5
    DO_TRACK_LEFT = 6

    def __init__(self):
        super().__init__()
        self.setWindowTitle("KERAMBOT JOYSTICK CONTROLLER")
        self.resize(1000, 750)
        
        # State Arrays and Local Trackers
        self.prev_axes = [0, 0, 0, 0, 0, 0]
        self.prev_buttons = [0] * 10
        
        self.brake_locked = True
        self.cutter_on = False
        self.cutter_command_pending = False
        self.dio2_on = False
        self.climb_up = True
        self.current_speed = 10
        self.modes = ["JOINT", "BASE", "TOOL"]
        self.current_mode_idx = 0
        self.robot_error = False

        # Temp trackers for pending commands waiting on ACK
        self.pending_brake = None  # requested brake state awaiting backend completion
        self.pending_cutter = False
        self.pending_mode_idx = 0
        
        # Backend controllers
        self.robot = RobotWebsocketClient()
        self.robot.log_signal.connect(self.append_log)
        self.robot.connection_status_signal.connect(self.update_robot_status)
        self.robot.state_signal.connect(self.handle_robot_state)
        self.robot.ack_signal.connect(self.handle_robot_ack)

        self.serial_reader = None

        self._setup_ui()
        self._apply_theme()

    def _setup_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(20, 20, 20, 20)
        main_layout.setSpacing(15)

        # Title
        title_lbl = QLabel("KERAMBOT JOYSTICK CONTROLLER")
        title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_lbl.setFont(QFont("Segoe UI", 24, QFont.Weight.Bold))
        main_layout.addWidget(title_lbl)

        content_layout = QHBoxLayout()
        main_layout.addLayout(content_layout)

        # ----------------------------------------------------
        # LEFT PANEL: Controls
        # ----------------------------------------------------
        left_layout = QVBoxLayout()
        left_layout.setSpacing(20)
        content_layout.addLayout(left_layout, stretch=1)

        # 1. Serial Section
        serial_group = QGroupBox("Serial Connection")
        serial_layout = QGridLayout(serial_group)
        
        serial_layout.addWidget(QLabel("Port:"), 0, 0)
        self.inp_port = QLineEdit("/dev/ttyUSB0")
        serial_layout.addWidget(self.inp_port, 0, 1)

        serial_layout.addWidget(QLabel("Baud:"), 1, 0)
        self.inp_baud = QLineEdit("115200")
        serial_layout.addWidget(self.inp_baud, 1, 1)

        self.btn_serial_conn = QPushButton("Connect Serial")
        self.btn_serial_disconn = QPushButton("Disconnect Serial")
        self.btn_serial_disconn.setEnabled(False)
        serial_layout.addWidget(self.btn_serial_conn, 2, 0)
        serial_layout.addWidget(self.btn_serial_disconn, 2, 1)
        
        left_layout.addWidget(serial_group)

        # 2. Robot Section (Consolidated for B1 requirement)
        robot_group = QGroupBox("Robot Connection")
        robot_layout = QVBoxLayout(robot_group)
        
        self.btn_robot_conn = QPushButton("Connect")
        robot_layout.addWidget(self.btn_robot_conn)
        
        left_layout.addWidget(robot_group)

        # 3. Brake Section (Consolidated for B2 requirement)
        brake_group = QGroupBox("Brake Control")
        brake_layout = QHBoxLayout(brake_group)
        
        self.btn_brake = QPushButton("Release Brake")
        brake_layout.addWidget(self.btn_brake)

        # Same DO_DIO_2 output used by controller_page.py (channel 2).
        self.btn_dio2 = QPushButton("DIO CH2: OFF")
        self.btn_dio2.setCheckable(True)
        self.btn_dio2.setStyleSheet("QPushButton { background-color: #444455; }")
        brake_layout.addWidget(self.btn_dio2)

        left_layout.addWidget(brake_group)
        left_layout.addStretch()

        # ----------------------------------------------------
        # RIGHT PANEL: Status & Logs
        # ----------------------------------------------------
        right_layout = QVBoxLayout()
        right_layout.setSpacing(20)
        content_layout.addLayout(right_layout, stretch=2)

        # System Status
        status_group = QGroupBox("System Status")
        status_layout = QGridLayout(status_group)

        self.lbl_serial_stat = QLabel("Serial: Disconnected")
        self.lbl_robot_stat = QLabel("WebSocket: Disconnected | Arm: Unknown")
        self.lbl_cur_joint = QLabel("Current Axis: None")
        self.lbl_cur_dir = QLabel("Direction: None")
        self.lbl_brake = QLabel("Brake: LOCKED")
        self.lbl_mode = QLabel("Mode: JOINT")
        self.lbl_speed = QLabel("Speed: 10%")
        self.lbl_cutter = QLabel("Cutter: OFF")
        self.lbl_dio2 = QLabel("DIO CH2: OFF")
        self.lbl_raw_data = QLabel("Raw: -")
        
        status_layout.addWidget(self.lbl_serial_stat, 0, 0)
        status_layout.addWidget(self.lbl_robot_stat, 0, 1)
        status_layout.addWidget(self.lbl_cur_joint, 1, 0)
        status_layout.addWidget(self.lbl_cur_dir, 1, 1)
        status_layout.addWidget(self.lbl_brake, 2, 0)
        status_layout.addWidget(self.lbl_mode, 2, 1)
        status_layout.addWidget(self.lbl_speed, 3, 0)
        status_layout.addWidget(self.lbl_cutter, 3, 1)
        status_layout.addWidget(self.lbl_dio2, 4, 0)
        status_layout.addWidget(self.lbl_raw_data, 5, 0, 1, 2)
        
        right_layout.addWidget(status_group)

        # Log Section
        log_group = QGroupBox("System Log")
        log_layout = QVBoxLayout(log_group)
        self.txt_log = QTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setFont(QFont("Consolas", 10))
        log_layout.addWidget(self.txt_log)
        
        right_layout.addWidget(log_group)

        # Bind Signals/Slots for UI Interactions
        self.btn_serial_conn.clicked.connect(self.connect_serial)
        self.btn_serial_disconn.clicked.connect(self.disconnect_serial)
        
        self.btn_robot_conn.clicked.connect(self.toggle_robot_connection)
        self.btn_brake.clicked.connect(self.toggle_brake_command)
        self.btn_dio2.toggled.connect(self.toggle_dio2_command)

    def _apply_theme(self):
        bg_color = "#1e1e2e"
        panel_color = "#2a2a35"
        text_color = "#ffffff"
        accent_color = "#9D4EDD"
        
        self.setStyleSheet(f"""
            QMainWindow {{ background-color: {bg_color}; }}
            QWidget {{ color: {text_color}; font-family: 'Segoe UI'; font-size: 14px; }}
            QGroupBox {{
                background-color: {panel_color};
                border: 2px solid {accent_color};
                border-radius: 8px;
                margin-top: 1.5em;
                padding-top: 1em;
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 15px;
                padding: 0 5px;
                color: {accent_color};
                font-weight: bold;
            }}
            QLineEdit {{
                background-color: #11111b;
                border: 1px solid #444455;
                border-radius: 4px;
                padding: 5px;
                color: {text_color};
            }}
            QPushButton {{
                background-color: #444455;
                border: none;
                border-radius: 6px;
                padding: 10px;
                font-weight: bold;
                color: {text_color};
            }}
            QPushButton:hover {{ background-color: {accent_color}; }}
            QPushButton:pressed {{ background-color: #7A3BBA; }}
            QPushButton:disabled {{ background-color: #2a2a35; color: #666; }}
            QTextEdit {{
                background-color: #11111b;
                border: 1px solid #444455;
                border-radius: 6px;
                color: #A6ACCD;
                padding: 5px;
            }}
        """)
        
        self.btn_serial_conn.setStyleSheet("QPushButton { background-color: #11998E; } QPushButton:hover { background-color: #0d7a71; }")
        self.btn_serial_disconn.setStyleSheet("QPushButton { background-color: #FF416C; } QPushButton:hover { background-color: #cc3456; }")
        self.btn_robot_conn.setStyleSheet("QPushButton { background-color: #11998E; }")
        self.btn_brake.setStyleSheet("QPushButton { background-color: #FF416C; }")

    # ----------------------------------------------------
    # UI SLOTS
    # ----------------------------------------------------
    @pyqtSlot(str)
    def append_log(self, message):
        timestamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        
        color = "#A6ACCD"
        if "❌" in message or "Error" in message or "Disconnected" in message:
            color = "#FF5555"
        elif "✅" in message or "Connected" in message or "✓" in message:
            color = "#50FA7B"
        elif "📤" in message:
            color = "#8BE9FD"
        elif "📥" in message:
            color = "#F1FA8C"
        elif "🟢" in message or "🔴" in message or "⏹️" in message or "🔘" in message or "🔄" in message:
            color = "#FFB86C"
        elif "⏳" in message or "⚠️" in message or "🛑" in message:
            color = "#F1FA8C"

        html = f"<span style='color: #6272A4;'>[{timestamp}]</span> &nbsp; <span style='color: {color};'>{message}</span>"
        self.txt_log.append(html)
        
        scrollbar = self.txt_log.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    @pyqtSlot(bool)
    def update_robot_status(self, is_connected):
        # Maps perfectly to B1 logic requested
        if is_connected:
            self.lbl_robot_stat.setText("WebSocket: Connected | Arm: Checking...")
            self.lbl_robot_stat.setStyleSheet("color: #50FA7B; font-weight: bold;")
            self.btn_robot_conn.setText("Disconnect")
            self.btn_robot_conn.setStyleSheet("QPushButton { background-color: #FF416C; }")
        else:
            self.lbl_robot_stat.setText("WebSocket: Disconnected | Arm: Unknown")
            self.lbl_robot_stat.setStyleSheet("color: #FF5555; font-weight: bold;")
            self.btn_robot_conn.setText("Connect")
            self.btn_robot_conn.setStyleSheet("QPushButton { background-color: #11998E; }")
            self.brake_locked = True
            self.pending_brake = None
            self.btn_brake.setText("Release Brake")
            self.lbl_brake.setText("Brake: UNKNOWN / ASSUMED LOCKED")
            self._stop_all_motion()

    @pyqtSlot(bool)
    def update_serial_status(self, is_connected):
        if is_connected:
            self.lbl_serial_stat.setText(f"Serial: Connected ({self.inp_port.text()})")
            self.lbl_serial_stat.setStyleSheet("color: #50FA7B; font-weight: bold;")
            self.btn_serial_conn.setEnabled(False)
            self.btn_serial_disconn.setEnabled(True)
            self.inp_port.setEnabled(False)
            self.inp_baud.setEnabled(False)
        else:
            self.lbl_serial_stat.setText("Serial: Disconnected")
            self.lbl_serial_stat.setStyleSheet("color: #FF5555; font-weight: bold;")
            self.btn_serial_conn.setEnabled(True)
            self.btn_serial_disconn.setEnabled(False)
            self.inp_port.setEnabled(True)
            self.inp_baud.setEnabled(True)

    @pyqtSlot(str)
    def update_raw_data(self, data_str):
        self.lbl_raw_data.setText(f"Raw: {data_str}")

    @pyqtSlot(dict)
    def handle_robot_state(self, data):
        # Worker-thread state is delivered through this Qt slot; all widget
        # updates stay on the GUI thread.
        if "_brake_locked" in data:
            self.brake_locked = bool(data["_brake_locked"])
            self.pending_brake = None
            self.btn_brake.setText(
                "Release Brake" if self.brake_locked else "Lock Brake"
            )
            self.btn_brake.setStyleSheet(
                "QPushButton { background-color: #FF416C; }"
                if self.brake_locked
                else "QPushButton { background-color: #11998E; }"
            )
            self.lbl_brake.setText(
                f"Brake: {'LOCKED' if self.brake_locked else 'RELEASED'}"
            )

        # Display WebSocket and EtherCAT/arm state independently.
        if "connected" in data or "ecat_state" in data:
            arm_ok = self.robot.arm_connected
            ready = self.robot.motion_ready
            if arm_ok and ready:
                arm_text, arm_color = "CONNECTED / READY", "#50FA7B"
            elif arm_ok:
                arm_text, arm_color = "CONNECTED / NOT READY", "#FFB86C"
            else:
                arm_text, arm_color = "DISCONNECTED", "#FF5555"
            self.lbl_robot_stat.setText(
                f"WebSocket: {'Connected' if self.robot.is_connected else 'Disconnected'} | Arm: {arm_text}"
            )
            self.lbl_robot_stat.setStyleSheet(
                f"color: {arm_color}; font-weight: bold;"
            )

        # Update safety status dynamically from periodic state payload
        if "error" in data or "fault" in data:
            has_error = data.get("error", False) or data.get("fault", False)
            if has_error and not self.robot_error:
                self.robot_error = True
                self.append_log("⚠️ Robot Error detected! Movement disabled.")
                self._stop_all_motion()
            elif not has_error and self.robot_error:
                self.robot_error = False
                self.append_log("✅ Robot Error cleared.")

    @pyqtSlot(dict)
    def handle_robot_ack(self, data):
        cmd = data.get("cmd")
        
        # B2: Brake ACK
        if cmd == "brake":
            # Some backend ACKs contain only {cmd, msg, message, done}, not `on`.
            # Do not update the UI on the intermediate "started" ACK.
            if "on" in data:
                self.brake_locked = bool(data["on"])
                self.pending_brake = None
            elif data.get("done") is True and self.pending_brake is not None:
                self.brake_locked = bool(self.pending_brake)
                self.pending_brake = None
            else:
                self.append_log(
                    f"📥 Brake command acknowledgement: {data.get('msg', data)}"
                )
                return

            self.btn_brake.setText(
                "Release Brake" if self.brake_locked else "Lock Brake"
            )
            self.btn_brake.setStyleSheet(
                "QPushButton { background-color: #FF416C; }"
                if self.brake_locked
                else "QPushButton { background-color: #11998E; }"
            )
            self.lbl_brake.setText(
                f"Brake: {'LOCKED' if self.brake_locked else 'RELEASED'}"
            )
            self.append_log(
                f"✅ BRAKE {'LOCKED' if self.brake_locked else 'RELEASED'} confirmed."
            )
            
        elif cmd == "dio":
            ch = data.get("ch")
            try:
                ch = int(ch)
            except (TypeError, ValueError):
                self.append_log(f"⚠️ DIO ACK has invalid channel: {data}")
                return

            if "on" not in data:
                self.append_log(f"📥 DIO CH{ch} ACK received: {data}")
                return
            on = bool(data.get("on"))

            if ch == self.DO_CUTTER:
                # Keep the requested state as the toggle source of truth.
                self.cutter_command_pending = False
                self.lbl_cutter.setText(
                    f"Cutter: {'ON' if self.cutter_on else 'OFF'}"
                )
                self.append_log(
                    f"✅ CUTTER server ACK: {'ON' if on else 'OFF'} "
                    f"(requested {'ON' if self.cutter_on else 'OFF'})."
                )
            elif ch == self.DO_CLIMB_DIRECTION:
                self.append_log(f"✅ CLIMB DIR {'UP' if on else 'DOWN'} confirmed.")
            elif ch == self.DO_DIO_2:
                self.dio2_on = on
                self.btn_dio2.blockSignals(True)
                self.btn_dio2.setChecked(on)
                self.btn_dio2.blockSignals(False)
                self.btn_dio2.setText(f"DIO CH2: {'ON' if on else 'OFF'}")
                self.lbl_dio2.setText(f"DIO CH2: {'ON' if on else 'OFF'}")
            else:
                self.append_log(f"✅ DIO CH{ch}: {'ON' if on else 'OFF'} confirmed.")
                
        # B8/B9: Speed ACK
        elif cmd == "speed":
            self.lbl_speed.setText(f"Speed: {data.get('pct', self.current_speed)}%")
            self.append_log(f"✅ SPEED {data.get('pct')}% confirmed.")
            
        # B10: Mode ACK
        elif cmd == "set_mode":
            mode = data.get("mode", self.modes[self.current_mode_idx])
            try:
                self.current_mode_idx = self.modes.index(mode)
            except ValueError:
                pass
            self.lbl_mode.setText(f"Mode: {mode}")
            self.append_log(f"✅ MODE {mode} confirmed.")

    # ----------------------------------------------------
    # HARDWARE CONTROL METHODS
    # ----------------------------------------------------
    def connect_serial(self):
        port = self.inp_port.text().strip()
        try:
            baud = int(self.inp_baud.text().strip())
        except ValueError:
            self.append_log("❌ Invalid Baud Rate")
            return
            
        if self.serial_reader and self.serial_reader.isRunning():
            self.serial_reader.stop()
            
        self.serial_reader = SerialReader(port, baud)
        self.serial_reader.log_signal.connect(self.append_log)
        self.serial_reader.connection_status_signal.connect(self.update_serial_status)
        self.serial_reader.raw_data_signal.connect(self.update_raw_data)
        self.serial_reader.data_received_signal.connect(self.process_joystick_data)
        self.serial_reader.start()

    def disconnect_serial(self):
        if self.serial_reader:
            self.serial_reader.stop()
            self.serial_reader = None

    def toggle_robot_connection(self):
        # GUI button retains normal connect/disconnect behavior.
        if self.robot.is_connected or self.robot.is_running:
            self.robot.stop()
        else:
            self.robot.start()

    def connect_robot_from_joystick(self):
        # Physical B1 is connect-only; it must never disconnect an active session.
        if self.robot.is_connected or self.robot.is_running:
            self.append_log(
                "ℹ️ B1: robot session is already active; no disconnect performed."
            )
            return
        self.robot.start()

    def _send_dio(self, channel, state, label):
        """Send DIO using controller_page.py's {cmd, ch, on} protocol."""
        payload = {"cmd": "dio", "ch": int(channel), "on": bool(state)}
        sent = self.robot.send_command(payload)
        if sent:
            self.append_log(
                f"📤 DIO CH{channel} ({label}) -> {'ON' if state else 'OFF'}"
            )
        else:
            self.append_log(
                f"❌ DIO CH{channel} ({label}) not sent: robot session is offline."
            )
        return sent

    def toggle_dio2_command(self, checked):
        self.dio2_on = bool(checked)
        self.btn_dio2.setText(f"DIO CH2: {'ON' if checked else 'OFF'}")
        self.lbl_dio2.setText(f"DIO CH2: {'ON' if checked else 'OFF'}")
        if not self._send_dio(self.DO_DIO_2, checked, "AUXILIARY OUTPUT"):
            self.btn_dio2.blockSignals(True)
            self.btn_dio2.setChecked(not checked)
            self.btn_dio2.blockSignals(False)
            self.dio2_on = not checked

    def toggle_cutter_command(self):
        # Change local requested state immediately, without waiting for ACK.
        desired = not self.cutter_on
        if self._send_dio(self.DO_CUTTER, desired, "CUTTER"):
            self.cutter_on = desired
            self.cutter_command_pending = True
            self.lbl_cutter.setText(f"Cutter: {'ON' if desired else 'OFF'}")
            self.append_log(f"🔧 Cutter requested {'ON' if desired else 'OFF'}.")

    def toggle_brake_command(self):
        if not self.robot.is_connected:
            self.append_log("⚠️ Brake command ignored: robot session is offline.")
            return

        # controller_page.py uses {"cmd":"brake","on":checked}:
        # on=False releases; on=True locks. B2 toggles the current confirmed state.
        requested_on = not self.brake_locked
        if self.pending_brake is not None:
            self.append_log("⏳ Brake command is still awaiting backend confirmation.")
            return

        self.pending_brake = requested_on
        self.append_log(
            f"📤 Sending brake command: on={requested_on} "
            f"({'LOCK' if requested_on else 'RELEASE'})."
        )
        sent = self.robot.send_command({"cmd": "brake", "on": requested_on})
        if not sent:
            self.pending_brake = None
            return

        self.append_log(
            f"📤 Brake {'LOCK' if requested_on else 'RELEASE'} requested; "
            "waiting for backend completion ACK."
        )

    def _can_move_arm(self):
        """Safety checks prior to issuing any movement"""
        return (
            self.robot.is_connected
            and self.robot.arm_connected
            and self.robot.motion_ready
            and not self.brake_locked
            and not self.robot_error
        )

    def _stop_all_motion(self):
        """Immediately halts all active joystick states and sends jog_stop"""
        if any(v != 0 for v in self.prev_axes):
            self.robot.send_command({"cmd": "jog_stop"})
            self.prev_axes = [0] * 6
            self.lbl_cur_joint.setText("Current Axis: None")
            self.lbl_cur_dir.setText("Direction: STOP")

    def _get_axis_name(self, ax_idx):
        if self.modes[self.current_mode_idx] == "JOINT":
            return ["J1", "J2", "J3", "J4", "J5", "J6"][ax_idx]
        else:
            return ["X", "Y", "Z", "RX", "RY", "RZ"][ax_idx]

    @pyqtSlot(tuple, tuple)
    def process_joystick_data(self, axes_tuple, buttons_tuple):
        # 1. Ensure arrays match to prevent index errors
        btns = list(buttons_tuple)
        while len(btns) < 10:
            btns.append(0)

        # 2. Process ALL Custom Buttons B1 through B10
        for i in range(10):
            curr = btns[i]
            prev = self.prev_buttons[i]
            
            if curr != prev:
                state_str = "PRESSED" if curr == 1 else "RELEASED"
                
                # Only log the press natively, let ACKs handle the success logs
                if curr == 1:
                    self.append_log(f"🔘 B{i+1} {state_str}")
                else:
                    self.append_log(f"🔘 B{i+1} {state_str}")
                    
                # B1: CONNECT / DISCONNECT
                if i == 0 and curr == 1:
                    self.connect_robot_from_joystick()
                    
                # B2: BRAKE
                elif i == 1 and curr == 1:
                    self.toggle_brake_command()
                    
                # B3: CLIMB DIRECTION
                elif i == 2 and curr == 1:
                    self.climb_up = not self.climb_up
                    self._send_dio(self.DO_CLIMB_DIRECTION, self.climb_up, "CLIMB DIRECTION")
                    
                # B4: HOLD TO CLIMB
                elif i == 3:
                    self._send_dio(self.DO_CLIMB_HOLD, bool(curr), "CLIMB HOLD")
                    
                # B5: TRACK LEFT
                elif i == 4:
                    self._send_dio(self.DO_TRACK_LEFT, bool(curr), "TRACK LEFT")
                    
                # B6: TRACK RIGHT
                elif i == 5:
                    self._send_dio(self.DO_TRACK_RIGHT, bool(curr), "TRACK RIGHT")
                    
                # B7: CUTTER
                elif i == 6 and curr == 1:
                    self.toggle_cutter_command()
                    
                # B8: SPEED +
                elif i == 7 and curr == 1:
                    self.current_speed = min(100, self.current_speed + 5)
                    self.robot.send_command({"cmd": "speed", "pct": self.current_speed})
                    
                # B9: SPEED -
                elif i == 8 and curr == 1:
                    self.current_speed = max(1, self.current_speed - 5)
                    self.robot.send_command({"cmd": "speed", "pct": self.current_speed})
                    
                # B10: MODE CHANGE
                elif i == 9 and curr == 1:
                    self.pending_mode_idx = (self.current_mode_idx + 1) % len(self.modes)
                    self.robot.send_command({"cmd": "set_mode", "mode": self.modes[self.pending_mode_idx]})
                    
                self.prev_buttons[i] = curr

        # 3. Track Axis Changes
        changed_to_zero = []
        changed_to_active = []
        
        for axis_idx in range(6):
            curr_val = axes_tuple[axis_idx]
            prev_val = self.prev_axes[axis_idx]
            
            if curr_val != prev_val:
                if curr_val == 0:
                    changed_to_zero.append(axis_idx)
                else:
                    changed_to_active.append((axis_idx, curr_val))
                self.prev_axes[axis_idx] = curr_val
                
        # 4. Halt Released Axes and Resume others safely
        if changed_to_zero:
            self.robot.send_command({"cmd": "jog_stop"})
            self.append_log(f"⏹️ STOP (Axis released)")

            active_axes = [(i, val) for i, val in enumerate(self.prev_axes) if val != 0]
            if self._can_move_arm():
                for ax_idx, ax_dir in active_axes:
                    ax_name = self._get_axis_name(ax_idx)
                    cmd = {
                        "cmd": "jog",
                        "mode": self.modes[self.current_mode_idx],
                        "axis": ax_idx,
                        "dir": ax_dir
                    }
                    self.robot.send_command(cmd)
                    self.append_log(f"🔄 Resuming {ax_name} {'+' if ax_dir == 1 else '-'}")

        # 5. Issue Commands for New Joystick Axes.
        # IMPORTANT: validate readiness BEFORE queuing any motion command.
        if changed_to_active:
            if not self._can_move_arm():
                reasons = []
                if not self.robot.is_connected:
                    reasons.append("WebSocket session offline")
                if not self.robot.arm_connected:
                    reasons.append("EtherCAT/arm not connected")
                if not self.robot.motion_ready:
                    reasons.append("motion_ready=false")
                if self.brake_locked:
                    reasons.append("brakes locked")
                if self.robot_error:
                    reasons.append("robot fault active")
                self.append_log(
                    "⚠️ Jog blocked (no command sent): " + ", ".join(reasons)
                )
                # Keep prev_axes at the current physical joystick values.
                # This prevents repeated jog attempts every serial polling cycle.
            else:
                for ax_idx, ax_dir in changed_to_active:
                    ax_name = self._get_axis_name(ax_idx)
                    cmd = {
                        "cmd": "jog",
                        "mode": self.modes[self.current_mode_idx],
                        "axis": ax_idx,
                        "dir": ax_dir
                    }
                    if self.robot.send_command(cmd):
                        self.lbl_cur_joint.setText(f"Current Axis: {ax_name}")
                        self.lbl_cur_dir.setText(
                            f"Direction: {'+ (Pos)' if ax_dir == 1 else '- (Neg)'}"
                        )
                        self.append_log(
                            f"{'🟢' if ax_dir == 1 else '🔴'} "
                            f"{ax_name} {'+' if ax_dir == 1 else '-'}"
                        )

        if all(val == 0 for val in self.prev_axes):
            self.lbl_cur_joint.setText("Current Axis: None")
            self.lbl_cur_dir.setText("Direction: STOP")

    def closeEvent(self, event):
        self.append_log("Shutting down...")
        self.disconnect_serial()
        self.robot.stop()
        event.accept()

# ============================================================
# MAIN ENTRY POINT
# ============================================================
def main():
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
