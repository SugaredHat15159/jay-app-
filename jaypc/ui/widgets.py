"""Small reusable widgets: cards, toggle switch, segmented control, level meter,
and the orb view. Author: sugaredhat."""
import json

from PySide6.QtCore import Qt, Signal, QRectF, QUrl, QUrlQuery, Property, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from ..config import resource_dir
from . import theme

try:
    from PySide6.QtWebEngineWidgets import QWebEngineView
    HAVE_WEBENGINE = True
except Exception:  # pragma: no cover
    QWebEngineView = None
    HAVE_WEBENGINE = False


def card(title=None, object_name="Card"):
    """A rounded card frame with an optional small caps title; returns (frame, body_layout)."""
    f = QFrame(); f.setObjectName(object_name)
    lay = QVBoxLayout(f); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(10)
    if title:
        t = QLabel(title.upper()); t.setObjectName("CardTitle"); lay.addWidget(t)
    return f, lay


def label(text, name=None, wrap=False):
    l = QLabel(text)
    if name:
        l.setObjectName(name)
    l.setWordWrap(wrap)
    return l


class Toggle(QAbstractButton):
    """iOS-style switch."""

    def __init__(self, checked=False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(46, 26)
        self._pos = 1.0 if checked else 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._animate)

    def _get(self):
        return self._pos

    def _set(self, v):
        self._pos = v
        self.update()

    knob = Property(float, _get, _set)

    def _animate(self, on):
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def setChecked(self, on):  # noqa: N802 - Qt API
        super().setChecked(on)
        self._pos = 1.0 if on else 0.0
        self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        on = QColor(theme.TOK["accent"]); off = QColor(theme.TOK["surface2"])
        track = QColor(off.red() + (on.red() - off.red()) * self._pos,
                       off.green() + (on.green() - off.green()) * self._pos,
                       off.blue() + (on.blue() - off.blue()) * self._pos)
        p.setPen(Qt.NoPen); p.setBrush(track)
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 13, 13)
        p.setBrush(QColor("#ffffff"))
        x = 3 + (self.width() - 26) * self._pos
        p.drawEllipse(QRectF(x, 3, 20, 20))
        p.end()


class Segmented(QWidget):
    """Row of exclusive buttons; emits the selected value."""
    changed = Signal(str)

    def __init__(self, options, value=None, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(6)
        self.group = QButtonGroup(self); self.group.setExclusive(True)
        self.buttons = {}
        for text, val in options:
            b = QPushButton(text); b.setObjectName("Seg"); b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, v=val: self.changed.emit(v))
            self.group.addButton(b); lay.addWidget(b); self.buttons[val] = b
        lay.addStretch(1)
        self.set_value(value)

    def set_value(self, v):
        b = self.buttons.get(v)
        if b:
            b.setChecked(True)

    def value(self):
        for v, b in self.buttons.items():
            if b.isChecked():
                return v
        return None


class LevelMeter(QWidget):
    """Thin live mic level bar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(6)
        self.v = 0.0
        self.color = QColor(theme.TOK["accent"])

    def set_level(self, v):
        self.v = max(0.0, min(1.0, v)) if v > self.v else self.v * 0.7 + v * 0.3
        self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing); p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.TOK["surface2"])); p.drawRoundedRect(QRectF(0, 0, self.width(), 6), 3, 3)
        p.setBrush(self.color); p.drawRoundedRect(QRectF(0, 0, self.width() * self.v, 6), 3, 3)
        p.end()


class OrbView(QWidget):
    """The JAY orb, rendered by the bundled orb.html (same code as the website).

    feed() takes jay/tts/level payloads. Works offline: nothing is loaded from the server.
    """

    def __init__(self, mode="home", parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        self.ready = False
        self.queue = []
        self.persona = None
        if not HAVE_WEBENGINE:
            l = QLabel("Orb needs the web view component (reinstall the app)")
            l.setAlignment(Qt.AlignCenter); l.setObjectName("OrbHint"); lay.addWidget(l)
            self.view = None
            return
        self.view = QWebEngineView(self)
        self.view.setContextMenuPolicy(Qt.NoContextMenu)
        self.view.page().setBackgroundColor(Qt.transparent)
        self.view.loadFinished.connect(self._loaded)
        lay.addWidget(self.view)
        url = QUrl.fromLocalFile(str(resource_dir() / "jaypc" / "ui" / "orb" / "orb.html"))
        q = QUrlQuery()
        if mode == "dock":
            q.addQueryItem("mode", "dock")
            q.addQueryItem("fps", "45")
        else:
            q.addQueryItem("keep", "1")       # always alive on the home screen
        url.setQuery(q)
        self.view.setUrl(url)

    def _loaded(self, ok):
        self.ready = bool(ok)
        if ok:
            if self.persona:
                self._js("window.orbPersona && orbPersona(%s,%s)" % (json.dumps(self.persona[0]), json.dumps(self.persona[1])))
            for js in self.queue[-3:]:
                self._js(js)
        self.queue = []

    def _js(self, code):
        if self.view is None:
            return
        if self.ready:
            self.view.page().runJavaScript(code)
        else:
            self.queue.append(code)

    def feed(self, payload: dict):
        self._js("window.orbMsg && orbMsg(%s)" % json.dumps(payload))

    def set_persona(self, color, name):
        self.persona = (color, name)
        if self.ready:
            self._js("window.orbPersona && orbPersona(%s,%s)" % (json.dumps(color), json.dumps(name)))
