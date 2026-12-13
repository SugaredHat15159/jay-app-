"""Spoken commands the PC handles itself, without a trip to the server.
Author: sugaredhat.  (pc-verbs-v1)

parse(text, pc_name) -> action dict, or None to send the text to JAY as usual.
Everything here is anchored to the whole phrase and needs an explicit target
("the overlay", "my computer", "the whiteboard"), so ordinary requests such as
"turn the volume up" or "mute" still go to the room like before.
"""
import re

_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
          "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
          "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}
_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "main": 1, "primary": 1, "other": "next", "next": "next"}

_LEAD = re.compile(r"^(?:(?:hey|ok|okay)\s+)?(?:jay|nova|jarvis)?\s*,?\s*"
                   r"(?:(?:please|can you|could you|would you|will you|go ahead and)\s+)*")
_TAIL = re.compile(r"\s+(?:please|for me|thanks|thank you|now)$")


def words_to_numbers(t):
    """'fifty five percent' -> '55 percent', 'a hundred' -> '100', 'half' stays."""
    t = re.sub(r"\b(?:a |one )?hundred\b", "100", t)
    def tens(m):
        return str(_TENS[m.group(1)] + (_UNITS.get(m.group(2) or "", 0)))
    t = re.sub(r"\b(" + "|".join(_TENS) + r")(?:[\s-](" + "|".join(k for k in _UNITS if _UNITS[k] < 10) + r"))?\b", tens, t)
    t = re.sub(r"\b(" + "|".join(_UNITS) + r")\b", lambda m: str(_UNITS[m.group(1)]), t)
    return t


