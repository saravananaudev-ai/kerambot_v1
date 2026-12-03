import sys
from datetime import datetime
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QStackedWidget, QPushButton, QFrame, QGraphicsOpacityEffect
)
from PyQt6.QtCore import Qt, QPropertyAnimation, QEasingCurve

from core import OperatorLogger, nrc
from login_page import RoleSelectScreen, LoginPage
from controller_page import MainWindow

class AppShell(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("KERAMBOT HRI")
        
        # Make the window frameless for a modern, immersive look
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.resize(1200, 700)
        
        # FIX 1: Scope the background ONLY to the main shell, preventing cascading to child widgets.
        # We also match it to the Neumorphic base color (#E0E5EC) instead of the old #f0f4f8.
        self.setObjectName("AppShell")
        self.setStyleSheet("QMainWindow#AppShell { background-color: #E0E5EC; }")
        
        self.op_logger = OperatorLogger()

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.role_screen = RoleSelectScreen()
        # Connect with the transition animation instead of a direct swap
        self.role_screen.role_chosen.connect(lambda r: self.transition_to(self.show_login, r))
        self.stack.addWidget(self.role_screen)

        # ─── ADVANCED UI: Floating Modern Close Button ───
        # self.btn_close = QPushButton("✕", self)
        # self.btn_close.setFixedSize(36, 36)
        # self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        # self.btn_close.setStyleSheet("""
        #     QPushButton {
        #         background-color: rgba(255, 82, 82, 0.1);
        #         color: #FF5252;
        #         border: 2px solid transparent;
        #         border-radius: 18px;
        #         font-size: 16px;
        #         font-weight: bold;
        #     }
        #     QPushButton:hover {
        #         background-color: #FF5252;
        #         color: white;
        #         border: 2px solid #FF5252;
        #     }
        # """)
        # self.btn_close.clicked.connect(self.close)

        self.curtain = QFrame(self)
        self.curtain.setStyleSheet("background-color: #E0E5EC;")
        self.curtain.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.curtain_effect = QGraphicsOpacityEffect(self.curtain)
        self.curtain.setGraphicsEffect(self.curtain_effect)
        self.curtain_effect.setOpacity(0.0)
        self.curtain.hide()

        self.login_widget = None
        self.main_widget  = None
        
        # Initial App Startup Fade-in
        self.startup_fade_in()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.curtain.resize(self.size())

    def startup_fade_in(self):
        """Creates a smooth fade-in effect when the app first launches."""
        self.curtain.show()
        self.curtain_effect.setOpacity(1.0)
        self.startup_anim = QPropertyAnimation(self.curtain_effect, b"opacity")
        self.startup_anim.setDuration(800)
        self.startup_anim.setStartValue(1.0)
        self.startup_anim.setEndValue(0.0)
        self.startup_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.startup_anim.finished.connect(self.curtain.hide)
        self.startup_anim.start()

    def transition_to(self, target_func, *args):
        """Fades the screen out, runs the UI swap function, and fades back in."""
        self.curtain.show()
        self.curtain.raise_() # Bring curtain to the absolute front


        # 1. Fade out to solid background color
        self.fade_anim = QPropertyAnimation(self.curtain_effect, b"opacity")
        self.fade_anim.setDuration(300)
        self.fade_anim.setStartValue(0.0)
        self.fade_anim.setEndValue(1.0)
        self.fade_anim.setEasingCurve(QEasingCurve.Type.InOutQuad)

        def on_darkened():
            # 2. When screen is covered, swap the widgets silently
            target_func(*args) 
            
            # 3. Fade back in to reveal the new page
            self.unfade_anim = QPropertyAnimation(self.curtain_effect, b"opacity")
            self.unfade_anim.setDuration(300)
            self.unfade_anim.setStartValue(1.0)
            self.unfade_anim.setEndValue(0.0)
            self.unfade_anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
            self.unfade_anim.finished.connect(self.curtain.hide)
            self.unfade_anim.start()

        self.fade_anim.finished.connect(on_darkened)
        self.fade_anim.start()

    def show_login(self, role: str):
        self.op_logger.start_session(username=f"[{role}_pending]", role=role)
        self.op_logger.log("ROLE_SELECTED", f"role={role}  timestamp={datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

        if self.login_widget:
            self.stack.removeWidget(self.login_widget)
            self.login_widget.deleteLater()
            
        self.login_widget = LoginPage(role)
        # Connect login success to trigger a cinematic transition to the controller
        self.login_widget.login_success.connect(lambda r, u: self.transition_to(self.launch_controller, r, u))

        self.login_widget.go_back.connect(self.go_home)
        
        self.stack.addWidget(self.login_widget)
        self.stack.setCurrentWidget(self.login_widget)

    def launch_controller(self, role: str, username: str):
        self.op_logger.start_session(username, role)
        self.op_logger.log("LOGIN", f"user={username} role={role} time={datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

        if self.main_widget:
            self.stack.removeWidget(self.main_widget)
            self.main_widget.deleteLater()
            
        self.main_widget = MainWindow(role=role, username=username, op_logger=self.op_logger)
        # Connect logout to trigger a cinematic transition back to home
        self.main_widget.logout_requested.connect(lambda: self.transition_to(self.go_home))
        
        inner = self.main_widget.centralWidget()
        self.stack.addWidget(inner)
        self.stack.setCurrentWidget(inner)
        self.main_widget.toast.setParent(self)

    def go_home(self):
        if self.main_widget:
            inner = self.main_widget.centralWidget()
            self.stack.removeWidget(inner)
            self.main_widget.close()
            self.main_widget.deleteLater()
            self.main_widget = None
        self.stack.setCurrentWidget(self.role_screen)

    def closeEvent(self, event):
        if self.main_widget and self.op_logger.rows:
            self.op_logger.log("APP_CLOSE", f"force close  user={self.op_logger.username}")
            try:
                self.op_logger.save()
            except Exception:
                pass
            if self.main_widget.socketFd >= 0:
                try:
                    nrc.disconnect_robot(self.main_widget.socketFd)
                except Exception:
                    pass
        event.accept()

if __name__ == "__main__":
    app = QApplication(sys.argv)
    shell = AppShell()
    shell.showFullScreen()
    sys.exit(app.exec())