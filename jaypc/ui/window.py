"""Main window + tray: wires the MQTT link, voice, player and pages together.
Author: sugaredhat."""
import logging
import threading
import time

from PySide6.QtCore import Qt, QTimer, Signal, Slot, QSize
from PySide6.QtGui import QAction, QActionGroup, QIcon, QPainter, QPixmap, QColor, QPen
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMainWindow, QMenu, QMessageBox, QStackedWidget, QSystemTrayIcon, QVBoxLayout,
                               QWidget)

from ..audio import Player, Voice
from .. import commands, dictate, localcmd, system as pcsys
from ..config import DATA_DIR, load_mappings
from ..hotkey import HoldHotkey, MediaKeys, ShortcutKeys
from ..link import Link
from . import theme
from .home import HomePage
from .canvas import OverlayController
from .overlay import OrbOverlay
from .pages import ActivityPage, CommandsPage, DashboardPage, SettingsPage
from .widgets import label

log = logging.getLogger("jaypc.ui")
OURS_S = 60   # replies within this long of a request from this PC belong to this PC

PAGES = ["Home", "Dashboard", "Commands", "Activity", "Settings"]


def mic_icon(color="#1c130a", size=28):
    pm = QPixmap(size, size); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
    c = QColor(color); p.setPen(Qt.NoPen); p.setBrush(c)
    w = size * 0.32
    p.drawRoundedRect(size / 2 - w / 2, size * 0.1, w, size * 0.5, w / 2, w / 2)
    pen = QPen(c, size * 0.08); pen.setCapStyle(Qt.RoundCap); p.setPen(pen); p.setBrush(Qt.NoBrush)
    p.drawArc(int(size * 0.24), int(size * 0.22), int(size * 0.52), int(size * 0.5), 180 * 16, 180 * 16)
    p.drawLine(int(size / 2), int(size * 0.72), int(size / 2), int(size * 0.88))
    p.end()
    return QIcon(pm)


