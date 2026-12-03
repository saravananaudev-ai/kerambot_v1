from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, 
    QFrame, QGraphicsDropShadowEffect, QSpacerItem, QSizePolicy, QApplication
)
from PyQt6.QtCore import (
    Qt, pyqtSignal, pyqtProperty, QPropertyAnimation, QEasingCurve,
    QParallelAnimationGroup, QSize, QObject
)
from PyQt6.QtGui import QColor, QFont, QPixmap, QIcon
from core import CREDENTIALS

# ═══════════════════════════════════════════════════════════════════
#  THEME SYSTEM
# ═══════════════════════════════════════════════════════════════════
THEMES = {
    "light": {
        "main_bg": "qlineargradient(spread:pad, x1:0, y1:0, x2:1, y2:1, stop:0 #EAF3FF, stop:0.45 #D6E4FF, stop:0.75 #E6D9FF, stop:1 #F3E8FF)",
        "card_bg": "rgba(255, 255, 255, 0.65)",
        "card_border": "rgba(255, 255, 255, 0.9)",
        "card_border_dark": "rgba(255, 255, 255, 0.4)",
        "text_primary": "#1A1C2E",
        "text_secondary": "#5C6A82",
        "grad_accent": "qlineargradient(spread:pad, x1:0, y1:0, x2:1, y2:1, stop:0 #4A00E0, stop:1 #8E2DE2)",
        "shadow_normal": QColor(130, 140, 170, 50),
        "shadow_hover": QColor(130, 140, 170, 90),
        "card_btn_bg": "rgba(255, 255, 255, 0.9)",
        "card_btn_text": "#4A00E0",
        "card_btn_border": "rgba(0,0,0,0.05)",
        "card_btn_hover_bg": "#F8F9FF",
        "card_btn_hover_text": "#8E2DE2",
        "title_color": "#1A1C2E",
        "sub_color": "#4A00E0",
        "theme_icon": "🌙",
        "theme_btn_bg": "rgba(0, 0, 0, 0.05)",
        "theme_btn_text": "#1A1C2E",
        "exit_btn_bg": "rgba(255, 59, 48, 0.1)",
        "exit_btn_text": "#FF3B30",
        "input_bg": "rgba(255, 255, 255, 0.8)",
        "input_border": "rgba(0,0,0,0.1)",
        "input_text": "#1A1C2E",
        "input_focus_border": "#4A00E0",
        "input_focus_bg": "white",
        "login_btn_bg": "qlineargradient(spread:pad, x1:0, y1:0, x2:1, y2:1, stop:0 #4A00E0, stop:1 #8E2DE2)",
        "login_btn_hover": "qlineargradient(spread:pad, x1:0, y1:0, x2:1, y2:1, stop:0 #5C10E8, stop:1 #9A3DE8)",
        "login_btn_text": "white",
        "top_title_color": "rgba(26, 28, 46, 0.8)",
        "back_btn_bg": "rgba(0, 0, 0, 0.05)",
        "back_btn_text": "#4A00E0",
        "back_btn_hover": "rgba(0, 0, 0, 0.1)",
    },
    "dark": {
        "main_bg": "qlineargradient(spread:pad, x1:0, y1:0, x2:1, y2:1, stop:0 #090B14, stop:0.5 #121626, stop:1 #1A1025)",
        "card_bg": "rgba(20, 25, 40, 0.65)",
        "card_border": "rgba(255, 255, 255, 0.1)",
        "card_border_dark": "rgba(0, 0, 0, 0.5)",
        "text_primary": "#FFFFFF",
        "text_secondary": "#8B9BB4",
        "grad_accent": "qlineargradient(spread:pad, x1:0, y1:0, x2:1, y2:1, stop:0 #00F0FF, stop:1 #8E2DE2)",
        "shadow_normal": QColor(0, 240, 255, 30),
        "shadow_hover": QColor(0, 240, 255, 80),
        "card_btn_bg": "rgba(0, 240, 255, 0.1)",
        "card_btn_text": "#00F0FF",
        "card_btn_border": "rgba(0, 240, 255, 0.4)",
        "card_btn_hover_bg": "#00F0FF",
        "card_btn_hover_text": "#090B14",
        "title_color": "#FFFFFF",
        "sub_color": "#00F0FF",
        "theme_icon": "☀️",
        "theme_btn_bg": "rgba(255, 255, 255, 0.1)",
        "theme_btn_text": "#FFFFFF",
        "exit_btn_bg": "rgba(255, 59, 48, 0.1)",
        "exit_btn_text": "#FF3B30",
        "input_bg": "rgba(0, 0, 0, 0.3)",
        "input_border": "rgba(255,255,255,0.05)",
        "input_text": "#FFFFFF",
        "input_focus_border": "#00F0FF",
        "input_focus_bg": "rgba(0, 240, 255, 0.05)",
        "login_btn_bg": "qlineargradient(spread:pad, x1:0, y1:0, x2:1, y2:1, stop:0 #00F0FF, stop:1 #8E2DE2)",
        "login_btn_hover": "qlineargradient(spread:pad, x1:0, y1:0, x2:1, y2:1, stop:0 #1DF4FF, stop:1 #9F46EA)",
        "login_btn_text": "white",
        "top_title_color": "rgba(255, 255, 255, 0.8)",
        "back_btn_bg": "rgba(255, 255, 255, 0.05)",
        "back_btn_text": "#8B9BB4",
        "back_btn_hover": "rgba(255, 255, 255, 0.1)",
    }
}

