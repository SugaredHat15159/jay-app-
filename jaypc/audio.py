"""Voice for the JAY PC Agent: mic, wake words, capture, STT and reply playback.
Author: sugaredhat.

One thread owns the microphone. It feeds openWakeWord (both 'hey jay' and
'hey nova' at once), and when a wake word fires, the Talk button is pressed or
the push-to-talk key is held, the same stream is recorded until you stop
talking. Nothing else ever opens the mic, so features can't fight over it.

End of speech is decided against a noise floor learned while idle, so it works
the same on a quiet headset and a noisy laptop mic.

Heavy imports (sounddevice, openwakeword, requests) happen inside threads so
this module imports anywhere.
"""
import io
import logging
import os
import queue
import threading
import time
import wave

import numpy as np
from PySide6.QtCore import QObject, Signal

from .config import resource_dir

log = logging.getLogger("jaypc.audio")

SAMPLE_RATE = 16000
CHUNK = 1280                      # 80 ms, openWakeWord's frame size
FRAME_S = CHUNK / SAMPLE_RATE

WAKE_WORDS = {"hey_jay": "jay", "hey_nova": "nova"}     # model key -> persona id
LISTEN_SETS = {"both": ["hey_jay", "hey_nova"], "jay": ["hey_jay"], "nova": ["hey_nova"]}


# ── pure helpers (unit-tested) ───────────────────────────────────────────────
def sensitivity_to_threshold(s):
    """1 (strict) .. 10 (eager)  ->  detection threshold 0.80 .. 0.485."""
    s = max(1, min(10, int(s)))
    return round(0.80 - (s - 1) * 0.035, 3)


def model_key(name):
    """Map an openWakeWord prediction key (file stem) to our wake key."""
    n = os.path.basename(str(name)).lower()
    for k in WAKE_WORDS:
        if n.startswith(k):
            return k
    return n


def rms(frame):
    if frame is None or len(frame) == 0:
        return 0.0
    f = frame.astype(np.float32)
    return float(np.sqrt(np.mean(f * f)))


class NoiseFloor:
    """Slow-moving estimate of background level while nobody is talking."""

    def __init__(self, start=200.0):
        self.value = start

    def update(self, r):
        # only learn from frames that look like background, not speech
        if r < self.value * 2.5 or self.value < 60:
            a = 0.03 if r > self.value else 0.08
            self.value = max(30.0, self.value + (r - self.value) * a)
        return self.value


class Endpointer:
    """Feed per-frame RMS; says when the utterance is over.

    feed() returns None (keep going), 'done' (speech then silence, or max length)
    or 'nothing' (no speech started within start_timeout).
    """

    def __init__(self, floor, start_timeout=4.0, quiet_ms=850, max_s=12.0, ignore_s=0.25):
        self.speak_th = max(floor * 3.0, floor + 250.0, 350.0)
        self.stop_th = self.speak_th * 0.6
        self.start_timeout, self.quiet_s, self.max_s, self.ignore_s = start_timeout, quiet_ms / 1000.0, max_s, ignore_s
        self.t = 0.0
        self.started = False
        self.quiet = 0.0
        self.voiced = 0.0

    def feed(self, r, dt=FRAME_S):
        self.t += dt
        if self.t <= self.ignore_s:          # skip the wake chime / key click
            return None
        if not self.started:
            if r >= self.speak_th:
                self.voiced += dt
                if self.voiced >= 0.16:
                    self.started = True
            else:
                self.voiced = 0.0
            if not self.started and self.t >= self.start_timeout:
                return "nothing"
        else:
            self.quiet = self.quiet + dt if r < self.stop_th else 0.0
            if self.quiet >= self.quiet_s:
                return "done"
        if self.t >= self.max_s:
            return "done" if self.started else "nothing"
        return None


def frames_to_wav(frames, sample_rate=SAMPLE_RATE):
    if not frames:
        return None
    pcm = np.concatenate(frames).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


MODEL_FILES = {"hey_jay": "hey_jay.onnx", "hey_nova": "hey_nova.onnx"}


def resolve_model_path(key):
    fname = MODEL_FILES.get(key, key + ".onnx")
    for d in (resource_dir() / "ww_models",):
        p = d / fname
        if p.is_file():
            return str(p)
    try:
        import openwakeword
        p = os.path.join(os.path.dirname(openwakeword.__file__), "resources", "models", fname)
        if os.path.isfile(p):
            return p
    except Exception:
        pass
    return key


