"""Settings, Commands, Activity and Dashboard pages. Author: sugaredhat."""
import time

from PySide6.QtCore import Qt, Signal, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
                               QScrollArea, QSlider, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import commands, autostart
from ..config import save_mappings
from .home import LISTEN_OPTS, REPLY_MODES
from .canvas import CARD_POSITIONS, CARD_SECONDS
from .overlay import ORB_MODES, ORB_POSITIONS
from .widgets import HAVE_WEBENGINE, QWebEngineView, Segmented, Toggle, card, label


def _page(title, subtitle=None):
    w = QWidget()
    outer = QVBoxLayout(w); outer.setContentsMargins(0, 0, 0, 0)
    sc = QScrollArea(); sc.setWidgetResizable(True); sc.setFrameShape(QFrame.NoFrame)
    outer.addWidget(sc)
    inner = QWidget(); sc.setWidget(inner)
    lay = QVBoxLayout(inner); lay.setContentsMargins(28, 22, 28, 24); lay.setSpacing(14)
    lay.addWidget(label(title, "PageTitle"))
    if subtitle:
        lay.addWidget(label(subtitle, "Muted", wrap=True))
    return w, lay


def list_input_devices():
    try:
        import sounddevice as sd
        seen, out = set(), []
        for d in sd.query_devices():
            n = d.get("name", "")
            if d.get("max_input_channels", 0) > 0 and n and n not in seen:
                seen.add(n); out.append(n)
        return out
    except Exception:
        return []


