import os
import csv
import random
from datetime import datetime
from collections import deque

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QFrame, QMessageBox
)
from PyQt6.QtCore import Qt, QTimer, QRectF, QPoint
from PyQt6.QtGui import (
    QPainter, QPainterPath, QPen, QColor, QFont, QBrush, QPixmap, QRadialGradient
)

# ═══════════════════════════════════════════════════════════════════
#  ROBOT MOCK & CREDENTIALS (UNTOUCHED)
# ═══════════════════════════════════════════════════════════════════
try:
    import nrc_interface as nrc
    NRC_AVAILABLE = True
except ImportError:
    NRC_AVAILABLE = False
    class _MockVec:
        def __init__(self, vals=None):
            self._v = vals or [round(random.uniform(-180, 180), 2) for _ in range(6)]
        def __getitem__(self, i): return self._v[i]
        def size(self): return len(self._v)

    class nrc:
        @staticmethod
        def connect_robot(ip, port): return 1
        @staticmethod
        def disconnect_robot(fd): pass
        @staticmethod
        def set_servo_poweron(fd): pass
        @staticmethod
        def set_servo_poweroff(fd): pass
        @staticmethod
        def set_servo_state(fd, state): pass
        @staticmethod
        def clear_error(fd): pass
        @staticmethod
        def set_current_mode(fd, m): pass
        @staticmethod
        def set_digital_output(fd, pin, state): return 0
        @staticmethod
        def set_speed(fd, v): pass
        @staticmethod
        def set_current_coord(fd, m): pass
        @staticmethod
        def robot_start_jogging(fd, axis, direction): pass
        @staticmethod
        def robot_stop_jogging(fd, axis): pass
        @staticmethod
        def get_current_position(fd, coord, vec): vec._v = [round(random.uniform(-180, 180), 2) for _ in range(6)]
        @staticmethod
        def get_curretn_motor_speed(fd, vec, sync): vec._v = [random.randint(0, 100) for _ in range(6)]
        @staticmethod
        def get_curretn_motor_torque(fd, vec, sync): vec._v = [random.randint(0, 100) for _ in range(6)]
        @staticmethod
        def get_digital_output(fd, vec): vec._v = [random.randint(0, 1) for _ in range(16)]
        @staticmethod
        def get_tool_hand_number(fd, n): return (0, 1)
        VectorDouble = _MockVec
        VectorInt = _MockVec

CREDENTIALS = {
    "manufacturer": {"1": "1"},
    "operator":     {"2": "2", "user1": "pass1"},
}

