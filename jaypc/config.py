"""Config + data paths for the JAY PC Agent. Author: sugaredhat.

Settings live in config.ini in the app data dir. Older config files from the
previous app are read as-is; missing keys get sensible defaults.
"""
import configparser
import json
import logging
import os
import sys
from pathlib import Path

log = logging.getLogger("jaypc.config")

DEFAULT_HOST = "100.119.255.57"

DEFAULTS = {
    "broker": {"host": DEFAULT_HOST, "port": "1884", "username": "jay-agent", "password": ""},
    "agent": {
        "name": "laptop",
        "client_id": "jay-pc-agent-laptop",
        # voice input
        "ww_enabled": "true",
        "ww_listen": "both",          # both | jay | nova
        "ww_sensitivity": "5",        # 1 (strict) .. 10 (eager)
        "wake_sound": "true",
        "ptt_enabled": "true",
        "hotkey": "ctrl+alt+j",
        "input_device": "",
        # voice output
        "reply_mode": "pc",           # pc | all | off
        "orb_mode": "pc",             # pc | all | off
        "orb_pos": "right",           # right | bottom-right | top-right | left
        # on-screen (overlay-v1)
        "card_mode": "pc",            # reply cards: pc | all | off
        "card_pos": "top-right",      # top-right | top-center | top-left | bottom-right | bottom-center | bottom-left
        "card_scope": "pc",           # remembered pc | all while cards are switched off
        "card_monitor": "cursor",     # cursor | primary | 1 | 2 ..
        "card_seconds": "auto",       # auto | 5 | 10 | 20 | 30 | 60
        "card_when_open": "false",    # also show cards while the JAY window is in front
        "local_cmds": "true",         # pc-verbs-v1: handle overlay/lock/volume/etc. on this PC
        "dict_enabled": "true",       # dictate-v1: hold a key, speak, it types
        "dict_key": "ctrl+alt+d",
        "dict_no_period": "false",    # leave off the final full stop
        "media_keys": "smart",        # media-keys-v1: pc | smart | jay
        "dnd_auto": "true",           # presence-v1: go quiet during calls / fullscreen
        "dnd_manual": "false",        # quiet mode switched on by hand (tray)
        "followup": "questions",      # followup-v1: questions | always | off
        "brief_on_unlock": "true",    # first unlock of the day shows a short brief
        "send_metrics": "true",       # metrics-v1: CPU/RAM/disk/battery/events to JAY for history + alerts
        "last_brief": "",
        "overlay_keys": "true",
        "key_overlay": "ctrl+alt+o",  # clipboard image overlay on/off
        "key_board": "ctrl+alt+w",    # whiteboard on/off
        "key_lock": "ctrl+alt+l",     # lock/unlock (click-through) all overlays
        "key_print3d": "ctrl+alt+3",  # print3d-v1: clipboard picture -> STL on JAY
        "print3d_dir": "",            # where STLs land (blank = Downloads\\JAY 3D)
        "print3d_open": "true",       # show the new STL in Explorer when it arrives
        # privacy / control
        "screen_enabled": "true",
        "control_enabled": "false",
        # app
        "background": "true",
    },
    "stt": {"url": f"http://{DEFAULT_HOST}:8080/api/stt"},
    "web": {"url": f"http://{DEFAULT_HOST}:8080/"},
    "ui": {"theme": "dark"},
}


def data_dir() -> Path:
    if getattr(sys, "frozen", False):
        if sys.platform == "win32":
            base = Path(os.environ.get("APPDATA", Path.home())) / "JAY-PC-Agent"
        else:
            base = Path.home() / ".local" / "share" / "jay-pc-agent"
    else:
        base = Path(__file__).resolve().parent.parent
    base.mkdir(parents=True, exist_ok=True)
    return base


def resource_dir() -> Path:
    """Where bundled files live (PyInstaller _MEIPASS or the source tree)."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


DATA_DIR = data_dir()
CONFIG_PATH = DATA_DIR / "config.ini"
MAPPINGS_PATH = DATA_DIR / "mappings.json"


class Config:
    """Thin wrapper over ConfigParser with typed getters."""

    def __init__(self, path: Path = CONFIG_PATH):
        self.path = path
        self.cp = configparser.ConfigParser()
        if path.exists():
            try:
                self.cp.read(path, encoding="utf-8")
            except Exception as exc:
                log.warning("config.ini unreadable (%s); using defaults", exc)
        self._migrate()
        for sec, vals in DEFAULTS.items():
            if sec not in self.cp:
                self.cp[sec] = {}
            for k, v in vals.items():
                if k not in self.cp[sec]:
                    self.cp[sec][k] = v

    def _migrate(self):
        a = self.cp["agent"] if "agent" in self.cp else None
        if a is None:
            return
        # old app: single wake word + tts_enabled flag
        if "ww_listen" not in a and "ww_word" in a:
            w = a.get("ww_word", "hey_jay")
            a["ww_listen"] = "nova" if w == "hey_nova" else "both"
        if "reply_mode" not in a and "tts_enabled" in a:
            a["reply_mode"] = "pc" if a.get("tts_enabled", "false").lower() == "true" else "off"

    # typed access
    def get(self, sec, key, default=""):
        try:
            return self.cp[sec].get(key, default)
        except KeyError:
            return default

    def flag(self, sec, key):
        return str(self.get(sec, key, "false")).strip().lower() in ("1", "true", "yes", "on")

    def num(self, sec, key, default=0):
        try:
            return int(float(self.get(sec, key, default)))
        except (TypeError, ValueError):
            return default

    def set(self, sec, key, value):
        if sec not in self.cp:
            self.cp[sec] = {}
        if isinstance(value, bool):
            value = "true" if value else "false"
        self.cp[sec][key] = str(value)

    def save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                self.cp.write(f)
        except Exception as exc:
            log.error("Could not save config: %s", exc)

    # convenience
    @property
    def name(self):
        return self.get("agent", "name", "laptop") or "laptop"

    @property
    def web_url(self):
        u = (self.get("web", "url") or "").strip()
        if not u:
            u = f"http://{self.get('broker', 'host', DEFAULT_HOST)}:8080/"
        return u if u.endswith("/") else u + "/"

    @property
    def stt_url(self):
        u = (self.get("stt", "url") or "").strip()
        return u or self.web_url + "api/stt"


DEFAULT_MAPPINGS = [
    {"phrase": "youtube", "kind": "url", "value": "youtube.com"},
    {"phrase": "github", "kind": "url", "value": "github.com"},
    {"phrase": "gmail", "kind": "url", "value": "mail.google.com"},
    {"phrase": "spotify", "kind": "app", "value": "spotify"},
    {"phrase": "notepad", "kind": "app", "value": "notepad"},
    {"phrase": "calculator", "kind": "app", "value": "calc"},
]


def load_mappings() -> list:
    if MAPPINGS_PATH.exists():
        try:
            data = json.loads(MAPPINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception as exc:
            log.warning("Bad mappings.json: %s", exc)
    save_mappings(DEFAULT_MAPPINGS)
    return list(DEFAULT_MAPPINGS)


def save_mappings(mappings: list):
    try:
        MAPPINGS_PATH.write_text(json.dumps(mappings, indent=2), encoding="utf-8")
    except Exception as exc:
        log.error("Could not save mappings: %s", exc)