# ── Settings ─────────────────────────────────────────────────────────────────
class SettingsPage(QWidget):
    saved = Signal(set)          # set of changed sections, e.g. {"broker","voice"}
    theme_changed = Signal(str)
    check_updates = Signal()
    test_card = Signal(str, str, str)   # pos, monitor, seconds (unsaved preview)

    def __init__(self, cfg, version):
        super().__init__()
        self.cfg = cfg
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        page, lay = _page("Settings")
        outer.addWidget(page)
        a = cfg.cp["agent"]

        def form_card(title):
            f, l = card(title)
            fm = QFormLayout(); fm.setSpacing(10); fm.setLabelAlignment(Qt.AlignLeft)
            fm.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
            l.addLayout(fm); lay.addWidget(f)
            return fm

        # connection
        fm = form_card("Connection")
        self.name = QLineEdit(cfg.name)
        self.host = QLineEdit(cfg.get("broker", "host"))
        self.port = QLineEdit(cfg.get("broker", "port"))
        self.user = QLineEdit(cfg.get("broker", "username"))
        self.pw = QLineEdit(cfg.get("broker", "password")); self.pw.setEchoMode(QLineEdit.Password)
        show = QCheckBox("show"); show.toggled.connect(lambda on: self.pw.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        pwr = QHBoxLayout(); pwr.addWidget(self.pw, 1); pwr.addWidget(show)
        self.web = QLineEdit(cfg.get("web", "url"))
        self.stt = QLineEdit(cfg.get("stt", "url"))
        fm.addRow("This PC's name", self.name)
        fm.addRow("JAY server", self.host)
        fm.addRow("Broker port", self.port)
        fm.addRow("Broker user", self.user)
        fm.addRow("Broker password", pwr)
        fm.addRow("Dashboard URL", self.web)
        fm.addRow("Speech-to-text URL", self.stt)

        # voice input
        fm = form_card("Talking to JAY")
        self.ww = Toggle(cfg.flag("agent", "ww_enabled"))
        self.listen = Segmented(LISTEN_OPTS, a.get("ww_listen", "both"))
        self.sens = QSlider(Qt.Horizontal); self.sens.setRange(1, 10); self.sens.setValue(cfg.num("agent", "ww_sensitivity", 5))
        sl = QLabel(str(self.sens.value())); self.sens.valueChanged.connect(lambda v: sl.setText(str(v)))
        sr = QHBoxLayout(); sr.addWidget(self.sens, 1); sr.addWidget(sl)
        self.chime = Toggle(cfg.flag("agent", "wake_sound"))
        self.ptt = Toggle(cfg.flag("agent", "ptt_enabled"))
        self.hotkey = QLineEdit(a.get("hotkey", "ctrl+alt+j"))
        self.mic = QComboBox(); self.mic.addItem("System default", "")
        for n in list_input_devices():
            self.mic.addItem(n, n)
        self.mic.setCurrentIndex(max(0, self.mic.findData(a.get("input_device", ""))))
        fm.addRow("Wake word", self.ww)
        fm.addRow("Listen for", self.listen)
        fm.addRow("Sensitivity", sr)
        fm.addRow("Chime when it hears you", self.chime)
        fm.addRow("Push-to-talk", self.ptt)
        fm.addRow("Hold-to-talk keys", self.hotkey)
        fm.addRow("Microphone", self.mic)

        # replies
        fm = form_card("Replies")
        self.reply = QComboBox()
        for t, v in REPLY_MODES:
            self.reply.addItem(t, v)
        self.reply.setCurrentIndex(max(0, self.reply.findData(a.get("reply_mode", "pc"))))
        self.orb_mode = QComboBox()
        for t, v in ORB_MODES:
            self.orb_mode.addItem(t, v)
        self.orb_mode.setCurrentIndex(max(0, self.orb_mode.findData(a.get("orb_mode", "pc"))))
        self.orb_pos = QComboBox()
        for t, v in ORB_POSITIONS:
            self.orb_pos.addItem(t, v)
        self.orb_pos.setCurrentIndex(max(0, self.orb_pos.findData(a.get("orb_pos", "right"))))
        fm.addRow("Play replies on this PC for", self.reply)
        fm.addRow("Show the side orb for", self.orb_mode)
        fm.addRow("Side orb position", self.orb_pos)

        # text cards (separate from the orb)
        fm = form_card("Text cards on screen")
        self.card_on = Toggle(a.get("card_mode", "pc") != "off")
        self.card_scope = QComboBox()
        for t, v in (("This PC's requests", "pc"), ("Everything Jay and Nova say", "all")):
            self.card_scope.addItem(t, v)
        self.card_pos = QComboBox()
        for t, v in CARD_POSITIONS:
            self.card_pos.addItem(t, v)
        self.card_mon = QComboBox()
        self.card_secs = QComboBox()
        for t, v in CARD_SECONDS:
            self.card_secs.addItem(t, v)
        self.card_open = Toggle(cfg.flag("agent", "card_when_open"))
        test = QPushButton("Show a test card"); test.setObjectName("Ghost")
        test.clicked.connect(lambda: self.test_card.emit(self.card_pos.currentData(), self.card_mon.currentData(),
                                                         self.card_secs.currentData()))
        tr = QHBoxLayout(); tr.addWidget(label("Try your choices before saving", "Faint")); tr.addStretch(1); tr.addWidget(test)
        self.card_on.toggled.connect(self._card_enable)
        fm.addRow("Show replies as text cards", self.card_on)
        fm.addRow("Show cards for", self.card_scope)
        fm.addRow("Position", self.card_pos)
        fm.addRow("Screen", self.card_mon)
        fm.addRow("Stay up for", self.card_secs)
        fm.addRow("Also while the JAY window is open", self.card_open)
        fm.addRow("", tr)
        self._load_cards()

        # PC commands spoken to this PC
        fm = form_card("Voice commands for this PC")
        self.local = Toggle(cfg.flag("agent", "local_cmds"))
        self.okeys = Toggle(cfg.flag("agent", "overlay_keys"))
        fm.addRow("Handle these right here", self.local)
        fm.addRow("", label("Whiteboard, “overlay my clipboard”, “lock the overlay”, “put a note on my screen "
                             "saying…”, “lock my computer”, “set the PC volume to 40”, “take a screenshot”, "
                             "“what's my battery”, “turn my clipboard into an STL”. Everything else still goes to JAY.",
                             "Faint", wrap=True))
        fm.addRow("Overlay + 3D shortcuts (Ctrl+Alt+O / W / L / 3)", self.okeys)

        # dictation
        fm = form_card("Dictation")
        self.dict_on = Toggle(cfg.flag("agent", "dict_enabled"))
        self.dict_key = QLineEdit(a.get("dict_key", "ctrl+alt+d"))
        self.dict_np = Toggle(cfg.flag("agent", "dict_no_period"))
        fm.addRow("Hold a key to type by voice", self.dict_on)
        fm.addRow("Hold-to-type keys", self.dict_key)
        fm.addRow("Leave off the final full stop", self.dict_np)
        fm.addRow("", label("Click into any text box, hold the keys, talk, let go. Say “new line” for a line "
                             "break, and end with “send it” to press Enter. You can also say “hey Jay, type …”.",
                             "Faint", wrap=True))

        fm = form_card("Quiet mode, follow-ups and brief")
        self.dnd_auto = Toggle(cfg.flag("agent", "dnd_auto"))
        self.follow = QComboBox()
        for t, v in (("When Jay or Nova expects an answer", "questions"), ("After every reply", "always"), ("Off", "off")):
            self.follow.addItem(t, v)
        self.follow.setCurrentIndex(max(0, self.follow.findData(a.get("followup", "questions"))))
        self.brief = Toggle(cfg.flag("agent", "brief_on_unlock"))
        fm.addRow("Go quiet during calls and fullscreen apps", self.dnd_auto)
        fm.addRow("", label("Replies show as cards instead of being spoken. You can also turn on Quiet mode "
                             "from the tray.", "Faint", wrap=True))
        fm.addRow("Keep listening for a follow-up", self.follow)
        fm.addRow("Show my briefing when I first unlock each day", self.brief)
        self.send_met = Toggle(cfg.flag("agent", "send_metrics"))
        fm.addRow("Send system stats to JAY (history, charts, alerts)", self.send_met)

        fm = form_card("Keyboard media keys")
        self.mkeys = QComboBox()
        for t, v in (("Control this PC like normal", "pc"),
                     ("Control JAY's Spotify while it's playing", "smart"),
                     ("Always control JAY's Spotify", "jay")):
            self.mkeys.addItem(t, v)
        self.mkeys.setCurrentIndex(max(0, self.mkeys.findData(a.get("media_keys", "smart"))))
        fm.addRow("Play/pause, next and previous", self.mkeys)
        fm.addRow("", label("“While it's playing”: if JAY has music going, your keyboard's media keys control it "
                             "instead of this PC. After you pause JAY that way, play resumes it for 30 minutes.",
                             "Faint", wrap=True))

        # privacy
        fm = form_card("Screen and control")
        self.screen = Toggle(cfg.flag("agent", "screen_enabled"))
        self.control = Toggle(cfg.flag("agent", "control_enabled"))
        fm.addRow("Let JAY see this screen when asked (never saved)", self.screen)
        fm.addRow("Let JAY use the mouse and keyboard", self.control)

        # app
        fm = form_card("App")
        self.theme = Segmented([("Dark", "dark"), ("Light", "light")], cfg.get("ui", "theme", "dark"))
        self.theme.changed.connect(self._theme)
        self.bg = Toggle(cfg.flag("agent", "background"))
        upd = QPushButton("Check for updates"); upd.setObjectName("Ghost"); upd.clicked.connect(self.check_updates)
        vr = QHBoxLayout(); vr.addWidget(label(f"Version {version}", "Muted")); vr.addStretch(1); vr.addWidget(upd)
        fm.addRow("Theme", self.theme)
        fm.addRow("Keep running in the tray when closed", self.bg)
        self.autostart = Toggle(autostart.is_enabled())          # autostart-v1 (lives in Windows, not config)
        self.autostart.setEnabled(autostart.WIN)
        fm.addRow("Start JAY when Windows starts (in the tray)", self.autostart)
        fm.addRow("", vr)

        save = QPushButton("Save changes"); save.clicked.connect(self.save)
        row = QHBoxLayout(); row.addStretch(1); row.addWidget(save)
        lay.addLayout(row); lay.addStretch(1)

    def _card_enable(self, on):
        for w in (self.card_scope, self.card_pos, self.card_mon, self.card_secs, self.card_open):
            w.setEnabled(on)

    def _load_cards(self):
        a = self.cfg.cp["agent"]
        mode = a.get("card_mode", "pc")
        self.card_on.setChecked(mode != "off")
        scope = mode if mode != "off" else a.get("card_scope", "pc")
        self.card_scope.setCurrentIndex(max(0, self.card_scope.findData(scope)))
        self.card_pos.setCurrentIndex(max(0, self.card_pos.findData(a.get("card_pos", "top-right"))))
        self.card_mon.clear()
        self.card_mon.addItem("Wherever the mouse is", "cursor")
        self.card_mon.addItem("Main screen", "primary")
        ss = QGuiApplication.screens()
        if len(ss) > 1:
            for i, s in enumerate(ss, 1):
                g = s.geometry()
                self.card_mon.addItem(f"Screen {i} ({g.width()}x{g.height()})", str(i))
        self.card_mon.setCurrentIndex(max(0, self.card_mon.findData(a.get("card_monitor", "cursor"))))
        self.card_secs.setCurrentIndex(max(0, self.card_secs.findData(a.get("card_seconds", "auto"))))
        self.card_open.setChecked(self.cfg.flag("agent", "card_when_open"))
        self._card_enable(self.card_on.isChecked())

    def _theme(self, name):
        self.cfg.set("ui", "theme", name); self.cfg.save(); self.theme_changed.emit(name)

    def load(self):
        """Refresh controls from config (e.g. after Home or tray changed things)."""
        a = self.cfg.cp["agent"]
        self.ww.setChecked(self.cfg.flag("agent", "ww_enabled"))
        self.listen.set_value(a.get("ww_listen", "both"))
        self.sens.setValue(self.cfg.num("agent", "ww_sensitivity", 5))
        self.reply.setCurrentIndex(max(0, self.reply.findData(a.get("reply_mode", "pc"))))
        self.orb_mode.setCurrentIndex(max(0, self.orb_mode.findData(a.get("orb_mode", "pc"))))
        self.screen.setChecked(self.cfg.flag("agent", "screen_enabled"))
        self.control.setChecked(self.cfg.flag("agent", "control_enabled"))
        self._load_cards()
        self.local.setChecked(self.cfg.flag("agent", "local_cmds"))

    def save(self):
        c, changed = self.cfg, set()
        if autostart.WIN and self.autostart.isChecked() != autostart.is_enabled():   # autostart-v1
            if not autostart.set_enabled(self.autostart.isChecked()):
                self.autostart.setChecked(autostart.is_enabled())

        def put(sec, key, val, group):
            if str(c.get(sec, key)) != str(val):
                c.set(sec, key, val); changed.add(group)

        name = self.name.text().strip() or "laptop"
        put("agent", "name", name, "broker")
        put("agent", "client_id", f"jay-pc-agent-{name}", "broker")
        put("broker", "host", self.host.text().strip(), "broker")
        put("broker", "port", self.port.text().strip() or "1884", "broker")
        put("broker", "username", self.user.text().strip(), "broker")
        put("broker", "password", self.pw.text(), "broker")
        put("web", "url", self.web.text().strip(), "web")
        put("stt", "url", self.stt.text().strip(), "voice")
        put("agent", "ww_enabled", self.ww.isChecked(), "voice")
        put("agent", "ww_listen", self.listen.value() or "both", "voice")
        put("agent", "ww_sensitivity", self.sens.value(), "voice")
        put("agent", "wake_sound", self.chime.isChecked(), "voice")
        put("agent", "ptt_enabled", self.ptt.isChecked(), "hotkey")
        put("agent", "hotkey", self.hotkey.text().strip() or "ctrl+alt+j", "hotkey")
        put("agent", "input_device", self.mic.currentData() or "", "voice")
        put("agent", "reply_mode", self.reply.currentData(), "replies")
        put("agent", "orb_mode", self.orb_mode.currentData(), "replies")
        put("agent", "orb_pos", self.orb_pos.currentData(), "replies")
        put("agent", "card_scope", self.card_scope.currentData(), "cards")
        put("agent", "card_mode", self.card_scope.currentData() if self.card_on.isChecked() else "off", "cards")
        put("agent", "card_pos", self.card_pos.currentData(), "cards")
        put("agent", "card_monitor", self.card_mon.currentData(), "cards")
        put("agent", "card_seconds", self.card_secs.currentData(), "cards")
        put("agent", "card_when_open", self.card_open.isChecked(), "cards")
        put("agent", "local_cmds", self.local.isChecked(), "local")
        put("agent", "overlay_keys", self.okeys.isChecked(), "shortcuts")
        put("agent", "dict_enabled", self.dict_on.isChecked(), "hotkey")
        put("agent", "dict_key", self.dict_key.text().strip() or "ctrl+alt+d", "hotkey")
        put("agent", "dict_no_period", self.dict_np.isChecked(), "dictation")
        put("agent", "media_keys", self.mkeys.currentData(), "media")
        put("agent", "dnd_auto", self.dnd_auto.isChecked(), "quiet")
        put("agent", "followup", self.follow.currentData(), "quiet")
        put("agent", "brief_on_unlock", self.brief.isChecked(), "quiet")
        put("agent", "send_metrics", self.send_met.isChecked(), "quiet")
        put("agent", "screen_enabled", self.screen.isChecked(), "privacy")
        put("agent", "control_enabled", self.control.isChecked(), "privacy")
        put("agent", "background", self.bg.isChecked(), "app")
        c.save()
        self.saved.emit(changed)
        QMessageBox.information(self, "Saved", "Settings saved." if changed else "Nothing changed.")


# ── Commands (phrase mappings) ───────────────────────────────────────────────
class CommandsPage(QWidget):
    def __init__(self, link, get_local, set_local):
        super().__init__()
        self.link, self.get_local, self.set_local = link, get_local, set_local
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        page, lay = _page("Commands", "Say “hey Jay, open YouTube on my PC”. These phrases decide what opens. "
                                      "Anything not listed is opened as a website (“open github” → github.com).")
        outer.addWidget(page)

        tf, tl = card("Try a phrase")
        tr = QHBoxLayout()
        self.try_in = QLineEdit(); self.try_in.setPlaceholderText("e.g. spotify")
        self.try_out = label("", "Muted")
        go = QPushButton("Open it"); go.setObjectName("Ghost")
        go.clicked.connect(self._try); self.try_in.returnPressed.connect(self._try)
        self.try_in.textChanged.connect(self._preview)
        tr.addWidget(self.try_in, 1); tr.addWidget(go)
        tl.addLayout(tr); tl.addWidget(self.try_out)
        lay.addWidget(tf)

        lf, ll = card("This PC's phrases")
        self.table = self._table(editable=True)
        ll.addWidget(self.table)
        br = QHBoxLayout()
        add = QPushButton("Add"); add.setObjectName("Ghost"); add.clicked.connect(lambda: self._add_row())
        rem = QPushButton("Remove selected"); rem.setObjectName("Ghost"); rem.clicked.connect(self._remove)
        save = QPushButton("Save"); save.clicked.connect(self._save)
        br.addWidget(add); br.addWidget(rem); br.addStretch(1); br.addWidget(save)
        ll.addLayout(br)
        ll.addWidget(label("Workflow: several steps separated by ; — other phrases, websites, apps, "
                           "“wait 2”, or “close discord”. e.g. dev setup → github; app:code; localhost:3000. "
                           "Say “start my dev setup” to this PC.", "Faint", wrap=True))
        lay.addWidget(lf)

        gf, gl = card("Shared phrases (from the JAY website)")
        self.gtable = self._table(editable=False)
        gl.addWidget(self.gtable)
        gl.addWidget(label("Edit these on the website. Phrases on this PC win if both have the same one.", "Faint"))
        lay.addWidget(gf)
        lay.addStretch(1)
        self.reload()

    def _table(self, editable):
        t = QTableWidget(0, 3)
        t.setHorizontalHeaderLabels(["Phrase", "Opens", "Value"])
        h = t.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Stretch); h.setSectionResizeMode(1, QHeaderView.Fixed)
        h.setSectionResizeMode(2, QHeaderView.Stretch); t.setColumnWidth(1, 130)
        t.verticalHeader().setVisible(False); t.verticalHeader().setDefaultSectionSize(42)
        t.setMinimumHeight(220 if editable else 160)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        if not editable:
            t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        return t

    def _kind_combo(self, kind):
        c = QComboBox(); c.addItem("Website", "url"); c.addItem("App", "app"); c.addItem("Script", "script")
        c.addItem("Workflow", "workflow")
        c.setCurrentIndex(max(0, c.findData(kind)))
        return c

    def _add_row(self, m=None):
        m = m or {"phrase": "", "kind": "url", "value": ""}
        r = self.table.rowCount(); self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem(m.get("phrase", "")))
        self.table.setCellWidget(r, 1, self._kind_combo(m.get("kind", "url")))
        self.table.setItem(r, 2, QTableWidgetItem(m.get("value", "")))
        if not m.get("phrase"):
            self.table.editItem(self.table.item(r, 0))

    def _remove(self):
        for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(r)

    def _collect(self):
        out = []
        for r in range(self.table.rowCount()):
            p = (self.table.item(r, 0).text() if self.table.item(r, 0) else "").strip()
            v = (self.table.item(r, 2).text() if self.table.item(r, 2) else "").strip()
            k = self.table.cellWidget(r, 1).currentData() if self.table.cellWidget(r, 1) else "url"
            if p and v:
                out.append({"phrase": p, "kind": k, "value": v})
        return out

    def _save(self):
        rows = self._collect()
        save_mappings(rows); self.set_local(rows)
        QMessageBox.information(self, "Saved", f"Saved {len(rows)} phrase(s).")

    def reload(self):
        self.table.setRowCount(0)
        for m in self.get_local():
            self._add_row(m)
        g = self.link.global_mappings if self.link else []
        self.gtable.setRowCount(0)
        kinds = {"url": "Website", "app": "App", "script": "Script", "workflow": "Workflow"}
        if not g:
            self.gtable.insertRow(0)
            self.gtable.setItem(0, 0, QTableWidgetItem("None yet. Add shared phrases on the JAY website."))
        for m in g:
            r = self.gtable.rowCount(); self.gtable.insertRow(r)
            self.gtable.setItem(r, 0, QTableWidgetItem(m.get("phrase", "")))
            self.gtable.setItem(r, 1, QTableWidgetItem(kinds.get(m.get("kind") or "url", "Website")))
            self.gtable.setItem(r, 2, QTableWidgetItem(m.get("value", "")))

    def _resolved(self):
        text = self.try_in.text().strip()
        if not text:
            return None
        local = self._collect()
        return commands.resolve_object(text, local + list(self.link.global_mappings if self.link else []))

    def _preview(self):
        p = self._resolved()
        if not p:
            self.try_out.setText(""); return
        if p["action"] == "workflow":
            steps = commands.split_steps(p.get("steps", ""))
            self.try_out.setText(f"Would run {len(steps)} steps: " + " → ".join(steps))
            return
        what = p.get("url") or p.get("app") or p.get("script")
        kind = {"open_url": "website", "open_app": "app", "run_script": "script"}.get(p["action"], "it")
        self.try_out.setText(f"Would open {kind}: {what}")

    def _try(self):
        p = self._resolved()
        if p:
            self.try_out.setText(commands.execute(p, self._collect() + list(self.link.global_mappings if self.link else [])))