# ── microphone + wake word + capture ─────────────────────────────────────────
class Voice(QObject):
    state = Signal(str)       # off | listening | capturing | thinking | idle | error
    status = Signal(str)      # human-readable log line
    heard = Signal(str)       # transcribed request text
    dictated = Signal(str)    # dictate-v1: transcribed text to type, not a request
    woke = Signal(str)        # persona id of the wake word that fired
    level = Signal(float)     # mic level 0..1 (~12 Hz)
    wake_sound = Signal()     # ask the player for the listening chime

    def __init__(self):
        super().__init__()
        self.wake_enabled = False
        self.words = LISTEN_SETS["both"]
        self.threshold = sensitivity_to_threshold(5)
        self.device = None
        self.stt_url = ""
        self.chime = True
        self._thread = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._capture = None          # None | "auto" | "ptt"
        self._ptt_released = False
        self._purpose = "ask"          # ask | dictate
        self._follow = False
        self._muted_until = 0.0
        self.floor = NoiseFloor()
        self._state = "off"

    # ── control (GUI thread) ─────────────────────────────────────────────────
    def configure(self, *, wake_enabled, listen, sensitivity, device, stt_url, chime):
        words = LISTEN_SETS.get(listen, LISTEN_SETS["both"])
        restart = (wake_enabled != self.wake_enabled or words != self.words or device != self.device)
        self.wake_enabled, self.words, self.device = wake_enabled, words, device
        self.threshold = sensitivity_to_threshold(sensitivity)
        self.stt_url, self.chime = stt_url, chime
        if restart:
            self._restart()
        elif not self._alive():
            self._set_state("listening" if wake_enabled else "off")

    def listen_now(self, follow=False):
        """Talk button: record one request with automatic end-of-speech.
        follow=True (followup-v1): a short window after a reply; ends quietly if you say nothing."""
        with self._lock:
            if self._capture:
                return
            self._capture = "auto"
            self._purpose = "ask"
            self._follow = follow
        self._ensure_thread()

    def ptt_down(self, purpose="ask"):
        with self._lock:
            if self._capture:
                return
            self._capture = "ptt"
            self._purpose = purpose
            self._follow = False
            self._ptt_released = False
        self._ensure_thread()

    def dictate_down(self):
        self.ptt_down("dictate")

    def dictate_up(self):
        self.ptt_up()

    def ptt_up(self):
        with self._lock:
            if self._capture == "ptt":
                self._ptt_released = True

    def set_muted(self, on):
        """Ignore wake words while a reply plays out of the speakers (+0.6 s tail)."""
        self._muted_until = float("inf") if on else time.time() + 0.6

    def shutdown(self):
        self._stop.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=2.5)
        self._thread = None

    # ── internals ────────────────────────────────────────────────────────────
    def _alive(self):
        return self._thread is not None and self._thread.is_alive()

    def _restart(self):
        self.shutdown()
        self._stop.clear()
        if self.wake_enabled or self._capture:
            self._ensure_thread()
        else:
            self._set_state("off")

    def _ensure_thread(self):
        if self._alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="jay-mic", daemon=True)
        self._thread.start()

    def _set_state(self, s):
        if s != self._state:
            self._state = s
            self.state.emit(s)

    def _load_model(self):
        try:
            from openwakeword.model import Model
        except Exception as exc:
            self.status.emit(f"Wake word unavailable: {exc}")
            return None
        paths = [resolve_model_path(k) for k in self.words]
        try:
            m = Model(wakeword_models=paths, inference_framework="onnx")
        except Exception as exc:
            self.status.emit(f"Wake model load failed: {exc}")
            return None
        try:
            for _ in range(6):
                m.predict(np.zeros(CHUNK, dtype=np.int16))
        except Exception:
            pass
        return m

    def _run(self):
        try:
            import sounddevice as sd
        except Exception as exc:
            self.status.emit(f"Microphone unavailable: {exc}")
            self._set_state("error")
            return
        model = self._load_model() if self.wake_enabled else None
        wake_on = model is not None
        names = ", ".join("hey " + WAKE_WORDS[w].title() for w in self.words)
        hits = {}
        last_fire = 0.0
        frames, ep = [], None
        last_level = 0.0
        try:
            with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                blocksize=CHUNK, device=self.device) as stream:
                if wake_on:
                    self.status.emit(f"Listening for {names}")
                while not self._stop.is_set():
                    with self._lock:
                        cap = self._capture
                    if not wake_on and not cap:
                        break                                  # nothing to do -> close mic
                    if not cap:
                        self._set_state("listening")
                    data, _ = stream.read(CHUNK)
                    frame = data.reshape(-1)
                    r = rms(frame)
                    now = time.time()
                    if now - last_level > 0.08:
                        last_level = now
                        self.level.emit(min(1.0, (r / 4000.0) ** 0.5))

                    if cap:
                        if ep is None:
                            ep = Endpointer(self.floor.value, start_timeout=5.0 if self._follow else 4.0)
                            frames = []
                            self._set_state("capturing")
                        frames.append(frame.copy())
                        if cap == "auto":
                            verdict = ep.feed(r)
                        else:
                            with self._lock:
                                verdict = "done" if self._ptt_released else None
                            if len(frames) * FRAME_S > 30:
                                verdict = "done"
                        if verdict:
                            clip = frames if verdict == "done" else None
                            frames, ep = [], None
                            with self._lock:
                                self._capture = None
                                purpose, self._purpose = self._purpose, "ask"
                            if clip:
                                self._set_state("typing" if purpose == "dictate" else "thinking")
                                threading.Thread(target=self._transcribe, args=(clip, purpose), daemon=True).start()
                            else:
                                if not self._follow:
                                    self.status.emit("Didn't catch that")
                                self._set_state("listening" if wake_on else "idle")
                            self._follow = False
                            if model is not None:
                                try:
                                    model.reset()
                                except Exception:
                                    pass
                            hits.clear()
                        continue

                    if now < self._muted_until:
                        continue                               # our own reply is playing
                    self.floor.update(r)
                    if not wake_on:
                        continue
                    try:
                        preds = model.predict(frame)
                    except Exception:
                        preds = {}
                    for name, score in (preds or {}).items():
                        k = model_key(name)
                        hits[k] = hits.get(k, 0) + 1 if score >= self.threshold else 0
                        # two frames in a row above threshold cuts most false triggers
                        if hits[k] >= 2 and now - last_fire > 2.0:
                            last_fire = now
                            hits.clear()
                            pid = WAKE_WORDS.get(k, "jay")
                            self.status.emit(f"Heard 'hey {pid.title()}'")
                            self.woke.emit(pid)
                            if self.chime:
                                self.wake_sound.emit()
                            with self._lock:
                                self._capture = "auto"
                                self._purpose = "ask"
                                self._follow = False
                            try:
                                model.reset()
                            except Exception:
                                pass
                            break
        except Exception as exc:
            if not self._stop.is_set():
                self.status.emit(f"Microphone error: {exc}")
                self._set_state("error")
                return
        finally:
            model = None
        if not self._stop.is_set():
            self._set_state("idle" if not self.wake_enabled else "listening")
        elif not self.wake_enabled:
            self._set_state("off")

    def _transcribe(self, frames, purpose="ask"):
        wav = frames_to_wav(frames)
        if not wav or len(wav) < 8000:
            self.status.emit("Too short, try again")
            self._set_state("listening" if self.wake_enabled else "idle")
            return
        try:
            import requests
            r = requests.post(self.stt_url, files={"audio": ("clip.wav", wav, "audio/wav")}, timeout=30)
            text = (r.json().get("text") or "").strip()
        except Exception as exc:
            self.status.emit(f"Speech-to-text failed: {exc}")
            self._set_state("error" if not self.wake_enabled else "listening")
            return
        if text:
            (self.dictated if purpose == "dictate" else self.heard).emit(text)
        else:
            self.status.emit("Didn't catch that")
        self._set_state("listening" if self.wake_enabled else "idle")


