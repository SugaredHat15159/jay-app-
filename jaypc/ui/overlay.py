"""Side-of-screen orb box shown while Jay/Nova speak. Author: sugaredhat.

Frameless, always on top, never takes focus, and clicks pass straight through
to whatever is underneath.
"""
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QVBoxLayout, QWidget

from .widgets import OrbView

ORB_MODES = [("This PC's requests", "pc"), ("Any time they talk", "all"), ("Off", "off")]
ORB_POSITIONS = [("Right side", "right"), ("Bottom right", "bottom-right"),
                 ("Top right", "top-right"), ("Left side", "left")]


class OrbOverlay(QWidget):
    SIZE = 210
    OURS_S = 60

    def __init__(self, cfg, link, app_in_front):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.cfg, self.link, self.app_in_front = cfg, link, app_in_front
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.resize(self.SIZE, self.SIZE)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        self.orb = None
        self._lay = lay
        self.active = False
        self.hide_timer = QTimer(self); self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self._hide)

    def _ensure(self):
        if self.orb is None:
            self.orb = OrbView(mode="dock", parent=self)
            self._lay.addWidget(self.orb)

    def set_persona(self, color, name):
        self._ensure()
        self.orb.set_persona(color, name)

    def _place(self):
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        g = scr.availableGeometry()
        m, w, h = 14, self.width(), self.height()
        pos = (self.cfg.get("agent", "orb_pos", "right") or "right").lower()
        if pos == "left":
            self.move(g.left() + m, g.center().y() - h // 2)
        elif pos == "bottom-right":
            self.move(g.right() - w - m, g.bottom() - h - m)
        elif pos == "top-right":
            self.move(g.right() - w - m, g.top() + m)
        else:
            self.move(g.right() - w - m, g.center().y() - h // 2)

    def _hide(self):
        self.active = False
        self.hide()

    # ── wake acknowledgement (wake-ack-v1) ──
    def begin(self):
        """Pop up as soon as JAY starts listening to you (wake word, mic button, hotkey)."""
        mode = (self.cfg.get("agent", "orb_mode", "pc") or "pc").lower()
        if mode == "off" or self.app_in_front():
            return
        self._ensure()
        if not self.active:
            self.active = True
            self._place()
            self.show()
        self.hide_timer.start(20000)     # safety net if nothing else happens

    def feed_local(self, p: dict):
        """Frames generated on this PC (your voice while listening, thinking pulse)."""
        if self.active and self.orb is not None:
            self.orb.feed(p)

    def end_soon(self, ms=900):
        if self.active:
            if self.orb is not None:
                self.orb.feed({"speaking": False, "level": 0})
            self.hide_timer.start(ms)

    def handle(self, p: dict):
        mode = (self.cfg.get("agent", "orb_mode", "pc") or "pc").lower()
        if mode == "off":
            if self.isVisible():
                self._hide()
            return
        speaking = bool(p.get("speaking"))
        if speaking and not self.active:
            ours = time.time() - self.link.last_request < self.OURS_S
            if (mode == "pc" and not ours) or self.app_in_front():
                return
            self.active = True
            self._ensure()
            self._place()
            self.show()
        if not self.active:
            return
        if speaking:
            self.hide_timer.stop()
        else:
            self.hide_timer.start(1500)
        self.orb.feed(p)