# ── Activity ─────────────────────────────────────────────────────────────────
class ActivityPage(QWidget):
    def __init__(self, log_path):
        super().__init__()
        lay = QVBoxLayout(self); lay.setContentsMargins(28, 22, 28, 24); lay.setSpacing(12)
        head = QHBoxLayout(); head.addWidget(label("Activity", "PageTitle")); head.addStretch(1)
        clr = QPushButton("Clear"); clr.setObjectName("Ghost"); head.addWidget(clr)
        lay.addLayout(head)
        lay.addWidget(label(f"Also saved to {log_path}", "Faint"))
        self.box = QPlainTextEdit(); self.box.setReadOnly(True); self.box.setMaximumBlockCount(2000)
        self.box.setStyleSheet("font-family: Consolas, 'JetBrains Mono', monospace; font-size: 12px;")
        lay.addWidget(self.box, 1)
        clr.clicked.connect(self.box.clear)

    def add(self, line):
        self.box.appendPlainText(f"{time.strftime('%H:%M:%S')}  {line}")


# ── Dashboard (the website) ──────────────────────────────────────────────────
class DashboardPage(QWidget):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.view = None
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)
        bar = QHBoxLayout(); bar.setContentsMargins(16, 8, 16, 8)
        self.url_lbl = label(cfg.web_url, "Faint")
        rl = QPushButton("Reload"); rl.setObjectName("Ghost"); rl.clicked.connect(self.reload)
        bar.addWidget(self.url_lbl); bar.addStretch(1); bar.addWidget(rl)
        lay.addLayout(bar)
        self._lay = lay
        if not HAVE_WEBENGINE:
            lay.addWidget(label("The web view isn't available in this build. Open the dashboard in your browser.", "Muted"))

    def ensure(self):
        """Load lazily the first time the tab is opened."""
        if self.view is not None or not HAVE_WEBENGINE:
            return
        self.view = QWebEngineView()
        page = self.view.page()
        for sig in ("permissionRequested", "featurePermissionRequested"):
            try:
                getattr(page, sig).connect(self._grant)
            except Exception:
                pass
        self._lay.addWidget(self.view, 1)
        self.reload()

    def _grant(self, *args):
        # dashboard mic button: grant on the JAY dashboard only
        try:
            if len(args) == 1:        # Qt 6.8+: QWebEnginePermission
                args[0].grant()
            else:
                from PySide6.QtWebEngineCore import QWebEnginePage
                self.view.page().setFeaturePermission(args[0], args[1], QWebEnginePage.PermissionPolicy.PermissionGrantedByUser)
        except Exception:
            pass

    def reload(self):
        self.url_lbl.setText(self.cfg.web_url)
        if self.view is not None:
            self.view.setUrl(QUrl(self.cfg.web_url))