# ── reply playback ───────────────────────────────────────────────────────────
def decode_wav(wav_bytes):
    with wave.open(io.BytesIO(wav_bytes), "rb") as w:
        ch, sr = w.getnchannels(), w.getframerate()
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    if ch > 1:
        audio = audio[: len(audio) - len(audio) % ch].reshape(-1, ch)
    return audio, sr


def chime_wave(sr=24000, vol=0.18, freqs=(880, 1320)):
    """Two soft blips: (880, 1320) = listening, (1047, 1568) = done."""
    out = []
    for f in freqs:
        t = np.arange(int(sr * 0.07)) / sr
        env = np.sin(np.pi * t / t[-1]) ** 2
        out.append(np.sin(2 * np.pi * f * t) * env)
        out.append(np.zeros(int(sr * 0.02)))
    return (np.concatenate(out) * vol * 32767).astype(np.int16), sr


class Player(QObject):
    """Plays reply clips one after another, never overlapping."""
    playing = Signal(bool)
    status = Signal(str)

    def __init__(self):
        super().__init__()
        self.q = queue.Queue()
        self._stop = threading.Event()
        self._gen = 0            # bumped by stop(); clips queued before it are dropped
        self.device = None
        self._t = threading.Thread(target=self._run, name="jay-player", daemon=True)
        self._t.start()

    def play(self, wav_bytes):
        self.q.put(("wav", wav_bytes, self._gen))

    def chime(self):
        if self.q.empty():
            self.q.put(("chime", None, self._gen))

    def done(self):
        """Short 'done' blip for commands confirmed without speech."""
        self.q.put(("done", None, self._gen))

    def stop(self):
        """Drop everything queued so far and cut the current clip."""
        self._gen += 1
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass

    def shutdown(self):
        self._stop.set()
        self.stop()
        self.q.put(("quit", None, self._gen))

    def _run(self):
        busy = False
        while not self._stop.is_set():
            try:
                kind, data, gen = self.q.get(timeout=0.25 if busy else None)
            except queue.Empty:
                if busy:
                    busy = False
                    self.playing.emit(False)
                continue
            if kind == "quit":
                break
            if gen != self._gen:
                continue                                # queued before a stop()
            try:
                import sounddevice as sd
                if kind == "chime":
                    audio, sr = chime_wave()
                elif kind == "done":
                    audio, sr = chime_wave(vol=0.16, freqs=(1047, 1568))
                else:
                    audio, sr = decode_wav(data)
                    if not busy:
                        busy = True
                        self.playing.emit(True)
                sd.play(audio, samplerate=sr, device=self.device)
                sd.wait()
            except Exception as exc:
                self.status.emit(f"Playback error: {exc}")
        if busy:
            self.playing.emit(False)
