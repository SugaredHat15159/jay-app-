"""Screen overlays: reference images, a draw-on whiteboard, and reply cards.
Author: sugaredhat.  (overlay-v1)

RefOverlay   a frameless, always-on-top image (clipboard, file or URL) with
             adjustable opacity. Unlocked you can drag / scroll-zoom it;
             locked it is click-through so you can trace under it.
Whiteboard   a full-monitor canvas you draw on. Locked it is click-through,
             so your notes stay on screen while you keep working.
ControlBar   the small floating bar for either one. It stays clickable even
             when its overlay is locked.
Toasts       quiet reply cards: fade out after a while, pin to keep, x to close.

Everything is driven by OverlayController.handle(dict), which the tray,
the global hotkeys and pc/command actions all feed.
"""
import logging
import threading
import time
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QObject, QPoint, QPointF, QPropertyAnimation, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider,
                               QSizeGrip, QVBoxLayout, QWidget)

from . import theme

log = logging.getLogger("jaypc.canvas")

TOOL_FLAGS = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
PEN_COLORS = ["#ff4d4d", "#ffb020", "#3ddc84", "#2f9bff", "#ffffff", "#111111"]
BOARD_BGS = [("clear", "Clear"), ("dim", "Dim"), ("board", "Board"), ("paper", "Paper")]


# ── helpers ──────────────────────────────────────────────────────────────────
def screens():
    return QGuiApplication.screens() or [QGuiApplication.primaryScreen()]


def pick_screen(which=None, current=None):
    """'1'/'2'.. | 'next' | 'primary' | 'cursor' (default) -> QScreen."""
    ss = screens()
    w = str(which or "cursor").strip().lower()
    if w.isdigit() and 1 <= int(w) <= len(ss):
        return ss[int(w) - 1]
    if w == "next" and current in ss:
        return ss[(ss.index(current) + 1) % len(ss)]
    if w == "primary":
        return QGuiApplication.primaryScreen()
    return QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()


def screen_index(scr):
    ss = screens()
    return (ss.index(scr) + 1) if scr in ss else 1


def clipboard_image():
    """Image on the clipboard: a copied picture, or a copied image file."""
    cb = QApplication.clipboard()
    img = cb.image()
    if img is not None and not img.isNull():
        return img
    md = cb.mimeData()
    if md is not None and md.hasUrls():
        for u in md.urls():
            if u.isLocalFile():
                im = QImage(u.toLocalFile())
                if not im.isNull():
                    return im
    return None


def pictures_dir():
    d = Path.home() / "Pictures" / "JAY"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _btn(text, tip, checkable=False, name="BarBtn"):
    b = QPushButton(text)
    b.setObjectName(name)
    b.setToolTip(tip)
    b.setCheckable(checkable)
    b.setFocusPolicy(Qt.NoFocus)
    b.setCursor(Qt.PointingHandCursor)
    return b


def bar_qss():
    t = theme.TOK
    return f"""
#BarFrame {{ background: {t['surface']}; border: 1px solid {t['border2']}; border-radius: 14px; }}
#BarFrame QLabel {{ color: {t['text2']}; font-size: 12px; background: transparent; }}
#Grip {{ color: {t['text3']}; font-size: 16px; padding: 0 2px; }}
QPushButton#BarBtn {{ background: transparent; color: {t['text']}; border: 1px solid transparent;
    border-radius: 8px; padding: 4px 9px; font-size: 13px; font-weight: 600; min-width: 18px; }}
QPushButton#BarBtn:hover {{ background: {t['hover']}; }}
QPushButton#BarBtn:checked {{ background: {t['accent_soft']}; border: 1px solid {t['accent']}; color: {t['accent']}; }}
QPushButton#BarClose {{ background: transparent; color: {t['text2']}; border: none; border-radius: 8px;
    padding: 4px 9px; font-size: 13px; font-weight: 700; }}
QPushButton#BarClose:hover {{ background: {t['danger']}; color: #fff; }}
QPushButton#Swatch {{ border-radius: 9px; min-width: 18px; max-width: 18px; min-height: 18px; max-height: 18px;
    padding: 0; border: 2px solid transparent; }}
QPushButton#Swatch:checked {{ border: 2px solid {t['text']}; }}
QSlider::groove:horizontal {{ height: 4px; background: {t['border2']}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {t['accent']}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {t['accent']}; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
"""


