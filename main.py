import sys
from PySide6.QtWidgets import QApplication
from main_window import JarvisHudWindow


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = JarvisHudWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()