class ThemeState(QObject):
    theme_changed = pyqtSignal(str)
    
    def __init__(self):
        super().__init__()
        self.current_theme = "light" # Light Theme is default
        
    def toggle(self):
        self.current_theme = "dark" if self.current_theme == "light" else "light"
        self.theme_changed.emit(self.current_theme)

# Global Theme Manager Instance
theme_manager = ThemeState()

# ═══════════════════════════════════════════════════════════════════
#  ANIMATED NEUMORPHIC ROLE CARD
# ═══════════════════════════════════════════════════════════════════
class AnimatedRoleCard(QWidget):
    clicked = pyqtSignal(str)

    def __init__(self, role: str, icon_emoji: str, color: str, desc: str, parent=None):
        super().__init__(parent)
        self.role = role
        self.color = color
        self.current_theme = theme_manager.current_theme
        
        self.setFixedSize(380, 440)
        self._y_offset = 25 
        
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(25, self._y_offset, 25, 50 - self._y_offset)

        self.card = QFrame()
        self.card.setFixedSize(320, 360)

        self.shadow = QGraphicsDropShadowEffect()
        self.shadow.setBlurRadius(30)
        self.shadow.setOffset(0, 10)
        self.card.setGraphicsEffect(self.shadow)

        cl = QVBoxLayout(self.card)
        cl.setContentsMargins(25, 30, 25, 25)
        cl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.icon_bg = QLabel()
        self.icon_bg.setFixedSize(90, 90)
        
        self.ico_lbl = QLabel(icon_emoji, self.icon_bg)
        self.ico_lbl.setFixedSize(90, 90)
        self.ico_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.ico_lbl.setStyleSheet("font-size: 42px; background: transparent; color: white;")
        
        cl.addWidget(self.icon_bg, alignment=Qt.AlignmentFlag.AlignHCenter)
        cl.addSpacing(15)

        self.nm = QLabel(role.upper())
        self.nm.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(self.nm)

        self.ds = QLabel(desc)
        self.ds.setWordWrap(True)
        self.ds.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(self.ds)
        
        cl.addStretch()

        self.btn = QPushButton("INITIALIZE PROFILE")
        self.btn.setFixedHeight(45)
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.clicked.connect(lambda: self.clicked.emit(self.role))
        cl.addWidget(self.btn)

        self.layout.addWidget(self.card)

        self.hover_group = QParallelAnimationGroup(self)
        self.anim_y = QPropertyAnimation(self, b"y_offset")
        self.anim_y.setDuration(300)
        self.anim_y.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim_blur = QPropertyAnimation(self, b"shadow_blur")
        self.anim_blur.setDuration(300)
        self.hover_group.addAnimation(self.anim_y)
        self.hover_group.addAnimation(self.anim_blur)

        self.apply_theme(self.current_theme)

    def apply_theme(self, theme_name):
        self.current_theme = theme_name
        t = THEMES[theme_name]
        
        self.card.setStyleSheet(f"""
            QFrame {{
                background-color: {t['card_bg']};
                border-radius: 28px;
                border-top: 1px solid {t['card_border']};
                border-left: 1px solid {t['card_border']};
                border-bottom: 1px solid {t['card_border_dark']};
                border-right: 1px solid {t['card_border_dark']};
            }}
        """)
        self.shadow.setColor(t['shadow_normal'])
        self.icon_bg.setStyleSheet(f"background: {t['grad_accent']}; border-radius: 45px; border: 2px solid {t['card_btn_text']};")
        self.nm.setStyleSheet(f"color: {t['text_primary']}; font-size: 20px; font-weight: 900; letter-spacing: 3px; border: none; background: transparent; font-family: 'Segoe UI', sans-serif;")
        self.ds.setStyleSheet(f"color: {t['text_secondary']}; font-size: 13px; font-weight: 500; border: none; background: transparent;")
        
        self.btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {t['card_btn_bg']}; 
                color: {t['card_btn_text']}; 
                border-radius: 14px; 
                font-weight: 800;
                font-size: 12px;
                letter-spacing: 1px;
                border: 1px solid {t['card_btn_border']};
            }}
            QPushButton:hover {{ 
                background-color: {t['card_btn_hover_bg']}; 
                color: {t['card_btn_hover_text']}; 
                border: 1px solid {t['card_btn_hover_bg']};
            }}
        """)

    @pyqtProperty(int)
    def y_offset(self): return self._y_offset

    @y_offset.setter
    def y_offset(self, val):
        self._y_offset = val
        self.layout.setContentsMargins(25, val, 25, 50 - val)

    @pyqtProperty(float)
    def shadow_blur(self): return self.shadow.blurRadius()

    @shadow_blur.setter
    def shadow_blur(self, val): self.shadow.setBlurRadius(val)

    def enterEvent(self, event):
        self.hover_group.stop()
        self.anim_y.setEndValue(5)
        self.anim_blur.setEndValue(50)
        self.shadow.setColor(THEMES[self.current_theme]["shadow_hover"])
        self.hover_group.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover_group.stop()
        self.anim_y.setEndValue(25)
        self.anim_blur.setEndValue(30)
        self.shadow.setColor(THEMES[self.current_theme]["shadow_normal"])
        self.hover_group.start()
        super().leaveEvent(event)


# ═══════════════════════════════════════════════════════════════════
#  ROLE SELECTION SCREEN
# ═══════════════════════════════════════════════════════════════════
class RoleSelectScreen(QWidget):
    role_chosen = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("bg")
        self.setAutoFillBackground(True)
        self.setMinimumSize(1400, 900)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        root = QVBoxLayout(self)
        
        # TOP BAR
        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(30, 30, 30, 0)
        top_bar.addStretch() 
        
        self.btn_theme = QPushButton()
        self.btn_theme.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_theme.setFixedSize(45, 45)
        self.btn_theme.clicked.connect(theme_manager.toggle)
        top_bar.addWidget(self.btn_theme)
        
        top_bar.addSpacing(10)

        self.btn_exit = QPushButton("⛔ TERMINATE SESSION")
        self.btn_exit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_exit.setFixedSize(180, 45)
        self.btn_exit.clicked.connect(self.close_application)
        top_bar.addWidget(self.btn_exit)
        
        root.addLayout(top_bar)

        # MAIN CONTENT
        root.addStretch(1) # Pushes content down towards center

        self.title = QLabel("KERAMBOT HRI")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.title)

        self.sub = QLabel("SELECT YOUR SECURE LOGIN PROFILE TO AUTHENTICATE")
        self.sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.sub)

        root.addSpacing(80)

        row = QHBoxLayout()
        row.setSpacing(80)
        row.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.cards = []
        for role, icon, color, desc in [
            ("manufacturer", "🏭", "#9C27B0", "Full hardware access & Sensor Diagnostics protocols"),
            ("operator",     "👷", "#007AFF", "Standard operations & Action Logging sequences"),
        ]:
            card = AnimatedRoleCard(role, icon, color, desc)
            card.clicked.connect(self.role_chosen.emit)
            self.cards.append(card)
            row.addWidget(card)

        root.addLayout(row)
        root.addStretch(2) 

        theme_manager.theme_changed.connect(self.apply_theme)
        self.apply_theme(theme_manager.current_theme)

    def apply_theme(self, theme_name):
        t = THEMES[theme_name]
        self.setStyleSheet(f"QWidget#bg {{ background: {t['main_bg']}; }}")
        
        self.title.setStyleSheet(f"color: {t['title_color']}; font-size: 72px; font-weight: 900; letter-spacing: 15px; background: transparent; font-family: 'Segoe UI', sans-serif;")
        self.sub.setStyleSheet(f"color: {t['sub_color']}; font-size: 16px; font-weight: 700; letter-spacing: 4px; background: transparent;")
        
        self.btn_theme.setText(t['theme_icon'])
        self.btn_theme.setStyleSheet(f"""
            QPushButton {{
                background-color: {t['theme_btn_bg']};
                color: {t['theme_btn_text']};
                font-size: 20px;
                border-radius: 22px;
                border: 1px solid rgba(128, 128, 128, 0.2);
            }}
            QPushButton:hover {{ background-color: rgba(128, 128, 128, 0.3); }}
        """)

        self.btn_exit.setStyleSheet(f"""
            QPushButton {{
                background-color: {t['exit_btn_bg']};
                color: {t['exit_btn_text']};
                font-size: 12px;
                font-weight: 800;
                letter-spacing: 1px;
                border-radius: 22px;
                border: 1px solid rgba(255, 59, 48, 0.4);
            }}
            QPushButton:hover {{ 
                background-color: #FF3B30; 
                color: white;
            }}
        """)
        
        for card in self.cards:
            card.apply_theme(theme_name)

    def close_application(self):
        window = self.window()
        if window:
            window.close()
        else:
            QApplication.quit()

# ═══════════════════════════════════════════════════════════════════
#  NEUMORPHIC LOGIN PAGE
# ═══════════════════════════════════════════════════════════════════
class LoginPage(QWidget):
    login_success = pyqtSignal(str, str)
    go_back = pyqtSignal()

    def __init__(self, role: str, parent=None):
        super().__init__(parent)
        self.role = role
        self.setObjectName("bg")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAutoFillBackground(True)

        root = QVBoxLayout(self)
        
        # TOP BAR
        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(30, 30, 30, 0)
        
        self.btn_back = QPushButton("← ABORT")
        self.btn_back.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_back.setFixedSize(130, 45)
        self.btn_back.clicked.connect(self.go_back.emit)
        top_bar.addWidget(self.btn_back)
        
        self.top_title = QLabel("KERAMBOT HRI // SECURE UPLINK")
        self.top_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top_bar.addWidget(self.top_title, 1) 
        
        self.btn_theme = QPushButton()
        self.btn_theme.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_theme.setFixedSize(45, 45)
        self.btn_theme.clicked.connect(theme_manager.toggle)
        top_bar.addWidget(self.btn_theme)
        
        # Add invisible spacer to balance the back button perfectly
        spacer = QWidget()
        spacer.setFixedSize(85, 45) # 130 (Back btn) - 45 (Theme btn) = 85 width
        top_bar.addWidget(spacer)

        root.addLayout(top_bar)
        
        # THIS STRETCH PUSHES THE LOGIN CARD TO THE DEAD CENTER VERTICALLY
        root.addStretch(1) 
        
        center_lay = QVBoxLayout()
        center_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.card = QFrame()
        self.card.setFixedSize(450, 520)
        
        self.shadow = QGraphicsDropShadowEffect()
        self.shadow.setBlurRadius(40)
        self.shadow.setOffset(0, 15)
        self.card.setGraphicsEffect(self.shadow)

        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(50, 50, 50, 50)
        lay.setSpacing(25)

        self.header_bg = QLabel()
        self.header_bg.setFixedSize(70, 70)
        
        icon = "🏭" if role == "manufacturer" else "👷"
        self.header_icon = QLabel(icon, self.header_bg)
        self.header_icon.setFixedSize(70, 70)
        self.header_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.header_icon.setStyleSheet("font-size: 32px; background: transparent; color: white;")
        
        lay.addWidget(self.header_bg, alignment=Qt.AlignmentFlag.AlignCenter)

        self.role_label = QLabel(f"{role.upper()} NODE")
        lay.addWidget(self.role_label, alignment=Qt.AlignmentFlag.AlignCenter)

        self.f_user = QLineEdit()
        self.f_user.setPlaceholderText("Enter Identification String")
        self.f_user.setFixedHeight(56)

        self.f_pass = QLineEdit()
        self.f_pass.setPlaceholderText("Enter Security Key")
        self.f_pass.setFixedHeight(56)
        self.f_pass.setEchoMode(QLineEdit.EchoMode.Password)
        
        lay.addWidget(self.f_user)
        lay.addWidget(self.f_pass)

        self.lbl_err = QLabel("")
        self.lbl_err.setStyleSheet("color: #FF3B30; font-size: 13px; font-weight: bold; background: transparent;")
        lay.addWidget(self.lbl_err, alignment=Qt.AlignmentFlag.AlignCenter)

        self.btn = QPushButton("ESTABLISH CONNECTION")
        self.btn.setFixedHeight(56)
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.clicked.connect(self.attempt_login)
        self.f_pass.returnPressed.connect(self.attempt_login)
        lay.addWidget(self.btn)

        center_lay.addWidget(self.card)
        root.addLayout(center_lay)
        
        # THIS STRETCH BALANCES THE TOP STRETCH TO KEEP CARD CENTERED
        root.addStretch(1) 

        theme_manager.theme_changed.connect(self.apply_theme)
        self.apply_theme(theme_manager.current_theme)

    def apply_theme(self, theme_name):
        t = THEMES[theme_name]
        self.setStyleSheet(f"QWidget#bg {{ background: {t['main_bg']}; }}")
        
        self.top_title.setStyleSheet(f"""
            color: {t['top_title_color']};
            font-size: 16px;
            font-weight: 800;
            letter-spacing: 5px;
            background: transparent;
        """)

        self.btn_theme.setText(t['theme_icon'])
        self.btn_theme.setStyleSheet(f"""
            QPushButton {{
                background-color: {t['theme_btn_bg']};
                color: {t['theme_btn_text']};
                font-size: 20px;
                border-radius: 22px;
                border: 1px solid rgba(128, 128, 128, 0.2);
            }}
            QPushButton:hover {{ background-color: rgba(128, 128, 128, 0.3); }}
        """)

        self.btn_back.setStyleSheet(f"""
            QPushButton {{
                background-color: {t['back_btn_bg']};
                color: {t['back_btn_text']};
                font-size: 13px;
                font-weight: 800;
                letter-spacing: 1px;
                border-radius: 22px;
                border: 1px solid rgba(128, 128, 128, 0.2);
            }}
            QPushButton:hover {{ background-color: {t['back_btn_hover']}; }}
        """)

        self.card.setStyleSheet(f"""
            QFrame {{ 
                background-color: {t['card_bg']}; 
                border-radius: 32px; 
                border-top: 1px solid {t['card_border']};
                border-left: 1px solid {t['card_border']};
                border-bottom: 1px solid {t['card_border_dark']};
                border-right: 1px solid {t['card_border_dark']};
            }}
        """)
        
        self.shadow.setColor(t['shadow_normal'])
        self.header_bg.setStyleSheet(f"background: {t['grad_accent']}; border-radius: 35px;")
        
        self.role_label.setStyleSheet(f"color: {t['text_primary']}; font-size: 24px; font-weight: 900; letter-spacing: 4px; background: transparent;")

        field_style = f"""
            QLineEdit {{
                background: {t['input_bg']};
                border-radius: 16px;
                padding: 0 20px;
                font-size: 15px;
                color: {t['input_text']};
                border: 1px solid {t['input_border']};
            }}
            QLineEdit:focus {{ 
                border: 1px solid {t['input_focus_border']}; 
                background: {t['input_focus_bg']}; 
            }}
        """
        self.f_user.setStyleSheet(field_style)
        self.f_pass.setStyleSheet(field_style)

        self.btn.setStyleSheet(f"""
            QPushButton {{
                background: {t['login_btn_bg']}; 
                color: {t['login_btn_text']}; 
                border-radius: 16px;
                font-size: 14px; 
                font-weight: 900; 
                letter-spacing: 3px;
                border: none;
            }}
            QPushButton:hover {{ background: {t['login_btn_hover']}; }}
        """)

    def attempt_login(self):
        # Password-free login: proceed using the selected role.
        # Preserve the existing signal signature expected by the main app.
        self.login_success.emit(self.role, self.role)
