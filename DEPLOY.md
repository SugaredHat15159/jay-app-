# Screen Vision: deploy

Deploy the server first, then the PC app. Each piece can be tested on its own.

## 1. Server (`/srv/jay`)

Copy `jay-screen.zip` to the server (from Windows: `scp jay-screen.zip <you>@100.119.255.57:/srv/jay/`).

```bash
cd /srv/jay
python3 -m zipfile -e jay-screen.zip /tmp/jay-screen
cp -r /tmp/jay-screen/server/jay-screen-addon addons/screen

# register the addon + build/start it (addons use their own compose file)
python3 addon_compose.py addons docker-compose.addons.yml
docker compose -f docker-compose.addons.yml build jay-screen-addon
docker compose -f docker-compose.addons.yml up -d jay-screen-addon

# vision model (~1.9 GB)
docker exec jay-ollama ollama pull qwen3-vl:2b

# NLP: optional patch (source/PC passthrough + memory guard), then restart to load the new intents
python3 /tmp/jay-screen/server/patch_nlp_screen.py
docker compose restart nlp

docker logs --tail 20 jay-screen-addon
```

Expected: `JAY Screen Vision starting (mode=auto, vision=qwen3-vl:2b ...)` followed by `connected to MQTT`.

> Heads-up: `./addon.sh rebuild` / `add` end with `dc restart jay-nlp`, but the compose
> **service** is `nlp` (`jay-nlp` is the container name). That's why the commands above
> run `docker compose restart nlp` explicitly.

**Test without the PC app.** This should log "no frame" and say *"I couldn't get a picture from your laptop…"*:

```bash
docker exec jay-mqtt mosquitto_pub -t skill/screen/request \
  -m '{"intent":"screen_query","text":"what am i looking at on my laptop"}'
```

## 2. PC app (`C:\Users\astan\dev\jay-pc-agent`)

Copy `pc-agent\screen.py` and `pc-agent\patch_app_screen.py` into the repo folder, then:

```powershell
cd C:\Users\astan\dev\jay-pc-agent
python patch_app_screen.py          # patches app.py / requirements.txt / spec (idempotent, compile-checked)
pip install -r requirements.txt     # adds mss + Pillow
python app.py                       # Settings now shows "Screen vision" (on) and "Remote control" (off)
```

Say **"hey jay, what am I looking at on my laptop"**. Activity shows
`[SCREEN] sent 1920x1080 of 'Code.exe' (310 KB) - not saved`.

Ship it as usual:

```powershell
del patch_app_screen.py
git add screen.py app.py requirements.txt jay-pc-agent.spec
git commit -m "Screen vision: in-memory capture + gated input control"
git tag v0.X.0 ; git push ; git push --tags
```

## Tuning

- **Too slow?** In `addons/screen/addon.manifest.json` set `"SCREEN_MODE": "text"` (OCR + window title only, a few seconds), or lower `SCREEN_VISION_MAX_SIDE` to `768`. Then run `python3 addon_compose.py addons docker-compose.addons.yml && docker compose -f docker-compose.addons.yml up -d jay-screen-addon`.
- **Smarter answers?** Use `qwen3-vl:4b` (slower on CPU).
- `OLLAMA_MAX_LOADED_MODELS=1`: a screen question swaps the vision model in, so the next normal question spends a few seconds reloading `qwen2.5:1.5b`.
- **More than one PC:** "on my desktop" targets the agent named `desktop`. With the NLP patch, asking through a PC's own wake word looks at that PC.
