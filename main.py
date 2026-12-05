import sys
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from core import OperatorLogger
from controller_page import MainWindow
from splash_screen import SplashScreen

if __name__ == "__main__":
    app = QApplication(sys.argv)

    # Launch the controller directly; no login or role-selection page is used.
    op_logger = OperatorLogger()
    op_logger.start_session(username="direct_operator", role="operator")
    controller = MainWindow(
        role="operator",
        username="direct_operator",
        op_logger=op_logger,
    )
    controller.logout_requested.connect(controller.close)

    splash = SplashScreen()
    splash.setWindowTitle("KERAMBOT")
    splash.setWindowFlags(Qt.WindowType.FramelessWindowHint)

    def launch_controller():
        splash.close()
        controller.showFullScreen()

    splash.finished.connect(launch_controller)
    splash.showFullScreen()
    sys.exit(app.exec())
