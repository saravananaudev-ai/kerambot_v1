import sys
import json
import asyncio
import threading
import traceback
from datetime import datetime

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, 
    QPushButton, QLabel, QFrame, QLineEdit, QGridLayout, QTextEdit
)
from PyQt6.QtCore import Qt, QObject, pyqtSignal
from PyQt6.QtGui import QFont, QCursor

import websockets

class DioClient(QObject):
    """Thread-safe WebSocket Client for independent DIO connections."""
    state_signal = pyqtSignal(dict)
    log_signal = pyqtSignal(str)
    conn_signal = pyqtSignal(bool)

    def __init__(self):
        super().__init__()
        self.name = "DIO"
        self.uri = ""
        self.connected = False
        self.loop = None
        self._cmd_queue = None
        self._run_flag = False

    def set_uri(self, uri):
        self.uri = uri

    def start_connection(self):
        if not self.uri:
            self.log_signal.emit(f"[{self.name}] ❌ No URI set.")
            return
        self._run_flag = True
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self._cmd_queue = asyncio.Queue()
        self.loop.run_until_complete(self._async_main())

    async def _async_main(self):
        while self._run_flag:
            self.log_signal.emit(f"[{self.name}] Connecting to {self.uri}...")
            try:
                async with websockets.connect(self.uri, ping_interval=5, ping_timeout=5) as ws:
                    self.connected = True
                    self.conn_signal.emit(True)
                    self.log_signal.emit(f"[{self.name}] ✅ WebSocket Connected!")

                    receive_task = asyncio.create_task(self._receive_loop(ws))

                    while self._run_flag:
                        cmd = await self._cmd_queue.get()
                        if cmd == "QUIT":
                            break
                        await ws.send(json.dumps(cmd))

                    receive_task.cancel()
                    if not self._run_flag:
                        break
                    
            except Exception as e:
                self.connected = False
                self.conn_signal.emit(False)
                self.log_signal.emit(f"[{self.name}] ❌ Connection Error: {e}. Retrying in 3s...")
                await asyncio.sleep(3)

    async def _receive_loop(self, ws):
        try:
            async for message in ws:
                try:
                    data = json.loads(message)
                    self.state_signal.emit(data)
                except json.JSONDecodeError:
                    continue
        except asyncio.CancelledError:
            pass
        except Exception as e:
            self.log_signal.emit(f"[{self.name}] ❌ Receive Error: {e}")

    def send(self, data):
        if not self.connected or self._cmd_queue is None or self.loop is None:
            self.log_signal.emit(f"[{self.name}] ⚠️ Cannot send, not connected.")
            return
        self.loop.call_soon_threadsafe(self._cmd_queue.put_nowait, data)

    def stop(self):
        self._run_flag = False
        if self.connected and self.loop and self._cmd_queue:
            self.loop.call_soon_threadsafe(self._cmd_queue.put_nowait, "QUIT")

    def set_dio(self, pin, state, pin_name):
        state_str = 'ON' if state else 'OFF'
        self.log_signal.emit(f"[{self.name}] Setting {pin_name} (Pin {pin}) to {state_str}")
        self.send({
            "cmd": "dio",
            "ch": pin,
            "on": state
        })

