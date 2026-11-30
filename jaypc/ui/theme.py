"""Colours, stylesheet and icons. Tokens match the JAY website. Author: sugaredhat."""
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

THEMES = {
    "dark": dict(bg="#14110d", bg2="#1a1610", surface="#221c15", surface2="#2a2319", hover="#2f2820",
                 border="rgba(240,210,170,0.10)", border2="rgba(240,210,170,0.20)",
                 text="#f2ebdc", text2="#b3a892", text3="#7c715d",
                 accent="#e8a04c", accent2="#e07a3c", accent_soft="rgba(232,160,76,0.14)",
                 success="#8fb96b", danger="#e07a5f", orb_bg="#030305"),
    "light": dict(bg="#f3ede0", bg2="#efe8d8", surface="#fffdf7", surface2="#f6f0e3", hover="#efe8d8",
                  border="rgba(60,45,25,0.12)", border2="rgba(60,45,25,0.22)",
                  text="#2a2114", text2="#6b5d48", text3="#9a8c74",
                  accent="#cf7a28", accent2="#b85f24", accent_soft="rgba(207,122,40,0.12)",
                  success="#5e8c3e", danger="#c75a3f", orb_bg="#030305"),
}
ON_ACCENT = "#1c130a"
TOK = dict(THEMES["dark"])
PERSONA_COLORS = {"jay": "#ff7a1a", "nova": "#2f6bff"}


def build_qss(theme: str) -> str:
    t = THEMES.get(theme, THEMES["dark"])
    TOK.clear(); TOK.update(t)
    grad = f"qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {t['accent']},stop:1 {t['accent2']})"
    return f"""
* {{ font-family: 'Segoe UI', 'Hanken Grotesk', system-ui, sans-serif; font-size: 14px; }}
QMainWindow, QWidget#Root, QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget {{ background: {t['bg']}; color: {t['text']}; }}
QWidget {{ color: {t['text']}; }}
QLabel {{ background: transparent; }}
#Sidebar {{ background: {t['bg2']}; border-right: 1px solid {t['border']}; }}
#Sidebar QListWidget {{ background: transparent; border: none; outline: none; }}
#Sidebar QListWidget::item {{ padding: 10px 14px; border-radius: 10px; margin: 2px 10px; color: {t['text2']}; }}
#Sidebar QListWidget::item:selected {{ background: {t['accent_soft']}; color: {t['accent']}; font-weight: 600; }}
#Sidebar QListWidget::item:hover:!selected {{ background: {t['hover']}; color: {t['text']}; }}
#Brand {{ font-size: 18px; font-weight: 800; }}
#BrandSub {{ color: {t['text3']}; font-size: 11px; }}
#Pill {{ color: {t['text2']}; font-size: 12px; }}
#PageTitle {{ font-size: 24px; font-weight: 700; }}
#Greeting {{ font-size: 28px; font-weight: 700; }}
#Muted {{ color: {t['text2']}; }}
#Faint {{ color: {t['text3']}; font-size: 12px; }}
#CardTitle {{ color: {t['text3']}; font-size: 11px; font-weight: 700; letter-spacing: 1px; }}
#Card {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 16px; }}
#OrbCard {{ background: {t['orb_bg']}; border: 1px solid {t['border']}; border-radius: 18px; }}
#OrbStatus {{ color: #e9e2d4; font-size: 15px; font-weight: 600; }}
#OrbHint {{ color: #9c9282; font-size: 12px; }}
QPushButton {{ background: {grad}; color: {ON_ACCENT}; border: none; border-radius: 10px; padding: 9px 16px; font-weight: 700; }}
QPushButton:hover {{ background: {t['accent']}; }}
QPushButton:disabled {{ background: {t['surface2']}; color: {t['text3']}; }}
QPushButton#Ghost {{ background: transparent; color: {t['text']}; border: 1px solid {t['border2']}; font-weight: 600; }}
QPushButton#Ghost:hover {{ background: {t['hover']}; }}
QPushButton#Seg {{ background: {t['surface2']}; color: {t['text2']}; border: 1px solid {t['border']}; border-radius: 9px; padding: 7px 14px; font-weight: 600; }}
QPushButton#Seg:checked {{ background: {t['accent_soft']}; color: {t['text']}; border: 1px solid {t['accent']}; }}
QPushButton#Seg:hover:!checked {{ background: {t['hover']}; }}
QPushButton#Talk {{ border-radius: 30px; min-width: 60px; max-width: 60px; min-height: 60px; max-height: 60px; padding: 0; font-size: 22px; }}
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTableWidget {{ background: {t['surface2']}; color: {t['text']}; border: 1px solid {t['border']}; border-radius: 9px; padding: 7px 10px; selection-background-color: {t['accent_soft']}; }}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{ border: 1px solid {t['accent']}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border2']}; selection-background-color: {t['accent_soft']}; outline: none; }}
QTableWidget {{ gridline-color: {t['border']}; padding: 0; }}
QHeaderView::section {{ background: {t['surface']}; color: {t['text3']}; border: none; border-bottom: 1px solid {t['border']}; padding: 8px; font-weight: 700; }}
QListWidget#Convo {{ background: transparent; border: none; outline: none; }}
QListWidget#Convo::item {{ border: none; padding: 0; }}
QSlider::groove:horizontal {{ height: 4px; background: {t['surface2']}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {t['accent']}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {t['text']}; width: 14px; height: 14px; margin: -6px 0; border-radius: 7px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {t['border2']}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QToolTip {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border2']}; padding: 6px; }}
QMenu {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border2']}; padding: 6px; }}
QMenu::item {{ padding: 7px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {t['accent_soft']}; }}
"""


def dot_icon(color_hex: str, size=16) -> QIcon:
    pm = QPixmap(size, size); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(color_hex)); p.setPen(Qt.NoPen)
    p.drawEllipse(size * 0.2, size * 0.2, size * 0.6, size * 0.6); p.end()
    return QIcon(pm)


def persona_logo(size: int = 64, listening: bool = False) -> QPixmap:
    """Dual-persona mark: orange J / blue N. A green dot when the mic is listening."""
    pm = QPixmap(size, size); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing); p.setPen(Qt.NoPen)
    r = size * 0.22
    p.setBrush(QColor(PERSONA_COLORS["jay"])); p.drawRoundedRect(0, 0, size, size, r, r)
    p.setClipRect(size // 2, 0, size - size // 2, size)
    p.setBrush(QColor(PERSONA_COLORS["nova"])); p.drawRoundedRect(0, 0, size, size, r, r)
    p.setClipping(False)
    f = QFont("Segoe UI", max(6, int(size * 0.36))); f.setBold(True); p.setFont(f)
    p.setPen(QColor("#ffffff"))
    p.drawText(QRectF(0, 0, size / 2, size), Qt.AlignCenter, "J")
    p.drawText(QRectF(size / 2, 0, size / 2, size), Qt.AlignCenter, "N")
    if listening:
        d = size * 0.34
        p.setBrush(QColor("#111111")); p.drawEllipse(QRectF(size - d - 1, size - d - 1, d + 2, d + 2))
        p.setBrush(QColor("#5fd35f")); p.drawEllipse(QRectF(size - d, size - d, d, d))
    p.end()
    return pm


def persona_icon(size=64, listening=False) -> QIcon:
    return QIcon(persona_logo(size, listening))