# ── floating control bar ─────────────────────────────────────────────────────
class ControlBar(QWidget):
    """Stays clickable even when the overlay below it is click-through."""

    def __init__(self, owner, whiteboard=False):
        super().__init__(None, TOOL_FLAGS | Qt.WindowDoesNotAcceptFocus)
        self.owner = owner
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._drag = None
        self.collapsed = False
        outer = QHBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        self.frame = QFrame(); self.frame.setObjectName("BarFrame"); outer.addWidget(self.frame)
        row = QHBoxLayout(self.frame); row.setContentsMargins(8, 5, 6, 5); row.setSpacing(4)
        self.row = row

        grip = QLabel("⠿"); grip.setObjectName("Grip"); grip.setToolTip("Drag to move")
        grip.setCursor(Qt.SizeAllCursor); row.addWidget(grip)

        self.extra = QWidget(); er = QHBoxLayout(self.extra); er.setContentsMargins(0, 0, 0, 0); er.setSpacing(4)
        self.op_label = QLabel("100%")
        self.op = QSlider(Qt.Horizontal); self.op.setRange(10, 100); self.op.setFixedWidth(110)
        self.op.setFocusPolicy(Qt.NoFocus); self.op.setToolTip("Opacity")
        self.op.valueChanged.connect(self._opacity)
        er.addWidget(QLabel("◐")); er.addWidget(self.op); er.addWidget(self.op_label)

        if whiteboard:
            er.addSpacing(6)
            self.swatches = []
            for c in PEN_COLORS:
                s = _btn("", f"Pen {c}", checkable=True, name="Swatch")
                s.setStyleSheet(f"QPushButton#Swatch {{ background: {c}; }}")
                s.clicked.connect(lambda _=False, c=c: owner.set_pen(c))
                er.addWidget(s); self.swatches.append((c, s))
            self.size = QSlider(Qt.Horizontal); self.size.setRange(2, 40); self.size.setFixedWidth(70)
            self.size.setFocusPolicy(Qt.NoFocus); self.size.setToolTip("Pen size")
            self.size.valueChanged.connect(owner.set_width)
            er.addWidget(self.size)
            self.eraser = _btn("⌫", "Eraser", checkable=True); self.eraser.toggled.connect(owner.set_eraser)
            self.bg = _btn("Clear", "Background: clear / dim / board / paper"); self.bg.clicked.connect(owner.cycle_bg)
            undo = _btn("↶", "Undo"); undo.clicked.connect(owner.undo)
            wipe = _btn("🗑", "Clear all ink"); wipe.clicked.connect(owner.clear)
            paste = _btn("📋", "Put the clipboard image on the board"); paste.clicked.connect(owner.paste_clipboard)
            save = _btn("💾", "Save as PNG to Pictures\\JAY"); save.clicked.connect(owner.save)
            for b in (self.eraser, self.bg, undo, wipe, paste, save):
                er.addWidget(b)
        else:
            fit = _btn("⤢", "Fit to screen / original size"); fit.clicked.connect(owner.toggle_fit)
            swap = _btn("📋", "Swap in the current clipboard image"); swap.clicked.connect(owner.reload_clipboard)
            er.addWidget(fit); er.addWidget(swap)

        self.mon = _btn("🖵 1", "Move to the next monitor"); self.mon.clicked.connect(owner.next_monitor)
        er.addWidget(self.mon)
        row.addWidget(self.extra)

        self.lock = _btn("🔓", "Lock: clicks go through to what's underneath", checkable=True)
        self.lock.toggled.connect(owner.set_locked)
        self.fold = _btn("–", "Shrink this bar")
        self.fold.clicked.connect(self.toggle_collapsed)
        close = _btn("✕", "Close", name="BarClose"); close.clicked.connect(owner.close_overlay)
        row.addWidget(self.lock); row.addWidget(self.fold); row.addWidget(close)
        self.restyle()

    def restyle(self):
        self.setStyleSheet(bar_qss())
        self.adjustSize()

    def _opacity(self, v):
        self.op_label.setText(f"{v}%")
        self.owner.set_opacity(v / 100.0, from_bar=True)

    def sync(self, opacity, locked, monitor):
        for w, fn in ((self.op, lambda: self.op.setValue(int(round(opacity * 100)))),
                      (self.lock, lambda: self.lock.setChecked(locked))):
            w.blockSignals(True); fn(); w.blockSignals(False)
        self.op_label.setText(f"{int(round(opacity * 100))}%")
        self.lock.setText("🔒" if locked else "🔓")
        self.mon.setText(f"🖵 {monitor}")
        self.mon.setVisible(len(screens()) > 1)
        self.adjustSize()

    def toggle_collapsed(self):
        self.collapsed = not self.collapsed
        self.extra.setVisible(not self.collapsed)
        self.fold.setText("+" if self.collapsed else "–")
        self.adjustSize()
        self.owner.place_bar()

    # drag the bar = drag the overlay
    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is not None:
            p = e.globalPosition().toPoint()
            self.owner.nudge(p - self._drag)
            self._drag = p

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._drag = None


