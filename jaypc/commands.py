"""pc/command execution: open URLs/apps/scripts, with phrase mappings.
Author: sugaredhat.
"""
import os
import subprocess
import sys
import webbrowser


def norm(s: str) -> str:
    return " ".join((s or "").lower().split())


_TARGET_SUFFIXES = tuple(
    f" on {a}{b}" for a in ("my ", "the ", "this ", "")
    for b in ("computer", "laptop", "pc", "desktop", "machine")
)


def strip_target(key: str) -> str:
    """Drop a trailing 'on my pc' style phrase the server may have left in."""
    for suf in sorted(_TARGET_SUFFIXES, key=len, reverse=True):
        if key.endswith(suf):
            return key[: -len(suf)].strip()
    return key


def resolve_object(obj: str, mappings: list):
    """Mappings first (local before global); else treat it as a website."""
    key = strip_target(norm(obj))
    for m in mappings:
        if norm(m.get("phrase")) == key:
            kind = (m.get("kind") or "url").lower()
            val = m.get("value") or ""
            if kind == "app":
                return {"action": "open_app", "app": val}
            if kind == "script":
                return {"action": "run_script", "script": val}
            return {"action": "open_url", "url": val}
    domain = key.replace(" ", "")
    if domain and "." not in domain:
        domain += ".com"
    return {"action": "open_url", "url": domain}


def execute(payload: dict, mappings: list) -> str:
    action = (payload.get("action") or "").strip().lower()

    if action == "open":
        return execute(resolve_object(payload.get("object", ""), mappings), mappings)

    if action == "open_url":
        url = (payload.get("url") or "").strip()
        if not url:
            return "error: open_url missing url"
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        webbrowser.open(url)
        return f"opened {url}"

    if action == "open_app":
        app = (payload.get("app") or "").strip()
        if not app:
            return "error: open_app missing app"
        try:
            if sys.platform == "win32":
                os.startfile(app)  # noqa: S606
            else:
                subprocess.Popen(["xdg-open", app])
            return f"opened {app}"
        except Exception:
            try:
                subprocess.Popen(app, shell=True)
                return f"opened {app} (shell)"
            except Exception as exc:
                return f"error: {exc}"

    if action == "run_script":
        script = (payload.get("script") or "").strip()
        if not script:
            return "error: run_script missing script"
        try:
            subprocess.Popen(script, shell=True)
            return f"ran {script}"
        except Exception as exc:
            return f"error: {exc}"

    if action == "ping":
        return "pong"

    return f"error: unknown action '{action}'"
