"""Qt stylesheets (Light Engineering Theme matching mockup + Dark Theme option)."""
from __future__ import annotations

import os
import sys

_BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CHECK_SVG = os.path.join(_BASE_DIR, "assets", "check_white.svg").replace("\\", "/")

LIGHT_QSS = """
QMainWindow, QWidget {
    background-color: #F1F5F9;
    color: #0F172A;
    font-family: "Malgun Gothic", "Segoe UI", sans-serif;
    font-size: 9.5pt;
}
QToolBar {
    background-color: #FFFFFF;
    border-bottom: 1px solid #CBD5E1;
    padding: 4px 8px;
    spacing: 8px;
}
QToolBar QToolButton, QToolBar QPushButton {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 5px 10px;
    color: #1E293B;
    font-weight: 600;
}
QToolBar QToolButton:hover, QToolBar QPushButton:hover {
    background-color: #E2E8F0;
    border-color: #CBD5E1;
}
QTabWidget::pane {
    border: 1px solid #CBD5E1;
    background-color: #F1F5F9;
    top: -1px;
}
QTabBar::tab {
    background-color: #E2E8F0;
    color: #475569;
    border: 1px solid #CBD5E1;
    border-bottom: none;
    padding: 9px 18px;
    margin-right: 2px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #FFFFFF;
    color: #0D2137;
    border-top: 3px solid #00A8E8;
}
QGroupBox {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    margin-top: 12px;
    padding: 14px 10px 10px 10px;
    font-weight: 800;
    font-size: 10.5pt;
    color: #0056B3;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
    color: #0056B3;
    font-weight: 800;
    font-size: 10.5pt;
}
QPushButton {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    padding: 6px 12px;
    color: #1E293B;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #F8FAFC;
    border-color: #94A3B8;
}
QPushButton#PrimaryBtn {
    background-color: #0077B6;
    color: #FFFFFF;
    border: none;
    padding: 8px 14px;
}
QPushButton#PrimaryBtn:hover {
    background-color: #005F92;
}
QPushButton#AccentBtn {
    background-color: #0E7490;
    color: #FFFFFF;
    border: none;
    padding: 8px 14px;
}
QPushButton#AccentBtn:hover {
    background-color: #155E75;
}
QPushButton#SuccessBtn {
    background-color: #059669;
    color: #FFFFFF;
    border: none;
    padding: 8px 14px;
}
QPushButton#SuccessBtn:hover {
    background-color: #047857;
}
QRadioButton, QCheckBox {
    background-color: transparent;
    spacing: 6px;
}
QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border: 1.5px solid #475569;
    border-radius: 0px;
    background-color: #FFFFFF;
}
QCheckBox::indicator:hover {
    border-color: #0066FF;
}
QCheckBox::indicator:checked {
    background-color: #0066FF;
    border: 1.5px solid #0066FF;
    border-radius: 0px;
    image: url("__CHECK_SVG__");
}
QRadioButton::indicator {
    width: 14px;
    height: 14px;
    border-radius: 8px;
    border: 1.5px solid #475569;
    background-color: #FFFFFF;
}
QRadioButton::indicator:hover {
    border-color: #0F172A;
}
QRadioButton::indicator:checked {
    border: 2px solid #000000;
    background-color: qradialgradient(
        cx:0.5, cy:0.5, radius:0.5,
        fx:0.5, fy:0.5,
        stop:0 #000000,
        stop:0.55 #000000,
        stop:0.62 #FFFFFF,
        stop:1 #FFFFFF
    );
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 4px;
    padding: 4px 6px;
    color: #0F172A;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus {
    border: 1.5px solid #00A8E8;
}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QTableWidget:disabled, QPushButton:disabled {
    background-color: #E2E8F0;
    color: #94A3B8;
    border-color: #CBD5E1;
}
QTableWidget {
    background-color: #FFFFFF;
    alternate-background-color: #F8FAFC;
    gridline-color: #E2E8F0;
    border: 1px solid #CBD5E1;
    border-radius: 4px;
    selection-background-color: #DBEAFE;
    selection-color: #0D2137;
}
QHeaderView::section {
    background-color: #0D2137;
    color: #FFFFFF;
    padding: 6px;
    border: none;
    border-right: 1px solid #1E3A5F;
    font-weight: 600;
}
QProgressBar {
    border: 1px solid #CBD5E1;
    border-radius: 4px;
    background-color: #E2E8F0;
    text-align: center;
    height: 16px;
    color: #0F172A;
    font-size: 8.5pt;
}
QProgressBar::chunk {
    background-color: #0077B6;
    border-radius: 3px;
}
QStatusBar {
    background-color: #FFFFFF;
    border-top: 1px solid #CBD5E1;
    color: #334155;
}
QFrame#KpiCard {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-left: 4px solid #00A8E8;
    border-radius: 6px;
    padding: 8px;
}
QToolTip {
    background-color: #0D2137;
    color: #FFFFFF;
    border: 1.5px solid #00A8E8;
    border-radius: 5px;
    padding: 6px 10px;
    font-family: "Malgun Gothic", sans-serif;
    font-size: 9pt;
}
QFrame#GuideBanner {
    background-color: #E0F2FE;
    border: 1px solid #7DD3FC;
    border-left: 5px solid #0077B6;
    border-radius: 6px;
}
QLabel#GuideTitle {
    color: #0D2137;
    font-weight: 700;
    font-size: 9.8pt;
    background-color: transparent;
}
QLabel#GuideDesc {
    color: #1E3A5F;
    font-size: 9pt;
    background-color: transparent;
}
QPushButton#NavBtn {
    background-color: #FFFFFF;
    border: 1.5px solid #0077B6;
    color: #0077B6;
    border-radius: 5px;
    padding: 6px 12px;
    font-weight: 700;
}
QPushButton#NavBtn:hover {
    background-color: #0077B6;
    color: #FFFFFF;
}
QFrame#AiPanel {
    background-color: #FFFFFF;
    border-left: 1px solid #CBD5E1;
}
QLabel#AiHeader {
    background-color: #0D2137;
    color: #FFFFFF;
    font-weight: 700;
    padding: 9px 12px;
    font-size: 10pt;
}
"""

