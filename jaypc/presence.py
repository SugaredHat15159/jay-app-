"""Who's at this PC, what it's doing, and PC-to-PC handoff helpers.
Author: sugaredhat.  (presence-v1)

Everything here is plain ctypes / winreg, so no extra dependencies.
On non-Windows the functions return harmless defaults.
"""
import base64
import ctypes
import os
import re
import socket
import sys
import time

WIN = sys.platform == "win32"
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe", "vivaldi.exe",
            "arc.exe", "librewolf.exe", "waterfox.exe", "zen.exe"}
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def hostname():
    try:
        return socket.gethostname()
    except Exception:
        return ""


# ── idle / at-the-keyboard ───────────────────────────────────────────────────
class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def idle_seconds():
    """Seconds since the last key press or mouse move on this PC."""
    if not WIN:
        return 0.0
    li = _LASTINPUTINFO(); li.cbSize = ctypes.sizeof(li)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
        return 0.0
    now = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
    return max(0.0, ((now - li.dwTime) & 0xFFFFFFFF) / 1000.0)


# ── foreground window ────────────────────────────────────────────────────────
class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", _RECT), ("rcWork", _RECT), ("dwFlags", ctypes.c_ulong)]


def foreground():
    """(exe_name, pid, is_fullscreen) of the window you're looking at."""
    if not WIN:
        return "", 0, False
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return "", 0, False
    pid = ctypes.c_ulong()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    exe = ""
    h = k.OpenProcess(0x1000, False, pid.value)          # PROCESS_QUERY_LIMITED_INFORMATION
    if h:
        buf = ctypes.create_unicode_buffer(520); n = ctypes.c_ulong(520)
        if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            exe = os.path.basename(buf.value).lower()
        k.CloseHandle(h)
    cls = ctypes.create_unicode_buffer(128)
    u.GetClassNameW(hwnd, cls, 128)
    full = False
    if cls.value not in SHELL_CLASSES:
        r = _RECT(); u.GetWindowRect(hwnd, ctypes.byref(r))
        mon = u.MonitorFromWindow(hwnd, 2)                  # MONITOR_DEFAULTTONEAREST
        mi = _MONITORINFO(); mi.cbSize = ctypes.sizeof(mi)
        if mon and u.GetMonitorInfoW(mon, ctypes.byref(mi)):
            m = mi.rcMonitor
            full = r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom
    return exe, pid.value, full


# ── microphone in use by another app (calls) ─────────────────────────────────
_MIC_KEY = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"


def mic_users(ignore=()):
    """Apps that have the microphone open right now (Windows records this for the privacy icon)."""
    if not WIN:
        return []
    import winreg
    ignore = [i.lower() for i in ignore if i]
    out = []

    def scan(path):
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        except OSError:
            return
        i = 0
        while True:
            try:
                name = winreg.EnumKey(key, i)
            except OSError:
                break
            i += 1
            if name == "NonPackaged":
                scan(path + "\\NonPackaged")
                continue
            try:
                sub = winreg.OpenKey(key, name)
                start = winreg.QueryValueEx(sub, "LastUsedTimeStart")[0]
                stop = winreg.QueryValueEx(sub, "LastUsedTimeStop")[0]
            except OSError:
                continue
            if start and not stop:
                app = name.replace("#", "\\").split("\\")[-1].lower()
                if not any(x in name.lower() for x in ignore):
                    out.append(app)
    scan(_MIC_KEY)
    return out


def own_names():
    """Names that identify this app in the mic list, so our own wake word isn't 'a call'."""
    exe = os.path.basename(sys.executable).lower()
    return [exe, "jay pc agent"] + (["python.exe", "pythonw.exe"] if exe.startswith("python") else [])


# ── battery (structured) ─────────────────────────────────────────────────────
def battery_info():
    """(percent, plugged_in) or None when there's no battery."""
    if not WIN:
        return None
    from .system import _PowerStatus
    s = _PowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        return None
    if s.BatteryFlag & 128 or s.BatteryLifePercent == 255:
        return None
    return int(s.BatteryLifePercent), s.ACLineStatus == 1


# ── handoff helpers ──────────────────────────────────────────────────────────
URL_RX = re.compile(r"^(?:https?://|about:|file:|[\w-]+(?:\.[\w-]+)+(?::\d+)?(?:/|$))\S*$", re.I)


def looks_like_url(t):
    t = (t or "").strip()
    return bool(t) and " " not in t and len(t) < 4000 and bool(URL_RX.match(t))


def image_to_payload(img, max_side=2600):
    """QImage -> base64 PNG string (shrunk if huge so the message stays small)."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    if max(img.width(), img.height()) > max_side:
        img = img.scaled(max_side, max_side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    ba = QByteArray(); buf = QBuffer(ba); buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG"); buf.close()
    return base64.b64encode(bytes(ba)).decode("ascii")


def payload_to_image(b64):
    from PySide6.QtGui import QImage
    return QImage.fromData(base64.b64decode(b64), "PNG")


def open_spotify():
    """Start (or focus) the Spotify desktop app."""
    try:
        if WIN:
            os.startfile("spotify:")                       # noqa: S606 - protocol handler
        else:
            import subprocess
            subprocess.Popen(["spotify"])
        return True
    except Exception:
        return False


# ── morning brief from JAY's retained skill states ───────────────────────────
def compose_brief(weather, alarms, timers, now=None):
    now = now or time.localtime()
    h = now.tm_hour
    hello = "Good morning" if h < 12 else ("Good afternoon" if h < 18 else "Good evening")
    parts = [hello + "."]
    locs = (weather or {}).get("locations") or []
    w = locs[0] if locs else None
    if w and w.get("temperature") is not None and not w.get("error"):
        u = (weather or {}).get("unit_short") or "F"
        s = f"{(w.get('location') or '').split(',')[0]}: {w.get('temperature')}°{u}"
        if w.get("description"):
            s += f", {str(w['description']).lower()}"
        if w.get("max_temp") is not None and w.get("min_temp") is not None:
            s += f", high {w['max_temp']} / low {w['min_temp']}"
        if w.get("chance_of_rain") not in (None, "", 0, "0"):
            s += f", {w['chance_of_rain']}% chance of rain"
        parts.append(s.strip(": ") + ".")
    al = [a for a in ((alarms or {}).get("alarms") or []) if a.get("status") in ("scheduled", "ringing")]
    al.sort(key=lambda a: a.get("alarm_time") or "")
    if al:
        def fmt(a):
            t = (a.get("alarm_time_text") or "")[-8:].lstrip("0").strip()
            return f"{a['name']} at {t}" if a.get("name") else t
        parts.append("Alarms: " + ", ".join(fmt(a) for a in al[:3]) + ("…" if len(al) > 3 else "") + ".")
    tm = [t for t in ((timers or {}).get("timers") or []) if t.get("status") in ("scheduled", "ringing")]
    if tm:
        parts.append(f"{len(tm)} timer{'s' if len(tm) != 1 else ''} running.")
    if len(parts) == 1:
        parts.append("Nothing scheduled.")
    return " ".join(parts)