# ── shared overlay behaviour ─────────────────────────────────────────────────
class _OverlayBase(QWidget):
    closed = Signal()

    def __init__(self, whiteboard=False):
        super().__init__(None, TOOL_FLAGS)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.locked = False
        self.opacity = 1.0
        self.screen_ = pick_screen()
        self.bar = ControlBar(self, whiteboard=whiteboard)

    # state
    def set_opacity(self, v, from_bar=False):
        self.opacity = max(0.1, min(1.0, float(v)))
        self.setWindowOpacity(self.opacity)
        if not from_bar:
            self.sync_bar()

    def set_locked(self, on):
        on = bool(on)
        was_visible = self.isVisible()
        self.locked = on
        self.setWindowFlag(Qt.WindowTransparentForInput, on)
        if was_visible:
            self.show()                      # flag changes re-create the native window
            self.setWindowOpacity(self.opacity)
            self.bar.raise_()
        self.sync_bar()
        self.update()

    def sync_bar(self):
        self.bar.sync(self.opacity, self.locked, screen_index(self.screen_))

    def place_bar(self):
        g = self.geometry()
        sg = self.screen_.availableGeometry()
        bw, bh = self.bar.sizeHint().width(), self.bar.sizeHint().height()
        self.bar.resize(bw, bh)
        x = g.center().x() - bw // 2
        y = g.top() - bh - 8
        if y < sg.top() + 4:                  # no room above: tuck it just inside the top edge
            y = max(sg.top() + 4, g.top() + 8)
        x = max(sg.left() + 4, min(x, sg.right() - bw - 4))
        self.bar.move(x, y)

    def nudge(self, delta: QPoint):
        self.move(self.pos() + delta)
        self.place_bar()

    def present(self):
        self.setWindowOpacity(self.opacity)
        self.show(); self.raise_()
        self.sync_bar(); self.place_bar()
        self.bar.show(); self.bar.raise_()

    def close_overlay(self):
        self.bar.hide()
        self.hide()
        self.closed.emit()

    def moveEvent(self, e):  # noqa: N802
        super().moveEvent(e)
        if self.bar.isVisible():
            self.place_bar()

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        if self.bar.isVisible():
            self.place_bar()


