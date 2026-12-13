# JAY PC Agent

Talk to Jay and Nova from your Windows PC, hear their replies, and let JAY open
things, see your screen and (if you allow it) use the mouse and keyboard.

Author: sugaredhat (SugaredHat15159)

## What it does

- **Wake words.** Listens for "hey Jay" and "hey Nova" at the same time. The one
  you say becomes the active persona. You can narrow it to one, or turn it off,
  from Home or the tray.
- **Push-to-talk and the mic button.** Hold Ctrl+Alt+J (configurable) or click
  the mic button on Home. Recording stops by itself when you stop talking.
- **Replies.** Played one after another without overlapping. By default only
  replies to requests made from this PC play here.
- **Speaking orb.** The JAY orb on Home, plus a small click-through box on the
  side of the screen while Jay/Nova talk (when the app is in the background).
- **PC commands.** "Hey Jay, open YouTube on my PC". Phrases are on the Commands
  page, with a box to try a phrase before saying it.
- **Screen vision and control.** "What am I looking at?" Captures stay in memory
  and are never saved. Mouse/keyboard control is off unless you turn it on.
- **Clipboard → STL.** Copy a picture or a sketch and say "hey Jay, turn my
  clipboard into an STL" (or press Ctrl+Alt+3, or use the tray's 3D Print menu).
  JAY's 3D Print addon builds a printable model, and the STL lands in
  `Downloads\JAY 3D` with a preview card. "…from my sketch, 15 cm tall" sets
  sketch mode and the height.
- **Dashboard tab.** The full JAY website inside the app.

## How it fits together

| File | Job |
|---|---|
| `app.py` | Entry point, single-instance lock, logging |
| `jaypc/config.py` | Settings (`config.ini` in `%APPDATA%\JAY-PC-Agent`) and phrase mappings |
| `jaypc/link.py` | MQTT connection to the JAY server |
| `jaypc/audio.py` | One shared mic: wake words, end-of-speech detection, speech-to-text, reply playback |
| `jaypc/hotkey.py` | Hold-to-talk keys |
| `jaypc/commands.py` | Opening sites, apps and scripts |
| `jaypc/ui/` | Home, Dashboard, Commands, Activity, Settings, tray, side orb |
| `screen.py` | In-memory screen capture and gated input |
| `updater.py` | Updates from GitHub Releases |

MQTT topics used: `pc/command[/<name>]`, `pc/status`, `stt/text`, `tts/audio`,
`tts/request`, `jay/tts/level`, `config/persona`, `skill/persona/state`,
`skill/globalmap/state`, `pc/screen/frame/<id>`.

## Run from source

```
pip install -r requirements.txt
python app.py            # add --tray to start hidden in the tray
```

On first run, open Settings and enter the broker password.

## Release

Push a tag like `v0.5.0`. GitHub Actions builds the installer and publishes the
release, and installed copies offer the update.