# ═══════════════════════════════════════════════════════════════════
#  LOGGER (UNTOUCHED)
# ═══════════════════════════════════════════════════════════════════
class OperatorLogger:
    LOGS_DIR = r"C:\Users\hutla\Music\s\Inexbot_API_v2.0.4 (1)\python\windows\win_python_3.10_x64_v2.0.4\logs"

    def __init__(self):
        self.session_start = datetime.now()
        self.username = ""
        self.role = "operator"
        self.rows: list[dict] = []
        self._saved = False

    def start_session(self, username: str, role: str = "operator"):
        self.username = username
        self.role = role
        self.session_start = datetime.now()
        self.rows.clear()
        self._saved = False

    def log(self, action: str, details: str = ""):
        now = datetime.now()
        self.rows.append({
            "date":     now.strftime("%Y-%m-%d"),
            "time":     now.strftime("%H:%M:%S"),
            "username": self.username,
            "role":     self.role,
            "action":   action,
            "details":  details,
        })

    def _write_files(self) -> tuple:
        os.makedirs(self.LOGS_DIR, exist_ok=True)
        base = f"{self.role}_{self.username}_{self.session_start.strftime('%Y%m%d_%H%M%S')}"
        csv_path = os.path.join(self.LOGS_DIR, base + ".csv")
        txt_path = os.path.join(self.LOGS_DIR, base + ".txt")
        fields = ["date", "time", "username", "role", "action", "details"]

        with open(csv_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(self.rows)

        with open(txt_path, "w", encoding="utf-8") as f:
            f.write("=" * 60 + "\n")
            f.write("  KERAMBOT HRI  -  Session Log\n")
            f.write(f"  Role    : {self.role.upper()}\n")
            f.write(f"  User    : {self.username}\n")
            f.write(f"  Started : {self.session_start.strftime('%Y-%m-%d  %H:%M:%S')}\n")
            f.write(f"  Saved   : {datetime.now().strftime('%Y-%m-%d  %H:%M:%S')}\n")
            f.write("=" * 60 + "\n\n")
            for r in self.rows:
                f.write(f"[{r['date']} {r['time']}]  {r['action']:<22}  {r['details']}\n")
            f.write("\n" + "=" * 60 + "\n")
            f.write(f"  Total events : {len(self.rows)}\n")
            f.write("=" * 60 + "\n")

        return csv_path, txt_path

    def save(self, show_dialog_parent=None) -> tuple:
        if not self.rows or self._saved: return "", ""
        self._saved = True
        csv_path, txt_path = self._write_files()
        if show_dialog_parent is not None:
            QMessageBox.information(show_dialog_parent, "Session Log Saved", f"Activity log saved:\n\nCSV: {csv_path}\nTXT: {txt_path}")
        return csv_path, txt_path

# ==========================================
# 1. THEME MANAGEMENT (Moved to core.py)
# ==========================================
class Theme:
    is_light = True # DEFAULT SET TO LIGHT THEME

    bg_dark = "#16202c"
    panel_dark = QColor(30, 43, 58, 230)
    text_dark = "#FFFFFF"
    text_dim_dark = "#cfd8dc"
    border_dark = QColor("#00FFFF")

    bg_light = "#EEEEFE"  
    panel_light = QColor("#E8E8F2") 
    text_light = "#2A2A4C" 
    text_dim_light = "#8A8AAB"
    border_light = QColor("#9D4EDD") 

    @classmethod
    def toggle(cls):
        cls.is_light = not cls.is_light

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
            grad_light = "#F3F3F9" 
            grad_dark = "#D8D8E6"  
            highlight = "#FFFFFF"
            shadow = "#B8B8D0"     
            
            color_map = {
                "#00FFFF": "#00C6FF", "#00AA00": "#11998E", "#DD0000": "#FF416C", 
                "#FF9800": "#F7971E", "#0277bd": "#0072FF", "#ff5252": "#FF416C", 
                "#1de9b6": "#00C6FF", "#00B4DB": "#00C6FF", "#FF0000": "#FF416C", "#00FF00": "#11998E",
                "#2e7d32": "#11998E", "#c62828": "#FF416C", "#d32f2f": "#FF416C", "#b71c1c": "#FF416C",
                "#4CAF50": "#11998E", "#f44336": "#FF416C", "#00d4ff": "#00C6FF", "#FF00FF": "#9D4EDD"
            }
            mapped_col = color_map.get(color, color)

            if mapped_col in ["#00C6FF", "#0072FF"]: grad_css = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #00C6FF, stop:1 #0072FF)"
            elif mapped_col == "#11998E": grad_css = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #38ef7d, stop:1 #11998E)"
            elif mapped_col == "#FF416C": grad_css = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #FF4B2B, stop:1 #FF416C)"
            elif mapped_col == "#F7971E": grad_css = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #FFD200, stop:1 #F7971E)"
            elif mapped_col == "#9D4EDD": grad_css = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #B5179E, stop:1 #7209B7)"
            else: grad_css = mapped_col

            if active:
                return f"""
                QPushButton {{ background: {grad_css}; color: white; border: none; border-radius: 12px; font-weight: bold; font-size: 18px; }}
                QPushButton:pressed {{ background: {mapped_col}; }}
                """
            else:
                return f"""
                QPushButton {{
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {grad_light}, stop:1 {grad_dark});
                    border-top: 2px solid {highlight}; border-left: 2px solid {highlight};
                    border-bottom: 2px solid {shadow}; border-right: 2px solid {shadow};
                    color: {cls.text_light}; border-radius: 12px; font-weight: bold; font-size: 18px;
                }}
                QPushButton:hover {{ 
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #FFFFFF, stop:1 {grad_light});
                    border-bottom: 2px solid {mapped_col}; color: {cls.text_light};
                }}
                QPushButton:pressed {{
                    background: {grad_css}; border-top: 2px solid {mapped_col}; border-left: 2px solid {mapped_col};
                    border-bottom: 2px solid {mapped_col}; border-right: 2px solid {mapped_col}; color: white;
                }}
                """
        else:
            if variant == "hollow":
                return f"""
                    QPushButton {{ background: {color}15; color: {color}; border: 1px solid {color}; border-radius: 4px; font-weight: bold; font-size: 18px; }}
                    QPushButton:hover {{ background: {color}; color: black; }}
                    QPushButton:pressed {{ background: {color}; color: black; }}
                    QPushButton:disabled {{ border: 1px solid #555; color: #555; background: transparent; }}
                """
            elif variant == "toggle":
                if active:
                    txt_col = "black" if color in ["#00FFFF", "#00d4ff", "#1de9b6"] else "white"
                    return f"QPushButton {{ background: {color}; color: {txt_col}; border: 1px solid white; border-radius: 4px; font-weight: bold; font-size: 18px; }}"
                else:
                    return f"""
                        QPushButton {{ background: transparent; color: #cfd8dc; border: 1px solid #546e7a; border-radius: 4px; font-weight: bold; font-size: 18px; }}
                        QPushButton:hover {{ background: {color}33; border: 1px solid {color}; color: white; }}
                        QPushButton:pressed {{ background: {color}; border: 1px solid {color}; color: black; }}
                    """
            else:
                txt_col = "black" if color in ["#1de9b6", "#00FF00", "#00FFFF"] else "white"
                border_style = "2px solid white" if active and color in ["#b71c1c"] else "none"
                return f"""
                    QPushButton {{ background-color: {color}; color: {txt_col}; border: {border_style}; border-radius: 4px; font-weight: bold; font-size: 18px; }}
                    QPushButton:hover {{ background-color: {color}dd; }}
                    QPushButton:pressed {{ background-color: {color}aa; }}
                    QPushButton:disabled {{ background-color: #555; color: #aaa; }}
                """

# ==========================================
# 2. SHARED UI COMPONENTS (Updated to New UI)
# ==========================================
class HudAnimationWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.animate)
        self.angle_outer = 0
        self.angle_inner = 0
        self.pulse_val = 100
        self.pulse_dir = 5
        self.center_img = QPixmap("karambot2.png") 

    def start_animation(self):
        if not self.timer.isActive(): self.timer.start(30)

    def stop_animation(self):
        self.timer.stop()

    def animate(self):
        self.angle_outer = (self.angle_outer + 1) % 360
        self.angle_inner = (self.angle_inner - 2) % 360
        self.pulse_val += self.pulse_dir
        if self.pulse_val >= 200 or self.pulse_val <= 50:
            self.pulse_dir *= -1
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        rect = self.rect(); w, h = rect.width(), rect.height()
        cx, cy = w / 2, h / 2
        min_dim = min(w, h)
        
        bg_color = QColor(Theme.get_bg())
        if not Theme.is_light: bg_color = QColor("#050a10")
        painter.fillRect(rect, bg_color)
        
        grid_col = QColor(0, 255, 255, 20) if not Theme.is_light else QColor(139, 139, 171, 40)
        painter.setPen(QPen(grid_col, 1))
        grid_step = 50
        for x in range(0, w, grid_step): painter.drawLine(x, 0, x, h)
        for y in range(0, h, grid_step): painter.drawLine(0, y, w, y)

        painter.translate(cx, cy)
        accent_col = Theme.get_border()

        radius = min_dim * 0.40
        painter.setPen(QPen(QColor(accent_col.red(), accent_col.green(), accent_col.blue(), 50), 2))
        for i in range(0, 360, 15):
            painter.save(); painter.rotate(i)
            painter.drawLine(int(radius), 0, int(radius - 10), 0)
            painter.restore()

        painter.save(); painter.rotate(self.angle_outer)
        pen_glow = QPen(QColor(accent_col.red(), accent_col.green(), accent_col.blue(), 200))
        pen_glow.setWidth(4); pen_glow.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen_glow)
        arc_r = radius - 20
        span = 100 * 16
        painter.drawArc(QRectF(-arc_r, -arc_r, arc_r*2, arc_r*2), 0, span)
        painter.drawArc(QRectF(-arc_r, -arc_r, arc_r*2, arc_r*2), 120*16, span)
        painter.drawArc(QRectF(-arc_r, -arc_r, arc_r*2, arc_r*2), 240*16, span)
        painter.restore()

        painter.save(); painter.rotate(self.angle_inner)
        pen_dash = QPen(QColor(accent_col.red(), accent_col.green(), accent_col.blue(), 100))
        pen_dash.setWidth(2); pen_dash.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen_dash)
        inner_r = radius - 40
        painter.drawEllipse(QRectF(-inner_r, -inner_r, inner_r*2, inner_r*2))
        painter.restore()

        center_bg_r = radius * 0.45
        radial = QRadialGradient(0, 0, center_bg_r)
        if Theme.is_light:
            radial.setColorAt(0, QColor(accent_col.red(), accent_col.green(), accent_col.blue(), 50))
            radial.setColorAt(1, QColor(255, 255, 255, 0))
        else:
            radial.setColorAt(0, QColor(0, 50, 60, 150))
            radial.setColorAt(1, QColor(0, 10, 20, 0))
            
        painter.setBrush(QBrush(radial)); painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(-center_bg_r, -center_bg_r, center_bg_r*2, center_bg_r*2))

        if not self.center_img.isNull():
            img_target_size = int(center_bg_r * 1.4) 
            scaled_img = self.center_img.scaled(img_target_size, img_target_size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            px = -scaled_img.width() // 2; py = -scaled_img.height() // 2
            painter.setOpacity(0.8 + (self.pulse_val / 1000.0)) 
            painter.drawPixmap(px, py, scaled_img)
            painter.setOpacity(1.0)
        else:
            painter.setPen(QColor(accent_col.red(), accent_col.green(), accent_col.blue(), self.pulse_val + 55))
            painter.setFont(QFont("Segoe UI", 14, QFont.Weight.Bold))
            painter.drawText(QRectF(-center_bg_r, -center_bg_r, center_bg_r*2, center_bg_r*2), Qt.AlignmentFlag.AlignCenter, "NO SIGNAL")

class SideRadarWidget(QWidget):
    def __init__(self, color_hex="#007AFF", parent=None): # Kept signature for compatibility, ignores arg
        super().__init__(parent)
        self.setFixedSize(85, 85)  
        self.angle_fast = 0; self.angle_slow = 0; self.angle_rev = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.animate)
        self.timer.start(30)
        
    def animate(self):
        self.angle_fast = (self.angle_fast + 2) % 360
        self.angle_slow = (self.angle_slow + 0.8) % 360
        self.angle_rev = (self.angle_rev - 1.5) % 360
        self.update()
        
    def paintEvent(self, event):
        painter = QPainter(self); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height(); cx, cy = w / 2, h / 2
        painter.translate(cx, cy)
        
        c_main = Theme.get_border()
        c_dim = QColor(c_main.red(), c_main.green(), c_main.blue(), 90)
        c_dark = QColor(c_main.red(), c_main.green(), c_main.blue(), 25)

        r_out = 38
        painter.setPen(QPen(c_dim, 1))
        for i in range(0, 360, 4):
            painter.save(); painter.rotate(i)
            length = 4 if i % 45 == 0 else 2
            painter.drawLine(int(r_out - length), 0, int(r_out), 0)
            painter.restore()

        painter.save(); painter.rotate(self.angle_slow)
        painter.setPen(QPen(c_main, 1.5))
        painter.drawArc(QRectF(-(r_out-4), -(r_out-4), (r_out-4)*2, (r_out-4)*2), 0, 180 * 16)
        painter.drawArc(QRectF(-(r_out-4), -(r_out-4), (r_out-4)*2, (r_out-4)*2), 210*16, 60 * 16)
        painter.restore()

        r_thick = 25
        painter.save(); painter.rotate(self.angle_rev)
        painter.setPen(QPen(c_dark, 5))
        painter.drawEllipse(QRectF(-r_thick, -r_thick, r_thick*2, r_thick*2))
        
        pen_thick = QPen(c_main, 5); pen_thick.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen_thick)
        painter.drawArc(QRectF(-r_thick, -r_thick, r_thick*2, r_thick*2), 45*16, 110 * 16)
        painter.drawArc(QRectF(-r_thick, -r_thick, r_thick*2, r_thick*2), 225*16, 50 * 16)
        painter.restore()

        r_dash = 16
        painter.save(); painter.rotate(self.angle_fast)
        pen_dash = QPen(c_dim, 1.5); pen_dash.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen_dash)
        painter.drawEllipse(QRectF(-r_dash, -r_dash, r_dash*2, r_dash*2))
        painter.restore()
        
        r_in = 10
        painter.setPen(QPen(c_dim, 1))
        painter.drawEllipse(QRectF(-r_in, -r_in, r_in*2, r_in*2))

class StatusLogWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(5, 5, 5, 5); self.layout_box.setSpacing(2)
        self.labels = []
        self.logs = deque(maxlen=5) 
        for i in range(5):
            lbl = QLabel("---")
            lbl.setAlignment(Qt.AlignmentFlag.AlignLeft)
            self.layout_box.addWidget(lbl); self.labels.append(lbl)

    def add_log(self, text):
        self.logs.appendleft(f"[{datetime.now().strftime('%H:%M:%S')}] {text}") 
        self.apply_theme()

    def apply_theme(self):
        for i, lbl in enumerate(self.labels):
            if i < len(self.logs): lbl.setText(self.logs[i])
            if i == 0:
                lbl.setStyleSheet(f"color: {Theme.get_border().name()}; font-weight: bold; font-size: 18px; font-family: monospace;")
            else:
                opacity = 255 - (i * 40)
                base_color = "65,65,95" if Theme.is_light else "200,200,200"
                lbl.setStyleSheet(f"color: rgba({base_color}, {opacity}); font-size: 16px; font-weight: bold; font-family: monospace;")

class RoundTechButton(QPushButton):
    def __init__(self, text, active_color_hex, parent=None):
        super().__init__(parent)
        self.setFixedSize(130, 130)
        self.text_str = text
        self.active_color = QColor(active_color_hex)
        self.hover_active = False
        self.last_pressed = False 
        self.rotation_angle = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.animate_ring)
        self.setStyleSheet("background-color: transparent; border: none;")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_active_state(self, is_active):
        self.last_pressed = is_active
        self.update()

    def enterEvent(self, event):
        self.hover_active = True
        self.timer.start(20)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover_active = False
        self.timer.stop()
        self.rotation_angle = 0
        self.update()
        super().leaveEvent(event)

    def animate_ring(self):
        self.rotation_angle = (self.rotation_angle + 5) % 360
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.rect().center().x(), self.rect().center().y()
        radius = 55
        
        if Theme.is_light:
            painter.setPen(Qt.PenStyle.NoPen)
            if not self.isDown() and not self.last_pressed:
                painter.setBrush(QColor(185, 185, 208, 160)) 
                painter.drawEllipse(QPoint(cx+4, cy+4), radius, radius)
                painter.setBrush(QColor(255, 255, 255, 255))
                painter.drawEllipse(QPoint(cx-4, cy-4), radius, radius)
            
            if self.isDown() or self.last_pressed:
                painter.setBrush(self.active_color)
            else:
                painter.setBrush(QColor(Theme.bg_light))
            painter.drawEllipse(QPoint(cx, cy), radius, radius)
            
            pen_color = QColor("#FFFFFF") if self.last_pressed else self.active_color
            pen = QPen(pen_color); pen.setWidth(2)
            painter.setPen(pen); painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPoint(cx, cy), radius - 6, radius - 6)
            
        else:
            bg_color = QColor(self.active_color); bg_color.setAlpha(40)
            painter.setBrush(bg_color); painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPoint(cx, cy), radius, radius)

            if self.isDown() or self.last_pressed: 
                painter.setBrush(self.active_color)
            else: 
                painter.setBrush(QColor(10, 20, 30, 200))
            
            pen_color = QColor("#FFFFFF") if self.last_pressed else self.active_color
            pen = QPen(pen_color); pen.setWidth(2)
            painter.setPen(pen)
            painter.drawEllipse(QPoint(cx, cy), radius - 5, radius - 5)

        if self.hover_active:
            painter.save(); painter.translate(cx, cy); painter.rotate(self.rotation_angle)
            ring_pen = QPen(self.active_color); ring_pen.setWidth(2); ring_pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(ring_pen); painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPoint(0, 0), radius + 4, radius + 4)
            painter.restore()

        txt_col = QColor("white") if (self.last_pressed or not Theme.is_light) else QColor(Theme.text_light)
        if Theme.is_light and self.last_pressed: txt_col = QColor("white")
        painter.setPen(txt_col); painter.setFont(QFont("Segoe UI", 14, QFont.Weight.Bold))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text_str)

