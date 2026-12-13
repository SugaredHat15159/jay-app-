"""Main window + tray: wires the MQTT link, voice, player and pages together.
Author: sugaredhat."""
import ctypes
import logging
import os
import re
import threading
import time

from PySide6.QtCore import Qt, QTimer, Signal, Slot, QSize
from PySide6.QtGui import QAction, QActionGroup, QIcon, QPainter, QPixmap, QColor, QPen
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMainWindow, QMenu, QMessageBox, QStackedWidget, QSystemTrayIcon, QVBoxLayout,
                               QWidget)

from ..audio import Player, Voice
from .. import commands, dictate, localcmd, presence as pres, sysmetrics, system as pcsys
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
        self.voice.wake_sound.connect(lambda: None if self._dnd else self.player.chime())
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

        # presence-v1: heartbeat, quiet mode, follow-ups, brief on unlock
        self._dnd, self._dnd_why = False, ""
        self._last_reply = ("", False, 0.0)
        self._armed_at = 0.0
        self._quiet_until = 0.0
        self.link.conv_arm.connect(lambda p: setattr(self, "_armed_at", time.time()))
        self.link.came_online.connect(self._heartbeat)
        self.link.came_online.connect(lambda: QTimer.singleShot(20000, lambda: self._maybe_brief("start")))
        self._pres_timer = QTimer(self); self._pres_timer.timeout.connect(self._heartbeat)
        self._pres_timer.start(30 * 1000)
        self._dnd_timer = QTimer(self); self._dnd_timer.timeout.connect(self._check_dnd)
        self._dnd_timer.start(3000)
        self._watch_unlock()

        # metrics-v1: system readings every 30 s, Windows events every minute
        self._met = sysmetrics.Collector(cfg.name)
        self._met_events = sysmetrics.WinEvents(cfg.name, self._metric_event, str(DATA_DIR / "metrics-state.json"))
        self._met_busy = False
        self._met_last_ev = 0.0
        self._met_timer = QTimer(self); self._met_timer.timeout.connect(self._metrics_tick)
        self._met_timer.start(30 * 1000)
        if not self._met.available():
            self.log("System stats off: psutil isn't available in this build")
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
            c.get("agent", "key_print3d", "ctrl+alt+3"): lambda: emit({"action": "print3d_clipboard"}),   # print3d-v1
        }, self.log)
        self.shortcuts.start()

    # ── metrics-v1 ───────────────────────────────────────────────────────────
    def _metric_event(self, kind, severity, title, detail="", ts=None):
        n = self.cfg.name
        self.link._pub(f"metrics/{n}/event", {"name": n, "ts": int(ts or time.time()), "kind": kind,
                                              "severity": severity, "title": title, "detail": detail})

    def _metrics_tick(self):
        if (self._met_busy or not self.link.is_up or not self._met.available()
                or not self.cfg.flag("agent", "send_metrics")):
            return
        self._met_busy = True

        def work():
            try:
                self._met.name = self._met_events.name = self.cfg.name
                p = self._met.sample()
                self.link._pub(f"metrics/{self.cfg.name}", p, qos=0)
                if not getattr(self, "_met_started", False):
                    self._met_started = True
                    self._met_events.start()
                if time.time() - self._met_last_ev >= 60:
                    self._met_last_ev = time.time()
                    self._met_events.check()
            except Exception as exc:
                log.warning("metrics: %s", exc)
            finally:
                self._met_busy = False
        threading.Thread(target=work, daemon=True).start()

    # ── presence-v1 ──────────────────────────────────────────────────────────
    def _heartbeat(self):
        if not self.link.is_up:
            return
        idle = pres.idle_seconds()
        info = {"version": self.version, "host": pres.hostname(), "idle_s": round(idle),
                "active": idle < 120, "dnd": self._dnd, "dnd_why": self._dnd_why}
        b = pres.battery_info()
        if b:
            info["battery"], info["charging"] = b
        self.link.presence(info)

    def _check_dnd(self):
        why = ""
        if self.cfg.flag("agent", "dnd_manual"):
            why = "manual"
        elif self.cfg.flag("agent", "dnd_auto"):
            try:
                users = pres.mic_users(ignore=pres.own_names())
                if users:
                    why = "call:" + users[0].replace(".exe", "")
                else:
                    exe, pid, full = pres.foreground()
                    if full and pid != os.getpid():
                        why = "fullscreen:" + exe.replace(".exe", "")
            except Exception as exc:
                log.debug("dnd check failed: %s", exc)
        on = bool(why)
        if on != self._dnd or why != self._dnd_why:
            was = self._dnd
            self._dnd, self._dnd_why = on, why
            if on != was:
                self.log("Quiet mode " + (f"on ({why.replace(':', ': ')})" if on else "off"))
                if on:
                    self.player.stop()
                self._heartbeat()

    def _names_other_pc(self, text):
        low = " " + re.sub(r"[^\w\s-]", " ", (text or "").lower()) + " "
        me = self.cfg.name.lower()
        for p in self.link.online_peers():
            for n in {(p.get("name") or "").lower(), (p.get("host") or "").lower()} - {"", me}:
                if re.search(r"\b" + re.escape(n) + r"\b", low):
                    return True
        return False

    def _resolve_target(self, to):
        """'desktop' / 'the room' -> ('pc', name) | ('jay', None) | ('self'|'offline'|'unknown', name)."""
        t = re.sub(r"^(?:my|the|our)\s+", "", (to or "").lower()).strip()
        if t in {"jay", "nova", "room", "living room", "speaker", "the speaker", "jay speaker", "home", "house",
                 "kitchen", "speakers"}:
            return "jay", None
        if t in (self.cfg.name.lower(), "this pc", "this computer", "here"):
            return "self", self.cfg.name
        for p in self.link.online_peers():
            n, h = (p.get("name") or "").lower(), (p.get("host") or "").lower()
            if t in (n, h) or (len(t) > 2 and (t in n or n in t)):
                return "pc", p.get("name")
        with self.link._glock:
            known = {k: v for k, v in self.link.peers.items()}
        for k, v in known.items():
            if t == k or (len(t) > 2 and (t in k or k in t)):
                return "offline", v.get("name") or k
        return "unknown", t

    def _handoff(self, a):
        kind, peer = self._resolve_target(a.get("to"))
        what = a.get("what", "auto")
        if kind == "unknown":
            return "unknown target"
        if kind == "self":
            return "error: that's this PC"
        if kind == "offline":
            return f"error: {peer} is offline"
        if what == "auto":
            exe, _, _ = pres.foreground()
            what = "tab" if exe in pres.BROWSERS else "clipboard"
        if what == "music":
            if kind == "jay":
                self.link.spotify_transfer("JAY", aliases=["jay"])
                return "Moving the music to JAY"
            self.link.to_pc(peer, {"action": "music_here"})
            return f"Moving the music to {peer}"
        if kind == "jay":
            return "error: JAY can only take the music"
        if what == "clipboard":
            cb = QApplication.clipboard()
            img = cb.image()
            if img is not None and not img.isNull():
                self.link.to_pc(peer, {"action": "clipboard_set", "image": pres.image_to_payload(img)})
                return f"Image sent to {peer}"
            text = cb.text()
            if not text:
                return "error: clipboard is empty"
            self.link.to_pc(peer, {"action": "clipboard_set", "text": text[:200000]})
            return f"Clipboard sent to {peer}"
        if what == "tab":
            def got(url):
                if url:
                    self.link.to_pc(peer, {"action": "open_url", "url": url})
                    self.log(f"Tab sent to {peer}: {url}")
                else:
                    self.canvas.toasts.show("Send tab", "Couldn't read the address from this window.",
                                            self._persona()["color"])
            self._grab_url(got)
            return f"Sending this tab to {peer}"
        return f"error: can't send {what}"

    def _grab_url(self, cb, _tries=0):
        """Copy the focused browser's address (Ctrl+L, Ctrl+C, Esc) without losing your clipboard."""
        if not dictate.WIN:
            cb(None); return
        if dictate._keys_held() and _tries < 40:
            QTimer.singleShot(50, lambda: self._grab_url(cb, _tries + 1)); return
        clip = QApplication.clipboard()
        old = dictate._snapshot(clip)
        clip.setText("")
        dictate._tap(0x4C, with_ctrl=True)               # L
        QTimer.singleShot(120, lambda: dictate._tap(0x43, with_ctrl=True))   # C

        def done():
            url = clip.text().strip()
            dictate._tap(0x1B)                           # Esc: put the address bar back
            clip.setMimeData(old)
            cb(url if pres.looks_like_url(url) else None)
        QTimer.singleShot(330, done)

    def _clipboard_in(self, a):
        src = a.get("from") or "another PC"
        clip = QApplication.clipboard()
        if a.get("image"):
            img = pres.payload_to_image(a["image"])
            if img.isNull():
                return "error: bad image"
            clip.setImage(img)
            msg = f"An image from {src} is on your clipboard. Ctrl+Alt+O puts it on screen."
        else:
            text = a.get("text") or ""
            clip.setText(text)
            preview = text if len(text) < 140 else text[:137] + "…"
            msg = f"From {src}: {preview}"
        self.canvas.toasts.show("Clipboard", msg, self._persona()["color"])
        return "clipboard set"

    def _music_here(self, a):
        pres.open_spotify()
        self.link.spotify_transfer(pres.hostname() or self.cfg.name, aliases=[self.cfg.name, pres.hostname()],
                                   wait_s=25)
        self.canvas.toasts.show("Spotify", f"Moving the music here from {a.get('from') or 'JAY'}…", "#1db954")
        return "opening Spotify"

    def _run_forwarded(self, a):
        """A sentence the room sent to this PC ('lock the laptop', 'open youtube on my pc')."""
        text = (a.get("text") or "").strip()
        rid = a.get("id")
        stripped = re.sub(r"\s+on (?:my |the |this )?(?:pc|computer|laptop|desktop|machine|"
                          + re.escape(self.cfg.name.lower()) + r")\s*[.!?]*$", "", text, flags=re.I)
        cmd = localcmd.parse(text, self.cfg.name) or localcmd.parse(stripped, self.cfg.name)
        ok, msg = False, "I don't know how to do that on this PC"
        if cmd:
            say = cmd.pop("say", "")
            res = str(self._overlay(cmd) or "")
            ok = not res.startswith("error") and res not in ("unknown target", "no overlay open", "no image on clipboard")
            msg = say or res if ok else res.replace("error: ", "")
        else:
            flow = commands.find_workflow(stripped, self.link.mappings())
            if flow:
                res = commands.execute({"action": "workflow", "steps": flow.get("value", ""),
                                        "name": flow.get("phrase", "")}, self.link.mappings())
                ok, msg = True, f"Starting {flow.get('phrase')}"
            else:
                m = re.match(r"^(?:please\s+)?(?:open|launch|start|run|go to|pull up|bring up)\s+(.+?)[.!?]*$",
                             stripped, re.I)
                if m:
                    res = commands.execute({"action": "open", "object": m.group(1)}, self.link.mappings())
                    ok, msg = not res.startswith("error"), res
        self.log(f'From the room: "{text}" -> {msg}')
        if rid is not None or a.get("from"):
            self.link.result(rid, ok, msg)
        return msg if ok else f"error: {msg}"

    def _fill_send_menu(self):
        self.send_menu.clear()
        peers = self.link.online_peers()
        if not peers:
            act = self.send_menu.addAction("No other PCs online"); act.setEnabled(False)
            return
        for p in peers:
            n = p.get("name")
            self.send_menu.addAction(n, lambda n=n: self.log(self._handoff({"what": "clipboard", "to": n})))

    def _show_brief(self, quiet=False):
        """JAY's full briefing (jay-bot) answers like any reply: card, plus speech unless quiet.
        Offline, fall back to a short one built from the last weather/alarm/timer state."""
        self.cfg.set("agent", "last_brief", time.strftime("%Y-%m-%d")); self.cfg.save()
        if self.link.is_up and self.link.briefing():
            if quiet:
                self._quiet_until = time.time() + 25
            return "Getting your briefing"
        st = self.link.states
        text = pres.compose_brief(st.get("weather"), st.get("alarm"), st.get("timer"))
        self.canvas.toasts.show("Today", text, self._persona()["color"], seconds=25)
        return text

    def _maybe_brief(self, why):
        if not self.cfg.flag("agent", "brief_on_unlock"):
            return
        today = time.strftime("%Y-%m-%d")
        if self.cfg.get("agent", "last_brief", "") == today or time.localtime().tm_hour < 4:
            return
        self.log(f"Brief ({why})")
        self._show_brief(quiet=True)          # unlock/start: a card, no surprise speech

    def _watch_unlock(self):
        if not dictate.WIN:
            return
        try:
            ctypes.windll.wtsapi32.WTSRegisterSessionNotification(int(self.winId()), 0)
        except Exception as exc:
            log.debug("unlock watch unavailable: %s", exc)

    def nativeEvent(self, event_type, message):  # noqa: N802
        try:
            if dictate.WIN and bytes(event_type) == b"windows_generic_MSG":
                from ctypes import wintypes
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == 0x02B1 and msg.wParam == 0x8:        # WM_WTSSESSION_CHANGE / UNLOCK
                    QTimer.singleShot(1500, lambda: self._maybe_brief("unlock"))
                    QTimer.singleShot(500, self._heartbeat)
        except Exception:
            pass
        return super().nativeEvent(event_type, message)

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
        act = a.get("action")
        if act == "handoff":                            # presence-v1
            return self._handoff(a)
        if act == "clipboard_set":
            return self._clipboard_in(a)
        if act == "music_here":
            return self._music_here(a)
        if act == "brief":
            return self._show_brief()
        if act == "print3d_clipboard":                  # print3d-v1
            return self._print3d_clipboard(a)
        if act == "print3d_result":
            return self._print3d_result(a)
        if act == "print3d_saved":
            return self._print3d_saved(a)
        if act == "say":
            return self._run_forwarded(a)
        if act == "type":                               # dictate-v1 ("hey Jay, type ...")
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

    # ── print3d-v1: clipboard picture -> STL on JAY ──────────────────────────
    def _print3d_dir(self):
        from pathlib import Path
        d = (self.cfg.get("agent", "print3d_dir", "") or "").strip()
        p = Path(os.path.expandvars(os.path.expanduser(d))) if d else Path.home() / "Downloads" / "JAY 3D"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _print3d_clipboard(self, a):
        from .canvas import clipboard_image
        color = self._persona()["color"]
        img = clipboard_image()
        if img is None:
            if a.get("from"):                           # JAY asked from the room: tell the person why nothing happens
                self.canvas.toasts.show("3D Print", "JAY asked for your clipboard, but there's no picture on it. "
                                                    "Copy one and ask again.", color)
                self.link._pub("tts/request", {"text": f"There's no picture on the {self.cfg.name}'s clipboard. "
                                                       "Copy one and ask again."})
            return "no image on clipboard"
        mode = a.get("mode") or "photo"
        if not self.link.print3d_job(pres.image_to_payload(img, max_side=1536), mode, a.get("height_mm")):
            return "error: not connected to JAY"
        what = "sketch" if mode == "sketch" else "picture"
        self.canvas.toasts.show("3D Print", f"Sent your clipboard {what} to JAY. The STL will land in "
                                            f"{self._print3d_dir()} in a few minutes.", color)
        return "sent to JAY"

    def _print3d_result(self, a):
        st = a.get("status")
        color = self._persona()["color"]
        if st == "done":
            threading.Thread(target=self._print3d_download, args=(dict(a),), daemon=True).start()
            return "downloading STL"
        if st == "error":
            self.canvas.toasts.show("3D Print", "The 3D model didn't work out: " + (a.get("message") or "unknown error"),
                                    "#e5484d")
            return "error: " + (a.get("message") or "3D model failed")
        if st == "cancelled":
            self.canvas.toasts.show("3D Print", "3D model cancelled.", color)
        return st or "ok"

    def _print3d_download(self, a):
        """Worker thread: fetch the STL + preview, then hand back to the GUI thread."""
        import urllib.request
        try:
            folder = self._print3d_dir()
            name = re.sub(r'[\\/:*?"<>|]', "", a.get("filename") or "") or f"jay-3d-{time.strftime('%Y%m%d-%H%M')}.stl"
            path = folder / name
            n = 2
            while path.exists():
                path = folder / f"{name[:-4]}-{n}.stl"; n += 1
            with urllib.request.urlopen(a["stl_url"], timeout=120) as r:
                path.write_bytes(r.read())
            prev = ""
            if a.get("preview_url"):
                try:
                    import base64
                    with urllib.request.urlopen(a["preview_url"], timeout=30) as r:
                        prev = base64.b64encode(r.read()).decode("ascii")
                except Exception:
                    prev = ""
            self._overlay_sig.emit({"action": "print3d_saved", "path": str(path), "preview": prev,
                                    "info": a.get("info") or {}})
        except Exception as exc:
            log.exception("print3d download failed")
            self._overlay_sig.emit({"action": "print3d_saved", "error": str(exc)})

    def _print3d_saved(self, a):
        color = self._persona()["color"]
        if a.get("error"):
            self.canvas.toasts.show("3D Print", f"Couldn't download the STL: {a['error']}", "#e5484d")
            return "error: " + a["error"]
        from pathlib import Path
        from PySide6.QtGui import QImage
        img = None
        if a.get("preview"):
            import base64
            img = QImage.fromData(base64.b64decode(a["preview"]))
        info, p = a.get("info") or {}, Path(a["path"])
        size = " × ".join(f"{v:g}" for v in info.get("size_mm") or []) + " mm" if info.get("size_mm") else ""
        gaps = "" if info.get("watertight", True) else " It has a few gaps; your slicer can repair them."
        self.canvas.toasts.show("3D Print", f"{p.name} is ready ({size}) in {p.parent}.{gaps}", color,
                                seconds=20, image=img)
        self.log(f"3D Print: saved {p}")
        if self.cfg.flag("agent", "print3d_open") and not self._dnd:
            self._open_folder(p)
        return str(p)

    def _open_folder(self, path):
        import subprocess
        from pathlib import Path
        p = Path(path)
        try:
            if os.name == "nt":
                if p.is_file():
                    subprocess.Popen(["explorer", "/select,", str(p)])
                else:
                    os.startfile(str(p))                # noqa: S606
            else:
                subprocess.Popen(["xdg-open", str(p if p.is_dir() else p.parent)])
        except Exception as exc:
            self.log(f"Couldn't open {p}: {exc}")
        return str(p)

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

    def _local_done(self, text, ok=True):
        """A spoken PC command was handled here: quiet confirm, no server round-trip."""
        p = self._persona()
        if text:
            self.home.add_message(p["name"], ("✓ " if ok else "") + text, p["color"])
        if self.cfg.get("agent", "reply_mode", "pc") != "off" and not self._dnd:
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
            if cmd and cmd.get("action") != "handoff" and self._names_other_pc(text):
                cmd = None                                  # "lock the desktop" said here: the desktop does it
            if cmd:
                self.home.add_message("You", text, theme.TOK["text"])
                say = cmd.pop("say", "")
                res = str(self._overlay(cmd) or "")
                if res == "unknown target":                 # not one of our PCs: let JAY handle it
                    if self.link.send_text(text):
                        self.log(f'Sent: "{text}"')
                    return
                if cmd.get("action") == "handoff":
                    say = res[7:].capitalize() if res.startswith("error: ") else res
                self.log(f'Handled on this PC: "{text}" -> {res}')
                if cmd.get("action") != "handoff" and (res.startswith("error") or res in ("no overlay open", "no image on clipboard")):
                    say = {"no overlay open": "No overlay is open",
                           "no image on clipboard": "No image on the clipboard"}.get(res, "Couldn't do that")
                ok = not (res.startswith("error") or res in ("no overlay open", "no image on clipboard"))
                self._local_done(say, ok)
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
        self._last_reply = (text, ours, time.time())
        self.home.add_message(p["name"], text, p["color"], dim=not ours)
        if self._cards_for(ours) or (ours and (self._dnd or time.time() < self._quiet_until)):   # overlay-v1 (+ quiet)
            self.canvas.toasts.show(p["name"], text, p["color"])

    def _on_tts_audio(self, wav):
        mode = self.cfg.get("agent", "reply_mode", "pc")
        if self._dnd or time.time() < self._quiet_until:
            return                          # presence-v1: quiet mode / unlock brief: the card shows it instead
        if mode == "all" or (mode == "pc" and self._ours()):
            self.player.play(wav)

    def _on_playing(self, on):
        self.voice.set_muted(on)            # don't let our own speakers trigger the wake word
        if not on:
            self._maybe_followup()

    # ── follow-up listening (followup-v1) ────────────────────────────────────
    def _maybe_followup(self):
        mode = (self.cfg.get("agent", "followup", "questions") or "off").lower()
        text, ours, at = self._last_reply
        if mode == "off" or not ours or self._dnd or time.time() - at > 45:
            return
        armed = time.time() - self._armed_at < 60
        if mode == "questions" and not (armed or text.rstrip().endswith("?")):
            return
        self._armed_at = 0.0
        self._last_reply = (text, False, at)          # one follow-up window per reply
        QTimer.singleShot(650, lambda: self.voice.listen_now(follow=True) if self._vstate != "capturing" else None)
        self.log("Listening for a follow-up…")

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
        pm = m.addMenu("3D Print")                      # print3d-v1
        pm.addAction("Clipboard → STL  (Ctrl+Alt+3)", lambda: self.log(f"3D Print: {self._print3d_clipboard({})}"))
        pm.addAction("Clipboard sketch → STL", lambda: self.log(f"3D Print: {self._print3d_clipboard({'mode': 'sketch'})}"))
        pm.addAction("Open STL folder", lambda: self._open_folder(self._print3d_dir()))
        cm = m.addMenu("Reply cards")
        self.card_group = QActionGroup(cm)
        self.a_card = {}
        for text, v in (("For this PC's requests", "pc"), ("For everything", "all"), ("Off", "off")):
            a = QAction(text, cm, checkable=True)
            a.triggered.connect(lambda _=False, v=v: self._tray_set("card_mode", v))
            self.card_group.addAction(a); cm.addAction(a); self.a_card[v] = a
        self.a_dnd = QAction("Quiet mode", m, checkable=True)            # presence-v1
        self.a_dnd.setChecked(self.cfg.flag("agent", "dnd_manual"))
        self.a_dnd.toggled.connect(lambda on: (self._tray_set("dnd_manual", "true" if on else "false"), self._check_dnd()))
        m.addAction(self.a_dnd)
        self.send_menu = m.addMenu("Send clipboard to")
        self.send_menu.aboutToShow.connect(self._fill_send_menu)
        m.addAction("Today's brief", self._show_brief)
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
            self._pres_timer.stop(); self._dnd_timer.stop(); self._met_timer.stop()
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
