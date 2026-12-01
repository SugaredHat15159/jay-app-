"""Windows system actions: lock, sleep, volume, media keys, battery.
Author: sugaredhat.  (pc-verbs-v1)

No extra dependencies: volume and media use the same virtual keys as a
keyboard's media buttons, so Windows shows its normal volume popup.
Each Windows volume key press moves the level by 2%.
"""
import ctypes
import sys

VK = {"mute": 0xAD, "down": 0xAE, "up": 0xAF, "next": 0xB0, "previous": 0xB1, "play_pause": 0xB3}
WIN = sys.platform == "win32"


def _press(vk, n=1):
    u = ctypes.windll.user32
    for _ in range(int(n)):
        u.keybd_event(vk, 0, 0, 0)
        u.keybd_event(vk, 0, 2, 0)        # KEYEVENTF_KEYUP


def lock():
    if not WIN:
        return "lock isn't supported on this OS"
    ctypes.windll.user32.LockWorkStation()
    return "Locked"


def sleep():
    if not WIN:
        return "sleep isn't supported on this OS"
    # SetSuspendState(hibernate=False, force=True, wakeupEventsDisabled=False)
    ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
    return "Sleeping"


def volume_set(pct):
    pct = max(0, min(100, int(pct)))
    if not WIN:
        return "volume isn't supported on this OS"
    _press(VK["down"], 50)                # to 0 (also unmutes)
    _press(VK["up"], round(pct / 2))
    return f"PC volume {pct}%"


def volume_step(up=True, pct=10):
    if not WIN:
        return "volume isn't supported on this OS"
    _press(VK["up" if up else "down"], max(1, round(pct / 2)))
    return "PC volume up" if up else "PC volume down"


def mute():
    if not WIN:
        return "mute isn't supported on this OS"
    _press(VK["mute"])
    return "PC mute toggled"


def unmute():
    if not WIN:
        return "mute isn't supported on this OS"
    _press(VK["up"]); _press(VK["down"])  # any volume key unmutes, level unchanged
    return "PC unmuted"


def media(which):
    if which not in ("play_pause", "next", "previous"):
        return f"unknown media key {which}"
    if not WIN:
        return "media keys aren't supported on this OS"
    _press(VK[which])
    return {"play_pause": "Play/pause", "next": "Next track", "previous": "Previous track"}[which]


class _PowerStatus(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]


def battery():
    """Human sentence about the battery, e.g. 'Battery 72%, charging'."""
    if not WIN:
        return "Battery info isn't available on this OS"
    s = _PowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        return "Couldn't read the battery"
    if s.BatteryFlag & 128:
        return "This PC has no battery"
    pct = s.BatteryLifePercent
    if pct == 255:
        return "Battery level unknown"
    plugged = s.ACLineStatus == 1
    msg = f"Battery {pct}%"
    if plugged:
        msg += ", charging" if pct < 100 else ", plugged in"
    elif s.BatteryLifeTime not in (0xFFFFFFFF, 4294967295):
        h, m = divmod(int(s.BatteryLifeTime) // 60, 60)
        msg += f", about {h}h {m:02d}m left" if h else f", about {m} min left"
    return msg