class TechSection(QWidget):
    def __init__(self, title_text, content_layout, parent=None):
        super().__init__(parent)
        self.title_text = title_text
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(15, 30, 15, 10) 
        self.main_layout.addLayout(content_layout)

    def paintEvent(self, event):
        painter = QPainter(self); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        painter.setPen(QColor(Theme.get_text())); painter.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        fm = painter.fontMetrics(); text_w = fm.horizontalAdvance(self.title_text); text_h = fm.height()
        text_x = 10; text_y = text_h + 5
        painter.drawText(text_x, text_y, self.title_text)

        if Theme.is_light:
            painter.setPen(QPen(QColor("#B8B8D0"), 2))
            painter.drawLine(text_x + text_w + 10, text_y - 4, w - 10, text_y - 4)
        else:
            pen = QPen(Theme.get_border()); pen.setWidth(1); painter.setPen(pen)
            path = QPainterPath(); gap = 8; start_x = text_x + text_w + gap
            path.moveTo(start_x, text_y - (text_h/2) + 3) 
            path.lineTo(w-10, text_y - (text_h/2) + 3); path.lineTo(w-1, text_y - (text_h/2) + 13) 
            path.lineTo(w-1, h-10); path.lineTo(w-10, h-1); path.lineTo(10, h-1); path.lineTo(1, h-10) 
            path.lineTo(1, text_y - (text_h/2) + 13); path.lineTo(10, text_y - (text_h/2) + 3)
            path.lineTo(text_x - gap, text_y - (text_h/2) + 3) 
            painter.drawPath(path)

