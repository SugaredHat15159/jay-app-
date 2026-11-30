"""JAY PC Agent — talk to Jay and Nova from your PC.
Author: sugaredhat (SugaredHat15159).

Entry point. The CI build stamps the version below from the git tag.
"""
import logging
import logging.handlers
import os
import sys
from urllib.parse import urlsplit

__version__ = "0.1.0"

from jaypc.config import CONFIG_PATH, DATA_DIR, Config  # noqa: E402


def _setup_logging():
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    root = logging.getLogger(); root.setLevel(logging.INFO)
    sh = logging.StreamHandler(); sh.setFormatter(fmt); root.addHandler(sh)
    try:
        fh = logging.handlers.RotatingFileHandler(DATA_DIR / "jay-pc-agent.log", maxBytes=512_000,
                                                  backupCount=2, encoding="utf-8")
        fh.setFormatter(fmt); root.addHandler(fh)
    except Exception:
        pass


_MUTEX = None


def _single_instance():
    """Named mutex: lets the installer close us during updates and stops a second copy."""
    global _MUTEX
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        _MUTEX = ctypes.windll.kernel32.CreateMutexW(None, False, "JayPcAgentMutex")
        return ctypes.windll.kernel32.GetLastError() != 183   # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def main():
    _setup_logging()
    first_copy = _single_instance()
    cfg = Config()
    if not CONFIG_PATH.exists():
        cfg.save()

    # The dashboard is http on a Tailscale IP; let its in-page mic work.
    flags = [f for f in os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").split() if f]
    flags.append("--autoplay-policy=no-user-gesture-required")
    parts = urlsplit(cfg.web_url)
    if parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1"):
        flags.append(f"--unsafely-treat-insecure-origin-as-secure=http://{parts.netloc}")
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(dict.fromkeys(flags))

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox
    try:
        QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    except Exception:
        pass
    app = QApplication(sys.argv)
    app.setApplicationName("JAY PC Agent")
    app.setQuitOnLastWindowClosed(False)

    from jaypc.ui import theme
    from jaypc.ui.window import MainWindow
    app.setWindowIcon(theme.persona_icon(64))
    app.setStyleSheet(theme.build_qss(cfg.get("ui", "theme", "dark")))
    if not first_copy:
        QMessageBox.information(None, "JAY", "JAY is already running — look for it in the system tray.")
        return 0
    win = MainWindow(cfg, __version__)
    if "--tray" in sys.argv and win.tray:
        win.hide()
    else:
        win.show()
    if not cfg.get("broker", "password"):
        win.show_page("Settings")
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
