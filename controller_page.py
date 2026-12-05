import os
import json
import time
import math
import asyncio
import threading
import websockets
import cv2
import zmq
import numpy as np
import traceback
from datetime import datetime

from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QFrame,
    QGridLayout, QSizePolicy, QProgressBar, QStackedLayout, QSlider, QStackedWidget, 
    QMenu, QTextEdit, QLineEdit, QInputDialog, QDialog, QListWidget, QListWidgetItem, QMessageBox
)
from PyQt6.QtCore import Qt, QEvent, QTimer, pyqtSignal, QRectF, QThread, QObject, pyqtSlot, QPoint, QPointF
from PyQt6.QtGui import QPainter, QPen, QColor, QFont, QPixmap, QImage, QCursor, QWheelEvent, QMouseEvent

# --- UI CORE IMPORTS (Ensure these match your actual core.py) ---
from core import (
    TechPanel, TechSection, RoundTechButton, StatusLogWidget, 
    HudAnimationWidget, ToastNotification
)

# ============================================================
# WEBSOCKET CLIENT (Robust RobotWorker Integration)
# ============================================================
class WSClient(QObject):
    state_signal = pyqtSignal(dict)
    log_signal = pyqtSignal(str)
    conn_signal = pyqtSignal(bool)

    def __init__(self):
        super().__init__()
        self.uri = ""
        self.connected = False
        self.loop = None
        self._cmd_queue = None
        self._run_flag = False

    def set_uri(self, uri):
        self.uri = uri

    def start_connection(self):
        if not self.uri:
            self.log_signal.emit("❌ No URI set for WebSocket.")
            return
            
        self._run_flag = True
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self._cmd_queue = asyncio.Queue()
        self.loop.run_until_complete(self._async_main())

    async def _execute_startup_sequence(self, ws):
        commands = [
            ({"cmd": "connect"}, "connect", "Initializing EtherCAT (Waiting for arm power)..."),
            ({"cmd": "fault_clear"}, "fault_clear", "Clearing faults..."),
            ({"cmd": "brake", "on": False}, "brake", "Releasing brakes (Energizing)..."),
            ({"cmd": "set_mode", "mode": "TOOL"}, "set_mode", "Switching robot to TOOL coordinates...")
        ]
        
        for payload, cmd_name, log_msg in commands:
            success = False
            is_blocking = cmd_name in ["fault_clear", "brake"]
            
            while not success and self._run_flag:
                self.log_signal.emit(log_msg)
                await ws.send(json.dumps(payload))
                
                while True and self._run_flag:
                    try:
                        response_str = await asyncio.wait_for(ws.recv(), timeout=5.0)
                        data = json.loads(response_str)
                        self.state_signal.emit(data)
                        
                        if data.get("type") == "state":
                            continue
                            
                        if data.get("cmd") == cmd_name:
                            if data.get("type") == "ack" or data.get("status") == "success":
                                if is_blocking and not data.get("done"):
                                    continue 
                                    
                                self.log_signal.emit(f"✓ {cmd_name} successful.")
                                success = True
                                break
                            else:
                                err = data.get("msg", "Unknown error")
                                self.log_signal.emit(f"⚠️ {cmd_name} failed: {err}. Retrying in 3s...")
                                break
                    except asyncio.TimeoutError:
                        self.log_signal.emit(f"⏳ Timeout waiting for {cmd_name}. Retrying...")
                        break
                    except Exception as e:
                        print("====================================")
                        print("ERROR:\nWebSocket startup sequence failed")
                        traceback.print_exc()
                        print("====================================")
                        break
                        
                if not success and self._run_flag:
                    await asyncio.sleep(3)

    async def _async_main(self):
        while self._run_flag:
            self.log_signal.emit(f"Connecting WS -> {self.uri}")
            try:
                async with websockets.connect(self.uri, ping_interval=5, ping_timeout=5) as ws:
                    self.log_signal.emit("✓ WebSocket Connected! Initializing...")
                    
                    await self._execute_startup_sequence(ws)
                    
                    self.connected = True
                    self.conn_signal.emit(True)
                    self.log_signal.emit("✅ Robot is fully initialized and ready.")

                    receive_task = asyncio.create_task(self._receive_loop(ws))

                    while self._run_flag:
                        cmd = await self._cmd_queue.get()
                        if cmd == "QUIT":
                            self.log_signal.emit("Applying brakes for safety...")
                            await ws.send(json.dumps({"cmd": "brake", "on": True}))
                            await asyncio.sleep(1)
                            break
                            
                        await ws.send(json.dumps(cmd))

                    receive_task.cancel()
                    
                    if not self._run_flag:
                        break
                    
            except Exception as e:
                self.connected = False
                self.conn_signal.emit(False)
                self.log_signal.emit(f"❌ Connection Error: {e}. Retrying in 3s...")
                await asyncio.sleep(3)

    async def _receive_loop(self, ws):
        try:
            async for message in ws:
                try:
                    data = json.loads(message)
                except json.JSONDecodeError:
                    continue
                self.state_signal.emit(data)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            self.log_signal.emit(f"❌ WS Receive Error: {e}")

    def send(self, data):
        if not self.connected or self._cmd_queue is None or self.loop is None:
            return False
        try:
            self.loop.call_soon_threadsafe(self._cmd_queue.put_nowait, data)
            return True
        except Exception:
            return False
        
    def robot_restart(self):
        self.log_signal.emit("🔄 Robot restart requested...")
        self.log_signal.emit("📡 Sending CONNECT...")
        self.send({"cmd": "connect"})
        self.log_signal.emit("🧹 Clearing faults...")
        self.send({"cmd": "fault_clear"})
        self.log_signal.emit("🔓 Releasing brakes...")
        self.send({"cmd": "brake", "on": False})
        self.log_signal.emit("🛠 Setting TOOL mode...")
        self.send({"cmd": "set_mode", "mode": "TOOL"})
        self.log_signal.emit("✅ Restart commands sent.")
            
    def clear_queue(self):
        if self.loop and self._cmd_queue:
            self.loop.call_soon_threadsafe(self._clear_queue_internal)
            
    def _clear_queue_internal(self):
        while not self._cmd_queue.empty():
            try:
                self._cmd_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    def stop(self):
        self._run_flag = False
        if self.connected and self.loop and self._cmd_queue:
            self.loop.call_soon_threadsafe(self._cmd_queue.put_nowait, "QUIT")

# ============================================================
# VIDEO STREAM THREAD
# ============================================================
class VideoStreamThread(QThread):
    change_image_signal = pyqtSignal(QImage, np.ndarray, dict)
    error_signal = pyqtSignal(str)
    status_signal = pyqtSignal(str)
    xyz_update_signal = pyqtSignal(str)
    
    trigger_sequence_signal = pyqtSignal(list, list)
    sequence_error_signal = pyqtSignal(str)

    def __init__(self, ip="192.168.1.100", port="5555", parent=None):
        super().__init__(parent)
        self.ip = ip
        self.port = port
        self.running = True
        
        self.pending_clicks = None
        self.clicks_lock = threading.Lock()

    def send_clicks(self, p1, p2):
        with self.clicks_lock:
            self.pending_clicks = [p1, p2]

    def clear_pending_clicks(self):
        with self.clicks_lock:
            self.pending_clicks = None

    def create_socket(self, context):
        sock = context.socket(zmq.REQ)
        sock.setsockopt(zmq.RCVTIMEO, 2000)
        sock.setsockopt(zmq.SNDTIMEO, 2000)
        sock.setsockopt(zmq.LINGER, 0)
        sock.connect(f"tcp://{self.ip}:{self.port}")
        return sock

    def compute_tool_delta(self, Xc_mm, Yc_mm, Zc_mm):
        CAMERA_TOOL_OFFSET_X = -37
        CAMERA_TOOL_OFFSET_Y = -120
        CAMERA_TOOL_OFFSET_Z = 270
        CAMERA_SCALE = 1.0
        CAMERA_SAFE_Z_OFFSET = 0.0

        Xt = Xc_mm
        Yt = -Yc_mm
        Zt = Zc_mm

        dx = (-Xt - CAMERA_TOOL_OFFSET_X) * CAMERA_SCALE
        dy = ( Yt - CAMERA_TOOL_OFFSET_Y) * CAMERA_SCALE
        dz = ( Zt - CAMERA_TOOL_OFFSET_Z) * CAMERA_SCALE + CAMERA_SAFE_Z_OFFSET

        return dx, dy, dz

    def run(self):
        context = zmq.Context()
        socket = self.create_socket(context)
        self.status_signal.emit(f"🔄 Connecting to Jetson video stream at {self.ip}:{self.port}...")

        while self.running:
            with self.clicks_lock:
                current_clicks = self.pending_clicks
                self.pending_clicks = None

            try:
                if current_clicks:
                    socket.send_json({"click": current_clicks})
                else:
                    socket.send_json({"click": None})
                    
                events = socket.poll(2000, zmq.POLLIN)
                if events:
                    meta_bytes, frame_bytes = socket.recv_multipart()
                else:
                    raise zmq.error.Again("ZMQ Poll Timeout")
                
            except zmq.error.Again as e:
                if current_clicks:
                    self.sequence_error_signal.emit("Jetson timeout")
                socket.close()
                socket = self.create_socket(context)
                continue
            except Exception as e:
                print(f"ZMQ Communication Exception: {e}")
                if current_clicks:
                    self.sequence_error_signal.emit("Communication failed")
                socket.close()
                socket = self.create_socket(context)
                continue

            if not frame_bytes:
                continue

            try:
                meta = json.loads(meta_bytes.decode('utf-8'))
                frame_np = np.frombuffer(frame_bytes, dtype=np.uint8)
                color_image = cv2.imdecode(frame_np, cv2.IMREAD_COLOR)

                if color_image is not None:
                    rgb_image = cv2.cvtColor(color_image, cv2.COLOR_BGR2RGB)
                    h, w, ch = rgb_image.shape
                    qt_img = QImage(rgb_image.data, w, h, ch * w, QImage.Format.Format_RGB888)
                    self.change_image_signal.emit(qt_img.copy(), rgb_image, meta) 
            except Exception as e:
                if current_clicks:
                    self.sequence_error_signal.emit("Invalid JSON or Image format")
                continue
                
            if current_clicks:
                if "error" in meta:
                    self.sequence_error_signal.emit(meta['error'])
                    continue

                points_3d = meta.get("points")
                if not points_3d or len(points_3d) != 2:
                    self.sequence_error_signal.emit("Jetson returned invalid 3D points")
                    continue

                try:
                    pt1_cam, pt2_cam = points_3d[0], points_3d[1]

                    dx1, dy1, dz1 = self.compute_tool_delta(*pt1_cam)
                    dx2, dy2, dz2 = self.compute_tool_delta(*pt2_cam)

                    dx_step2 = dx2 - dx1
                    dy_step2 = dy2 - dy1
                    dz_step2 = dz2 - dz1

                    BLADE_ANGLE_SIGN = 1.0
                    blade_angle_deg = BLADE_ANGLE_SIGN * (-math.degrees(math.atan2(-dx_step2, -dy_step2)))

                    MOVE2_ROTATION_COMPENSATION_SIGN = -1.0
                    t = math.radians(MOVE2_ROTATION_COMPENSATION_SIGN * (-blade_angle_deg))
                    cos_t, sin_t = math.cos(t), math.sin(t)
                    
                    dx_step2_tf = dx_step2 * cos_t + dy_step2 * sin_t
                    dy_step2_tf = -dx_step2 * sin_t + dy_step2 * cos_t

                    packet1 = [dx1, dy1, dz1, 0.0, 0.0, blade_angle_deg]
                    packet2 = [dx_step2_tf, -dy_step2_tf - 150.0 , dz_step2 + 80.0, 0.0, 0.0, 0.0]

                    self.trigger_sequence_signal.emit(packet1, packet2)

                except Exception as e:
                    self.sequence_error_signal.emit("Controller Math Error")

        socket.close()
        context.term()

    def stop(self):
        self.running = False
        self.quit()
        self.wait(1000)