def normalize(text):
    t = (text or "").lower().replace("%", " percent")
    t = re.sub(r"[^\w'\s]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = _LEAD.sub("", t).strip()
    for _ in range(2):
        t = _TAIL.sub("", t).strip()
    return words_to_numbers(t)


def _opacity(t):
    if re.search(r"\bhalf\b", t):
        return 50
    m = re.search(r"\b(\d{1,3})\s*(?:percent|per cent)\b", t) or re.search(r"\bopacity (?:to |at |of )?(\d{1,3})\b", t)
    return max(10, min(100, int(m.group(1)))) if m else None


def _monitor(t):
    m = re.search(r"\bon (?:my |the )?(?:monitor|screen|display) (\d)\b", t)
    if m:
        return m.group(1)
    m = re.search(r"\bon (?:my |the )?(first|second|third|fourth|main|primary|other|next) (?:monitor|screen|display)\b", t)
    if m:
        return str(_ORD[m.group(1)])
    return None


def _target_re(pc_name):
    names = ["pc", "computer", "laptop", "desktop", "machine"]
    n = (pc_name or "").strip().lower()
    if n and n.isascii() and n.replace(" ", "").isalnum() and n not in names:
        names.append(re.escape(n))
    return r"(?:my |the |this )?(?:" + "|".join(names) + r")"


_P3_T = r"(?:s ?t ?l|3 ?d ?(?:models?|prints?|printables?|files?|objects?)|printable(?: models?)?)"
_P3_SRC = r"(?:my |the |this |that )?(?:clipboard|picture|image|photo|drawing|sketch|doodle|screenshot|pic)"
_P3 = [re.compile(p) for p in (
    rf"^(?:turn|make|convert|change|transform) {_P3_SRC} (?:into|to|in to) (?:an? )?{_P3_T}\b(.*)$",
    rf"^(?:make|create|generate|build|give)(?: me)? (?:an? )?{_P3_T} (?:of|from|out of|with) {_P3_SRC}\b(.*)$",
    rf"^3 ?d print {_P3_SRC}\b(.*)$",
    rf"^{_P3_SRC} (?:to|into) (?:an? )?{_P3_T}\b(.*)$",
)]


def print3d(t):
    """'turn my clipboard into an stl', 'make a 3d model from my sketch 15 cm tall' (print3d-v1)."""
    if not any(rx.match(t) for rx in _P3):
        return None
    a = {"action": "print3d_clipboard", "say": "Sent your clipboard to JAY for a 3D model",
         "mode": "sketch" if re.search(r"\b(?:sketch|sketches|drawing|drew|doodle|line ?art)\b", t) else "photo"}
    m = re.search(r"\b(\d+(?:\.\d+)?) ?(mm|millimet\w*|cm|centimet\w*|inch\w*|in)\b", t)
    if m:
        k = 1.0 if m.group(2).startswith(("mm", "millimet")) else 10.0 if m.group(2).startswith(("cm", "centimet")) else 25.4
        mm = float(m.group(1)) * k
        if 5 <= mm <= 1000:
            a["height_mm"] = round(mm, 1)
    return a


def parse(text, pc_name=""):
    t = normalize(text)
    if not t or len(t.split()) > 18:
        return None
    PC = _target_re(pc_name)
    OV = r"(?:the |my |this |that )?(?:overlay|overlays|image|picture|reference|tracing)"
    WB = r"(?:the |my |a )?white ?boards?"

    # ── notes on screen ──
    m = re.match(r"^(?:put|pin|stick|leave|write|show) (?:a |up a )?note (?:on (?:my |the )?screen )?"
                 r"(?:saying|that says|which says|reading|that reads|to say)?\s*(.+)$", t) \
        or re.match(r"^note to self\s+(.+)$", t)
    if m and m.group(1).strip():
        body = m.group(1).strip()
        return {"action": "show_text", "title": "Note", "text": body[:1].upper() + body[1:], "pin": True,
                "say": "Note pinned"}

    # ── clipboard picture -> printable STL on JAY (print3d-v1) ──
    p3 = print3d(t)
    if p3:
        return p3

    # ── handoff to another PC / the room (presence-v1) ──
    TO = r"(?:to|over to|onto|on) (?:my |the |our )?([\w][\w' -]{0,30}?)(?: pc| computer)?"
    m = re.match(rf"^(?:send|share|copy|move|give|put) (?:my |the |this )?clipboard {TO}$", t)
    if m:
        return {"action": "handoff", "what": "clipboard", "to": m.group(1).strip(), "say": ""}
    m = re.match(rf"^(?:send|share|move|open|put|throw) (?:this |the |my |current )?(?:tab|page|link|site|website|web page|url) {TO}$", t)
    if m:
        return {"action": "handoff", "what": "tab", "to": m.group(1).strip(), "say": ""}
    m = re.match(rf"^(?:move|send|switch|transfer|take|put|play) (?:the |my |this )?(?:music|spotify|song|track|playback|audio)"
                 rf"(?: back)? {TO}$", t)
    if m:
        return {"action": "handoff", "what": "music", "to": m.group(1).strip(), "say": ""}
    m = re.match(rf"^(?:send|share|move|throw) (?:this|that|it) {TO}$", t)
    if m:
        return {"action": "handoff", "what": "auto", "to": m.group(1).strip(), "say": ""}

    # ── morning brief (presence-v1) ──
    if re.match(r"^(?:give me |what'?s |show me |read me )?(?:my |the |a |today'?s )?(?:morning |daily )?(?:brief|briefing|rundown)"
                r"(?: for today)?$", t) or t in ("what's today look like", "what does today look like"):
        return {"action": "brief", "say": ""}

    # ── typing (dictate-v1) ──
    m = re.match(r"^(?:type|dictate|write)(?: out| in| this)?[\s:]+(?!of\b|a note\b)(.+)$", t)
    if m and len(m.group(1).split()) >= 1:
        raw = re.sub(r"^\s*(?:(?:hey|ok|okay)\s+)?(?:jay|nova|jarvis)?[\s,]*", "", text or "", flags=re.I).strip()
        raw = re.sub(r"^(?:please\s+)?(?:type|dictate|write)(?:\s+(?:out|in|this))?[\s:,]+", "", raw, flags=re.I)
        return {"action": "type", "text": raw or m.group(1), "say": ""}

    # ── closing ──
    if re.match(r"^(?:close|hide|remove|clear|dismiss|get rid of|take down) (?:all )?(?:the |my |all )?"
                r"(?:notes?|cards?)(?: off (?:my |the )?screen)?$", t):
        return {"action": "overlay_close", "which": "cards", "say": "Cleared"}
    if re.match(rf"^(?:close|hide|remove|get rid of|take down|turn off) {WB}$", t):
        return {"action": "overlay_close", "which": "whiteboard", "say": "Whiteboard closed"}
    if re.match(rf"^(?:close|hide|remove|get rid of|take down|turn off) (?:all )?{OV}(?: off (?:my |the )?screen)?$", t) \
            or re.match(r"^(?:close|clear) (?:everything|all) (?:on|off) (?:my |the )?screen$", t):
        which = "all" if re.search(r"\b(?:overlays|everything|all)\b", t) else "image"
        return {"action": "overlay_close", "which": which, "say": "Overlay closed"}

    # ── lock / unlock overlays (before computer lock) ──
    m = re.match(rf"^(un)?lock {OV}$", t) or re.match(rf"^(un)?lock {WB}$", t)
    if m:
        which = "whiteboard" if "board" in t else "image"
        return {"action": "overlay_lock", "which": which, "locked": not m.group(1),
                "say": ("Unlocked" if m.group(1) else "Locked") + (" the whiteboard" if which == "whiteboard" else " the overlay")}
    m = re.match(rf"^make {OV} (click ?through|clickable|interactive)$", t)
    if m:
        through = "through" in m.group(1)
        return {"action": "overlay_lock", "which": "image", "locked": through,
                "say": "Overlay is click-through" if through else "Overlay is clickable"}

    # ── opacity ──
    if re.search(r"\b(?:overlay|image|picture|whiteboard|board)\b", t) and re.search(r"\b(?:opacity|percent|see ?through|transparent|half)\b", t) \
            and not re.search(r"\bclipboard\b", t) and re.match(r"^(?:set|make|change|turn|put)\b", t):
        v = _opacity(t)
        if v is None and re.search(r"\bmore (?:see ?through|transparent)\b", t):
            v = 30
        if v is not None:
            which = "whiteboard" if "board" in t else "image"
            return {"action": "overlay_opacity", "which": which, "value": v, "say": f"Opacity {v}%"}

    # ── whiteboard ──
    if re.match(rf"^(?:open|show|start|bring up|pull up|give me|get) {WB}(?: .*)?$", t) or re.match(rf"^{WB}(?: .*)?$", t):
        a = {"action": "whiteboard", "say": "Whiteboard open"}
        if re.search(r"\bclipboard\b", t):
            a["clipboard"] = True
        mon = _monitor(t)
        if mon:
            a["monitor"] = mon
        for bg in ("paper", "dim", "clear"):
            if re.search(rf"\b{bg}\b", t):
                a["background"] = bg
        if re.search(r"\b(?:black|board|chalk|dark)\b", t.replace("whiteboard", "").replace("white board", "")):
            a["background"] = "board"
        return a

    # ── clipboard image overlay ──
    if re.search(r"\bclipboard\b", t) and re.match(
            r"^(?:overlay|show|put|pin|trace|display|throw|bring up|pull up|float|stick|paste|open|reference)\b", t):
        a = {"action": "overlay_clipboard", "say": "Clipboard on screen"}
        v = _opacity(t)
        tracing = t.startswith("trace") or re.search(r"\b(?:trace|tracing)\b", t)
        if v is None and tracing:
            v = 50
        if v is not None:
            a["opacity"] = v
        if tracing or re.search(r"\b(?:lock(?:ed)?|click ?through)\b", t):
            a["locked"] = True
        mon = _monitor(t)
        if mon:
            a["monitor"] = mon
        return a
    if re.match(r"^(?:open|show|overlay|put up) (?:an |a )?(?:image|picture) (?:file|from (?:a |my )?files?)$", t):
        return {"action": "overlay_image", "say": "Pick an image"}

    # ── computer ──
    if re.match(rf"^lock {PC}$", t) or re.match(r"^lock (?:my |the )?(?:screen|workstation)$", t):
        return {"action": "system", "op": "lock", "say": "Locking"}
    if re.match(rf"^(?:put|send) {PC} to sleep$", t) or re.match(rf"^(?:sleep|suspend) {PC}$", t) \
            or re.match(rf"^{PC} (?:go )?to sleep$", t):
        return {"action": "system", "op": "sleep", "say": "Going to sleep"}
    if re.match(rf"^unmute {PC}(?: volume| sound| audio)?$", t):
        return {"action": "system", "op": "unmute", "say": "PC unmuted"}
    if re.match(rf"^mute {PC}(?: volume| sound| audio)?$", t):
        return {"action": "system", "op": "mute", "say": "PC muted"}
    m = re.match(rf"^(?:set |turn |put |change )?{PC} (?:volume|sound) (?:to |at )?(\d{{1,3}})(?: percent)?$", t) \
        or re.match(rf"^(?:set |turn |put |change )?(?:the )?volume (?:on |of )?{PC} (?:to |at )?(\d{{1,3}})(?: percent)?$", t) \
        or re.match(rf"^(?:set |turn |put |change )(?:the )?volume (?:to |at )?(\d{{1,3}})(?: percent)? on {PC}$", t)
    if m:
        v = max(0, min(100, int(m.group(1))))
        return {"action": "system", "op": "volume", "value": v, "say": f"PC volume {v}%"}
    m = re.match(rf"^turn {PC}(?: volume| sound)? (up|down)$", t) \
        or re.match(rf"^turn (up|down) {PC}(?: volume| sound)?$", t) \
        or re.match(rf"^{PC} (?:volume|sound) (up|down)$", t) \
        or re.match(rf"^turn (?:the )?volume (up|down) on {PC}$", t)
    if m:
        return {"action": "system", "op": "volume_up" if m.group(1) == "up" else "volume_down",
                "say": f"PC volume {m.group(1)}"}
    if re.match(r"^(?:take |grab |capture |get )?(?:a |me a )?screen ?shot(?: of (?:my |the |this )?(?:screen|pc|computer|laptop|desktop))?$", t) \
            or re.match(rf"^screen ?shot {PC}$", t):
        return {"action": "system", "op": "screenshot", "say": "Screenshot saved"}
    if re.search(r"\bbattery\b", t) and len(t.split()) <= 9 and re.match(
            r"^(?:what'?s|what is|how'?s|how is|how much|check|show|tell me)?\s*(?:my |the |this )?(?:pc'?s? |computer'?s? |laptop'?s? )?"
            r"battery(?: level| life| left| percentage| at| status)?(?: is (?:left|there))?(?: on (?:my |the |this )?\w+)?$", t):
        return {"action": "system", "op": "battery", "say": ""}
    return None