DARK_QSS = """
QMainWindow, QWidget {
    background-color: #0F172A;
    color: #E2E8F0;
    font-family: "Malgun Gothic", "Segoe UI", sans-serif;
    font-size: 9.5pt;
}
QToolBar {
    background-color: #1E293B;
    border-bottom: 1px solid #334155;
    padding: 4px 8px;
    spacing: 8px;
}
QToolBar QPushButton {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 5px 10px;
    color: #E2E8F0;
    font-weight: 600;
}
QToolBar QPushButton:hover {
    background-color: #334155;
}
QTabWidget::pane {
    border: 1px solid #334155;
    background-color: #0F172A;
}
QTabBar::tab {
    background-color: #1E293B;
    color: #94A3B8;
    border: 1px solid #334155;
    border-bottom: none;
    padding: 9px 18px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #0F172A;
    color: #FFFFFF;
    border-top: 3px solid #00A8E8;
}
QGroupBox {
    background-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 6px;
    margin-top: 12px;
    padding: 14px 10px 10px 10px;
    font-weight: 800;
    font-size: 10.5pt;
    color: #38BDF8;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
    color: #38BDF8;
    font-weight: 800;
    font-size: 10.5pt;
}
QPushButton {
    background-color: #334155;
    border: 1px solid #475569;
    border-radius: 5px;
    padding: 6px 12px;
    color: #F8FAFC;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #475569;
}
QPushButton#PrimaryBtn {
    background-color: #0284C7;
    color: #FFFFFF;
    border: none;
    padding: 8px 14px;
}
QPushButton#AccentBtn {
    background-color: #0E7490;
    color: #FFFFFF;
    border: none;
    padding: 8px 14px;
}
QPushButton#SuccessBtn {
    background-color: #059669;
    color: #FFFFFF;
    border: none;
    padding: 8px 14px;
}
QRadioButton, QCheckBox {
    background-color: transparent;
    spacing: 6px;
}
QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border: 1.5px solid #475569;
    border-radius: 0px;
    background-color: #FFFFFF;
}
QCheckBox::indicator:hover {
    border-color: #0066FF;
}
QCheckBox::indicator:checked {
    background-color: #0066FF;
    border: 1.5px solid #0066FF;
    border-radius: 0px;
    image: url("__CHECK_SVG__");
}
QRadioButton::indicator {
    width: 14px;
    height: 14px;
    border-radius: 8px;
    border: 1.5px solid #475569;
    background-color: #FFFFFF;
}
QRadioButton::indicator:hover {
    border-color: #0F172A;
}
QRadioButton::indicator:checked {
    border: 2px solid #000000;
    background-color: qradialgradient(
        cx:0.5, cy:0.5, radius:0.5,
        fx:0.5, fy:0.5,
        stop:0 #000000,
        stop:0.55 #000000,
        stop:0.62 #FFFFFF,
        stop:1 #FFFFFF
    );
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
    background-color: #0F172A;
    border: 1px solid #475569;
    border-radius: 4px;
    padding: 4px 6px;
    color: #F8FAFC;
}
QTableWidget {
    background-color: #1E293B;
    alternate-background-color: #0F172A;
    gridline-color: #334155;
    border: 1px solid #334155;
    selection-background-color: #1D4ED8;
    selection-color: #FFFFFF;
}
QHeaderView::section {
    background-color: #0D2137;
    color: #38BDF8;
    padding: 6px;
    border: none;
    border-right: 1px solid #334155;
    font-weight: 600;
}
QProgressBar {
    border: 1px solid #334155;
    border-radius: 4px;
    background-color: #1E293B;
    text-align: center;
    height: 16px;
    color: #F8FAFC;
}
QProgressBar::chunk {
    background-color: #00A8E8;
}
QStatusBar {
    background-color: #1E293B;
    border-top: 1px solid #334155;
    color: #CBD5E1;
}
QFrame#KpiCard {
    background-color: #1E293B;
    border: 1px solid #334155;
    border-left: 4px solid #00A8E8;
    border-radius: 6px;
    padding: 8px;
}
QToolTip {
    background-color: #0D2137;
    color: #FFFFFF;
    border: 1.5px solid #00A8E8;
    border-radius: 5px;
    padding: 6px 10px;
    font-family: "Malgun Gothic", sans-serif;
    font-size: 9pt;
}
QFrame#GuideBanner {
    background-color: #E0F2FE;
    border: 1px solid #7DD3FC;
    border-left: 5px solid #0077B6;
    border-radius: 6px;
}
QLabel#GuideTitle {
    color: #0D2137;
    font-weight: 700;
    font-size: 9.8pt;
    background-color: transparent;
}
QLabel#GuideDesc {
    color: #1E3A5F;
    font-size: 9pt;
    background-color: transparent;
}
QPushButton#NavBtn {
    background-color: #FFFFFF;
    border: 1.5px solid #0077B6;
    color: #0077B6;
    border-radius: 5px;
    padding: 6px 12px;
    font-weight: 700;
}
QPushButton#NavBtn:hover {
    background-color: #0077B6;
    color: #FFFFFF;
}
QFrame#AiPanel {
    background-color: #1E293B;
    border-left: 1px solid #334155;
}
QLabel#AiHeader {
    background-color: #0D2137;
    color: #38BDF8;
    font-weight: 700;
    padding: 9px 12px;
    font-size: 10pt;
}
"""

LIGHT_QSS = LIGHT_QSS.replace("__CHECK_SVG__", _CHECK_SVG)
DARK_QSS = DARK_QSS.replace("__CHECK_SVG__", _CHECK_SVG)
