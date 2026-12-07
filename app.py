"""Entry point for BLF CAN Reverse Engineering Studio (Hybrid AI)."""
from __future__ import annotations

import os
import sys

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("BLF CAN Reverse Engineering Studio")
    app.setFont(QFont("Malgun Gothic", 9))

    win = MainWindow()
    win.showMaximized()

    # Optional CLI argument: auto-populate BLF path if passed
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        win.tab_preprocess.set_blf_path(sys.argv[1])

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
