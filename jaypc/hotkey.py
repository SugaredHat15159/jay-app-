"""Global hold-to-talk hotkey (pynput). Author: sugaredhat.

Only watches the keyboard; the microphone belongs to audio.Voice.
"""
import sys
import logging

log = logging.getLogger("jaypc.hotkey")


def normalize_key_name(name):
    name = (name or "").lower()
    for k in ("ctrl", "alt", "shift"):
        if name.startswith(k):
            return k
    if name.startswith("cmd") or name.startswith("win"):
        return "cmd"
    return name


def normalize_keycode(char, vk):
    """With Ctrl/Alt held Windows often sends char=None; fall back to the VK code."""
    if char and char.isalnum():
        return char.lower()
    if vk is not None and (65 <= vk <= 90 or 48 <= vk <= 57):
        return chr(vk).lower()
    if char:
        return char.lower()
    return f"vk{vk}" if vk is not None else "?"


def parse_hotkey(spec):
    return {normalize_key_name(p.strip()) for p in (spec or "").split("+") if p.strip()}


def combo_satisfied(pressed, target):
    return bool(target) and target.issubset(pressed)


class HoldHotkey:
    def __init__(self, spec, on_down, on_up, on_status=None):
        self.spec = spec
        self.target = parse_hotkey(spec)
        self.on_down, self.on_up = on_down, on_up
        self.on_status = on_status or (lambda s: None)
        self._pressed = set()
        self._held = False
        self._listener = None

    def _norm(self, key):
        from pynput import keyboard
        if isinstance(key, keyboard.Key):
            return normalize_key_name(key.name)
        return normalize_keycode(getattr(key, "char", None), getattr(key, "vk", None))

    def start(self):
        if self._listener is not None:
            return
        try:
            from pynput import keyboard
        except Exception as exc:
            self.on_status(f"Push-to-talk unavailable: {exc}")
            return
        self._listener = keyboard.Listener(on_press=self._press, on_release=self._release)
        self._listener.daemon = True
        self._listener.start()
        self.on_status(f"Push-to-talk ready (hold {self.spec})")

    def stop(self):
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
        self._listener = None
        if self._held:
            self._held = False
            self.on_up()

    def _press(self, key):
        self._pressed.add(self._norm(key))
        if not self._held and combo_satisfied(self._pressed, self.target):
            self._held = True
            self.on_down()

    def _release(self, key):
        self._pressed.discard(self._norm(key))
        if self._held and not combo_satisfied(self._pressed, self.target):
            self._held = False
            self.on_up()


# ── overlay shortcuts (overlay-v1) ───────────────────────────────────────────
def to_pynput(spec):
    """'ctrl+alt+o' -> '<ctrl>+<alt>+o' (pynput GlobalHotKeys format)."""
    out = []
    for p in (spec or "").lower().split("+"):
        p = p.strip()
        if not p:
            continue
        if p in ("ctrl", "alt", "shift", "cmd", "win"):
            out.append("<cmd>" if p == "win" else f"<{p}>")
        elif len(p) == 1:
            out.append(p)
        else:
            out.append(f"<{p}>")
    return "+".join(out)


class ShortcutKeys:
    """Press-once global shortcuts. Callbacks run on pynput's thread."""

    def __init__(self, mapping, on_status=None):
        self.mapping = {to_pynput(k): fn for k, fn in mapping.items() if k}
        self.on_status = on_status or (lambda s: None)
        self._l = None

    def start(self):
        try:
            from pynput import keyboard
            self._l = keyboard.GlobalHotKeys(self.mapping)
            self._l.daemon = True
            self._l.start()
        except Exception as exc:
            self.on_status(f"Overlay shortcuts unavailable: {exc}")

    def stop(self):
        try:
            if self._l:
                self._l.stop()
        except Exception:
            pass
        self._l = None


# ── keyboard media keys -> JAY's Spotify (media-keys-v1) ────────────────────
MEDIA_VK = {0xB3: "play_pause", 0xB0: "next", 0xB1: "previous", 0xB2: "stop"}
LLKHF_INJECTED = 0x10


class MediaKeys:
    """Watches the keyboard's media keys. decide(name) -> True means 'JAY takes this
    one': on Windows the key is then swallowed so it doesn't also play/pause on the PC.
    Keys the app sends itself (injected) are always left alone."""

    def __init__(self, decide, on_status=None):
        self.decide = decide
        self.on_status = on_status or (lambda s: None)
        self._l = None
        self._eaten = set()

    def start(self):
        if sys.platform != "win32":
            self.on_status("Media key routing is Windows-only")
            return
        try:
            from pynput import keyboard
        except Exception as exc:
            self.on_status(f"Media keys unavailable: {exc}")
            return
        self._l = keyboard.Listener(win32_event_filter=self._filter)
        self._l.daemon = True
        self._l.start()

    def _filter(self, msg, data):
        name = MEDIA_VK.get(getattr(data, "vkCode", 0))
        if not name or (getattr(data, "flags", 0) & LLKHF_INJECTED):
            return True
        down = msg in (0x100, 0x104)                 # WM_KEYDOWN / WM_SYSKEYDOWN
        vk = data.vkCode
        if down:
            take = False
            try:
                take = bool(self.decide(name))
            except Exception:
                take = False
            if take:
                self._eaten.add(vk)
                self._l.suppress_event()
            return True
        if vk in self._eaten:                         # swallow the matching key-up too
            self._eaten.discard(vk)
            self._l.suppress_event()
        return True

    def stop(self):
        try:
            if self._l:
                self._l.stop()
        except Exception:
            pass
        self._l = None
