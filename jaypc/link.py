"""MQTT link between the PC and the JAY server. Author: sugaredhat.

Runs paho's network loop on its own thread and hands everything to the GUI
through Qt signals (queued across threads automatically).

Subscribes:
  pc/command, pc/command/<name>   commands for this PC
  tts/audio                        reply audio (WAV)
  tts/request                      reply text (for the conversation list)
  jay/tts/level                    speech levels for the orb (orb-levels-v1)
  skill/persona/state              active persona + colours (retained)
  skill/globalmap/state            shared phrase mappings (retained)
"""
import json
import logging
import threading
import time

import paho.mqtt.client as mqtt
from PySide6.QtCore import QObject, Signal

OVERLAY_ACTIONS = {"overlay_clipboard", "overlay_image", "overlay_file", "whiteboard", "overlay_opacity",
                   "overlay_lock", "overlay_close", "show_text", "overlay_toggle", "system", "type",
                   "say", "clipboard_set", "music_here", "brief",                 # presence-v1
                   "print3d_clipboard", "print3d_result"}                          # print3d-v1

from . import commands

log = logging.getLogger("jaypc.link")

try:
    import screen as jay_screen  # screen-vision-v1 (repo root)
except Exception:  # pragma: no cover - optional
    jay_screen = None


class Link(QObject):
    connected = Signal(bool, str)        # up?, detail
    activity = Signal(str)               # log line
    tts_audio = Signal(bytes)            # WAV
    reply_text = Signal(str)             # what Jay/Nova is saying
    orb_frame = Signal(dict)             # jay/tts/level payload
    persona = Signal(dict)               # skill/persona/state payload
    ack = Signal(dict)                   # jay/ack: quick command done, no speech (quiet-confirm-v1)
    overlay = Signal(dict)               # overlay-v1: image / whiteboard / text card actions
    came_online = Signal()               # presence-v1: send a heartbeat right away
    peers_changed = Signal()             # presence-v1: another PC came/went
    conv_arm = Signal(dict)              # conversation/arm: JAY expects a follow-up

    def __init__(self, cfg, get_local_mappings):
        super().__init__()
        self.cfg = cfg
        self.get_local_mappings = get_local_mappings
        self.global_mappings = []
        self._glock = threading.Lock()
        self.peers = {}                  # presence-v1: name -> last pc/status payload
        self.states = {}                 # presence-v1: weather / alarm / timer retained state
        self.client = None
        self.is_up = False
        self.last_request = 0.0          # when this PC last sent something to JAY
        self.commands_enabled = True

    # ── lifecycle ────────────────────────────────────────────────────────────
    def start(self):
        self.stop()
        c = self.cfg
        self.name = c.name
        cid = f"jay-pc-agent-{self.name}"
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid)
        user, pw = c.get("broker", "username"), c.get("broker", "password")
        if not pw:
            self.connected.emit(False, "no broker password — open Settings")
            return
        self.client.username_pw_set(user, pw)
        # presence-v1: the broker announces us offline by itself if we vanish (crash, sleep, wifi)
        self.client.will_set(f"pc/status/{self.name}", json.dumps({"name": self.name, "status": "offline",
                                                                  "ts": time.time()}), qos=1, retain=True)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(1, 30)
        host, port = c.get("broker", "host"), c.num("broker", "port", 1884)
        self.connected.emit(False, f"connecting to {host}:{port}")
        try:
            self.client.connect_async(host, port, keepalive=30)
            self.client.loop_start()
        except Exception as exc:
            self.connected.emit(False, f"connect failed: {exc}")

    def stop(self):
        if self.client is None:
            return
        try:
            self._status("offline")
            self._pub(f"pc/status/{getattr(self, 'name', '?')}",
                      {"name": getattr(self, "name", "?"), "status": "offline", "ts": time.time()}, retain=True)
            self.client.loop_stop()
            self.client.disconnect()
        except Exception:
            pass
        self.client = None
        self.is_up = False

    # ── paho callbacks (network thread) ──────────────────────────────────────
    def _on_connect(self, client, userdata, flags, rc, properties=None):
        if rc != 0:
            self.is_up = False
            self.connected.emit(False, f"broker refused (rc={rc}) — check user/password")
            return
        self.is_up = True
        subs = [("pc/command", 1), (f"pc/command/{self.name}", 1), ("tts/audio", 1),
                ("tts/request", 1), ("jay/tts/level", 0), ("skill/persona/state", 1),
                ("skill/globalmap/state", 1), ("stt/text", 1), ("jay/ack", 1),
                ("skill/spotify/state", 1),                  # media-keys-v1
                ("pc/status/+", 1), ("skill/weather/state", 1), ("skill/alarm/state", 1),
                ("skill/timer/state", 1), ("conversation/arm", 1)]   # presence-v1
        client.subscribe(subs)
        host = self.cfg.get("broker", "host")
        self.connected.emit(True, f"{host} as '{self.name}'")
        self.activity.emit(f"Connected to {host} as '{self.name}'")
        self._status("online")
        self.came_online.emit()

    def _on_disconnect(self, client, userdata, flags, rc, properties=None):
        self.is_up = False
        self.connected.emit(False, "reconnecting…")

    def _on_message(self, client, userdata, msg):
        t = msg.topic
        try:
            if t == "jay/tts/level":
                p = json.loads(msg.payload)
                if isinstance(p, dict):
                    self.orb_frame.emit(p)
            elif t == "jay/ack":
                p = json.loads(msg.payload or b"{}")
                if isinstance(p, dict):
                    self.ack.emit(p)
            elif t == "tts/audio":
                self.tts_audio.emit(bytes(msg.payload))
            elif t == "tts/request":
                p = json.loads(msg.payload)
                text = (p.get("text") or "").strip() if isinstance(p, dict) else ""
                if text and p.get("source") != "discord":
                    self.reply_text.emit(text)
            elif t == "stt/text":
                # someone asked from another room/device: replies are no longer ours
                p = json.loads(msg.payload)
                if isinstance(p, dict) and not (p.get("source") == "pc" and p.get("name") == self.name):
                    self.last_request = 0.0
            elif t == "skill/spotify/state":          # media-keys-v1
                p = json.loads(msg.payload or b"{}")
                if isinstance(p, dict):
                    self.spotify_playing = bool(p.get("playing") or p.get("is_playing"))
                    self.spotify_track = p.get("track") or ""
                return
            elif t.startswith("pc/status/"):          # presence-v1: other PCs
                p = json.loads(msg.payload or b"{}")
                n = t.split("/", 2)[2]
                if isinstance(p, dict) and n:
                    with self._glock:
                        self.peers[n.lower()] = dict(p, name=p.get("name") or n)
                    self.peers_changed.emit()
                return
            elif t == "conversation/arm":
                p = json.loads(msg.payload or b"{}")
                if isinstance(p, dict) and p.get("source") == "pc" and p.get("name") in (None, "", getattr(self, "name", "")):
                    self.conv_arm.emit(p)
                return
            elif t in ("skill/weather/state", "skill/alarm/state", "skill/timer/state"):
                p = json.loads(msg.payload or b"{}")
                if isinstance(p, dict):
                    self.states[t.split("/")[1]] = p
                return
            elif t == "skill/persona/state":
                p = json.loads(msg.payload or b"{}")
                if isinstance(p, dict):
                    self.persona.emit(p)
            elif t == "skill/globalmap/state":
                p = json.loads(msg.payload or b"{}")
                with self._glock:
                    self.global_mappings = list(p.get("mappings") or [])
            elif t in ("pc/command", f"pc/command/{self.name}"):
                self._command(json.loads(msg.payload))
        except Exception as exc:
            log.warning("bad message on %s: %s", t, exc)

    # ── pc/command ───────────────────────────────────────────────────────────
    def mappings(self):
        with self._glock:
            g = list(self.global_mappings)
        return list(self.get_local_mappings() or []) + g

    def _command(self, payload):
        if not isinstance(payload, dict):
            return
        act = (payload.get("action") or "").strip().lower()
        if act in ("screen_capture", "input"):
            threading.Thread(target=self._screen_action, args=(act, payload), daemon=True).start()
            return
        if not self.commands_enabled:
            self.activity.emit(f"Ignored command (commands paused): {act}")
            self._status("disabled")
            return
        if act in OVERLAY_ACTIONS:           # overlay-v1: GUI work happens on the Qt thread
            self.overlay.emit(dict(payload))
            self.activity.emit(f"Overlay: {act}")
            self._status(f"overlay: {act}")
            return
        result = commands.execute(payload, self.mappings())
        self.activity.emit(f"Command {act}: {result}")
        self._status(result)

    def _screen_action(self, act, payload):
        """Capture (RAM only, QoS0, never retained) or a gated input action."""
        if act == "screen_capture":
            topic = str(payload.get("reply_topic") or "")
            if not topic.startswith("pc/screen/frame/"):
                self.activity.emit(f"Screen: refused odd reply topic {topic!r}")
                return
            if jay_screen is None:
                reply = {"ok": False, "error": "screen module missing in this build"}
            elif not self.cfg.flag("agent", "screen_enabled"):
                reply = {"ok": False, "error": "screen sharing is turned off on this PC"}
            else:
                try:
                    reply = jay_screen.capture(int(payload.get("max_side", 1920)),
                                               int(payload.get("quality", 80)),
                                               str(payload.get("monitor") or "active"))
                except Exception as exc:
                    reply = {"ok": False, "error": str(exc)[:200]}
            reply["req_id"] = payload.get("req_id")
            reply["name"] = self.name
            try:
                self.client.publish(topic, json.dumps(reply), qos=0, retain=False)
            except Exception as exc:
                self.activity.emit(f"Screen: send failed: {exc}")
            if reply.get("ok"):
                self.activity.emit(f"Screen: sent {reply.get('width')}x{reply.get('height')} "
                                   f"of '{reply.get('app') or '?'}' (not saved)")
            else:
                self.activity.emit(f"Screen: {reply.get('error')}")
            return
        if not self.cfg.flag("agent", "control_enabled"):
            self.activity.emit("Control: refused (remote control is off in Settings)")
            self._status("input refused: control disabled")
            return
        if jay_screen is None:
            self._status("error: screen module missing")
            return
        try:
            res = jay_screen.perform_input(payload.get("input") or {})
        except Exception as exc:
            res = f"error: {exc}"
        self.activity.emit(f"Control: {res}")
        self._status(res)

    # ── publishing ───────────────────────────────────────────────────────────
    def _pub(self, topic, obj, qos=1, retain=False):
        if self.client is None:
            return False
        try:
            self.client.publish(topic, json.dumps(obj), qos=qos, retain=retain)
            return True
        except Exception as exc:
            self.activity.emit(f"Publish to {topic} failed: {exc}")
            return False

    def _status(self, status):
        self._pub("pc/status", {"client_id": f"jay-pc-agent-{getattr(self, 'name', '?')}",
                                "name": getattr(self, "name", "?"), "status": status})

    spotify_playing = False
    spotify_track = ""

    # ── presence-v1 ──────────────────────────────────────────────────────────
    def presence(self, info):
        """Retained heartbeat on pc/status/<name> (the dashboard's Devices card reads it)."""
        n = getattr(self, "name", "?")
        return self._pub(f"pc/status/{n}", dict(info, name=n, status="online", ts=time.time()), retain=True)

    def online_peers(self, max_age=150):
        with self._glock:
            items = list(self.peers.values())
        me = getattr(self, "name", "").lower()
        return [p for p in items if p.get("status") == "online" and (p.get("name") or "").lower() != me
                and time.time() - float(p.get("ts") or 0) < max_age]

    def to_pc(self, name, payload):
        payload = dict(payload, **{"from": getattr(self, "name", "?")})
        return self._pub(f"pc/command/{name}", payload)

    def result(self, rid, ok, message):
        return self._pub("pc/result", {"id": rid, "name": getattr(self, "name", "?"), "ok": bool(ok),
                                       "message": message})

    def briefing(self):
        """Ask JAY's briefing (weather, calendar, packages, mail...) for this PC."""
        self.last_request = time.time()
        return self._pub("skill/briefing/request", {"intent": "briefing", "skill": "briefing", "text": "briefing",
                                                    "data": {}, "source": "pc", "name": getattr(self, "name", "?")})

    def spotify_transfer(self, device, aliases=(), wait_s=0):
        """Ask JAY's Spotify skill to move playback to a Connect device by name."""
        self.last_request = time.time()
        return self._pub("skill/spotify/request", {
            "intent": "transfer_playback", "skill": "spotify", "text": f"move the music to {device}",
            "data": {"device": device, "aliases": [a for a in aliases if a], "wait_s": wait_s},
            "confidence": 1.0, "source": "pc_handoff", "name": getattr(self, "name", "?"),
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})

    def spotify(self, intent):
        """media-keys-v1: drive JAY's Spotify skill directly (no NLP round-trip)."""
        self.last_request = time.time()
        return self._pub("skill/spotify/request", {
            "intent": intent, "skill": "spotify", "text": intent.replace("_", " "),
            "data": {"entity_type": "control", "entity_value": intent},
            "confidence": 1.0, "source": "pc_media", "name": getattr(self, "name", "?"),
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})

    def print3d_job(self, image_b64, mode="photo", height_mm=None, label=""):
        """print3d-v1: hand a picture to JAY's 3D Print addon; the STL comes back as print3d_result."""
        self.last_request = time.time()
        p = {"image": image_b64, "name": getattr(self, "name", "?"), "mode": mode or "photo", "source": "pc"}
        if height_mm:
            p["height_mm"] = float(height_mm)
        if label:
            p["label"] = label
        return self._pub("skill/3dprint/job", p)

    def send_text(self, text):
        """Send a spoken/typed request into JAY's normal pipeline."""
        self.last_request = time.time()
        return self._pub("stt/text", {"text": text, "source": "pc", "name": self.name})

    def set_persona(self, pid):
        return self._pub("config/persona", {"persona": pid}, retain=True)  # same as the dashboard
