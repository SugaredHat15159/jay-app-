"""Start with Windows: the per-user Run entry, launching quietly into the tray.
Author: sugaredhat.  (autostart-v1)

The installer writes the same value (its "Start JAY when Windows starts" box),
so this switch and the installer always agree.
"""
import os
import sys

KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "JAY PC Agent"
WIN = sys.platform == "win32"


def command():
    """What Windows runs at login."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --tray'
    py = sys.executable
    pyw = os.path.join(os.path.dirname(py), "pythonw.exe")      # no console window in dev
    if WIN and os.path.exists(pyw):
        py = pyw
    return f'"{py}" "{os.path.abspath(sys.argv[0])}" --tray'


APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
# Task Manager's enable/disable lives here (first byte 0x02 = on, 0x03 = off). Using it for the
# Settings switch means a reinstall/update (which rewrites the Run value) keeps your choice,
# and Task Manager -> Startup apps always shows the same state as the switch.


def _approved(winreg):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED) as k:
            data, _ = winreg.QueryValueEx(k, NAME)
            return not (bytes(data)[:1] and bytes(data)[0] & 1)
    except OSError:
        return True                    # no entry = Windows treats it as enabled


def _set_approved(winreg, on):
    data = bytes([0x02 if on else 0x03]) + bytes(11)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, APPROVED, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, NAME, 0, winreg.REG_BINARY, data)


def is_enabled():
    if not WIN:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as k:
            val, _ = winreg.QueryValueEx(k, NAME)
    except OSError:
        return False
    return bool(str(val).strip()) and _approved(winreg)


def set_enabled(on):
    """Returns True if the change stuck."""
    if not WIN:
        return False
    import winreg
    try:
        if on:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, command())
        _set_approved(winreg, on)
        return is_enabled() == bool(on)
    except OSError:
        return False