# ── reference image ──────────────────────────────────────────────────────────
class RefOverlay(_OverlayBase):
    MIN_SIDE = 60

    def __init__(self):
        super().__init__(whiteboard=False)
        self.image = QImage()
        self._pix = QPixmap()
        self._drag = None
        self.grip = QSizeGrip(self); self.grip.resize(18, 18)

    def set_image(self, img: QImage, screen=None, fit=True):
        self.image = img
        self._pix = QPixmap.fromImage(img)
        if screen is not None:
            self.screen_ = screen
        if fit:
            self.fit()
        self.update()

    def fit(self, frac=0.6):
        sg = self.screen_.availableGeometry()
        iw, ih = max(1, self.image.width()), max(1, self.image.height())
        s = min(sg.width() * frac / iw, sg.height() * frac / ih, 1.0 if frac < 1 else 99)
        w, h = max(self.MIN_SIDE, int(iw * s)), max(self.MIN_SIDE, int(ih * s))
        self.setGeometry(sg.center().x() - w // 2, sg.center().y() - h // 2, w, h)

    def toggle_fit(self):
        sg = self.screen_.availableGeometry()
        iw, ih = max(1, self.image.width()), max(1, self.image.height())
        full = min(sg.width() / iw, sg.height() / ih)
        if abs(self.width() - int(iw * full)) < 4:       # already full: go back to 1:1 (capped to screen)
            s = min(1.0, full)
        else:
            s = full
        w, h = int(iw * s), int(ih * s)
        self.setGeometry(sg.center().x() - w // 2, sg.center().y() - h // 2, w, h)

    def reload_clipboard(self):
        img = clipboard_image()
        if img is not None:
            c = self.geometry().center()
            self.set_image(img, fit=True)
            g = self.geometry(); g.moveCenter(c); self.setGeometry(g)

    def next_monitor(self):
        self.screen_ = pick_screen("next", self.screen_)
        self.fit(); self.sync_bar(); self.place_bar()

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = self.rect()
        if not self._pix.isNull():
            p.drawPixmap(r, self._pix)
        if not self.locked:                          # outline = "I'm grabbable"
            pen = QPen(QColor(theme.TOK["accent"])); pen.setWidth(2); pen.setStyle(Qt.DashLine)
            p.setPen(pen); p.setBrush(Qt.NoBrush)
            p.drawRect(r.adjusted(1, 1, -1, -1))
        p.end()

    def resizeEvent(self, e):  # noqa: N802
        self.grip.move(self.width() - self.grip.width(), self.height() - self.grip.height())
        self.grip.setVisible(not self.locked)
        super().resizeEvent(e)

    def set_locked(self, on):
        super().set_locked(on)
        self.grip.setVisible(not on)

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is not None:
            p = e.globalPosition().toPoint()
            self.nudge(p - self._drag)
            self._drag = p

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._drag = None

    def mouseDoubleClickEvent(self, e):  # noqa: N802
        self.toggle_fit()

    def wheelEvent(self, e):  # noqa: N802
        steps = e.angleDelta().y() / 120.0
        if e.modifiers() & Qt.ControlModifier:          # ctrl+wheel = opacity
            self.set_opacity(self.opacity + 0.05 * steps)
            return
        f = 1.1 ** steps
        c = self.geometry().center()
        w = max(self.MIN_SIDE, int(self.width() * f))
        h = max(self.MIN_SIDE, int(w * self.image.height() / max(1, self.image.width())))
        g = QRect(0, 0, w, h); g.moveCenter(c)
        self.setGeometry(g)


# ── whiteboard ───────────────────────────────────────────────────────────────
class Whiteboard(_OverlayBase):
    def __init__(self):
        super().__init__(whiteboard=True)
        self.pen_color = PEN_COLORS[0]
        self.pen_width = 5
        self.erasing = False
        self.bg_mode = "clear"
        self.strokes = []          # (path, color, width, erase)
        self._cur = None
        self._ink = QPixmap()
        self.backdrop = None       # QPixmap placed centred
        self.setCursor(Qt.CrossCursor)

    def open_on(self, screen=None):
        if screen is not None:
            self.screen_ = screen
        self.setGeometry(self.screen_.geometry())
        self._rebuild_ink()
        self.bar.size.blockSignals(True); self.bar.size.setValue(self.pen_width); self.bar.size.blockSignals(False)
        self._sync_tools()

    # tools
    def set_pen(self, c):
        self.pen_color = c
        self.erasing = False
        self.bar.eraser.blockSignals(True); self.bar.eraser.setChecked(False); self.bar.eraser.blockSignals(False)
        self._sync_tools()

    def set_width(self, w):
        self.pen_width = int(w)

    def set_eraser(self, on):
        self.erasing = bool(on)
        self._sync_tools()

    def _sync_tools(self):
        for c, s in self.bar.swatches:
            s.blockSignals(True); s.setChecked(c == self.pen_color and not self.erasing); s.blockSignals(False)
        self.bar.bg.setText(dict(BOARD_BGS)[self.bg_mode])

    def cycle_bg(self):
        keys = [k for k, _ in BOARD_BGS]
        self.set_bg(keys[(keys.index(self.bg_mode) + 1) % len(keys)])

    def set_bg(self, mode):
        if mode in dict(BOARD_BGS):
            self.bg_mode = mode
            self._sync_tools(); self.update()

    def undo(self):
        if self.strokes:
            self.strokes.pop(); self._rebuild_ink(); self.update()

    def clear(self):
        self.strokes.clear(); self.backdrop = None; self._rebuild_ink(); self.update()

    def paste_clipboard(self):
        img = clipboard_image()
        if img is not None:
            self.set_backdrop(img)

    def set_backdrop(self, img: QImage):
        r = self.rect()
        pm = QPixmap.fromImage(img)
        if pm.width() > r.width() * 0.8 or pm.height() > r.height() * 0.8:
            pm = pm.scaled(int(r.width() * 0.8), int(r.height() * 0.8), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.backdrop = pm
        self.update()

    def next_monitor(self):
        self.screen_ = pick_screen("next", self.screen_)
        self.setGeometry(self.screen_.geometry())
        self._rebuild_ink(); self.sync_bar(); self.place_bar()

    def save(self):
        out = self.grab()
        path = pictures_dir() / time.strftime("whiteboard-%Y%m%d-%H%M%S.png")
        ok = out.save(str(path), "PNG")
        log.info("whiteboard saved to %s (%s)", path, ok)
        return str(path) if ok else ""

    # ink layer
    def _rebuild_ink(self):
        dpr = self.devicePixelRatioF() or 1.0
        self._ink = QPixmap(max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr)))
        self._ink.setDevicePixelRatio(dpr)
        self._ink.fill(Qt.transparent)
        for s in self.strokes:
            self._draw_stroke(s)

    def _draw_stroke(self, s, upto_last=False):
        path, color, width, erase = s
        p = QPainter(self._ink)
        p.setRenderHint(QPainter.Antialiasing)
        if erase:
            p.setCompositionMode(QPainter.CompositionMode_Clear)
            pen = QPen(Qt.transparent, width * 3)
        else:
            pen = QPen(QColor(color), width)
        pen.setCapStyle(Qt.RoundCap); pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen); p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.end()

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self._rebuild_ink()

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            path = QPainterPath(e.position()); path.lineTo(e.position() + QPointF(0.01, 0.01))
            self._cur = (path, self.pen_color, self.pen_width, self.erasing)
            self._draw_stroke(self._cur); self.update()
        elif e.button() == Qt.RightButton:
            self.undo()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._cur is not None:
            path = self._cur[0]
            last = path.currentPosition()
            seg = QPainterPath(last); seg.lineTo(e.position())
            path.lineTo(e.position())
            self._draw_stroke((seg,) + self._cur[1:])
            self.update()

    def mouseReleaseEvent(self, e):  # noqa: N802
        if self._cur is not None:
            self.strokes.append(self._cur)
            self._cur = None

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        bg = {"clear": QColor(0, 0, 0, 1),            # alpha 1: still catches the pen
              "dim": QColor(0, 0, 0, 110),
              "board": QColor(22, 24, 22, 238),
              "paper": QColor(250, 248, 240, 245)}[self.bg_mode]
        p.fillRect(self.rect(), bg)
        if self.backdrop is not None:
            r = self.backdrop.rect(); r.moveCenter(self.rect().center())
            p.drawPixmap(r, self.backdrop)
        p.drawPixmap(0, 0, self._ink)
        if not self.locked:
            pen = QPen(QColor(theme.TOK["accent"])); pen.setWidth(3)
            p.setPen(pen); p.setBrush(Qt.NoBrush)
            p.drawRect(self.rect().adjusted(1, 1, -2, -2))
        p.end()

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() == Qt.Key_Z and e.modifiers() & Qt.ControlModifier:
            self.undo()
        elif e.key() == Qt.Key_Escape:
            self.set_locked(True)