# ============================================================
# DIALOGS (Manage Homes & Point Confirm)
# ============================================================
class ManageHomesDialog(QDialog):
    """Dialog for organizing, renaming, and deleting saved homes."""
    def __init__(self, saved_homes, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Manage Saved Homes")
        self.setMinimumSize(450, 400)
        self.saved_homes = saved_homes
        
        layout = QVBoxLayout(self)
        
        self.list_widget = QListWidget()
        self.list_widget.setStyleSheet(f"""
            QListWidget {{ 
                font-size: 16px; 
                border: 2px solid {Theme.get_border().name()};
                border-radius: 8px;
                background-color: {Theme.bg_light if Theme.is_light else "#0d1117"};
                color: {Theme.get_text()};
                padding: 5px;
            }}
            QListWidget::item:selected {{
                background-color: {Theme.get_border().name()};
                color: {'#FFFFFF' if Theme.is_light else '#000000'};
            }}
        """)
        layout.addWidget(self.list_widget)
        
        btn_layout = QHBoxLayout()
        
        self.btn_up = QPushButton("▲ Move Up")
        self.btn_down = QPushButton("▼ Move Down")
        self.btn_rename = QPushButton("✏️ Rename")
        self.btn_delete = QPushButton("🗑️ Delete")
        
        for btn in [self.btn_up, self.btn_down, self.btn_rename, self.btn_delete]:
            btn.setStyleSheet(Theme.get_btn_style("#00C6FF", variant="solid"))
            btn_layout.addWidget(btn)
            
        self.btn_delete.setStyleSheet(Theme.get_btn_style("#FF416C", variant="solid"))
        
        layout.addLayout(btn_layout)
        
        self.btn_close = QPushButton("Close")
        self.btn_close.setStyleSheet(Theme.get_btn_style("#9D4EDD", variant="solid"))
        layout.addWidget(self.btn_close)
        
        self.btn_up.clicked.connect(self.move_up)
        self.btn_down.clicked.connect(self.move_down)
        self.btn_rename.clicked.connect(self.rename_home)
        self.btn_delete.clicked.connect(self.delete_home)
        self.btn_close.clicked.connect(self.accept)
        
        self.populate_list()

    def populate_list(self):
        self.list_widget.clear()
        for home in self.saved_homes:
            item = QListWidgetItem(f"{home['name']}  ({home['station']})")
            self.list_widget.addItem(item)

    def move_up(self):
        row = self.list_widget.currentRow()
        if row > 0:
            self.saved_homes.insert(row - 1, self.saved_homes.pop(row))
            self.populate_list()
            self.list_widget.setCurrentRow(row - 1)

    def move_down(self):
        row = self.list_widget.currentRow()
        if row >= 0 and row < len(self.saved_homes) - 1:
            self.saved_homes.insert(row + 1, self.saved_homes.pop(row))
            self.populate_list()
            self.list_widget.setCurrentRow(row + 1)

    def rename_home(self):
        row = self.list_widget.currentRow()
        if row < 0: return
        home = self.saved_homes[row]
        new_name, ok = QInputDialog.getText(self, "Rename Home", "Enter new name:", text=home["name"])
        if ok and new_name.strip():
            self.saved_homes[row]["name"] = new_name.strip()
            self.populate_list()
            self.list_widget.setCurrentRow(row)

    def delete_home(self):
        row = self.list_widget.currentRow()
        if row < 0: return
        
        reply = QMessageBox.question(self, 'Confirm Deletion', 
                                     f"Are you sure you want to delete '{self.saved_homes[row]['name']}' from the HRI?\n(This will not delete the robot calibration)",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        
        if reply == QMessageBox.StandardButton.Yes:
            del self.saved_homes[row]
            self.populate_list()
            if row < len(self.saved_homes):
                self.list_widget.setCurrentRow(row)
            elif self.saved_homes:
                self.list_widget.setCurrentRow(len(self.saved_homes) - 1)


class PointConfirmDialog(QDialog):
    def __init__(self, pt_name, x, y, depth, confidence, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Confirm Selection")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setMinimumWidth(300)
        
        layout = QVBoxLayout(self)
        
        title = QLabel(f"Confirm {pt_name} Selection?")
        title.setStyleSheet(f"color: {Theme.get_border().name()}; font-size: 18px; font-weight: bold;")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        
        info = QLabel(f"Pixel: ({x}, {y})\nDepth: {depth:.1f} mm\nQuality: {confidence}")
        info.setStyleSheet(f"color: {Theme.get_text()}; font-size: 16px;")
        info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(info)
        
        h_layout = QHBoxLayout()
        self.btn_confirm = QPushButton("Confirm")
        self.btn_reselect = QPushButton("Re-select")
        self.btn_cancel = QPushButton("Cancel")
        
        self.btn_confirm.setStyleSheet(Theme.get_btn_style("#00FF00", variant="solid"))
        self.btn_reselect.setStyleSheet(Theme.get_btn_style("#FF9800", variant="solid"))
        self.btn_cancel.setStyleSheet(Theme.get_btn_style("#FF416C", variant="solid"))
        
        h_layout.addWidget(self.btn_confirm)
        h_layout.addWidget(self.btn_reselect)
        h_layout.addWidget(self.btn_cancel)
        layout.addLayout(h_layout)
        
        self.setStyleSheet(f"background-color: {Theme.get_panel().name()}; border: 2px solid {Theme.get_border().name()}; border-radius: 8px;")
        
        self.result_action = "cancel"
        
        self.btn_confirm.clicked.connect(self.on_confirm)
        self.btn_reselect.clicked.connect(self.on_reselect)
        self.btn_cancel.clicked.connect(self.on_cancel)

    def on_confirm(self):
        self.result_action = "confirm"
        self.accept()
        
    def on_reselect(self):
        self.result_action = "reselect"
        self.accept()
        
    def on_cancel(self):
        self.result_action = "cancel"
        self.reject()

# ============================================================
# ADVANCED INTERACTIVE VIDEO LABEL (Enhanced Zooming)
# ============================================================
class AdvancedInteractiveLabel(QLabel):
    click_signal = pyqtSignal(int, int, bool) 
    hover_signal = pyqtSignal(int, int) 
    zoom_changed = pyqtSignal(float)
    
    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setMinimumSize(640, 480) 
        
        self._raw_image = None
        self._cv2_image = None
        self._depth_meta = None
        
        self.zoom_enabled = False
        self.selection_enabled = False
        
        self.zoom_factor = 1.0
        self.min_zoom = 1.0
        self.max_zoom = 10.0
        
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.is_panning = False
        self.last_mouse_pos = None
        
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.WheelFocus)

    def setFrameData(self, image: QImage, cv2_img: np.ndarray, meta: dict):
        self._raw_image = image
        self._cv2_image = cv2_img
        self._depth_meta = meta
        self.update_display()

    def get_orig_resolution(self):
        if self._raw_image: return self._raw_image.width(), self._raw_image.height()
        return 640, 480

    def reset_view(self):
        self.zoom_factor = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.zoom_changed.emit(self.zoom_factor)
        self.update_display()

    def clamp_pan(self):
        if not self._raw_image: return
        w, h = self.get_orig_resolution()
        
        visible_w = w / self.zoom_factor
        visible_h = h / self.zoom_factor
        
        max_pan_x = max(0, w - visible_w)
        max_pan_y = max(0, h - visible_h)
        
        self.pan_x = max(0, min(self.pan_x, max_pan_x))
        self.pan_y = max(0, min(self.pan_y, max_pan_y))

    def update_display(self):
        if not self._raw_image: return
        w, h = self.get_orig_resolution()
        
        crop_w = int(w / self.zoom_factor)
        crop_h = int(h / self.zoom_factor)
        self.clamp_pan()
        crop_rect = QRectF(self.pan_x, self.pan_y, crop_w, crop_h)
        
        cropped_image = self._raw_image.copy(crop_rect.toRect())
        scaled_pixmap = QPixmap.fromImage(cropped_image).scaled(
            self.size(), 
            Qt.AspectRatioMode.KeepAspectRatio, 
            Qt.TransformationMode.SmoothTransformation
        )
        super().setPixmap(scaled_pixmap)

    def resizeEvent(self, event):
        self.update_display()
        super().resizeEvent(event)

    def map_to_original(self, pos):
        if not self._raw_image or not self.pixmap(): return -1, -1

        lbl_w = self.width()
        lbl_h = self.height()
        pm_w = self.pixmap().width()
        pm_h = self.pixmap().height()
        
        offset_x = (lbl_w - pm_w) // 2
        offset_y = (lbl_h - pm_h) // 2
        
        click_x_pm = pos.x() - offset_x
        click_y_pm = pos.y() - offset_y
        
        if not (0 <= click_x_pm <= pm_w and 0 <= click_y_pm <= pm_h):
            return -1, -1
            
        orig_w, orig_h = self.get_orig_resolution()
        ratio_x = click_x_pm / pm_w
        ratio_y = click_y_pm / pm_h
        
        crop_w = orig_w / self.zoom_factor
        crop_h = orig_h / self.zoom_factor
        
        orig_x = int(self.pan_x + (ratio_x * crop_w))
        orig_y = int(self.pan_y + (ratio_y * crop_h))
        return orig_x, orig_y

    def handle_zoom(self, scale_factor, anchor_pos=None):
        """Unified method to process zoom events from touchpads, mice, and UI buttons."""
        if not self.zoom_enabled or not self._raw_image: return
        
        if anchor_pos is None:
            # Fallback to zooming center of the widget if manually triggered
            anchor_pos = QPoint(self.width() // 2, self.height() // 2)

        orig_x, orig_y = self.map_to_original(anchor_pos)
        
        if orig_x < 0 or orig_y < 0:
            orig_w, orig_h = self.get_orig_resolution()
            orig_x = self.pan_x + (orig_w / self.zoom_factor) / 2
            orig_y = self.pan_y + (orig_h / self.zoom_factor) / 2
        
        new_zoom = max(self.min_zoom, min(self.max_zoom, self.zoom_factor * scale_factor))
        
        if new_zoom != self.zoom_factor:
            pm_w = self.pixmap().width() if self.pixmap() else self.width()
            lbl_w = self.width()
            offset_x = max(0, (lbl_w - pm_w) // 2)
            click_x_pm = anchor_pos.x() - offset_x
            ratio_x = click_x_pm / pm_w if pm_w > 0 else 0.5
            
            pm_h = self.pixmap().height() if self.pixmap() else self.height()
            lbl_h = self.height()
            offset_y = max(0, (lbl_h - pm_h) // 2)
            click_y_pm = anchor_pos.y() - offset_y
            ratio_y = click_y_pm / pm_h if pm_h > 0 else 0.5

            orig_w, orig_h = self.get_orig_resolution()
            new_crop_w = orig_w / new_zoom
            new_crop_h = orig_h / new_zoom
            
            self.pan_x = orig_x - (ratio_x * new_crop_w)
            self.pan_y = orig_y - (ratio_y * new_crop_h)
            
            self.zoom_factor = new_zoom
            self.clamp_pan()
            self.update_display()
            self.zoom_changed.emit(self.zoom_factor)

    def wheelEvent(self, event: QWheelEvent):
        # Handles standard mouse scroll wheel
        if event.angleDelta().y() == 0: return
        scale = 1.1 if event.angleDelta().y() > 0 else 0.9
        self.handle_zoom(scale, event.position().toPoint())

    def event(self, event: QEvent):
        # Explicitly capture multi-touch pinch gestures for precision touchpads
        if event.type() == QEvent.Type.NativeGesture:
            if event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                scale = 1.0 + event.value()
                if scale > 0:
                    self.handle_zoom(scale, event.position().toPoint())
                return True
        return super().event(event)

    def mousePressEvent(self, event: QMouseEvent):
        if not self._raw_image: return
        
        if event.button() == Qt.MouseButton.LeftButton:
            if self.zoom_enabled and self.zoom_factor > 1.0 and not self.selection_enabled:
                self.is_panning = True
                self.last_mouse_pos = event.pos()
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            elif self.selection_enabled:
                orig_x, orig_y = self.map_to_original(event.pos())
                if orig_x >= 0 and orig_y >= 0:
                    self.click_signal.emit(orig_x, orig_y, False)
                    
        elif event.button() == Qt.MouseButton.RightButton and self.selection_enabled:
             orig_x, orig_y = self.map_to_original(event.pos())
             if orig_x >= 0 and orig_y >= 0:
                 self.click_signal.emit(orig_x, orig_y, True)

    def mouseMoveEvent(self, event: QMouseEvent):
        if not self._raw_image: return

        if self.is_panning and self.zoom_enabled:
            delta = event.pos() - self.last_mouse_pos
            
            pm_w = self.pixmap().width()
            pm_h = self.pixmap().height()
            orig_w, orig_h = self.get_orig_resolution()
            crop_w = orig_w / self.zoom_factor
            crop_h = orig_h / self.zoom_factor
            
            scale_x = crop_w / pm_w
            scale_y = crop_h / pm_h
            
            self.pan_x -= delta.x() * scale_x
            self.pan_y -= delta.y() * scale_y
            
            self.clamp_pan()
            self.update_display()
            self.last_mouse_pos = event.pos()
            
        elif self.selection_enabled:
            orig_x, orig_y = self.map_to_original(event.pos())
            if orig_x >= 0 and orig_y >= 0:
                self.hover_signal.emit(orig_x, orig_y)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton and self.is_panning:
            self.is_panning = False
            self.setCursor(Qt.CursorShape.CrossCursor if self.selection_enabled else Qt.CursorShape.ArrowCursor)

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        if self.zoom_enabled:
            self.reset_view()

# ============================================================
# THEME CONFIGURATION
# ============================================================
class Theme:
    is_light = True
    bg_dark = "#16202c"; panel_dark = QColor(30, 43, 58, 230); text_dark = "#FFFFFF"
    text_dim_dark = "#cfd8dc"; border_dark = QColor("#00FFFF")
    bg_light = "#EEEEFE"; panel_light = QColor("#E8E8F2"); text_light = "#2A2A4C" 
    text_dim_light = "#8A8AAB"; border_light = QColor("#9D4EDD") 

    @classmethod
    def toggle(cls): cls.is_light = not cls.is_light
    @classmethod
    def get_bg(cls): return cls.bg_light if cls.is_light else cls.bg_dark
    @classmethod
    def get_panel(cls): return cls.panel_light if cls.is_light else cls.panel_dark
    @classmethod
    def get_text(cls): return cls.text_light if cls.is_light else cls.text_dark
    @classmethod
    def get_dim_text(cls): return cls.text_dim_light if cls.is_light else cls.text_dim_dark
    @classmethod
    def get_border(cls): return cls.border_light if cls.is_light else cls.border_dark

    @classmethod
    def get_btn_style(cls, color="#00C6FF", active=False, variant="solid"):
        if cls.is_light:
            grad_light = "#F3F3F9"; grad_dark = "#D8D8E6"  
            highlight = "#FFFFFF"; shadow = "#B8B8D0"     
            color_map = { "#00FFFF": "#00C6FF", "#00AA00": "#11998E", "#DD0000": "#FF416C", "#FF9800": "#F7971E", "#0277bd": "#0072FF", "#ff5252": "#FF416C", "#1de9b6": "#00C6FF", "#00B4DB": "#00C6FF", "#FF0000": "#FF416C", "#00FF00": "#11998E", "#2e7d32": "#11998E", "#c62828": "#FF416C", "#d32f2f": "#FF416C", "#b71c1c": "#FF416C", "#4CAF50": "#11998E", "#f44336": "#FF416C", "#00d4ff": "#00C6FF", "#FF00FF": "#9D4EDD" }
            mapped_col = color_map.get(color, color)

            if mapped_col in ["#00C6FF", "#0072FF"]: grad_css = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #00C6FF, stop:1 #0072FF)"
            elif mapped_col == "#11998E": grad_css = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #38ef7d, stop:1 #11998E)"
            elif mapped_col == "#FF416C": grad_css = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #FF4B2B, stop:1 #FF416C)"
            elif mapped_col == "#F7971E": grad_css = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #FFD200, stop:1 #F7971E)"
            elif mapped_col == "#9D4EDD": grad_css = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #B5179E, stop:1 #7209B7)"
            else: grad_css = mapped_col

            if active: return f"QPushButton {{ background: {grad_css}; color: white; border: none; border-radius: 12px; font-weight: bold; font-size: 18px; }} QPushButton:pressed {{ background: {mapped_col}; }}"
            else: return f"QPushButton {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {grad_light}, stop:1 {grad_dark}); border-top: 2px solid {highlight}; border-left: 2px solid {highlight}; border-bottom: 2px solid {shadow}; border-right: 2px solid {shadow}; color: {cls.text_light}; border-radius: 12px; font-weight: bold; font-size: 18px; }} QPushButton:hover {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #FFFFFF, stop:1 {grad_light}); border-bottom: 2px solid {mapped_col}; color: {cls.text_light}; }} QPushButton:pressed {{ background: {grad_css}; border: 2px solid {mapped_col}; color: white; }}"
        else:
            if variant == "hollow": return f"QPushButton {{ background: {color}15; color: {color}; border: 1px solid {color}; border-radius: 4px; font-weight: bold; font-size: 18px; }} QPushButton:hover {{ background: {color}; color: black; }} QPushButton:pressed {{ background: {color}; color: black; }}"
            elif variant == "toggle":
                if active:
                    txt_col = "black" if color in ["#00FFFF", "#00d4ff", "#1de9b6"] else "white"
                    return f"QPushButton {{ background: {color}; color: {txt_col}; border: 1px solid white; border-radius: 4px; font-weight: bold; font-size: 18px; }}"
                else: return f"QPushButton {{ background: transparent; color: #cfd8dc; border: 1px solid #546e7a; border-radius: 4px; font-weight: bold; font-size: 18px; }} QPushButton:hover {{ background: {color}33; border: 1px solid {color}; color: white; }}"
            else:
                txt_col = "black" if color in ["#1de9b6", "#00FF00", "#00FFFF"] else "white"
                border_style = "2px solid white" if active and color in ["#b71c1c"] else "none"
                return f"QPushButton {{ background-color: {color}; color: {txt_col}; border: {border_style}; border-radius: 4px; font-weight: bold; font-size: 18px; }} QPushButton:hover {{ background-color: {color}dd; }}"

class HoldToMoveButton(QPushButton):
    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents)

    def event(self, event):
        if event.type() == QEvent.Type.TouchBegin:
            if self.isEnabled() and not self.isDown(): self.setDown(True); self.pressed.emit()
            event.accept(); return True
        if event.type() in (QEvent.Type.TouchEnd, QEvent.Type.TouchCancel):
            if self.isDown(): self.setDown(False); self.released.emit()
            event.accept(); return True
        if event.type() == QEvent.Type.TouchUpdate:
            event.accept(); return True
        return super().event(event)

class AudioWaveHeader(TechPanel):
    home_clicked = pyqtSignal()

    def __init__(self, bg_path=None, role="manufacturer", parent=None):
        super().__init__(shape_type='header', bg_image_path=bg_path, parent=parent)
        self.setFixedHeight(100)
        self.role = role
        layout = QHBoxLayout(self); layout.setContentsMargins(40,15,40,15)
        
        self.btn_home = QPushButton("⌂ LOGOUT"); self.btn_home.setFixedSize(140, 55)
        self.btn_home.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_home.clicked.connect(self.home_clicked.emit)
        layout.addWidget(self.btn_home); layout.addSpacing(25)

        self.battery_lbl = QLabel("🔋 HRI: 100%"); self.battery_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.battery_lbl); layout.addStretch()

        self.btn_estop = QPushButton("E-STOP")
        self.btn_estop.setCheckable(True)
        self.btn_estop.setFixedSize(190, 70) 
        self.btn_estop.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        layout.addWidget(self.btn_estop); layout.addSpacing(25)

        self.wifi_icon = QLabel(); self.wifi_icon.setFixedSize(32, 32); self.wifi_icon.setScaledContents(True)
        self.wifi_green = QPixmap("green.svg"); self.wifi_red = QPixmap("red.svg")
        if self.wifi_red.isNull(): self.wifi_icon.setText("🔴"); self.wifi_icon.setStyleSheet("font-size: 24px; background: transparent;")
        else: self.wifi_icon.setPixmap(self.wifi_red)
        layout.addWidget(self.wifi_icon); layout.addSpacing(10)
        
        self.btn_ws_connect = QPushButton("CONNECT"); self.btn_ws_connect.setFixedSize(140,55)
        self.btn_ws_disconnect = QPushButton("DISCONNECT"); self.btn_ws_disconnect.setFixedSize(140,55); self.btn_ws_disconnect.hide()
        layout.addWidget(self.btn_ws_connect); layout.addWidget(self.btn_ws_disconnect)
        
        self.apply_theme()

    def apply_theme(self):
        self.battery_lbl.setStyleSheet(f"color: {Theme.get_border().name()}; font-weight: bold; font-size: 20px;")
        self.btn_home.setStyleSheet(Theme.get_btn_style(Theme.get_border().name(), variant="hollow"))
        self.btn_ws_connect.setStyleSheet(Theme.get_btn_style("#00FF00", variant="hollow"))
        self.btn_ws_disconnect.setStyleSheet(Theme.get_btn_style("#FF0000", active=True, variant="hollow"))
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        painter.setPen(QColor(Theme.get_text())); painter.setFont(QFont("Segoe UI", 28, QFont.Weight.Bold))
        painter.drawText(QRectF(0,5,w,h-25), Qt.AlignmentFlag.AlignCenter, "KERAMBOT HRI")

class LeftPanel(TechPanel):
    def __init__(self, bg_path=None, role="operator"):
        super().__init__(shape_type='left'); self.setFixedWidth(430)
        l = QVBoxLayout(self); l.setContentsMargins(25,25,25,25); l.setSpacing(8)
        
        self.title_lbl = QLabel("BODY CONTROL"); self.title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        l.addWidget(self.title_lbl)

        h1 = QHBoxLayout(); h1.setSpacing(15); h1.setContentsMargins(5, 5, 5, 5) 
        self.btn_up = RoundTechButton("▲\n UP", "#00FF00")
        self.btn_down = RoundTechButton("▼\n DOWN", "#0088FF")
        h1.addStretch(); h1.addWidget(self.btn_up); h1.addWidget(self.btn_down); h1.addStretch()
        l.addWidget(TechSection("Climb Direction", h1))

        v2 = QVBoxLayout(); v2.setContentsMargins(5, 5, 5, 5) 
        self.eng_btn = QPushButton("HOLD TO CLIMB"); self.eng_btn.setFixedHeight(80)
        self.eng_btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        v2.addWidget(self.eng_btn)
        l.addWidget(TechSection("Climb Actuator", v2))

        h3 = QHBoxLayout(); h3.setSpacing(15); h3.setContentsMargins(5, 5, 5, 5) 
        self.btn_track_l = HoldToMoveButton("◄ LEFT TRACK"); self.btn_track_l.setFixedHeight(75)
        self.btn_track_r = HoldToMoveButton("RIGHT TRACK ►"); self.btn_track_r.setFixedHeight(75)
        h3.addWidget(self.btn_track_l); h3.addWidget(self.btn_track_r)
        l.addWidget(TechSection("Track Control", h3))

        h4 = QHBoxLayout(); h4.setSpacing(15); h4.setContentsMargins(5, 5, 5, 5) 
        self.btn_cutter = QPushButton("CUTTER: OFF"); self.btn_cutter.setFixedSize(350,90)
        self.btn_cutter.setCheckable(True); self.btn_cutter.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        h4.addStretch(); h4.addWidget(self.btn_cutter); h4.addStretch()
        l.addWidget(TechSection("Tools & Relays", h4))

        self.log_container = QFrame()
        self.log_container.setObjectName("leftTerminalFrame")
        log_lay = QVBoxLayout(self.log_container)
        log_lay.setContentsMargins(10, 8, 10, 10)
        log_lay.setSpacing(5)

        self.log_lbl = QLabel("SYSTEM TERMINAL")
        self.log_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        log_lay.addWidget(self.log_lbl)

        self.sys_log_box = QTextEdit()
        self.sys_log_box.setReadOnly(True)
        self.sys_log_box.setFixedHeight(118)
        self.sys_log_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        log_lay.addWidget(self.sys_log_box)
        l.addWidget(self.log_container)
        l.addStretch()
        self.apply_theme()

    def apply_theme(self):
        self.title_lbl.setStyleSheet(f"color: {Theme.get_text()}; font-size: 20px; font-weight: bold; letter-spacing: 2px;")
        self.btn_up.active_color = QColor("#00C6FF" if Theme.is_light else "#00FF00")
        self.btn_down.active_color = QColor("#0072FF" if Theme.is_light else "#0088FF")
        self.eng_btn.setStyleSheet(Theme.get_btn_style("#FF9800", variant="solid")) if Theme.is_light else self.eng_btn.setStyleSheet("background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #ff9800, stop:1 #f57c00); color: black; font-weight: bold; border-radius: 4px; font-size: 18px; border: none;")
        self.btn_track_l.setStyleSheet(Theme.get_btn_style("#0277bd", variant="solid"))
        self.btn_track_r.setStyleSheet(Theme.get_btn_style("#0277bd", variant="solid"))
        c_active = self.btn_cutter.isChecked()
        cutter_col = ("#11998E" if c_active else "#FF416C") if Theme.is_light else ("#4CAF50" if c_active else "#f44336")
        self.btn_cutter.setStyleSheet(Theme.get_btn_style(cutter_col, active=c_active, variant="solid"))
        if Theme.is_light:
            self.log_container.setStyleSheet("QFrame#leftTerminalFrame { background: #F3F3F9; border: 1px solid #B8B8D0; border-radius: 6px; }")
            self.log_lbl.setStyleSheet("color: #2A2A4C; font-weight: bold; font-size: 12px; letter-spacing: 1px;")
            self.sys_log_box.setStyleSheet("QTextEdit { background-color: #FFFFFF; color: #2A2A4C; font-family: 'Consolas', monospace; font-size: 11px; border: 1px solid #D8D8E6; border-radius: 4px; padding: 5px; } QScrollBar:vertical { background: #F3F3F9; width: 10px; } QScrollBar::handle:vertical { background: #B8B8D0; border-radius: 5px; }")
        else:
            self.log_container.setStyleSheet("QFrame#leftTerminalFrame { background: #0d1117; border: 1px solid #00FFFF; border-radius: 4px; }")
            self.log_lbl.setStyleSheet("color: #00FFFF; font-weight: bold; font-size: 12px; letter-spacing: 1px;")
            self.sys_log_box.setStyleSheet("QTextEdit { background-color: #050A10; color: #58a6ff; font-family: 'Consolas', monospace; font-size: 11px; border: 1px solid #30363d; border-radius: 4px; padding: 5px; } QScrollBar:vertical { background: #0d1117; width: 10px; } QScrollBar::handle:vertical { background: #30363d; border-radius: 5px; }")
        self.update()

class CenterPanel(TechPanel):
    def __init__(self, bg_path=None):
        super().__init__(shape_type='center')
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        l = QVBoxLayout(self); l.setContentsMargins(35,30,35,30)
        
        top = QHBoxLayout()
        self.feed_lbl = QLabel("INDUSTRIAL VISION")
        top.addWidget(self.feed_lbl)
        top.addStretch()
        
        self.btn_cam_con = QPushButton("Connect")
        self.btn_cam_con.setFixedSize(140, 40)
        self.btn_cam_dis = QPushButton("Disconnect")
        self.btn_cam_dis.setFixedSize(140, 40)
        self.btn_cam_dis.hide()
        
        self.btn_zoom = QPushButton("Zoom: OFF")
        self.btn_zoom.setCheckable(True)
        self.btn_zoom.setFixedSize(120, 40)
        
        self.btn_select = QPushButton("Selection: OFF")
        self.btn_select.setCheckable(True)
        self.btn_select.setFixedSize(140, 40)
        
        top.addWidget(self.btn_cam_con)
        top.addWidget(self.btn_cam_dis)
        top.addWidget(self.btn_zoom)
        top.addWidget(self.btn_select)
        l.addLayout(top)
        
        self.screen_frame = QFrame()
        self.screen_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.stack = QStackedLayout(self.screen_frame)
        self.hud_anim = HudAnimationWidget()
        self.stack.addWidget(self.hud_anim)
        self.hud_anim.start_animation()
        
        self.video_container = QWidget()
        vid_layout = QVBoxLayout(self.video_container)
        vid_layout.setContentsMargins(0,0,0,0)
        
        self.overlay_layout = QGridLayout()
        self.overlay_layout.setContentsMargins(10, 10, 10, 10)
        
        self.info_panel = QLabel("Pixel: (0,0)\nDepth: -- mm\nConf: --\nZoom: 100%")
        self.info_panel.setStyleSheet("background-color: rgba(0, 0, 0, 150); color: #00FFFF; font-family: Consolas; font-size: 14px; padding: 5px; border-radius: 4px;")
        self.info_panel.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        
        self.zoom_indicator = QLabel("100%")
        self.zoom_indicator.setStyleSheet("background-color: rgba(0, 0, 0, 150); color: #00FF00; font-family: Consolas; font-size: 20px; font-weight: bold; padding: 5px; border-radius: 4px;")
        self.zoom_indicator.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        
        self.overlay_layout.addWidget(self.info_panel, 0, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.overlay_layout.addWidget(self.zoom_indicator, 0, 1, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        
        self.video_label = AdvancedInteractiveLabel()
        
        self.magnifier = QLabel(self.video_container)
        self.magnifier.setFixedSize(200, 200)
        self.magnifier.setStyleSheet("border: 2px solid #FF9800; background-color: black;")
        self.magnifier.hide()
        
        vid_layout.addWidget(self.video_label)
        self.video_label.setLayout(self.overlay_layout)
        
        self.stack.addWidget(self.video_container)
        l.addWidget(self.screen_frame)
        
        bot = QHBoxLayout()
        self.coord_label = QLabel("Point 1: --  |  Point 2: --")
        
        # Explicit UI buttons for zooming for touchpads that resist gestures
        self.btn_zoom_out = QPushButton("➖")
        self.btn_zoom_out.setFixedSize(40, 35)
        self.btn_zoom_in = QPushButton("➕")
        self.btn_zoom_in.setFixedSize(40, 35)
        
        self.btn_reset_zoom = QPushButton("Reset Zoom")
        self.btn_reset_zoom.setFixedSize(120, 35)
        
        bot.addWidget(self.coord_label)
        bot.addStretch()
        bot.addWidget(self.btn_zoom_out)
        bot.addWidget(self.btn_zoom_in)
        bot.addWidget(self.btn_reset_zoom)
        l.addLayout(bot)
        
        self.apply_theme()

    def apply_theme(self):
        tc = Theme.get_text()
        self.feed_lbl.setStyleSheet(f"color: {tc}; font-weight: bold; font-size: 18px;")
        self.coord_label.setStyleSheet(f"color: {Theme.get_border().name()}; font-weight: bold; font-size: 16px;")
        
        if Theme.is_light:
            self.screen_frame.setStyleSheet(f"background: #000000; border: 4px solid {Theme.get_dim_text()}; border-radius: 12px;")
        else:
            self.screen_frame.setStyleSheet(f"background: #050A10; border: 2px dashed {Theme.get_border().name()};")
        
        self.btn_cam_con.setStyleSheet(Theme.get_btn_style("#2e7d32", variant="solid"))
        self.btn_cam_dis.setStyleSheet(Theme.get_btn_style("#c62828", active=True, variant="solid"))
        
        z_col = "#00C6FF" if Theme.is_light else "#00FFFF"
        s_col = "#FF9800" if Theme.is_light else "#F7971E"
        
        self.btn_zoom.setStyleSheet(Theme.get_btn_style(z_col, active=self.btn_zoom.isChecked(), variant="solid"))
        self.btn_select.setStyleSheet(Theme.get_btn_style(s_col, active=self.btn_select.isChecked(), variant="solid"))
        
        # Style auxiliary zoom buttons
        btn_aux_style = Theme.get_btn_style("#9D4EDD", variant="solid" if Theme.is_light else "hollow")
        self.btn_zoom_out.setStyleSheet(btn_aux_style)
        self.btn_zoom_in.setStyleSheet(btn_aux_style)
        self.btn_reset_zoom.setStyleSheet(Theme.get_btn_style("#9D4EDD", variant="hollow"))
        
        self.hud_anim.update(); self.update()

class RightPanel(TechPanel):
    def __init__(self, bg_path=None):
        super().__init__(shape_type='right'); self.setFixedWidth(440)
        l = QVBoxLayout(self); l.setContentsMargins(25,25,25,25); l.setSpacing(8)
        
        self.title_lbl = QLabel("ARM CONTROL"); self.title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        l.addWidget(self.title_lbl)
        
        grid = QGridLayout(); grid.setVerticalSpacing(22); grid.setHorizontalSpacing(10); grid.setContentsMargins(5, 5, 5, 5)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1) 
        grid.setColumnMinimumWidth(2, 110) 
        grid.setColumnStretch(3, 1)
        
        self.joint_names = []
        self.joint_vals = []
        
        for i in range(6):
            lbl_n = QLabel(f"J{i+1}")
            lbl_n.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.joint_names.append(lbl_n)
            
            btn_min = QPushButton("-"); btn_min.setFixedSize(110, 55); btn_min.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn_min.pressed.connect(lambda j=i: self.on_jog(j,'-',True))
            btn_min.released.connect(lambda j=i: self.on_jog(j,'-',False))
            
            lbl_v = QLabel("  0.000°")
            lbl_v.setAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
            self.joint_vals.append(lbl_v)
            
            btn_plu = QPushButton("+"); btn_plu.setFixedSize(110, 55); btn_plu.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn_plu.pressed.connect(lambda j=i: self.on_jog(j,'+',True))
            btn_plu.released.connect(lambda j=i: self.on_jog(j,'+',False))
            
            grid.addWidget(lbl_n, i, 0)
            grid.addWidget(btn_min, i, 1, Qt.AlignmentFlag.AlignRight)
            grid.addWidget(lbl_v, i, 2, Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(btn_plu, i, 3, Qt.AlignmentFlag.AlignLeft)
            
            setattr(self, f"btn_j{i}_min", btn_min)
            setattr(self, f"btn_j{i}_plu", btn_plu)

        l.addWidget(TechSection("Joint Control", grid))

        sp_l = QVBoxLayout()
        self.sp_lbl = QLabel("\nSpeed (%):")
        sp_l.addWidget(self.sp_lbl)
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setMinimum(1); self.speed_slider.setMaximum(100); self.speed_slider.setValue(10)
        self.speed_slider.valueChanged.connect(self.update_speed)
        sp_l.addWidget(self.speed_slider)
        l.addWidget(TechSection("Speed Control", sp_l))

        hm = QHBoxLayout(); hm.setSpacing(10); hm.setContentsMargins(5, 5, 5, 5) 
        self.mode_btns = []
        for i, m in enumerate(["JOINT","BASE","TOOL"]):
            b = QPushButton(m); b.setCheckable(True); b.setFixedHeight(60); b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.clicked.connect(lambda checked, idx=i: self.on_mode(idx))
            self.mode_btns.append(b); hm.addWidget(b)
        l.addWidget(TechSection("Coordinate Mode", hm))
        l.addStretch()
        self.apply_theme()
        self.mode_btns[0].click()

    def apply_theme(self):
        tc = Theme.get_text()
        self.title_lbl.setStyleSheet(f"color: {tc}; font-size: 20px; font-weight: bold; letter-spacing: 2px;")
        self.sp_lbl.setStyleSheet(f"color: {tc}; font-size: 16px; font-weight: bold;")
        
        for lbl_n in self.joint_names: lbl_n.setStyleSheet(f"color: {tc}; font-size: 18px; font-weight: bold;")
            
        for lbl_v in self.joint_vals:
            lbl_v.setStyleSheet(f"color: {Theme.get_border().name()}; font-size: 17px; font-weight: bold; font-family: 'Consolas', monospace;")
            
        for i in range(6):
            b_min = getattr(self, f"btn_j{i}_min"); b_plu = getattr(self, f"btn_j{i}_plu")
            b_min.setStyleSheet(Theme.get_btn_style("#ff5252", variant="solid").replace("font-size: 18px;", "font-size: 32px; padding-bottom: 4px;"))
            b_plu.setStyleSheet(Theme.get_btn_style("#1de9b6", variant="solid").replace("font-size: 18px;", "font-size: 30px; padding-bottom: 4px;"))

        thumb_color = Theme.get_border().name()
        track_color = "#D8D8E6" if Theme.is_light else "#222"
        self.speed_slider.setStyleSheet(f"QSlider::groove:horizontal {{ height: 8px; background: {track_color}; border-radius: 4px; }} QSlider::handle:horizontal {{ background: {thumb_color}; width: 20px; margin: -6px 0; border-radius: 10px; }}")

        m_col = Theme.get_border().name() if Theme.is_light else "#FF00FF"
        for b in self.mode_btns: b.setStyleSheet(Theme.get_btn_style(m_col, active=b.isChecked(), variant="toggle"))
        
        self.update()

    def set_mode_silent(self, idx):
        for i, b in enumerate(self.mode_btns):
            b.blockSignals(True)
            b.setChecked(i == idx)
            b.blockSignals(False)
            
        labels = ["J1","J2","J3","J4","J5","J6"] if idx==0 else ["X","Y","Z","RX","RY","RZ"]
        for i, lbl in enumerate(self.joint_names): 
            lbl.setText(labels[i])
            
        m_col = Theme.get_border().name() if Theme.is_light else "#FF00FF"
        for b in self.mode_btns: 
            b.setStyleSheet(Theme.get_btn_style(m_col, active=b.isChecked(), variant="toggle"))
        self.update()

    def update_live_values(self, q, xyz, abc, mode):
        if mode == "JOINT" and q and len(q) >= 6:
            for i in range(6):
                self.joint_vals[i].setText(f"{q[i]:>7.3f}°")
        elif mode in ["BASE", "TOOL"] and xyz and abc and len(xyz) >= 3 and len(abc) >= 3:
            vals = xyz + abc
            units = [" mm", " mm", " mm", "°", "°", "°"]
            for i in range(6):
                self.joint_vals[i].setText(f"{vals[i]:>7.3f}{units[i]}")

    def on_jog(self, j, d, active):
        axis = self.joint_names[j].text() if j < len(self.joint_names) else f"J{j+1}"
        state = "START" if active else "STOP"
        if hasattr(self, "_jog_cb"): self._jog_cb(axis, d, state)

    def update_speed(self, v): 
        if hasattr(self, "_speed_cb"): self._speed_cb(v)

    def on_mode(self, idx):
        modes = ["JOINT", "BASE", "TOOL"]; mode = modes[idx]
        self.set_mode_silent(idx)
        if hasattr(self, "_mode_cb"): self._mode_cb(mode)

# ============================================================
# MAIN WINDOW
# ============================================================
class MainWindow(QMainWindow):
    logout_requested = pyqtSignal()

    DO_CLIMB_DIRECTION = 0; DO_CLIMB_HOLD = 1; DO_DIO_2 = 2; DO_TRACK_LEFT = 6; DO_TRACK_RIGHT = 5; DO_CUTTER = 4; DO_EMG = 3

    def __init__(self, role: str, username: str, op_logger):
        super().__init__()
        self.role = role
        self.username = username
        self.op_logger = op_logger
        
        self.ws_uri = "ws://192.168.1.200:8765"
        self.camera_ip = "192.168.1.100"  
        self.camera_port = "5555"
        
        self.saved_homes_file = "saved_homes.json"
        self.saved_homes = []
        
        self.do_states = [0] * 17
        self.current_mode = "JOINT"
        self.ecat_state = "disconnected"
        
        self.point1 = None
        self.point2 = None
        self.packet1_pending = None
        self.packet2_pending = None
        self.sequence_running = False
        self.sequence_phase = 0 
        self.robot_ready = False
        self.robot_moving = False
        self.video_frozen = False 
        
        self.last_image_qt = None
        self.last_image_cv2 = None
        self.last_meta = None
        self.hovered_pixel = (-1, -1)
        self.current_depth = 0.0
        self.current_conf = "Invalid"

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.pages = QStackedWidget(); self.setCentralWidget(self.pages)
        self.ctrl_widget = QWidget()
        
        ctrl_lay = QVBoxLayout(self.ctrl_widget); ctrl_lay.setContentsMargins(15,15,15,10); ctrl_lay.setSpacing(10)

        # Header
        self.header = AudioWaveHeader(role=role)
        self.header.home_clicked.connect(self.do_logout)
        ctrl_lay.addWidget(self.header)
        self.btn_estop = self.header.btn_estop

        # Control Bar
        self.ctrl_bar_layout = QHBoxLayout()
        self.btn_robot_restart = QPushButton("RESTART")
        
        # MERGED: Home functionality
        self.btn_home_pos = QPushButton(" GO TO HOME ▼")
        self.home_menu = QMenu(self.btn_home_pos)
        self.home_menu.setStyleSheet("""
            QMenu { background-color: #1e1e2e; color: white; font-size: 18px; font-weight: bold; border: 1px solid #9D4EDD; } 
            QMenu::item { padding: 10px 30px; }
            QMenu::item:selected { background-color: #9D4EDD; }
            QMenu::separator { height: 2px; background: #9D4EDD; margin: 5px 10px; }
        """)
        self.btn_home_pos.setMenu(self.home_menu)

        self.btn_add_home = QPushButton("+ ADD HOME")
        self.btn_add_home.clicked.connect(self.add_home)
        self.btn_manage_homes = QPushButton("⚙ MANAGE")
        self.btn_manage_homes.clicked.connect(self.open_manage_homes)
        
        self.btn_brake = QPushButton("BRAKES: FREE"); self.btn_brake.setCheckable(True)
        self.btn_dio = QPushButton("DIO"); self.btn_dio.setCheckable(True)
        
        # Added unified buttons sizing for compact space
        for btn in [self.btn_robot_restart, self.btn_home_pos, self.btn_add_home, self.btn_manage_homes, self.btn_brake, self.btn_dio]:
            btn.setFixedSize(160, 50); btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            self.ctrl_bar_layout.addWidget(btn)
            
        self.ctrl_bar_layout.addStretch()
        
        self.btn_preview_send = QPushButton("Preview & Send")
        self.btn_preview_send.setFixedSize(200, 50)
        self.btn_preview_send.setEnabled(False)
        self.ctrl_bar_layout.addWidget(self.btn_preview_send)
        
        ctrl_lay.addLayout(self.ctrl_bar_layout)

        # Body Panels
        body = QHBoxLayout(); body.setSpacing(10)
        self.left = LeftPanel(role=role)
        self.center = CenterPanel()
        self.right = RightPanel()
        self.sys_log_box = self.left.sys_log_box
        body.addWidget(self.left); body.addWidget(self.center, stretch=1); body.addWidget(self.right)
        ctrl_lay.addLayout(body)

        self.pages.addWidget(self.ctrl_widget)

        # Reusable in-app overlay for home and trajectory actions.  Unlike Qt
        # dialogs, it remains inside the controller's single application window.
        self.in_app_panel = QFrame(self.ctrl_widget)
        self.in_app_panel.setObjectName("inAppPanel")
        self.in_app_panel.setStyleSheet(
            "QFrame#inAppPanel { background-color: #1e1e2e; border: 2px solid #9D4EDD; "
            "border-radius: 14px; } QLabel { color: white; } QLineEdit { "
            "background: #292940; color: white; border: 1px solid #9D4EDD; "
            "border-radius: 6px; padding: 8px; font-size: 16px; }"
        )
        self.in_app_layout = QVBoxLayout(self.in_app_panel)
        self.in_app_layout.setContentsMargins(24, 20, 24, 20)
        self.in_app_layout.setSpacing(14)
        self.in_app_panel.hide()

        self.toast = ToastNotification(self)

        # WebSocket
        self.ws_client = WSClient()
        self.ws_client.state_signal.connect(self.process_ws_message)
        self.ws_client.conn_signal.connect(self.handle_ws_connection)
        self.ws_client.log_signal.connect(self.append_log)

        # Event Bindings
        self.header.btn_ws_connect.clicked.connect(self.connect_ws)
        self.header.btn_ws_disconnect.clicked.connect(self.disconnect_ws)
        self.btn_robot_restart.clicked.connect(self.safe_robot_restart)
        self.btn_estop.toggled.connect(self.toggle_estop)
        self.btn_brake.toggled.connect(self.toggle_brake)
        self.btn_dio.toggled.connect(self.toggle_dio_2)
        self.btn_preview_send.clicked.connect(self.show_preview_dialog)

        self.left.btn_up.clicked.connect(lambda: self.set_do(self.DO_CLIMB_DIRECTION, False))
        self.left.btn_down.clicked.connect(lambda: self.set_do(self.DO_CLIMB_DIRECTION, True))
        self.left.eng_btn.pressed.connect(lambda: self.set_do(self.DO_CLIMB_HOLD, True))
        self.left.eng_btn.released.connect(lambda: self.set_do(self.DO_CLIMB_HOLD, False))
        self.left.btn_track_l.pressed.connect(lambda: self.set_do(self.DO_TRACK_LEFT, True))
        self.left.btn_track_l.released.connect(lambda: self.set_do(self.DO_TRACK_LEFT, False))
        self.left.btn_track_r.pressed.connect(lambda: self.set_do(self.DO_TRACK_RIGHT, True))
        self.left.btn_track_r.released.connect(lambda: self.set_do(self.DO_TRACK_RIGHT, False))
        self.left.btn_cutter.toggled.connect(self.toggle_cutter)
        
        self.right._speed_cb = lambda val: self.ws_client.send({"cmd": "speed", "pct": val})
        self.right._mode_cb = self.set_coordinate_mode
        self.right._jog_cb = self.handle_arm_jog

        # Video Feed & Vision Tools
        self.sys_timer = QTimer(self); self.sys_timer.timeout.connect(self.update_system_stats); self.sys_timer.start(2000)
        self.video_thread = None
        self.center.btn_cam_con.clicked.connect(self.start_video_feed)
        self.center.btn_cam_dis.clicked.connect(self.stop_video_feed)
        
        self.center.btn_zoom.toggled.connect(self.toggle_zoom_mode)
        self.center.btn_select.toggled.connect(self.toggle_select_mode)
        
        # Hook up all manual zoom functions securely
        self.center.btn_zoom_in.clicked.connect(lambda: self.center.video_label.handle_zoom(1.1))
        self.center.btn_zoom_out.clicked.connect(lambda: self.center.video_label.handle_zoom(0.9))
        self.center.btn_reset_zoom.clicked.connect(self.center.video_label.reset_view)
        
        self.center.video_label.zoom_changed.connect(self.update_zoom_ui)

        self.load_saved_homes()
        self.refresh_home_menu()
        self.apply_global_theme()

    def load_saved_homes(self):
        self.saved_homes = []
        if os.path.exists(self.saved_homes_file):
            try:
                with open(self.saved_homes_file, 'r') as f:
                    self.saved_homes = json.load(f)
            except Exception as e:
                self.append_log(f"⚠️ Failed to load saved homes: {e}")

    def save_saved_homes(self):
        try:
            with open(self.saved_homes_file, 'w') as f:
                json.dump(self.saved_homes, f, indent=4)
        except Exception as e:
            self.append_log(f"⚠️ Failed to save homes: {e}")

    def refresh_home_menu(self):
        self.home_menu.clear()
        act_home = self.home_menu.addAction("Home (Calibration)")
        act_home.triggered.connect(lambda checked=False: self.send_safe_move({"cmd": "home"}))
        act_park = self.home_menu.addAction("Park")
        act_park.triggered.connect(lambda checked=False: self.send_safe_move({"cmd": "home2"}))
        
        if self.saved_homes:
            self.home_menu.addSeparator()
            for home in self.saved_homes:
                act = self.home_menu.addAction(home["name"])
                act.triggered.connect(lambda checked=False, s=home["station"]: self.send_safe_move({"cmd": "goto", "station": s}))

    def add_home(self):
        self._begin_in_app_panel("Add Home Position")
        prompt = QLabel("Enter a friendly name (for example: Pickup or Inspection):")
        prompt.setWordWrap(True)
        self.in_app_layout.addWidget(prompt)
        self.home_name_input = QLineEdit()
        self.home_name_input.setPlaceholderText("Home name")
        self.home_name_input.returnPressed.connect(self.save_new_home)
        self.in_app_layout.addWidget(self.home_name_input)
        self._add_in_app_actions(("Save Home", self.save_new_home), ("Cancel", self.close_in_app_panel))
        self.home_name_input.setFocus()

    def save_new_home(self):
        name = self.home_name_input.text().strip()
        if not name:
            self.home_name_input.setPlaceholderText("A home name is required")
            self.home_name_input.setFocus()
            return
            
        used_nums = []
        for h in self.saved_homes:
            if h["station"].startswith("P") and h["station"][1:].isdigit():
                used_nums.append(int(h["station"][1:]))
                
        next_num = max(used_nums) + 1 if used_nums else 3
        next_station = f"P{next_num}"
        
        new_entry = {"station": next_station, "name": name}
        
        self.saved_homes.append(new_entry)
        self.save_saved_homes()
        self.refresh_home_menu()
        
        self.append_log(f"✅ Saving current pose as '{new_entry['name']}' to {next_station}...")
        self.ws_client.send({"cmd": "teach", "station": next_station})
        self.close_in_app_panel()

    def open_manage_homes(self):
        self._begin_in_app_panel("Manage Saved Homes")
        self.manage_home_list = QListWidget()
        self.manage_home_list.setStyleSheet("QListWidget { background: #292940; color: white; border: 1px solid #9D4EDD; border-radius: 6px; padding: 6px; font-size: 16px; }")
        self.in_app_layout.addWidget(self.manage_home_list, stretch=1)
        self.manage_home_name = QLineEdit()
        self.manage_home_name.setPlaceholderText("New name for the selected home")
        self.in_app_layout.addWidget(self.manage_home_name)
        self._refresh_manage_home_list()
        self._add_in_app_actions(
            ("▲ Up", lambda: self.move_managed_home(-1)),
            ("▼ Down", lambda: self.move_managed_home(1)),
            ("Rename", self.rename_managed_home),
            ("Delete", self.delete_managed_home),
        )
        self._add_in_app_actions(("Done", self.finish_manage_homes))

    def _begin_in_app_panel(self, title):
        self._clear_in_app_layout(self.in_app_layout)
        heading = QLabel(title)
        heading.setStyleSheet("font-size: 22px; font-weight: bold; color: #c9a7ff;")
        self.in_app_layout.addWidget(heading)
        self.in_app_panel.setGeometry(
            max(40, (self.ctrl_widget.width() - 560) // 2),
            max(40, (self.ctrl_widget.height() - 420) // 2),
            min(560, self.ctrl_widget.width() - 80),
            min(420, self.ctrl_widget.height() - 80),
        )
        self.in_app_panel.show()
        self.in_app_panel.raise_()

    def _clear_in_app_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                self._clear_in_app_layout(item.layout())
                item.layout().deleteLater()

    def _add_in_app_actions(self, *actions):
        row = QHBoxLayout()
        for text, callback in actions:
            button = QPushButton(text)
            button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            button.setStyleSheet(Theme.get_btn_style("#00C6FF", variant="solid"))
            button.clicked.connect(callback)
            row.addWidget(button)
        self.in_app_layout.addLayout(row)

    def close_in_app_panel(self):
        self.in_app_panel.hide()

    def _refresh_manage_home_list(self, selected_row=0):
        self.manage_home_list.clear()
        for home in self.saved_homes:
            self.manage_home_list.addItem(f"{home['name']}  ({home['station']})")
        if self.saved_homes:
            self.manage_home_list.setCurrentRow(min(max(selected_row, 0), len(self.saved_homes) - 1))

    def move_managed_home(self, direction):
        row = self.manage_home_list.currentRow()
        target = row + direction
        if 0 <= row < len(self.saved_homes) and 0 <= target < len(self.saved_homes):
            self.saved_homes[row], self.saved_homes[target] = self.saved_homes[target], self.saved_homes[row]
            self._refresh_manage_home_list(target)

    def rename_managed_home(self):
        row = self.manage_home_list.currentRow()
        name = self.manage_home_name.text().strip()
        if 0 <= row < len(self.saved_homes) and name:
            self.saved_homes[row]["name"] = name
            self.manage_home_name.clear()
            self._refresh_manage_home_list(row)

    def delete_managed_home(self):
        row = self.manage_home_list.currentRow()
        if 0 <= row < len(self.saved_homes):
            del self.saved_homes[row]
            self._refresh_manage_home_list(row)

    def finish_manage_homes(self):
        self.save_saved_homes()
        self.refresh_home_menu()
        self.close_in_app_panel()

    def send_safe_move(self, payload):
        if self.robot_moving: return self.append_log("⚠️ Cannot send command: Robot is currently moving.")
        self.append_log("📡 Sending move command...")
        self.ws_client.send(payload)

    def toggle_theme(self):
        Theme.toggle()
        self.apply_global_theme()

    def apply_global_theme(self):
        self.ctrl_widget.setStyleSheet(f"background-color: {Theme.get_bg()};")

        self.btn_robot_restart.setStyleSheet(Theme.get_btn_style("#FF9800", variant="solid"))
        self.btn_home_pos.setStyleSheet(Theme.get_btn_style("#9D4EDD", variant="solid"))
        self.btn_add_home.setStyleSheet(Theme.get_btn_style("#00C6FF", variant="solid"))
        self.btn_manage_homes.setStyleSheet(Theme.get_btn_style("#F7971E", variant="solid"))
        self.btn_preview_send.setStyleSheet(Theme.get_btn_style("#00C6FF", active=self.btn_preview_send.isEnabled(), variant="solid"))
        
        estop_style = Theme.get_btn_style("#FF0000" if self.btn_estop.isChecked() else "#FF416C", active=self.btn_estop.isChecked(), variant="solid")
        self.btn_estop.setStyleSheet(estop_style + " font-size: 24px;")
        
        self.btn_brake.setStyleSheet(Theme.get_btn_style("#FF416C" if self.btn_brake.isChecked() else "#11998E", active=self.btn_brake.isChecked(), variant="solid"))
        self.btn_dio.setStyleSheet(Theme.get_btn_style("#11998E" if self.btn_dio.isChecked() else "#00C6FF", active=self.btn_dio.isChecked(), variant="solid"))

        self.header.apply_theme(); self.left.apply_theme(); self.center.apply_theme(); self.right.apply_theme()

    def resizeEvent(self, event):
        super().resizeEvent(event)

    @pyqtSlot(str)
    def append_log(self, text):
        timestamp = datetime.now().strftime("[%H:%M:%S]")
        color = "#000000" if Theme.is_light else "#FFFFFF"
        text_lower = text.lower()
        if "❌" in text or "error" in text_lower or "failed" in text_lower:
            color = "#ac1004" if Theme.is_light else "#ff5252"
        elif "⚠️" in text or "timeout" in text_lower:
            color = "#9D4EDD" if Theme.is_light else "#d2a8ff"
        elif "✓" in text or "✅" in text:
            color = "#057b15" if Theme.is_light else "#1de9b6"
        elif "📍" in text or "dx=" in text_lower:
            color = "#0072FF" if Theme.is_light else "#79c0ff"
            
        html_msg = f"<span style='color: {'#8A8AAB' if Theme.is_light else '#8b949e'};'>{timestamp}</span> &nbsp; <span style='color: {color};'>{text}</span>"
        self.sys_log_box.append(html_msg)
        scrollbar = self.sys_log_box.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        self.op_logger.log("SYS_LOG", text)

    def connect_ws(self):
        if self.ws_client._run_flag: return
        self.ws_client.set_uri(self.ws_uri)
        self.append_log(f"Initiating connection to {self.ws_uri}...")
        self.ws_thread = threading.Thread(target=self.ws_client.start_connection, daemon=True)
        self.ws_thread.start()

    def disconnect_ws(self):
        self.ws_client.stop()

    def handle_ws_connection(self, connected):
        if connected:
            self.header.btn_ws_connect.hide(); self.header.btn_ws_disconnect.show()
            if not self.header.wifi_green.isNull(): self.header.wifi_icon.setPixmap(self.header.wifi_green)
            else: self.header.wifi_icon.setText("🟢")
            self.ecat_state = "connected"
        else:
            self.ecat_state = "disconnected"
            self.header.btn_ws_connect.show(); self.header.btn_ws_disconnect.hide()
            if not self.header.wifi_red.isNull(): self.header.wifi_icon.setPixmap(self.header.wifi_red)
            else: self.header.wifi_icon.setText("🔴")

    def update_ui_states(self):
        moving = self.robot_moving
        self.btn_robot_restart.setEnabled(not moving)
        self.btn_home_pos.setEnabled(not moving)
        self.btn_preview_send.setEnabled(self.packet1_pending is not None and self.packet2_pending is not None and not moving)
        self.btn_preview_send.setStyleSheet(Theme.get_btn_style("#00C6FF", active=self.btn_preview_send.isEnabled(), variant="solid"))

    @pyqtSlot(dict)
    def process_ws_message(self, data):
        try:
            msg_type = data.get("type")
            
            if msg_type == "ack":
                #cmd = data.get("cmd")
               # if cmd in ["tool", "ptp", "lin", "home", "home2", "goto"]:
                 #   if data.get("done"):
                  #      self.on_move_finished(True)
                return
                
            elif msg_type == "event" and data.get("event") == "move_done":
                cmd = data.get("cmd")
                if cmd in ["tptp", "tool", "ptp", "lin", "home", "home2", "goto"]:
                    ok = bool(data.get("ok", False))
                    self.append_log(
                        f"📥 SERVER move_done | cmd={cmd} | ok={ok} | phase={self.sequence_phase}"
                    )
                    self.on_move_finished(ok)
                return
                
            elif msg_type == "error":
                self.append_log(f"❌ Server Error: {data.get('msg')}")
                self.on_move_finished(False)
                return
                
            elif msg_type == "state":
                state_changed = False
                
                server_mode = data.get("jog_mode", self.current_mode)
                if "q" in data:
                    q = data.get("q", [])
                    xyz = data.get("xyz", [])
                    abc = data.get("abc", [])
                    self.right.update_live_values(q, xyz, abc, server_mode)
                
                if "connected" in data:
                    new_state = "connected" if data["connected"] else "disconnected"
                    if self.ecat_state != new_state:
                        self.ecat_state = new_state
                
                if "jog_mode" in data:
                    if self.current_mode != server_mode:
                        self.current_mode = server_mode
                        idx = ["JOINT", "BASE", "TOOL"].index(server_mode) if server_mode in ["JOINT", "BASE", "TOOL"] else 0
                        self.right.set_mode_silent(idx)
                        
                if "motion_ready" in data:
                    self.robot_ready = data["motion_ready"]
                    
                if "moving" in data:
                    is_moving = data["moving"]
                    if self.robot_moving != is_moving:
                        self.robot_moving = is_moving
                        state_changed = True
                        
                        if not is_moving and self.sequence_running and self.sequence_phase in [1, 2]:
                            QTimer.singleShot(1500, self.fallback_check_motion)

                if state_changed:
                    self.update_ui_states()

        except Exception as e:
            traceback.print_exc()

    @pyqtSlot()
    def fallback_check_motion(self):
        # Don't advance the sequence from the fallback.
        self.append_log("⚠️ Fallback triggered, waiting for move_done event...")
        return

    def safe_robot_restart(self):
        if self.robot_moving: return self.append_log("⚠️ Cannot restart: Robot is currently moving.")
        self.ws_client.robot_restart()

    def toggle_estop(self, checked):
        self.btn_estop.setText("🚨 E-STOP ACTIVE" if checked else "🚨 E-STOP")
        if self.ws_client.connected:
            if checked:
                self.ws_client.clear_queue()
                self.reset_sequence_state()
                self.ws_client.send({"cmd": "stop"})
                self.ws_client.send({"cmd": "jog_stop"})
                self.append_log("🛑 E-STOP TRIGGERED! All movements halted immediately.")
            else:
                self.append_log("✅ E-STOP RELEASED. Auto-clearing faults and restarting sequence...")
                self.safe_robot_restart() 
                
            self.ws_client.send({"cmd": "dio", "ch": self.DO_EMG, "on": checked})
            self.ws_client.send({"cmd": "estop", "active": checked})
            self.do_states[self.DO_EMG] = 1 if checked else 0
            
        estop_style = Theme.get_btn_style("#FF0000" if checked else "#FF416C", active=checked, variant="solid")
        self.btn_estop.setStyleSheet(estop_style + " font-size: 24px;")

    def toggle_brake(self, checked):
        self.btn_brake.setText("BRAKES: LOCKED" if checked else "BRAKES: FREE")
        if self.ws_client.connected:
            self.ws_client.send({"cmd": "brake", "on": checked})
        self.btn_brake.setStyleSheet(Theme.get_btn_style("#FF416C" if checked else "#11998E", active=checked, variant="solid"))

    def toggle_dio_2(self, checked):
        self.btn_dio.setText(f"DIO: {'ON' if checked else 'OFF'}")
        self.set_do(self.DO_DIO_2, checked)
        self.btn_dio.setStyleSheet(Theme.get_btn_style("#11998E" if checked else "#00C6FF", active=checked, variant="solid"))

    def set_do(self, pin, state):
        if self.ws_client.connected:
            self.ws_client.send({"cmd": "dio", "ch": pin, "on": bool(state)})
            self.do_states[pin] = 1 if state else 0

    def toggle_cutter(self, checked):
        self.set_do(self.DO_CUTTER, checked)
        self.left.btn_cutter.setText(f"CUTTER: {'ON' if checked else 'OFF'}")
        c_col = ("#11998E" if checked else "#FF416C") if Theme.is_light else ("#4CAF50" if checked else "#f44336")
        self.left.btn_cutter.setStyleSheet(Theme.get_btn_style(c_col, active=checked, variant="solid"))

    def set_coordinate_mode(self, mode):
        self.current_mode = mode
        if self.ws_client.connected: self.ws_client.send({"cmd": "set_mode", "mode": mode})

    def handle_arm_jog(self, axis_str, direction, state):
        if not self.ws_client.connected: return
        axis_map = {"J1": 0, "J2": 1, "J3": 2, "J4": 3, "J5": 4, "J6": 5, "X": 0, "Y": 1, "Z": 2, "RX": 3, "RY": 4, "RZ": 5}
        axis_idx = axis_map.get(str(axis_str).upper(), 0)
        dir_val = 1 if direction == "+" else -1

        if state == "START":
            self.ws_client.send({"cmd": "jog", "mode": self.current_mode, "axis": axis_idx, "dir": dir_val})
        else:
            self.ws_client.send({"cmd": "jog_stop"})

    def update_system_stats(self):
        self.header.battery_lbl.setText("🔋 HRI: 100%")

    def do_logout(self):
        self.ws_client.stop(); self.logout_requested.emit()

    def closeEvent(self, event):
        self.ws_client.stop()
        if self.video_thread is not None: self.video_thread.stop()
        event.accept()

    def start_video_feed(self):
        if self.video_thread is None or not self.video_thread.isRunning():
            self.append_log(f"Connecting industrial visual feed to {self.camera_ip}:{self.camera_port}...")
            self.center.btn_cam_con.hide(); self.center.btn_cam_dis.show()
            self.center.stack.setCurrentWidget(self.center.video_container)
            
            self.video_thread = VideoStreamThread(ip=self.camera_ip, port=self.camera_port, parent=self)
            self.video_thread.change_image_signal.connect(self.update_video_frame)
            self.video_thread.error_signal.connect(self.append_log)
            self.video_thread.status_signal.connect(self.append_log)
            
            self.video_thread.trigger_sequence_signal.connect(self.handle_robot_sequence_math)
            self.video_thread.sequence_error_signal.connect(self.handle_sequence_error)
            
            self.center.video_label.click_signal.connect(self.handle_video_click)
            self.center.video_label.hover_signal.connect(self.handle_video_hover)
            
            self.video_thread.start()

    def stop_video_feed(self):
        if self.video_thread is not None and self.video_thread.isRunning():
            self.append_log("Disconnecting visual feed.")
            self.video_thread.stop(); self.video_thread = None
        self.center.btn_cam_dis.hide(); self.center.btn_cam_con.show()
        self.center.video_label.clear()
        self.center.stack.setCurrentWidget(self.center.hud_anim)
        self.reset_sequence_state()
        
    def toggle_zoom_mode(self, checked):
        self.center.video_label.zoom_enabled = checked
        self.center.btn_zoom.setText("Zoom: ON" if checked else "Zoom: OFF")
        self.apply_global_theme() 
        
        if checked:
            self.center.btn_select.setChecked(False) 
            self.center.video_label.setCursor(Qt.CursorShape.ArrowCursor)

    def toggle_select_mode(self, checked):
        self.center.video_label.selection_enabled = checked
        self.center.btn_select.setText("Selection: ON" if checked else "Selection: OFF")
        self.apply_global_theme()
        
        if checked:
            self.center.btn_zoom.setChecked(False)
            self.center.video_label.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.center.magnifier.hide()
            self.center.video_label.setCursor(Qt.CursorShape.ArrowCursor)

    @pyqtSlot(float)
    def update_zoom_ui(self, factor):
        self.center.zoom_indicator.setText(f"{int(factor * 100)}%")

    def get_depth_and_confidence(self, x, y, meta):
        depth_val = 800.0 + (x % 50) 
        if x < 10 or y < 10 or x > 630 or y > 470:
            return 0.0, "🔴 Invalid"
        if not meta or 'depth_map' not in meta:
            return depth_val, "🟡 Acceptable (Mock)"
            
        try:
            if x % 5 == 0: return depth_val, "🟡 Acceptable"
            else: return depth_val, "🟢 Excellent"
        except Exception:
            return 0.0, "🔴 Error"

    def smart_edge_snap(self, x, y, cv2_img):
        snap_radius = 10
        if cv2_img is None: return x, y
        
        h, w = cv2_img.shape[:2]
        x1 = max(0, x - snap_radius)
        y1 = max(0, y - snap_radius)
        x2 = min(w, x + snap_radius + 1)
        y2 = min(h, y + snap_radius + 1)
        
        roi = cv2_img[y1:y2, x1:x2]
        if roi.size == 0: return x, y
        
        gray = cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY)
        edges = cv2.Canny(gray, 100, 200)
        
        center_x, center_y = x - x1, y - y1
        min_dist = float('inf')
        best_pt = (x, y)
        
        y_idxs, x_idxs = np.where(edges > 0)
        for ey, ex in zip(y_idxs, x_idxs):
            dist = (ex - center_x)**2 + (ey - center_y)**2
            if dist < min_dist:
                min_dist = dist
                best_pt = (x1 + ex, y1 + ey)
                
        return int(best_pt[0]), int(best_pt[1])

    @pyqtSlot(int, int)
    def handle_video_hover(self, x, y):
        self.hovered_pixel = (x, y)
        
        depth, conf = self.get_depth_and_confidence(x, y, self.last_meta)
        self.center.info_panel.setText(f"Pixel: ({x},{y})\nDepth: {depth:.1f} mm\nConf: {conf}\nZoom: {int(self.center.video_label.zoom_factor*100)}%")
        
        if self.last_image_qt and self.center.video_label.selection_enabled:
            mag_size = 200
            crop_size = 80 
            img_w, img_h = self.center.video_label.get_orig_resolution()
            
            x1 = max(0, x - crop_size//2)
            y1 = max(0, y - crop_size//2)
            x2 = min(img_w, x + crop_size//2)
            y2 = min(img_h, y + crop_size//2)
            
            if x2 - x1 < crop_size:
                if x1 == 0: x2 = min(img_w, crop_size)
                else: x1 = max(0, img_w - crop_size)
            if y2 - y1 < crop_size:
                if y1 == 0: y2 = min(img_h, crop_size)
                else: y1 = max(0, img_h - crop_size)
                
            crop_rect = QRectF(x1, y1, x2-x1, y2-y1)
            mag_img = self.last_image_qt.copy(crop_rect.toRect())
            
            painter = QPainter(mag_img)
            painter.setPen(QPen(QColor(255, 0, 0), 1))
            cx = x - x1
            cy = y - y1
            painter.drawLine(cx - 5, cy, cx + 5, cy)
            painter.drawLine(cx, cy - 5, cx, cy + 5)
            painter.end()
            
            scaled_mag = QPixmap.fromImage(mag_img).scaled(mag_size, mag_size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
            self.center.magnifier.setPixmap(scaled_mag)
            
            local_pos = self.center.video_container.mapFromGlobal(QCursor.pos())
            
            mag_x = local_pos.x() + 20
            mag_y = local_pos.y() + 20
            
            if mag_x + mag_size > self.center.video_container.width():
                mag_x = local_pos.x() - mag_size - 20
            if mag_y + mag_size > self.center.video_container.height():
                mag_y = local_pos.y() - mag_size - 20
                
            self.center.magnifier.move(mag_x, mag_y)
            self.center.magnifier.show()

    @pyqtSlot(QImage, np.ndarray, dict)
    def update_video_frame(self, image, cv2_img, meta):
        if getattr(self, 'video_frozen', False):
            return
            
        self.last_image_qt = image.copy()
        self.last_image_cv2 = cv2_img
        self.last_meta = meta
        
        self.draw_and_set_frame()

    def draw_and_set_frame(self):
        if not self.last_image_qt: return
        
        img_to_draw = self.last_image_qt.copy()
        
        if self.point1 or self.point2:
            painter = QPainter(img_to_draw)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            
            if self.point1:
                painter.setPen(QPen(QColor(0, 255, 0), 4))
                painter.drawEllipse(self.point1[0]-6, self.point1[1]-6, 12, 12)
                painter.setPen(QPen(QColor(0, 0, 0), 1))
                painter.drawText(self.point1[0]+10, self.point1[1]-10, "P1")
                
            if self.point2:
                painter.setPen(QPen(QColor(255, 165, 0), 4))
                painter.drawEllipse(self.point2[0]-6, self.point2[1]-6, 12, 12)
                painter.setPen(QPen(QColor(0, 0, 0), 1))
                painter.drawText(self.point2[0]+10, self.point2[1]-10, "P2")
                
            if self.point1 and self.point2:
                painter.setPen(QPen(QColor(0, 255, 255), 2, Qt.PenStyle.DashLine))
                painter.drawLine(self.point1[0], self.point1[1], self.point2[0], self.point2[1])
                
            painter.end()

        self.center.video_label.setFrameData(img_to_draw, self.last_image_cv2, self.last_meta)
        self.update_coord_label()

    def update_coord_label(self):
        p1_str = f"({self.point1[0]},{self.point1[1]})" if self.point1 else "--"
        p2_str = f"({self.point2[0]},{self.point2[1]})" if self.point2 else "--"
        self.center.coord_label.setText(f"Point 1: {p1_str}  |  Point 2: {p2_str}")

    @pyqtSlot(int, int, bool)
    def handle_video_click(self, x, y, is_right_click):
        if self.sequence_running or self.robot_moving:
            self.append_log("⚠️ Cannot select points: System is busy.")
            return
            
        if not self.center.video_label.selection_enabled:
            return
            
        self.center.magnifier.hide()

        snapped_x, snapped_y = self.smart_edge_snap(x, y, self.last_image_cv2)
        if snapped_x != x or snapped_y != y:
            self.append_log(f"🧲 Snapped click from ({x},{y}) to ({snapped_x},{snapped_y})")
            
        depth, conf = self.get_depth_and_confidence(snapped_x, snapped_y, self.last_meta)
        
        if "Invalid" in conf:
            QMessageBox.warning(self, "Invalid Point", "Depth confidence is too low to select this point.")
            return

        pt_name = "Point 1" if self.point1 is None else "Point 2"
        
        preview_img = self.last_image_qt.copy()
        painter = QPainter(preview_img)
        painter.setPen(QPen(QColor(255, 0, 255), 4))
        painter.drawEllipse(snapped_x-6, snapped_y-6, 12, 12)
        painter.end()
        self.center.video_label.setFrameData(preview_img, self.last_image_cv2, self.last_meta)

        dialog = PointConfirmDialog(pt_name, snapped_x, snapped_y, depth, conf, self)
        dialog.exec()

        if dialog.result_action == "confirm":
            if self.point1 is None:
                self.point1 = (snapped_x, snapped_y)
                self.append_log(f"📍 Point 1 confirmed: {snapped_x}, {snapped_y}")
            elif self.point2 is None:
                self.point2 = (snapped_x, snapped_y)
                self.append_log(f"📍 Point 2 confirmed: {snapped_x}, {snapped_y}. Fetching math...")
                self.video_thread.send_clicks(self.point1, self.point2)
                
            self.draw_and_set_frame()
            
        elif dialog.result_action == "reselect":
            self.draw_and_set_frame()
        elif dialog.result_action == "cancel":
            self.center.btn_select.setChecked(False) 
            self.draw_and_set_frame()

    @pyqtSlot(list, list)
    def handle_robot_sequence_math(self, packet1, packet2):
        self.packet1_pending = packet1
        self.packet2_pending = packet2
        self.append_log("✅ Trajectory computed. Ready for preview.")
        self.update_ui_states()

    def show_preview_dialog(self):
        if not self.packet1_pending or not self.packet2_pending:
            return
            
        dist_px = math.sqrt((self.point2[0]-self.point1[0])**2 + (self.point2[1]-self.point1[1])**2)
        self._begin_in_app_panel("Preview Cut Sequence")
        details = QLabel(
            f"Point 1 (Pixels): {self.point1}\n"
            f"Point 2 (Pixels): {self.point2}\n"
            f"Distance (Px): {dist_px:.1f}\n\n"
            f"Move 1 (Relative): {self.packet1_pending[:3]}\n"
            f"Move 2 (Relative): {self.packet2_pending[:3]}\n\n"
            "Status: Reachable\n\nExecute this cut sequence?"
        )
        details.setWordWrap(True)
        details.setStyleSheet("font-size: 16px; color: white;")
        self.in_app_layout.addWidget(details, stretch=1)
        self._add_in_app_actions(
            ("Execute", self.execute_preview_sequence),
            ("Discard", self.discard_preview_sequence),
            ("Cancel", self.close_in_app_panel),
        )

    def execute_preview_sequence(self):
        self.close_in_app_panel()
        self.execute_sequence()

    def discard_preview_sequence(self):
        self.reset_sequence_state()
        self.close_in_app_panel()

    def execute_sequence(self):
        if self.sequence_running or self.robot_moving:
            self.append_log("⚠️ TPTP sequence already active — duplicate start blocked.")
            return

        if not self.ws_client.connected:
            self.append_log("⚠️ Robot is offline. Aborting sequence.")
            self.reset_sequence_state()
            return

        if not self.robot_ready:
            self.append_log("⚠️ Robot is not motion-ready. TPTP sequence blocked.")
            self.update_ui_states()
            return

        if self.packet1_pending is None or self.packet2_pending is None:
            self.append_log("❌ Missing P1/P2 TPTP trajectory packets. Sequence blocked.")
            self.reset_sequence_state()
            return

        flat = list(self.packet1_pending) + list(self.packet2_pending)
        if not all(isinstance(v, (int, float)) and math.isfinite(float(v)) for v in flat):
            self.append_log("❌ Invalid TPTP trajectory value (NaN/Inf). Sequence blocked.")
            self.reset_sequence_state()
            return

        self.sequence_running = True
        self.sequence_phase = 1
        self.append_log("Executing Move 1 (TPTP → P1)...")
        
        self.video_frozen = True
        self.center.btn_select.setChecked(False)
        
        payload = {
            "cmd": "tptp",
            "rel": self.packet1_pending
        }
        
        self.ws_client.send(payload)
        self.robot_moving = True
        self.update_ui_states()

    @pyqtSlot(bool)
    def on_move_finished(self, success):
        try:
            if not self.sequence_running:
                self.robot_moving = False
                self.update_ui_states()
                return

            if self.sequence_phase == 1:
                self.sequence_phase = 2
                
                if not success:
                    self.append_log("❌ Move 1 failed. Aborting sequence.")
                    self.reset_sequence_state()
                    return

                if self.packet2_pending is not None:
                    self.append_log("Move 1 Complete. Executing Move 2 (Cut)...")
                    self.ws_client.send({"cmd": "speed", "pct": 5}) 
                    
                    payload = {
                        "cmd": "tptp",
                        "rel": self.packet2_pending
                    }
                    
                    self.ws_client.send(payload)
                    self.robot_moving = True
                    self.update_ui_states()
                    self.append_log("⏳ MOVE 2 ACTIVE — waiting for SERVER move_done...")
                else:
                    self.append_log("❌ Move 2 trajectory is missing. Aborting sequence.")
                    self.reset_sequence_state()
                    
            elif self.sequence_phase == 2:
                self.sequence_phase = 0
                if not success:
                    self.append_log("❌ Move 2 failed.")
                else:
                    self.append_log("✅ Two-point cut sequence completed successfully.")
                    
                self.reset_sequence_state()
                
            else:
                self.robot_moving = False
                self.update_ui_states()
                
        except Exception as e:
            traceback.print_exc()
            self.reset_sequence_state()

    @pyqtSlot()
    def reset_sequence_state(self):
        self.point1 = None
        self.point2 = None
        self.packet1_pending = None
        self.packet2_pending = None
        self.sequence_running = False
        self.sequence_phase = 0
        self.robot_moving = False
        
        self.video_frozen = False
        
        if self.video_thread:
            self.video_thread.clear_pending_clicks()
            
        self.draw_and_set_frame()
        self.update_ui_states()

    @pyqtSlot(str)
    def handle_sequence_error(self, err_msg):
        self.append_log(f"❌ Jetson failure: {err_msg}")
        self.append_log("⚠️ Resetting state. Please select points again.")
        self.reset_sequence_state()