class MainTestWindow(QMainWindow):
    # Constants from main app
    DO_CLIMB_DIRECTION = 0 
    DO_CLIMB_HOLD = 1 
    DO_DIO_2 = 2 
    DO_TRACK_LEFT = 6 
    DO_TRACK_RIGHT = 5 
    DO_CUTTER = 4 
    DO_EMG = 3

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Standalone DIO Test GUI")
        self.setMinimumSize(600, 700)
        self.setStyleSheet("background-color: #1e1e2e; color: #cdd6f4;")

        # Initialize Client
        self.dio_client = DioClient()
        self.dio_thread = None

        # State tracking for toggle buttons
        self.dio_states = {
            self.DO_CLIMB_DIRECTION: False,
            self.DO_CLIMB_HOLD: False,
            self.DO_DIO_2: False,
            self.DO_TRACK_LEFT: False,
            self.DO_TRACK_RIGHT: False,
            self.DO_CUTTER: False,
            self.DO_EMG: False
        }

        # Central Layout
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)

        # Top Section: Controller Panel
        self.build_dio_panel(main_layout)

        # Bottom Section: Shared Log
        self.build_log_panel(main_layout)

        # Connect Signals
        self.setup_signals()

    def build_dio_panel(self, parent_layout):
        self.dio_frame = QFrame()
        self.dio_frame.setStyleSheet("QFrame { background-color: #181825; border: 2px solid #89b4fa; border-radius: 10px; }")
        dio_layout = QVBoxLayout(self.dio_frame)

        title = QLabel("🔌 DIO CONTROLLER ONLY")
        title.setStyleSheet("font-size: 20px; font-weight: bold; color: #89b4fa; border: none;")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dio_layout.addWidget(title)

        # URI Setup
        uri_layout = QHBoxLayout()
        self.dio_uri_input = QLineEdit("ws://192.168.1.200:8765")
        self.dio_uri_input.setStyleSheet("background: #11111b; border: 1px solid #45475a; padding: 5px; border-radius: 5px;")
        uri_layout.addWidget(QLabel("URI:"))
        uri_layout.addWidget(self.dio_uri_input)
        dio_layout.addLayout(uri_layout)

        # Connection Buttons
        conn_layout = QHBoxLayout()
        self.btn_dio_connect = QPushButton("Connect DIO")
        self.btn_dio_disconnect = QPushButton("Disconnect DIO")
        self.btn_dio_disconnect.setEnabled(False)
        for btn in [self.btn_dio_connect, self.btn_dio_disconnect]:
            btn.setStyleSheet(self.get_btn_style("#a6e3a1"))
            btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            conn_layout.addWidget(btn)
        dio_layout.addLayout(conn_layout)

        # Specific DIO Controls (Grid Layout for neatness)
        dio_layout.addSpacing(10)
        control_lbl = QLabel("SPECIFIC DIO PINS")
        control_lbl.setStyleSheet("font-weight: bold; border: none; color: #bac2de;")
        control_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dio_layout.addWidget(control_lbl)

        grid = QGridLayout()
        grid.setSpacing(10)

        # Create specific buttons
        self.btn_climb_dir = self.create_toggle_button("Climb Direction (Pin 0)")
        self.btn_climb_hold = self.create_toggle_button("Climb Hold (Pin 1)")
        self.btn_dio2 = self.create_toggle_button("DIO 2 (Pin 2)")
        self.btn_emg = self.create_toggle_button("EMG (Pin 3)", active_color="#f38ba8")
        self.btn_cutter = self.create_toggle_button("Cutter (Pin 4)")
        self.btn_track_r = self.create_toggle_button("Track Right (Pin 5)")
        self.btn_track_l = self.create_toggle_button("Track Left (Pin 6)")
        
        # Add to grid
        grid.addWidget(self.btn_climb_dir, 0, 0)
        grid.addWidget(self.btn_climb_hold, 0, 1)
        grid.addWidget(self.btn_dio2, 1, 0)
        grid.addWidget(self.btn_emg, 1, 1)
        grid.addWidget(self.btn_cutter, 2, 0)
        grid.addWidget(self.btn_track_r, 3, 0)
        grid.addWidget(self.btn_track_l, 3, 1)

        # Keep a list for easy disabling/enabling
        self.dio_buttons = [
            self.btn_climb_dir, self.btn_climb_hold, self.btn_dio2, 
            self.btn_emg, self.btn_cutter, self.btn_track_r, self.btn_track_l
        ]

        # Connect specific actions
        self.btn_climb_dir.clicked.connect(lambda: self.toggle_pin(self.DO_CLIMB_DIRECTION, self.btn_climb_dir, "Climb Direction"))
        self.btn_climb_hold.clicked.connect(lambda: self.toggle_pin(self.DO_CLIMB_HOLD, self.btn_climb_hold, "Climb Hold"))
        self.btn_dio2.clicked.connect(lambda: self.toggle_pin(self.DO_DIO_2, self.btn_dio2, "DIO 2"))
        self.btn_emg.clicked.connect(lambda: self.toggle_pin(self.DO_EMG, self.btn_emg, "EMG"))
        self.btn_cutter.clicked.connect(lambda: self.toggle_pin(self.DO_CUTTER, self.btn_cutter, "Cutter"))
        self.btn_track_r.clicked.connect(lambda: self.toggle_pin(self.DO_TRACK_RIGHT, self.btn_track_r, "Track Right"))
        self.btn_track_l.clicked.connect(lambda: self.toggle_pin(self.DO_TRACK_LEFT, self.btn_track_l, "Track Left"))

        dio_layout.addLayout(grid)
        parent_layout.addWidget(self.dio_frame, stretch=2)

    def build_log_panel(self, parent_layout):
        log_frame = QFrame()
        log_frame.setStyleSheet("QFrame { background-color: #11111b; border: 1px solid #45475a; border-radius: 5px; }")
        log_layout = QVBoxLayout(log_frame)
        
        lbl = QLabel("SYSTEM TERMINAL")
        lbl.setStyleSheet("font-weight: bold; color: #bac2de; border: none;")
        log_layout.addWidget(lbl)
        
        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setStyleSheet("border: none; font-family: Consolas, monospace; font-size: 12px; color: #cdd6f4;")
        log_layout.addWidget(self.log_box)
        
        parent_layout.addWidget(log_frame, stretch=1)

    def create_toggle_button(self, text, active_color="#a6e3a1"):
        btn = QPushButton(text)
        btn.setProperty("active_color", active_color)
        btn.setStyleSheet(self.get_toggle_style(False, active_color))
        btn.setEnabled(False) # disabled until connected
        btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        return btn

    def get_btn_style(self, bg_color):
        return f"""
            QPushButton {{ 
                background-color: {bg_color}; 
                color: #11111b; 
                font-weight: bold; 
                border-radius: 5px; 
                padding: 10px; 
                border: none;
            }}
            QPushButton:hover {{ background-color: #ffffff; }}
            QPushButton:disabled {{ background-color: #45475a; color: #a6adc8; }}
        """

    def get_toggle_style(self, active, active_color="#a6e3a1"):
        if active:
            return f"""
                QPushButton {{ 
                    background-color: {active_color}; 
                    color: #11111b; 
                    font-weight: bold; 
                    border-radius: 5px; 
                    padding: 15px; 
                    border: 2px solid white;
                }}
            """
        else:
            return f"""
                QPushButton {{ 
                    background-color: transparent; 
                    color: #bac2de; 
                    font-weight: bold; 
                    border-radius: 5px; 
                    padding: 15px; 
                    border: 1px solid #45475a;
                }}
                QPushButton:hover {{ background-color: #313244; }}
                QPushButton:disabled {{ border: 1px solid #313244; color: #585b70; }}
            """

    def toggle_pin(self, pin_num, button, pin_name):
        # Toggle state
        current_state = self.dio_states[pin_num]
        new_state = not current_state
        self.dio_states[pin_num] = new_state

        # Update styling based on new state
        active_color = button.property("active_color")
        button.setStyleSheet(self.get_toggle_style(new_state, active_color))
        
        # Send command
        self.dio_client.set_dio(pin_num, new_state, pin_name)

    def setup_signals(self):
        self.dio_client.log_signal.connect(self.append_log)
        self.dio_client.conn_signal.connect(self.on_dio_conn_changed)
        self.btn_dio_connect.clicked.connect(self.connect_dio)
        self.btn_dio_disconnect.clicked.connect(self.dio_client.stop)

    def connect_dio(self):
        if self.dio_client._run_flag: return
        self.dio_client.set_uri(self.dio_uri_input.text())
        self.dio_thread = threading.Thread(target=self.dio_client.start_connection, daemon=True)
        self.dio_thread.start()

    def on_dio_conn_changed(self, connected):
        self.btn_dio_connect.setEnabled(not connected)
        self.btn_dio_disconnect.setEnabled(connected)
        self.dio_uri_input.setEnabled(not connected)
        
        for btn in self.dio_buttons:
            btn.setEnabled(connected)

    def append_log(self, msg):
        timestamp = datetime.now().strftime("[%H:%M:%S]")
        color = "#a6e3a1" if "✅" in msg else "#f38ba8" if "❌" in msg else "#89b4fa" if "Setting" in msg else "#cdd6f4"
        self.log_box.append(f"<span style='color: #6c7086;'>{timestamp}</span> <span style='color: {color};'>{msg}</span>")
        # Auto-scroll to bottom
        scrollbar = self.log_box.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def closeEvent(self, event):
        self.append_log("Shutting down... Stopping DIO client.")
        self.dio_client.stop()
        event.accept()

if __name__ == "__main__":
    app = QApplication(sys.argv)
    font = QFont("Segoe UI", 10)
    app.setFont(font)
    
    window = MainTestWindow()
    window.show()
    sys.exit(app.exec())