# ── reply cards ──────────────────────────────────────────────────────────────
class _TimeLine(QWidget):
    """Thin countdown line at the bottom of a card."""

    def __init__(self, color):
        super().__init__()
        self.color, self.frac = QColor(color), 1.0
        self.setFixedHeight(3)

    def set_frac(self, f):
        self.frac = max(0.0, min(1.0, f)); self.update()

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen); p.setBrush(self.color)
        p.drawRoundedRect(QRectF(0, 0, self.width() * self.frac, 3), 1.5, 1.5)
        p.end()


class Toast(QWidget):
    done = Signal(object)

    def __init__(self, title, text, color, seconds, image=None):
        super().__init__(None, TOOL_FLAGS | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.total = max(3.0, float(seconds))
        self.left = self.total
        self.pinned = False
        self.hovered = False
        self.color = color
        t = theme.TOK
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame(); card.setObjectName("ToastCard"); outer.addWidget(card)
        v = QVBoxLayout(card); v.setContentsMargins(14, 10, 10, 12); v.setSpacing(4)
        head = QHBoxLayout(); head.setSpacing(4)
        dot = QLabel("●"); dot.setStyleSheet(f"color:{color}; font-size:11px;")
        name = QLabel(title); name.setObjectName("ToastTitle")
        self.pin = _btn("📌", "Keep this on screen", checkable=True)
        self.pin.toggled.connect(self._pin)
        x = _btn("✕", "Dismiss", name="BarClose"); x.clicked.connect(self.dismiss)
        head.addWidget(dot); head.addWidget(name); head.addStretch(1); head.addWidget(self.pin); head.addWidget(x)
        v.addLayout(head)
        body = QLabel(text); body.setObjectName("ToastText"); body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(body)
        if image is not None and not image.isNull():               # print3d-v1: e.g. the STL preview
            pic = QLabel(); pic.setAlignment(Qt.AlignCenter)
            pic.setPixmap(QPixmap.fromImage(image).scaled(200, 200, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            v.addWidget(pic)
        self.line = _TimeLine(color); v.addSpacing(4); v.addWidget(self.line)
        self.setStyleSheet(bar_qss() + f"""
#ToastCard {{ background: {t['surface']}; border: 1px solid {t['border2']};
    border-left: 4px solid {color}; border-radius: 14px; }}
#ToastTitle {{ color: {t['text2']}; font-size: 12px; font-weight: 700; }}
#ToastText {{ color: {t['text']}; font-size: 14px; }}""")
        self.setFixedWidth(380)
        self.adjustSize()
        self.tick = QTimer(self); self.tick.setInterval(100); self.tick.timeout.connect(self._tick)
        self.fade = None

    def start(self):
        self.setWindowOpacity(0.0)
        self.show()
        a = QPropertyAnimation(self, b"windowOpacity", self); a.setDuration(180)
        a.setStartValue(0.0); a.setEndValue(1.0); a.start()
        self._in = a
        self.tick.start()

    def _pin(self, on):
        self.pinned = on
        if not on:
            self.left = max(self.left, 4.0)
        self.line.setVisible(not on)

    def _tick(self):
        if self.pinned or self.hovered:
            return
        self.left -= 0.1
        self.line.set_frac(self.left / self.total)
        if self.left <= 0:
            self.dismiss()

    def dismiss(self):
        if self.fade is not None:
            return
        self.tick.stop()
        self.fade = QPropertyAnimation(self, b"windowOpacity", self); self.fade.setDuration(260)
        self.fade.setStartValue(self.windowOpacity()); self.fade.setEndValue(0.0)
        self.fade.setEasingCurve(QEasingCurve.InQuad)
        self.fade.finished.connect(self._gone)
        self.fade.start()

    def _gone(self):
        self.hide()
        self.done.emit(self)
        self.deleteLater()

    def enterEvent(self, e):  # noqa: N802
        self.hovered = True

    def leaveEvent(self, e):  # noqa: N802
        self.hovered = False


CARD_POSITIONS = [("Top right", "top-right"), ("Top centre", "top-center"), ("Top left", "top-left"),
                  ("Bottom right", "bottom-right"), ("Bottom centre", "bottom-center"), ("Bottom left", "bottom-left")]
CARD_SECONDS = [("Depends on length", "auto"), ("5 seconds", "5"), ("10 seconds", "10"), ("20 seconds", "20"),
                ("30 seconds", "30"), ("1 minute", "60")]


class ToastManager(QObject):
    MAX = 4

    def __init__(self, cfg, orb_rect=None):
        super().__init__()
        self.cfg = cfg
        self.items = []
        self.orb_rect = orb_rect or (lambda: None)    # visible side-orb geometry, to keep clear of it
        self._override = None                         # settings preview: {"pos", "monitor", "seconds"}

    @staticmethod
    def seconds_for(text):
        return min(30.0, max(6.0, 3.0 + 0.35 * len((text or "").split())))

    def show(self, title, text, color=None, seconds=None, pinned=False, image=None):
        text = (text or "").strip()
        if not text:
            return None
        color = color or theme.TOK["accent"]
        if not seconds:
            pref = str(self._opt("seconds", "card_seconds", "auto")).lower()
            seconds = float(pref) if pref.replace(".", "", 1).isdigit() else self.seconds_for(text)
        t = Toast(title or "JAY", text, color, seconds, image)
        t.done.connect(self._remove)
        self.items.append(t)
        while len([i for i in self.items if not i.pinned]) > self.MAX:
            old = next(i for i in self.items if not i.pinned)
            old.dismiss()
            self.items.remove(old)
        t.start()
        if pinned:
            t.pin.setChecked(True)
        self.layout()
        return t

    def _opt(self, key, cfg_key, default):
        if self._override and self._override.get(key) is not None:
            return self._override[key]
        return self.cfg.get("agent", cfg_key, default) or default

    def preview(self, pos, monitor, seconds, color=None):
        """Settings 'Test' button: show one card with unsaved choices."""
        self._override = {"pos": pos, "monitor": monitor, "seconds": seconds}
        t = self.show("Test card", "Replies from Jay and Nova will appear here. Pin to keep, x to close.",
                      color)
        self.layout()
        if t is not None:
            t.done.connect(lambda *_: setattr(self, "_override", None))
        return t

    def _remove(self, t):
        if t in self.items:
            self.items.remove(t)
        self.layout()

    def layout(self):
        scr = pick_screen(self._opt("monitor", "card_monitor", "cursor"))
        g = scr.availableGeometry()
        pos = str(self._opt("pos", "card_pos", "top-right")).lower()
        m, gap = 16, 10
        top = pos.startswith("top")
        w = self.items[0].width() if self.items else 380
        if pos.endswith("right"):
            x = g.right() - w - m
        elif pos.endswith("center") or pos.endswith("centre"):
            x = g.center().x() - w // 2
        else:
            x = g.left() + m
        # keep clear of the side orb if it is up in the same spot
        orb = self.orb_rect()
        if orb is not None and g.intersects(orb):
            col = QRect(x, g.top(), w, g.height())
            if col.intersects(orb):
                x = orb.left() - w - gap if orb.center().x() > g.center().x() else orb.right() + gap
        y = g.top() + m if top else g.bottom() - m
        for t in reversed(self.items):               # newest nearest the edge
            h = t.sizeHint().height(); t.resize(t.width(), h)
            if top:
                t.move(x, y); y += h + gap
            else:
                y -= h; t.move(x, y); y -= gap

    def clear(self):
        for t in list(self.items):
            t.dismiss()
        self.items.clear()


# ── controller ───────────────────────────────────────────────────────────────
class OverlayController(QObject):
    """One reference image + one whiteboard + reply cards, driven by dict actions."""
    _url_ready = Signal(object, dict)
    status = Signal(str)

    ACTIONS = {"overlay_clipboard", "overlay_image", "overlay_file", "whiteboard", "overlay_opacity",
               "overlay_lock", "overlay_close", "show_text", "overlay_toggle"}

    def __init__(self, cfg, orb_rect=None):
        super().__init__()
        self.cfg = cfg
        self.ref = None
        self.board = None
        self.toasts = ToastManager(cfg, orb_rect)
        self._url_ready.connect(self._on_url)

    # pieces
    def _ref(self):
        if self.ref is None:
            self.ref = RefOverlay()
        return self.ref

    def _board(self):
        if self.board is None:
            self.board = Whiteboard()
        return self.board

    def _apply_common(self, ov, a):
        if a.get("opacity") is not None:
            v = float(a["opacity"])
            ov.set_opacity(v / 100.0 if v > 1 else v)
        if a.get("locked") is not None:
            ov.set_locked(_truthy(a["locked"]))

    def restyle(self):
        for ov in (self.ref, self.board):
            if ov is not None:
                ov.bar.restyle(); ov.update()

    def any_open(self):
        return any(ov is not None and ov.isVisible() for ov in (self.ref, self.board))

    # actions
    def handle(self, a: dict) -> str:
        act = (a.get("action") or "").strip().lower()
        try:
            if act == "overlay_clipboard":
                img = clipboard_image()
                if img is None:
                    self.toasts.show("Overlay", "There's no image on the clipboard. Copy one first "
                                     "(right-click → Copy image, or Win+Shift+S).")
                    return "no image on clipboard"
                return self._show_ref(img, a)
            if act in ("overlay_image", "overlay_file"):
                if a.get("image"):                       # metrics-v1: an image sent in the message (charts)
                    import base64
                    img = QImage.fromData(base64.b64decode(a["image"]))
                    if img.isNull():
                        return "error: bad image"
                    return self._show_ref(img, a)
                src = (a.get("path") or a.get("url") or "").strip()
                if not src:
                    path, _ = QFileDialog.getOpenFileName(None, "Pick an image for the overlay",
                                                          str(Path.home() / "Pictures"),
                                                          "Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp)")
                    if not path:
                        return "cancelled"
                    src = path
                if src.lower().startswith(("http://", "https://")):
                    threading.Thread(target=self._fetch, args=(src, a), daemon=True).start()
                    return "loading image"
                img = QImage(src)
                if img.isNull():
                    return f"couldn't open {src}"
                return self._show_ref(img, a)
            if act == "whiteboard":
                b = self._board()
                if b.isVisible() and not a.get("monitor"):
                    b.raise_(); b.bar.raise_()
                else:
                    b.open_on(pick_screen(a.get("monitor")))
                if a.get("background"):
                    b.set_bg(str(a["background"]).lower())
                if a.get("clipboard"):
                    b.paste_clipboard()
                b.set_locked(False)
                self._apply_common(b, a)
                b.present()
                return "whiteboard open"
            if act == "overlay_toggle":
                which = (a.get("which") or "image").lower()
                ov = self.board if which == "whiteboard" else self.ref
                if ov is not None and ov.isVisible():
                    ov.close_overlay(); return f"{which} closed"
                return self.handle({**a, "action": "whiteboard" if which == "whiteboard" else "overlay_clipboard"})
            if act == "overlay_opacity":
                ovs = self._targets(a)
                v = float(a.get("value", a.get("opacity", 50)))
                for ov in ovs:
                    ov.set_opacity(v / 100.0 if v > 1 else v)
                return f"opacity {v}" if ovs else "no overlay open"
            if act == "overlay_lock":
                ovs = self._targets(a)
                for ov in ovs:
                    want = (not ov.locked) if a.get("locked") in (None, "toggle") else _truthy(a["locked"])
                    ov.set_locked(want)
                return "locked toggled" if ovs else "no overlay open"
            if act == "overlay_close":
                which = (a.get("which") or "all").lower()
                for ov in self._targets({"which": which}):
                    ov.close_overlay()
                if which in ("cards", "text", "notes", "everything"):
                    self.toasts.clear()
                return f"closed {which}"
            if act == "show_text":
                self.toasts.show(a.get("title") or "JAY", a.get("text") or "", a.get("color"),
                                 a.get("seconds"), _truthy(a.get("pin", False)))
                return "shown"
        except Exception as exc:
            log.exception("overlay action %s failed", act)
            return f"error: {exc}"
        return f"error: unknown overlay action '{act}'"

    def _targets(self, a):
        which = (a.get("which") or "all").lower()
        out = []
        if which in ("all", "image", "overlay") and self.ref is not None and self.ref.isVisible():
            out.append(self.ref)
        if which in ("all", "whiteboard", "board") and self.board is not None and self.board.isVisible():
            out.append(self.board)
        return out

    def _show_ref(self, img, a):
        r = self._ref()
        r.set_image(img, screen=pick_screen(a.get("monitor")), fit=True)
        r.set_locked(False)
        r.set_opacity(1.0)
        self._apply_common(r, a)
        r.present()
        return f"overlay {img.width()}x{img.height()}"

    def _fetch(self, url, a):
        try:
            import requests
            data = requests.get(url, timeout=15).content
            img = QImage.fromData(data)
        except Exception as exc:
            log.warning("overlay fetch failed: %s", exc)
            img = QImage()
        self._url_ready.emit(img, a)

    def _on_url(self, img, a):
        if img.isNull():
            self.toasts.show("Overlay", "Couldn't load that image link.")
            return
        self._show_ref(img, a)

    def shutdown(self):
        for ov in (self.ref, self.board):
            if ov is not None:
                ov.bar.close(); ov.close()
        self.toasts.clear()


def _truthy(v):
    return str(v).strip().lower() in ("1", "true", "yes", "on", "locked")
