"""Dictation: put transcribed speech into whatever window has focus.
Author: sugaredhat.  (dictate-v1)

Text goes in by paste (clipboard + Ctrl+V), which handles any characters and
is instant even for long text. The user's clipboard is restored afterwards.
"""
import re
import sys

from PySide6.QtCore import QMimeData, QTimer
from PySide6.QtWidgets import QApplication

WIN = sys.platform == "win32"
VK_CONTROL, VK_V, VK_RETURN = 0x11, 0x56, 0x0D
HELD = (0x10, 0x11, 0x12, 0x5B, 0x5C)        # shift, ctrl, alt, left/right win

_SEND = re.compile(r"(?:\s*[.!?,]\s*|\s+and\s+)send(?: it| that| this)?[.!]?\s*$", re.I)
_SPOKEN = [
    (re.compile(r"\s*\bnew paragraph\b[\s,.]*", re.I), "\n\n"),
    (re.compile(r"\s*\bnew line\b[\s,.]*", re.I), "\n"),
]


def clean(text, drop_final_period=False):
    """Returns (text_to_type, press_enter)."""
    t = (text or "").strip()
    enter = False
    if _SEND.search(t) and len(t.split()) > 1:
        t, enter = _SEND.sub("", t).rstrip(" ,"), True
    for rx, rep in _SPOKEN:
        t = rx.sub(rep, t)
    t = re.sub(r"\n([a-z])", lambda m: "\n" + m.group(1).upper(), t)
    if drop_final_period and t.endswith(".") and not t.endswith(".."):
        t = t[:-1]
    if t and not enter and not t.endswith("\n"):
        t += " "                                  # so the next dictation joins cleanly
    return t, enter


def _keys_held():
    if not WIN:
        return False
    import ctypes
    g = ctypes.windll.user32.GetAsyncKeyState
    return any(g(vk) & 0x8000 for vk in HELD)


def _tap(vk, with_ctrl=False):
    import ctypes
    u = ctypes.windll.user32
    if with_ctrl:
        u.keybd_event(VK_CONTROL, 0, 0, 0)
    u.keybd_event(vk, 0, 0, 0)
    u.keybd_event(vk, 0, 2, 0)
    if with_ctrl:
        u.keybd_event(VK_CONTROL, 0, 2, 0)


def _snapshot(cb):
    md = cb.mimeData()
    copy = QMimeData()
    if md is not None:
        for f in md.formats():
            try:
                copy.setData(f, md.data(f))
            except Exception:
                pass
    return copy


def type_text(text, enter=False, done=None, _tries=0):
    """Paste text into the focused window (GUI thread). Waits for hotkey keys to be let go."""
    if not text and not enter:
        return
    if _keys_held() and _tries < 40:              # up to ~2 s for ctrl/alt to come up
        QTimer.singleShot(50, lambda: type_text(text, enter, done, _tries + 1))
        return
    if not WIN:
        try:
            from pynput.keyboard import Controller, Key
            k = Controller()
            k.type(text)
            if enter:
                k.press(Key.enter); k.release(Key.enter)
        except Exception:
            pass
        if done:
            done()
        return
    cb = QApplication.clipboard()
    old = _snapshot(cb)

    def paste():
        if text:
            _tap(VK_V, with_ctrl=True)
        if enter:
            QTimer.singleShot(60, lambda: _tap(VK_RETURN))
        QTimer.singleShot(450, restore)

    def restore():
        try:
            cb.setMimeData(old)
        except Exception:
            pass
        if done:
            done()

    if text:
        cb.setText(text)
    QTimer.singleShot(40, paste)