class MainWindow(QMainWindow):
    _log_sig = Signal(str)
    _overlay_sig = Signal(dict)     # overlay-v1: shortcut thread -> Qt thread
    _media_sig = Signal(str)        # media-keys-v1: hook thread -> Qt thread

    def __init__(self, cfg, version):
        super().__init__()
        self.cfg, self.version = cfg, version
        self.setWindowTitle("JAY")
        self.setWindowIcon(theme.persona_icon(64))
        self.resize(1200, 800); self.setMinimumSize(900, 620)
        self._quitting = False
        self._local_maps = load_mappings()
        self._persona_state = {}
        self._speaking = False
        self._vstate = "off"
        self._ack = None                 # wake-ack-v1: None | "listen" | "think"
        self._ack_pid = None
        self._think_until = 0.0

        # services
        self.link = Link(cfg, lambda: self._local_maps)
        self.voice = Voice()
        self.player = Player()
        self.hotkey = None

        # ── layout ──
        root = QWidget(); root.setObjectName("Root"); self.setCentralWidget(root)
        h = QHBoxLayout(root); h.setContentsMargins(0, 0, 0, 0); h.setSpacing(0)
        side = QFrame(); side.setObjectName("Sidebar"); side.setFixedWidth(210)
        sl = QVBoxLayout(side); sl.setContentsMargins(0, 20, 0, 16); sl.setSpacing(8)
        brand = QHBoxLayout(); brand.setContentsMargins(20, 0, 16, 14)
        logo = QLabel(); logo.setPixmap(theme.persona_logo(36)); brand.addWidget(logo)
        bt = QVBoxLayout(); bt.setSpacing(0)
        bt.addWidget(label("JAY", "Brand")); bt.addWidget(label("PC agent", "BrandSub"))
        brand.addLayout(bt); brand.addStretch(1); sl.addLayout(brand)
        self.nav = QListWidget()
        for p in PAGES:
            QListWidgetItem(p, self.nav)
        sl.addWidget(self.nav, 1)
        self.pill = label("● offline", "Pill"); self.pill.setContentsMargins(20, 0, 12, 0); self.pill.setWordWrap(True)
        sl.addWidget(self.pill)
        sl.addWidget(label(f"   v{version}", "Faint"))
        h.addWidget(side)

        self.stack = QStackedWidget(); h.addWidget(self.stack, 1)
        self.home = HomePage(cfg)
        self.home.talk_btn.setText(""); self.home.talk_btn.setIcon(mic_icon()); self.home.talk_btn.setIconSize(QSize(28, 28))
        self.dash = DashboardPage(cfg)
        self.cmds = CommandsPage(self.link, lambda: self._local_maps, self._set_local_maps)
        self.activity = ActivityPage(DATA_DIR / "jay-pc-agent.log")
        self.settings = SettingsPage(cfg, version)
        for w in (self.home, self.dash, self.cmds, self.activity, self.settings):
            self.stack.addWidget(w)
        self.nav.currentRowChanged.connect(self._goto)
        self.nav.setCurrentRow(0)

        self.overlay = OrbOverlay(cfg, self.link,
                                  lambda: self.isVisible() and self.isActiveWindow() and not self.isMinimized())

        self.canvas = OverlayController(            # overlay-v1
            cfg, lambda: self.overlay.frameGeometry() if self.overlay.isVisible() else None)
        self.shortcuts = None

        # ── wiring ──
        self._log_sig.connect(self.activity.add)
        self._overlay_sig.connect(self._overlay)
        self._media_sig.connect(self._on_media_routed)
        self.media = None
        self._jay_paused_at = 0.0
        self.link.overlay.connect(self._overlay)
        self.link.connected.connect(self._on_connected)
        self.link.activity.connect(self.log)
        self.link.tts_audio.connect(self._on_tts_audio)
        self.link.reply_text.connect(self._on_reply_text)
        self.link.orb_frame.connect(self._on_orb)
        self.link.persona.connect(self._on_persona)
        self.link.ack.connect(self._on_ack)

        self.voice.status.connect(self.log)
        self.voice.state.connect(self._on_voice_state)
        self.voice.heard.connect(self._on_heard)
        self.voice.dictated.connect(self._on_dictated)
        self.voice.woke.connect(self._on_woke)
        self.voice.level.connect(self.home.meter.set_level)
        self.voice.level.connect(self._on_mic_level)
        self.voice.wake_sound.connect(self.player.chime)
        self.player.playing.connect(self._on_playing)
        self.player.status.connect(self.log)

        self.home.talk.connect(self.talk_now)
        self.home.persona_pick.connect(self._pick_persona)
        self.home.setting.connect(self._quick_setting)
        self.settings.saved.connect(self._on_settings_saved)
        self.settings.theme_changed.connect(self.apply_theme)
        self.settings.check_updates.connect(lambda: self.check_updates(manual=True))
        self.settings.test_card.connect(
            lambda pos, mon, secs: self.canvas.toasts.preview(pos, mon, secs, self._persona()["color"]))

        self._build_tray()
        self.apply_theme(cfg.get("ui", "theme", "dark"))
        self.link.start()
        self._apply_voice()
        self._apply_hotkey()
        self._apply_shortcuts()
        self._apply_media()
        QTimer.singleShot(4000, lambda: self.check_updates(manual=False))
        self._ack_timer = QTimer(self); self._ack_timer.setInterval(40)
        self._ack_timer.timeout.connect(self._ack_tick)
        self._greet_timer = QTimer(self); self._greet_timer.timeout.connect(self.home.sync_from_config)
        self._greet_timer.start(10 * 60 * 1000)

    # ── helpers ──────────────────────────────────────────────────────────────
    def log(self, line):
        log.info(line)
        self._log_sig.emit(line)

    def _ours(self):
        return time.time() - self.link.last_request < OURS_S

    def _persona(self, pid=None):
        pid = pid or self._persona_state.get("active") or "jay"
        p = (self._persona_state.get("personas") or {}).get(pid) or {}
        return {"id": pid, "name": p.get("name") or pid.title(),
                "color": p.get("color") or theme.PERSONA_COLORS.get(pid, "#ff7a1a")}

    def _goto(self, i):
        self.stack.setCurrentIndex(i)
        page = self.stack.widget(i)
        if page is self.dash:
            self.dash.ensure()
        elif page is self.cmds:
            self.cmds.reload()
        elif page is self.settings:
            self.settings.load()

    def show_page(self, name):
        self.nav.setCurrentRow(PAGES.index(name))

    def apply_theme(self, name):
        QApplication.instance().setStyleSheet(theme.build_qss(name))
        self.home.meter.update()
        if hasattr(self, "canvas"):
            self.canvas.restyle()

    # ── services config ──────────────────────────────────────────────────────
    def _apply_voice(self):
        c = self.cfg
        self.voice.configure(wake_enabled=c.flag("agent", "ww_enabled"),
                             listen=c.get("agent", "ww_listen", "both"),
                             sensitivity=c.num("agent", "ww_sensitivity", 5),
                             device=(c.get("agent", "input_device") or None),
                             stt_url=c.stt_url, chime=c.flag("agent", "wake_sound"))
        self._refresh_tray()

    def _apply_hotkey(self):
        if self.hotkey:
            self.hotkey.stop(); self.hotkey = None
        if getattr(self, "dict_hotkey", None):
            self.dict_hotkey.stop()
        self.dict_hotkey = None
        if self.cfg.flag("agent", "ptt_enabled"):
            self.hotkey = HoldHotkey(self.cfg.get("agent", "hotkey", "ctrl+alt+j"),
                                     self.voice.ptt_down, self.voice.ptt_up, self.log)
            self.hotkey.start()
        if self.cfg.flag("agent", "dict_enabled"):        # dictate-v1
            spec = self.cfg.get("agent", "dict_key", "ctrl+alt+d")
            self.dict_hotkey = HoldHotkey(spec, self.voice.dictate_down, self.voice.dictate_up,
                                          lambda s: self.log(s.replace("Push-to-talk", "Dictation")))
            self.dict_hotkey.start()
        self.home.refresh_status()

    def _apply_shortcuts(self):
        """overlay-v1: ctrl+alt+o clipboard overlay, ctrl+alt+w whiteboard, ctrl+alt+l lock."""
        if self.shortcuts:
            self.shortcuts.stop(); self.shortcuts = None
        if not self.cfg.flag("agent", "overlay_keys"):
            return
        c, emit = self.cfg, self._overlay_sig.emit
        self.shortcuts = ShortcutKeys({
            c.get("agent", "key_overlay", "ctrl+alt+o"): lambda: emit({"action": "overlay_toggle", "which": "image"}),
            c.get("agent", "key_board", "ctrl+alt+w"): lambda: emit({"action": "overlay_toggle", "which": "whiteboard"}),
            c.get("agent", "key_lock", "ctrl+alt+l"): lambda: emit({"action": "overlay_lock"}),
        }, self.log)
        self.shortcuts.start()

    # ── media keys (media-keys-v1) ───────────────────────────────────────────
    def _apply_media(self):
        if self.media:
            self.media.stop(); self.media = None
        if (self.cfg.get("agent", "media_keys", "smart") or "pc") != "pc":
            self.media = MediaKeys(self._media_decide, self.log)
            self.media.start()

    def _media_decide(self, key):
        """Runs on the keyboard hook thread: decide fast, publish, hand the UI bit to Qt."""
        mode = self.cfg.get("agent", "media_keys", "smart") or "pc"
        if mode == "pc" or not self.link.is_up:
            return False
        playing = self.link.spotify_playing
        recent_pause = time.time() - self._jay_paused_at < 1800
        if mode == "smart" and not playing and not (key == "play_pause" and recent_pause):
            return False                                   # JAY isn't playing: normal PC key
        if key in ("play_pause", "stop"):
            intent = "pause_music" if (playing or key == "stop") else "resume_music"
        else:
            intent = "next_track" if key == "next" else "previous_track"
        if intent == "pause_music":
            self._jay_paused_at = time.time()
        elif intent == "resume_music":
            self._jay_paused_at = 0.0
        self.link.spotify(intent)
        self._media_sig.emit(intent)
        return True

    def _on_media_routed(self, intent):
        text = {"pause_music": "Paused JAY's music", "resume_music": "Playing on JAY",
                "next_track": "Next track on JAY", "previous_track": "Previous track on JAY"}.get(intent, intent)
        self.log(f"Media key -> {text}")
        if (self.cfg.get("agent", "card_mode", "pc") or "pc") != "off":
            self.canvas.toasts.show("Spotify", text, "#1db954", seconds=3)

    def _overlay(self, a):
        if a.get("action") == "type":                   # dictate-v1 ("hey Jay, type ...")
            body, enter = dictate.clean(a.get("text", ""), self.cfg.flag("agent", "dict_no_period"))
            dictate.type_text(body, enter)
            return f"typed {len(body.split())} words"
        if a.get("action") == "system":                 # pc-verbs-v1
            res = self._system(a)
            self.log(f"PC {a.get('op')}: {res}")
            return res
        res = self.canvas.handle(a)
        if a.get("action") != "show_text":
            self.log(f"Overlay {a.get('action')}: {res}")
        return res

    def _system(self, a):
        """pc-verbs-v1: lock, sleep, volume, mute, screenshot, battery, media keys."""
        op = (a.get("op") or "").lower()
        try:
            if op == "lock":
                QTimer.singleShot(700, pcsys.lock); return "locking"
            if op == "sleep":
                QTimer.singleShot(1500, pcsys.sleep); return "sleeping"
            if op == "volume":
                return pcsys.volume_set(a.get("value", 50))
            if op in ("volume_up", "volume_down"):
                return pcsys.volume_step(op == "volume_up", int(a.get("value", 10)))
            if op == "mute":
                return pcsys.mute()
            if op == "unmute":
                return pcsys.unmute()
            if op in ("play_pause", "next", "previous"):
                return pcsys.media(op)
            if op == "battery":
                msg = pcsys.battery()
                self.canvas.toasts.show("Battery", msg, self._persona()["color"])
                return msg
            if op == "screenshot":
                return self._screenshot()
        except Exception as exc:
            log.exception("system %s failed", op)
            return f"error: {exc}"
        return f"error: unknown op '{op}'"

    def _screenshot(self):
        from PySide6.QtGui import QCursor, QGuiApplication
        from .canvas import pictures_dir
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        for w in (self.canvas.ref, self.canvas.board):    # keep our own bars out of the shot
            if w is not None and w.bar.isVisible():
                w.bar.hide()
        pm = scr.grabWindow(0)
        for w in (self.canvas.ref, self.canvas.board):
            if w is not None and w.isVisible():
                w.bar.show()
        path = pictures_dir() / time.strftime("screenshot-%Y%m%d-%H%M%S.png")
        if not pm.save(str(path), "PNG"):
            return "error: couldn't save screenshot"
        QApplication.clipboard().setPixmap(pm)
        self.canvas.toasts.show("Screenshot", f"Saved to {path} and copied to the clipboard.",
                                self._persona()["color"])
        return str(path)

    def _on_dictated(self, text):
        """dictate-v1: type what was said into the focused window."""
        body, enter = dictate.clean(text, self.cfg.flag("agent", "dict_no_period"))
        self.log(f"Dictated {len(body.split())} words" + (" + Enter" if enter else ""))
        self._ack = None
        self._ack_timer.stop()
        self.overlay.end_soon(300)
        self.home.orb.feed({"speaking": False, "level": 0})
        dictate.type_text(body, enter)

    def _local_done(self, text):
        """A spoken PC command was handled here: quiet confirm, no server round-trip."""
        p = self._persona()
        if text:
            self.home.add_message(p["name"], "✓ " + text, p["color"])
        if self.cfg.get("agent", "reply_mode", "pc") != "off":
            self.player.done()
        self._ack = None
        self._ack_timer.stop()
        flash = {"speaking": True, "level": 0.85, "color": p["color"], "name": p["name"]}
        self.overlay.feed_local(flash); self.home.orb.feed(flash)
        def settle():
            self.overlay.end_soon(700)
            self.home.orb.feed({"speaking": False, "level": 0})
        QTimer.singleShot(260, settle)

    def _cards_for(self, ours):
        mode = (self.cfg.get("agent", "card_mode", "pc") or "pc").lower()
        if mode == "off" or (mode == "pc" and not ours):
            return False
        if self.cfg.flag("agent", "card_when_open"):
            return True
        return not (self.isVisible() and self.isActiveWindow() and not self.isMinimized())

    def _quick_setting(self, sec, key, val):
        if key == "commands_enabled":
            self.link.commands_enabled = val == "true"
            self.log("PC commands " + ("on" if self.link.commands_enabled else "paused"))
            self._refresh_tray()
            return
        self.cfg.set(sec, key, val); self.cfg.save()
        if key in ("ww_enabled", "ww_listen", "ww_sensitivity"):
            self._apply_voice()
        self.home.refresh_status()
        self._refresh_tray()

    def _on_settings_saved(self, changed):
        if "broker" in changed:
            self.link.start()
        if "web" in changed:
            self.dash.reload()
        if changed & {"voice", "broker"}:
            self._apply_voice()
        if "hotkey" in changed:
            self._apply_hotkey()
        if "shortcuts" in changed:
            self._apply_shortcuts()
        if "media" in changed:
            self._apply_media()
        self.home.sync_from_config()
        self._refresh_tray()

    def _set_local_maps(self, rows):
        self._local_maps = rows

    # ── events ───────────────────────────────────────────────────────────────
    @Slot(bool, str)
    def _on_connected(self, up, detail):
        color = theme.TOK["success"] if up else theme.TOK["danger"]
        self.pill.setText(f"<span style='color:{color}'>●</span> {'online' if up else 'offline'}")
        self.pill.setToolTip(detail)
        self.home.set_connection(up, detail)
        if self.tray:
            self.tray.setToolTip(f"JAY — {'connected' if up else detail}")

    def talk_now(self):
        self.player.stop()
        self.voice.listen_now()

    def _on_woke(self, pid):
        if pid != self._persona_state.get("active"):
            self.link.set_persona(pid)
        self.player.stop()                  # barge in over a reply that's still playing
        self._woke_at = time.time()
        self._ack_pid = pid                 # the orb takes the woken persona's colour right away
        p = self._persona(pid)
        self.overlay.set_persona(p["color"], p["name"])
        self.home.orb.set_persona(p["color"], p["name"])

    # ── wake acknowledgement: orb reacts the moment JAY is listening ─────────
    def _ack_frame(self, level):
        p = self._persona(self._ack_pid)
        return {"speaking": True, "level": round(level, 3), "color": p["color"], "name": p["name"]}

    def _on_mic_level(self, lv):
        if self._ack == "listen":
            f = self._ack_frame(min(1.0, lv * 1.5))
            self.overlay.feed_local(f)
            self.home.orb.feed(f)

    def _ack_tick(self):
        if self._ack != "think" or time.time() > self._think_until:
            self._ack_timer.stop()
            if self._ack == "think":        # no reply came
                self._ack = None
                self.overlay.end_soon()
                self.home.orb.feed({"speaking": False, "level": 0})
            return
        t = time.time()
        import math
        f = self._ack_frame(0.12 + 0.08 * math.sin(t * 7.0))
        self.overlay.feed_local(f)
        self.home.orb.feed(f)

    def _on_heard(self, text):
        if self.cfg.flag("agent", "local_cmds"):          # pc-verbs-v1
            cmd = localcmd.parse(text, self.cfg.name)
            if cmd:
                self.home.add_message("You", text, theme.TOK["text"])
                say = cmd.pop("say", "")
                res = str(self._overlay(cmd) or "")
                self.log(f'Handled on this PC: "{text}" -> {res}')
                if res.startswith("error") or res in ("no overlay open", "no image on clipboard"):
                    say = {"no overlay open": "No overlay is open",
                           "no image on clipboard": "No image on the clipboard"}.get(res, "Couldn't do that")
                self._local_done(say)
                return
            flow = commands.find_workflow(text, self.link.mappings())      # workflow-v1
            if flow:
                self.home.add_message("You", text, theme.TOK["text"])
                res = commands.execute({"action": "workflow", "steps": flow.get("value", ""),
                                        "name": flow.get("phrase", "")}, self.link.mappings())
                self.log(f'Workflow "{flow.get("phrase")}": {res}')
                self._local_done(f"Starting {flow.get('phrase')}")
                return
        if self.link.send_text(text):
            self.home.add_message("You", text, theme.TOK["text"])
            self.log(f'Sent: "{text}"')
        else:
            self.log(f'Not connected, couldn\'t send: "{text}"')

    def _on_reply_text(self, text):
        p = self._persona()
        ours = self._ours()
        self.home.add_message(p["name"], text, p["color"], dim=not ours)
        if self._cards_for(ours):                       # overlay-v1: quiet reply card
            self.canvas.toasts.show(p["name"], text, p["color"])

    def _on_tts_audio(self, wav):
        mode = self.cfg.get("agent", "reply_mode", "pc")
        if mode == "all" or (mode == "pc" and self._ours()):
            self.player.play(wav)

    def _on_playing(self, on):
        self.voice.set_muted(on)            # don't let our own speakers trigger the wake word

    def _on_orb(self, p):
        speaking = bool(p.get("speaking"))
        if speaking and self._ack:          # the real reply has started: hand over to it
            self._ack = None
            self._ack_timer.stop()
        if speaking != self._speaking:
            self._speaking = speaking
            self.home.set_speaking(speaking)
        if self.isVisible() and not self.isMinimized():
            self.home.orb.feed(p)
        self.overlay.handle(p)

    def _on_ack(self, a):
        """quiet-confirm-v1: a quick command finished without a spoken reply."""
        ours = self._ours()
        p = self._persona()
        if a.get("text"):
            self.home.add_message(p["name"], "✓ " + a["text"], p["color"], dim=not ours)
        if not ours:
            return
        if self.cfg.get("agent", "reply_mode", "pc") != "off":
            self.player.done()
        self._ack = None
        self._ack_timer.stop()
        flash = {"speaking": True, "level": 0.85, "color": p["color"], "name": p["name"]}
        self.overlay.feed_local(flash); self.home.orb.feed(flash)
        def settle():
            self.overlay.end_soon(700)
            self.home.orb.feed({"speaking": False, "level": 0})
        QTimer.singleShot(260, settle)

    def _on_persona(self, state):
        self._persona_state = state or {}
        p = self._persona()
        self.home.set_personas(state.get("personas") or {}, p["id"])
        self.overlay.set_persona(p["color"], p["name"])

    def _pick_persona(self, pid):
        if not self.link.set_persona(pid):
            self.log("Not connected; can't switch persona")

    def _on_voice_state(self, s):
        prev, self._vstate = self._vstate, s
        if s == "capturing":
            if time.time() - getattr(self, "_woke_at", 0) > 1.5:
                self._ack_pid = None        # mic button / hotkey: use the active persona
            self._ack = "listen"
            self.overlay.begin()
        elif s == "thinking":
            self._ack = "think"
            self._think_until = time.time() + 15
            self._ack_timer.start()
        elif prev == "capturing":           # stopped without catching anything
            self._ack = None
            self.overlay.end_soon()
            self.home.orb.feed({"speaking": False, "level": 0})
        self.home.set_voice_state(s)
        self._refresh_tray()

    # ── tray ─────────────────────────────────────────────────────────────────
    def _build_tray(self):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(theme.persona_icon(32), self)
        m = QMenu()
        m.addAction("Open JAY", self.show_window)
        m.addAction("Talk now", self.talk_now)
        m.addSeparator()
        self.a_ww = QAction("Wake word on", m, checkable=True)
        self.a_ww.toggled.connect(lambda on: self._tray_set("ww_enabled", "true" if on else "false"))
        m.addAction(self.a_ww)
        lm = m.addMenu("Listen for")
        self.listen_group = QActionGroup(lm)
        self.a_listen = {}
        for text, v in (("Hey Jay and hey Nova", "both"), ("Hey Jay only", "jay"), ("Hey Nova only", "nova")):
            a = QAction(text, lm, checkable=True)
            a.triggered.connect(lambda _=False, v=v: self._tray_set("ww_listen", v))
            self.listen_group.addAction(a); lm.addAction(a); self.a_listen[v] = a
        rm = m.addMenu("Play replies")
        self.reply_group = QActionGroup(rm)
        self.a_reply = {}
        for text, v in (("For this PC's requests", "pc"), ("For everything", "all"), ("Off", "off")):
            a = QAction(text, rm, checkable=True)
            a.triggered.connect(lambda _=False, v=v: self._tray_set("reply_mode", v))
            self.reply_group.addAction(a); rm.addAction(a); self.a_reply[v] = a
        self.a_cmds = QAction("Allow PC commands", m, checkable=True, checked=True)
        self.a_cmds.toggled.connect(lambda on: self._quick_setting("agent", "commands_enabled", "true" if on else "false"))
        m.addAction(self.a_cmds)
        om = m.addMenu("Overlay")                       # overlay-v1
        om.addAction("Clipboard image  (Ctrl+Alt+O)", lambda: self._overlay({"action": "overlay_clipboard"}))
        om.addAction("Open image file…", lambda: self._overlay({"action": "overlay_image"}))
        om.addAction("Whiteboard  (Ctrl+Alt+W)", lambda: self._overlay({"action": "whiteboard"}))
        om.addAction("Lock / unlock  (Ctrl+Alt+L)", lambda: self._overlay({"action": "overlay_lock"}))
        om.addAction("Close overlays", lambda: self._overlay({"action": "overlay_close"}))
        cm = m.addMenu("Reply cards")
        self.card_group = QActionGroup(cm)
        self.a_card = {}
        for text, v in (("For this PC's requests", "pc"), ("For everything", "all"), ("Off", "off")):
            a = QAction(text, cm, checkable=True)
            a.triggered.connect(lambda _=False, v=v: self._tray_set("card_mode", v))
            self.card_group.addAction(a); cm.addAction(a); self.a_card[v] = a
        m.addSeparator()
        m.addAction("Settings", lambda: (self.show_window(), self.show_page("Settings")))
        m.addAction("Quit JAY", self.quit_app)
        self.tray.setContextMenu(m)
        self.tray.activated.connect(lambda r: self.show_window() if r in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) else None)
        self.tray.show()
        self._tray_menu = m

    def _tray_set(self, key, val):
        self.cfg.set("agent", key, val)
        if key == "card_mode" and val != "off":
            self.cfg.set("agent", "card_scope", val)
        self.cfg.save()
        if key in ("ww_enabled", "ww_listen"):
            self._apply_voice()
        self.home.sync_from_config()
        self._refresh_tray()

    def _refresh_tray(self):
        if not self.tray:
            return
        c = self.cfg
        for w in (self.a_ww, self.a_cmds):
            w.blockSignals(True)
        self.a_ww.setChecked(c.flag("agent", "ww_enabled"))
        self.a_cmds.setChecked(self.link.commands_enabled)
        for w in (self.a_ww, self.a_cmds):
            w.blockSignals(False)
        a = self.a_listen.get(c.get("agent", "ww_listen", "both"))
        if a:
            a.setChecked(True)
        a = self.a_reply.get(c.get("agent", "reply_mode", "pc"))
        if a:
            a.setChecked(True)
        a = self.a_card.get(c.get("agent", "card_mode", "pc"))
        if a:
            a.setChecked(True)
        listening = c.flag("agent", "ww_enabled") and self.voice._state in ("listening", "capturing")
        self.tray.setIcon(theme.persona_icon(32, listening))

    # ── window lifecycle ─────────────────────────────────────────────────────
    def show_window(self):
        self.showNormal(); self.raise_(); self.activateWindow()

    def closeEvent(self, e):
        if not self._quitting and self.cfg.flag("agent", "background") and self.tray:
            e.ignore(); self.hide()
            if not getattr(self, "_told", False):
                self._told = True
                self.tray.showMessage("JAY is still running", "Wake word and replies keep working. "
                                      "Right-click the tray icon to quit.", theme.persona_icon(32), 4000)
            return
        self.quit_app()

    def quit_app(self):
        self._quitting = True
        try:
            if self.hotkey:
                self.hotkey.stop()
            if getattr(self, "dict_hotkey", None):
                self.dict_hotkey.stop()
            if self.media:
                self.media.stop()
            if self.shortcuts:
                self.shortcuts.stop()
            self.canvas.shutdown()
            self.voice.shutdown()
            self.player.shutdown()
            self.link.stop()
        except Exception:
            pass
        if self.tray:
            self.tray.hide()
        QApplication.quit()

    # ── updates ──────────────────────────────────────────────────────────────
    _upd = Signal(bool, bool, str, str)

    def check_updates(self, manual=False):
        try:
            import updater
        except Exception:
            if manual:
                QMessageBox.information(self, "Updates", "Updater not available in this build.")
            return
        if not getattr(self, "_upd_wired", False):
            self._upd.connect(self._on_update); self._upd_wired = True

        def work():
            try:
                latest = updater.check_latest()
                avail = bool(latest) and updater.is_newer(latest["tag"], self.version) and bool(latest["asset_url"])
                self._upd.emit(manual, avail, (latest or {}).get("tag", ""), (latest or {}).get("asset_url") or "")
            except Exception as exc:
                self.log(f"Update check failed: {exc}")
                if manual:
                    self._upd.emit(True, False, "", "")
        threading.Thread(target=work, daemon=True).start()

    def _on_update(self, manual, avail, tag, url):
        if avail:
            if QMessageBox.question(self, "Update available",
                                    f"Version {tag} is out (you have {self.version}). Install it now?") == QMessageBox.Yes:
                def work():
                    try:
                        import updater
                        path = updater.download_installer(url)
                        self.log("Launching installer…")
                        updater.launch_installer(path)
                        QTimer.singleShot(0, self.quit_app)
                    except Exception as exc:
                        self.log(f"Update failed: {exc}")
                threading.Thread(target=work, daemon=True).start()
        elif manual:
            QMessageBox.information(self, "Up to date", f"You're on the latest version ({self.version}).")