class TechPanel(QWidget):
    def __init__(self, shape_type='center', bg_image_path=None, parent=None):
        super().__init__(parent)
        self.shape_type = shape_type
        self.bg_image_path = bg_image_path
        self.setStyleSheet("background-color: transparent;")

    def get_image_path(self):
        # Support old background paths if they exist
        if self.bg_image_path and os.path.exists(self.bg_image_path):
            return self.bg_image_path
            
        if Theme.is_light:
            if self.shape_type == 'left': return "pannal_left_lite.png"
            if self.shape_type == 'right': return "pannal_left_lite.png"
            if self.shape_type == 'header': return "top_lite.jpeg"
            if self.shape_type == 'center': return ""
        else:
            if self.shape_type == 'left': return "pannal_left_dark.png"
            if self.shape_type == 'right': return "pannal_right_dark.png"
            if self.shape_type == 'header': return "Top_Dark.png"
            if self.shape_type == 'center': return "Top_Dark.png"
        return None

    def paintEvent(self, event):
        painter = QPainter(self); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        
        path = QPainterPath()
        if Theme.is_light:
            radius = 20; pad = 12
            rect = QRectF(pad, pad, w - pad*2, h - pad*2)
            path.addRoundedRect(rect, radius, radius)
        else:
            cut = 30
            if self.shape_type == 'left':
                path.moveTo(0, 0); path.lineTo(w - cut, 0); path.lineTo(w, cut)
                path.lineTo(w, h - cut); path.lineTo(w - cut, h); path.lineTo(0, h); path.lineTo(0, 0)
            elif self.shape_type == 'right':
                path.moveTo(cut, 0); path.lineTo(w, 0); path.lineTo(w, h)
                path.lineTo(cut, h); path.lineTo(0, h - cut); path.lineTo(0, cut); path.lineTo(cut, 0)
            elif self.shape_type == 'header':
                path.moveTo(0, 0); path.lineTo(w, 0); path.lineTo(w, h - 20)
                path.lineTo(w - 20, h); path.lineTo(20, h); path.lineTo(0, h - 20); path.lineTo(0, 0)
            else: 
                path.moveTo(cut, 0); path.lineTo(w - cut, 0); path.lineTo(w, cut)
                path.lineTo(w, h - cut); path.lineTo(w - cut, h); path.lineTo(cut, h)
                path.lineTo(0, h - cut); path.lineTo(0, cut); path.lineTo(cut, 0)

        img_path = self.get_image_path()
        if img_path and os.path.exists(img_path):
            pixmap = QPixmap(img_path)
            painter.save()
            painter.setClipPath(path)
            painter.drawPixmap(0, 0, w, h, pixmap)
            
            painter.setPen(Qt.PenStyle.NoPen)
            if Theme.is_light:
                painter.setBrush(QColor(255, 255, 255, 20)) 
            else:
                painter.setBrush(QColor(10, 20, 30, 150)) 
            painter.drawPath(path)
            painter.restore()
            return 

        if Theme.is_light:
            radius = 20; pad = 12
            rect = QRectF(pad, pad, w - pad*2, h - pad*2)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(180, 180, 204, 140))
            painter.drawRoundedRect(QRectF(pad+5, pad+5, w - pad*2, h - pad*2), radius, radius)
            painter.setBrush(QColor(255, 255, 255, 255))
            painter.drawRoundedRect(QRectF(pad-5, pad-5, w - pad*2, h - pad*2), radius, radius)
            painter.setBrush(QColor(Theme.bg_light))
            painter.drawRoundedRect(rect, radius, radius)
            return

        painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(Theme.get_panel()); painter.drawPath(path)
        pen = QPen(Theme.get_border()); pen.setWidth(2)
        painter.setPen(pen); painter.setBrush(Qt.BrushStyle.NoBrush); painter.drawPath(path)

