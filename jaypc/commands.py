"""pc/command execution: open URLs/apps/scripts, with phrase mappings.
Author: sugaredhat.
"""
import os
import re
import subprocess
import sys
import threading
import time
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
            if kind == "workflow":
                return {"action": "workflow", "steps": val, "name": m.get("phrase", "")}
            return {"action": "open_url", "url": val}
    domain = key.replace(" ", "")
    if domain and "." not in domain:
        domain += ".com"
    return {"action": "open_url", "url": domain}


# ── workflows (workflow-v1) ──────────────────────────────────────────────────
# A workflow mapping's value is a list of steps separated by ';' or new lines:
#   github ; app:code ; localhost:3000 ; wait 2 ; close discord
# A step can be another phrase from your mappings, 'app:' / 'url:' / 'script:',
# 'wait N' (seconds), 'close <app>', or just a website / app / path.
_PATHY = re.compile(r"^[a-z]:\\|\.(?:exe|lnk|appref-ms|msc)$", re.I)


def split_steps(value):
    return [p.strip() for p in re.split(r"[;\n]+", value or "") if p.strip()]


def step_payload(step, mappings, depth=0):
    """One workflow step -> a payload for execute(), or ('wait', s) / ('close', name)."""
    low = step.strip()
    m = re.match(r"^(?:wait|pause|sleep)\s+(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds?)?$", low, re.I)
    if m:
        return ("wait", min(60.0, float(m.group(1))))
    m = re.match(r"^(?:close|kill|quit)\s*:?\s+(.+)$", low, re.I)
    if m:
        return ("close", m.group(1).strip())
    m = re.match(r"^(app|url|script|site|web)\s*:\s*(.+)$", low, re.I)
    if m:
        kind, val = m.group(1).lower(), m.group(2).strip()
        if kind == "app":
            return {"action": "open_app", "app": val}
        if kind == "script":
            return {"action": "run_script", "script": val}
        return {"action": "open_url", "url": val}
    key = norm(low)
    for mm in mappings:                                  # another phrase you already set up
        if norm(mm.get("phrase")) == key:
            kind = (mm.get("kind") or "url").lower()
            if kind == "workflow":
                if depth >= 2:
                    return None
                return {"action": "workflow", "steps": mm.get("value", ""), "depth": depth + 1}
            return resolve_object(low, mappings)
    if low.lower().startswith(("http://", "https://")):
        return {"action": "open_url", "url": low}
    if re.match(r"^(?:localhost|\d{1,3}(?:\.\d{1,3}){3})(?::\d+)?(?:/\S*)?$", low, re.I):
        return {"action": "open_url", "url": "http://" + low}         # local dev servers are plain http
    if re.match(r"^[\w.-]+\.[a-z]{2,}(?::\d+)?(?:/\S*)?$", low, re.I) and not low.lower().endswith(
            (".exe", ".lnk", ".bat", ".cmd", ".ps1", ".msc")):
        return {"action": "open_url", "url": low}
    if low.lower().endswith((".bat", ".cmd", ".ps1")):
        return {"action": "run_script", "script": low}
    if _PATHY.search(low) or "\\" in low:
        return {"action": "open_app", "app": low}
    if " " not in low and "." in low:
        return {"action": "open_url", "url": low}
    return {"action": "open_app", "app": low}


def close_app(name):
    exe = name.strip().strip('"')
    if sys.platform == "win32":
        if not exe.lower().endswith(".exe"):
            exe += ".exe"
        r = subprocess.run(["taskkill", "/IM", exe, "/F"], capture_output=True, text=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return f"closed {exe}" if r.returncode == 0 else f"{exe} wasn't running"
    r = subprocess.run(["pkill", "-f", exe], capture_output=True)
    return f"closed {exe}" if r.returncode == 0 else f"{exe} wasn't running"


def run_workflow(value, mappings, depth=0, gap=0.4, log=None):
    """Run steps in order (call from a background thread). Returns a list of results."""
    results = []
    for step in split_steps(value):
        p = step_payload(step, mappings, depth)
        if p is None:
            res = f"skipped {step} (too deeply nested)"
        elif isinstance(p, tuple) and p[0] == "wait":
            time.sleep(p[1]); res = f"waited {p[1]:g}s"
        elif isinstance(p, tuple) and p[0] == "close":
            res = close_app(p[1])
        elif p.get("action") == "workflow":
            res = "; ".join(run_workflow(p["steps"], mappings, p.get("depth", depth + 1), gap, log))
        else:
            res = execute(p, mappings)
            time.sleep(gap)
        results.append(res)
        if log:
            log(res)
    return results


def find_workflow(text, mappings):
    """'start my dev setup' / 'game mode' -> the matching workflow mapping, or None."""
    t = re.sub(r"[^\w\s']", " ", (text or "").lower())
    t = " ".join(t.split())
    t = re.sub(r"^(?:(?:hey|ok|okay)\s+)?(?:jay|nova|jarvis)?\s*(?:please\s+)?", "", t).strip()
    flows = [m for m in mappings if (m.get("kind") or "").lower() == "workflow" and m.get("phrase")]
    if not flows:
        return None
    m = re.match(r"^(?:start|launch|run|open|begin|load|kick off|set up|fire up|switch to|go to|enter|activate)"
                 r"(?: up)?\s+(?:my |the |a )?(.+?)$", t)
    cands = [t]
    if m:
        body = m.group(1)
        cands += [body, re.sub(r"\s+(?:workflow|mode|setup|routine)$", "", body)]
    cands += [re.sub(r"\s+(?:workflow|routine)$", "", c) for c in list(cands)]
    for c in cands:
        for f in flows:
            if norm(f["phrase"]) == norm(c):
                return f
    return None


def execute(payload: dict, mappings: list) -> str:
    action = (payload.get("action") or "").strip().lower()

    if action == "workflow":
        steps = split_steps(payload.get("steps", ""))
        if not steps:
            return "error: workflow has no steps"
        threading.Thread(target=run_workflow, args=(payload.get("steps", ""), mappings,
                                                     payload.get("depth", 0)), daemon=True).start()
        return f"running {payload.get('name') or 'workflow'} ({len(steps)} steps)"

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
            if script.lower().endswith(".ps1") and sys.platform == "win32":
                subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script])
            else:
                subprocess.Popen(script, shell=True)
            return f"ran {script}"
        except Exception as exc:
            return f"error: {exc}"

    if action == "ping":
        return "pong"

    return f"error: unknown action '{action}'"
