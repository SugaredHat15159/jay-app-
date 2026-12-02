"""Home screen: orb, talk button, wake word + reply controls, conversation.
Author: sugaredhat."""
import time
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget)

from . import theme
from .overlay import ORB_MODES
from .widgets import LevelMeter, OrbView, Segmented, Toggle, card, label

LISTEN_OPTS = [("Both", "both"), ("Jay", "jay"), ("Nova", "nova")]
REPLY_MODES = [("This PC's requests", "pc"), ("Everything", "all"), ("Off", "off")]


def _greeting():
    h = datetime.now().hour
    return "Good morning" if h < 12 else "Good afternoon" if h < 18 else "Good evening"


class Bubble(QFrame):
    def __init__(self, who, text, color, dim=False):
        super().__init__()
        lay = QVBoxLayout(self); lay.setContentsMargins(12, 8, 12, 8); lay.setSpacing(2)
        top = QLabel(f"<span style='color:{color};font-weight:700'>{who}</span>"
                     f"<span style='color:{theme.TOK['text3']}'>  ·  {datetime.now().strftime('%H:%M')}</span>")
        body = QLabel(text); body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if dim:
            body.setStyleSheet(f"color:{theme.TOK['text2']}")
        lay.addWidget(top); lay.addWidget(body)


class HomePage(QWidget):
    talk = Signal()                      # Talk button
    persona_pick = Signal(str)           # jay | nova
    setting = Signal(str, str, str)      # section, key, value  (saved immediately)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.personas = {"jay": {"name": "Jay", "color": theme.PERSONA_COLORS["jay"]},
                         "nova": {"name": "Nova", "color": theme.PERSONA_COLORS["nova"]}}
        self.active = "jay"
        self.voice_state = "off"
        self.speaking = False

        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.NoFrame)
        outer.addWidget(scroll)
        root = QWidget(); scroll.setWidget(root)
        lay = QVBoxLayout(root); lay.setContentsMargins(28, 22, 28, 24); lay.setSpacing(16)

        # header
        head = QHBoxLayout()
        hl = QVBoxLayout(); hl.setSpacing(2)
        self.greet = label(_greeting(), "Greeting")
        self.conn = label("Connecting…", "Muted")
        hl.addWidget(self.greet); hl.addWidget(self.conn)
        head.addLayout(hl, 1)
        self.persona_seg = Segmented([("Jay", "jay"), ("Nova", "nova")], "jay")
        self.persona_seg.changed.connect(self.persona_pick)
        pv = QVBoxLayout(); pv.addWidget(label("ACTIVE VOICE", "CardTitle"), 0, Qt.AlignRight)
        pv.addWidget(self.persona_seg, 0, Qt.AlignRight)
        head.addLayout(pv)
        lay.addLayout(head)

        # orb + conversation
        mid = QHBoxLayout(); mid.setSpacing(16)
        orb_card = QFrame(); orb_card.setObjectName("OrbCard")
        ol = QVBoxLayout(orb_card); ol.setContentsMargins(10, 10, 10, 14); ol.setSpacing(8)
        self.orb = OrbView(mode="home")
        self.orb.setMinimumHeight(300)
        ol.addWidget(self.orb, 1)
        bar = QHBoxLayout(); bar.setContentsMargins(10, 0, 10, 0); bar.setSpacing(14)
        self.talk_btn = QPushButton(""); self.talk_btn.setObjectName("Talk")
        self.talk_btn.setCursor(Qt.PointingHandCursor); self.talk_btn.setToolTip("Talk to JAY")
        self.talk_btn.clicked.connect(self.talk)
        sv = QVBoxLayout(); sv.setSpacing(2)
        self.status = label("", "OrbStatus"); self.hint = label("", "OrbHint")
        sv.addWidget(self.status); sv.addWidget(self.hint)
        bar.addWidget(self.talk_btn); bar.addLayout(sv, 1)
        ol.addLayout(bar)
        self.meter = LevelMeter(); ol.addWidget(self.meter)
        mid.addWidget(orb_card, 3)

        conv, cl = card("Conversation")
        self.convo = QListWidget(); self.convo.setObjectName("Convo")
        self.convo.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.convo.setSelectionMode(QListWidget.NoSelection)
        self.empty = label("Say “hey Jay” or “hey Nova”, or press the mic button.", "Faint", wrap=True)
        cl.addWidget(self.empty); cl.addWidget(self.convo, 1)
        conv.setMinimumWidth(280)
        mid.addWidget(conv, 2)
        lay.addLayout(mid, 1)

        # control cards
        grid = QGridLayout(); grid.setSpacing(16)
        a = cfg.cp["agent"]

        ww, wl = card("Wake word")
        r = QHBoxLayout(); r.addWidget(label("Listen for wake words")); r.addStretch(1)
        self.ww_toggle = Toggle(cfg.flag("agent", "ww_enabled"))
        self.ww_toggle.toggled.connect(lambda on: self.setting.emit("agent", "ww_enabled", "true" if on else "false"))
        r.addWidget(self.ww_toggle); wl.addLayout(r)
        self.listen_seg = Segmented(LISTEN_OPTS, a.get("ww_listen", "both"))
        self.listen_seg.changed.connect(lambda v: self.setting.emit("agent", "ww_listen", v))
        wl.addWidget(self.listen_seg)
        sr = QHBoxLayout(); sr.addWidget(label("Sensitivity", "Faint"))
        self.sens = QSlider(Qt.Horizontal); self.sens.setRange(1, 10)
        self.sens.setValue(cfg.num("agent", "ww_sensitivity", 5))
        self.sens_lbl = label(str(self.sens.value()), "Faint")
        self.sens.valueChanged.connect(lambda v: self.sens_lbl.setText(str(v)))
        self.sens.sliderReleased.connect(lambda: self.setting.emit("agent", "ww_sensitivity", str(self.sens.value())))
        sr.addWidget(self.sens, 1); sr.addWidget(self.sens_lbl); wl.addLayout(sr)
        wl.addWidget(label("Lower if it wakes by itself, higher if it misses you.", "Faint", wrap=True))
        grid.addWidget(ww, 0, 0)

        rp, rl = card("Voice replies")
        rl.addWidget(label("Play replies on this PC for", "Faint"))
        self.reply_mode = QComboBox()
        for t, v in REPLY_MODES:
            self.reply_mode.addItem(t, v)
        self.reply_mode.setCurrentIndex(max(0, self.reply_mode.findData(a.get("reply_mode", "pc"))))
        self.reply_mode.currentIndexChanged.connect(
            lambda _: self.setting.emit("agent", "reply_mode", self.reply_mode.currentData()))
        rl.addWidget(self.reply_mode)
        rl.addWidget(label("Show the side orb for", "Faint"))
        self.orb_mode = QComboBox()
        for t, v in ORB_MODES:
            self.orb_mode.addItem(t, v)
        self.orb_mode.setCurrentIndex(max(0, self.orb_mode.findData(a.get("orb_mode", "pc"))))
        self.orb_mode.currentIndexChanged.connect(
            lambda _: self.setting.emit("agent", "orb_mode", self.orb_mode.currentData()))
        rl.addWidget(self.orb_mode)
        grid.addWidget(rp, 0, 1)

        pc, pl = card("This PC")
        self.pc_name = label(cfg.name, None)
        self.pc_name.setStyleSheet("font-size:16px;font-weight:700")
        pl.addWidget(self.pc_name)
        for text, key in (("Open apps and sites when asked", "commands_enabled"),
                          ("Let JAY see this screen when asked", "screen_enabled"),
                          ("Let JAY use the mouse and keyboard", "control_enabled")):
            row = QHBoxLayout(); row.addWidget(label(text), 1)
            tg = Toggle(cfg.flag("agent", key) if key != "commands_enabled" else True)
            tg.toggled.connect(lambda on, k=key: self.setting.emit("agent", k, "true" if on else "false"))
            row.addWidget(tg); pl.addLayout(row)
            setattr(self, f"tg_{key}", tg)
        grid.addWidget(pc, 0, 2)
        for c in range(3):
            grid.setColumnStretch(c, 1)
        lay.addLayout(grid)
        self.refresh_status()

    # ── updates from the window ──────────────────────────────────────────────
    def set_connection(self, up, detail):
        color = theme.TOK["success"] if up else theme.TOK["danger"]
        self.conn.setText(f"<span style='color:{color}'>●</span>  {'Connected to ' + detail if up else detail}")

    def set_personas(self, personas, active):
        for pid, p in (personas or {}).items():
            if pid in self.personas:
                self.personas[pid].update({k: v for k, v in p.items() if k in ("name", "color")})
        if active in self.personas:
            self.active = active
            self.persona_seg.set_value(active)
            p = self.personas[active]
            self.orb.set_persona(p["color"], p["name"])
            from PySide6.QtGui import QColor
            self.meter.color = QColor(p["color"])
        self.refresh_status()

    def set_voice_state(self, s):
        self.voice_state = s
        self.refresh_status()

    def set_speaking(self, on):
        self.speaking = on
        self.refresh_status()

    def refresh_status(self):
        name = self.personas.get(self.active, {}).get("name", "Jay")
        hk = self.cfg.get("agent", "hotkey", "ctrl+alt+j").title().replace("+", " + ")
        listen = self.cfg.get("agent", "ww_listen", "both")
        words = {"both": "“hey Jay” or “hey Nova”", "jay": "“hey Jay”", "nova": "“hey Nova”"}[listen if listen in ("both", "jay", "nova") else "both"]
        s = self.voice_state
        if self.speaking:
            st, hint = f"{name} is speaking", ""
        elif s == "capturing":
            st, hint = "Listening…", "Stop talking and it sends automatically"
        elif s == "thinking":
            st, hint = "Thinking…", ""
        elif s == "typing":
            st, hint = "Typing what you said…", ""
        elif s == "listening":
            st, hint = f"Say {words}", f"or press the mic, or hold {hk}"
        elif s == "error":
            st, hint = "Microphone problem", "See Activity for details, or pick another mic in Settings"
        else:
            st, hint = "Wake word is off", f"Press the mic, or hold {hk} to talk"
        self.status.setText(st); self.hint.setText(hint)
        self.talk_btn.setEnabled(s not in ("capturing", "thinking"))

    def add_message(self, who, text, color, dim=False):
        self.empty.hide()
        item = QListWidgetItem(self.convo)
        w = Bubble(who, text, color, dim)
        item.setSizeHint(w.sizeHint())
        self.convo.addItem(item); self.convo.setItemWidget(item, w)
        while self.convo.count() > 60:
            self.convo.takeItem(0)
        self.convo.scrollToBottom()

    def sync_from_config(self):
        """Settings page changed something: mirror it here without re-emitting."""
        a = self.cfg.cp["agent"]
        for w in (self.ww_toggle, self.listen_seg, self.sens, self.reply_mode, self.orb_mode):
            w.blockSignals(True)
        self.ww_toggle.setChecked(self.cfg.flag("agent", "ww_enabled"))
        self.listen_seg.set_value(a.get("ww_listen", "both"))
        self.sens.setValue(self.cfg.num("agent", "ww_sensitivity", 5)); self.sens_lbl.setText(str(self.sens.value()))
        self.reply_mode.setCurrentIndex(max(0, self.reply_mode.findData(a.get("reply_mode", "pc"))))
        self.orb_mode.setCurrentIndex(max(0, self.orb_mode.findData(a.get("orb_mode", "pc"))))
        for w in (self.ww_toggle, self.listen_seg, self.sens, self.reply_mode, self.orb_mode):
            w.blockSignals(False)
        for key in ("screen_enabled", "control_enabled"):
            tg = getattr(self, f"tg_{key}"); tg.blockSignals(True); tg.setChecked(self.cfg.flag("agent", key)); tg.blockSignals(False)
        self.pc_name.setText(self.cfg.name)
        self.greet.setText(_greeting())
        self.refresh_status()