class ToastNotification(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.SubWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.layout = QHBoxLayout(self)
        self.bg = QFrame()
        self.bg_layout = QHBoxLayout(self.bg); self.bg_layout.setContentsMargins(15, 12, 15, 12); self.bg_layout.setSpacing(15)
        self.icon_lbl = QLabel("ℹ")
        self.msg_lbl = QLabel("Message"); self.msg_lbl.setWordWrap(True)
        self.bg_layout.addWidget(self.icon_lbl); self.bg_layout.addWidget(self.msg_lbl, 1)
        self.layout.addWidget(self.bg)
        self.timer = QTimer(self); self.timer.timeout.connect(self.hide_toast)
        self.hide()

    def show_message(self, title, message, type="info"):
        self.msg_lbl.setText(f"<span style='font-size: 15px; font-weight: bold;'>{title}</span><br><span style='font-size: 13px;'>{message}</span>")
        self.msg_lbl.setStyleSheet(f"color: {Theme.get_text()}; font-family: Segoe UI;")
        colors = {"success": "#00FF00", "error": "#D50000", "warning": "#FF9100", "info": Theme.get_border().name()}
        c = colors.get(type, Theme.get_border().name())
        bg_col = "#E8E8F2" if Theme.is_light else "rgba(20,30,40,240)"
        self.bg.setStyleSheet(f"background-color: {bg_col}; border: 2px solid {c}; border-radius: 8px;")
        self.icon_lbl.setStyleSheet(f"color: {c}; font-size: 30px; font-weight: bold;")
        if self.parent():
            p_rect = self.parent().rect()
            self.setGeometry((p_rect.width() - 380) // 2, p_rect.height() - 85 - 50, 380, 85)
        self.show(); self.raise_(); self.timer.start(3500)

    def hide_toast(self): self.hide(); self.timer.stop()
