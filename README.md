# Ableton Web Remote

A zero-dependency local Wi-Fi web remote that runs **directly inside Ableton Live 12** (macOS & Windows) — no external Python installation, no background server to launch, and no apps to install on bandmates' phones.

Built in Berlin by alt-rock band **[Feeling Like A Million](https://open.spotify.com/artist/2oFYkq6bFx58bcHyNle61B)** while recording Album #3.

> **New to GitHub or just want the quick guide?** Open **[Quick-Start-Manual.pdf](./Quick-Start-Manual.pdf)** (printable 2-page musician's guide for Mac & Windows).

## Features
- **Zero-Launcher Built-In Server**: Runs inside Ableton Live 12's own bundled Python 3.11. Just open Ableton Live 12 and the web remote is immediately live on your rehearsal Wi-Fi.
- **Transport & Recording**: Giant **Play / Stop** (matches Ableton Live natively), smart **Stop / Start** button (stops while playing, rewinds to Bar 1 when stopped), **Record** (with glowing REC alert), **Undo / Redo**, **Click (Metronome)**, **Loop**, **Tap Tempo**, BPM nudges/editor, and ±1 / ±4 bar jumps.
- **Scrap Take (2-tap safe)**: Stops recording, undoes the botched take, and rewinds straight back to where you started recording.
- **Arrangement Locators / Cue Points**: Tap any song section to jump (moves both Live's Play Start Marker and playhead), **tap the active locator again** while stopped to start playback, toggle **Auto-Loop** to automatically loop whichever section you tap, or **press and hold** a locator card to **rename**, **move on the bar grid** (`-4 / -1 / +1 / +4 Bars` or `Move to Playhead`), **delete**, or one-tap **Loop This Section**.
- **Loop Control Strip**: Appears when Loop is active — adjust length with **`÷2` / `−1` / `+1` / `×2`**, shift **`◀` / `▶`**, **`Jump`** to loop start, or snap **`Start Here`** to the playhead.
- **Tracks, Groups & Mixer**: Actual Ableton track colors, **Arm (`R`)**, **One-Tap Group Arm** (arm/disarm an entire group including nested sub-groups, with armed ratio badge like `3/4`), foldable nested groups, **Mute (`M`)**, **Solo (`S`)**, touch volume faders with live dB readouts (double-tap dB readout to reset to `0.0 dB`), **Master** fader, **`All` / `Groups` / `Armed` / `Unarmed`** filter pills, and `Disarm All` / `Unsolo All` / `Unmute All`.
- **Multi-Phone Real-Time Sync**: Anyone on the rehearsal Wi-Fi can scan the QR code and control Ableton simultaneously.

---

## Folder Layout

```text
ableton-web-remote/
├── mac/             # macOS scripts & shortcut (Install, Show-QR-Code.webloc, Update)
├── windows/         # Windows scripts & shortcut (Install, Show-QR-Code.url, Update)
├── remote_script/   # Self-contained Ableton Live 12 Remote Script (installed automatically)
└── dev/             # Optional standalone Demo Simulator (for testing without Ableton)
```

---

## First-Time Setup (No Python or Git Needed)

1. **[Download the latest release](https://github.com/skrohn/ableton-web-remote/releases/latest)** (Source code `.zip`) and unzip it somewhere permanent (e.g. `Documents/ableton-web-remote`).
2. **Open your OS folder and run Install**:
   - **macOS:** Open **`mac/`** → double-click **`Install.command`** *(first time: right-click → **Open** if macOS prompts)*.
   - **Windows:** Open **`windows/`** → double-click **`Install.bat`**.
3. **Enable it in Ableton Live 12**:
   - Restart Ableton Live 12 if it was already open.
   - Open **Settings (`Cmd/Ctrl + ,`) → Link, Tempo & MIDI**.
   - Under **Control Surface**, select **`AbletonWebRemote`** (leave Input & Output as `None`).
   - *(If your firewall asks whether Ableton Live 12 may accept incoming connections on your private Wi-Fi, click **Allow**.)*

---

## Every Rehearsal

1. **Just open Ableton Live 12** — a browser tab with the **scannable QR code** opens automatically!
2. Bandmates on the same Wi-Fi point their phone cameras at the QR code and tap the link.
3. Want to stop the QR tab from auto-opening (e.g. when mixing solo)? Uncheck **`Open QR automatically when Ableton starts`** at the bottom of the QR popup.
   - To pop the QR code up again anytime: double-click **`mac/Show-QR-Code.webloc`** / **`windows/Show-QR-Code.url`**, open `http://localhost:8080`, tap the QR icon on any connected phone, **or** toggle `AbletonWebRemote` off → on in Ableton's Control Surface settings.
   - *Tip:* On iPhone/Android, tap **Share → Add to Home Screen** for a full-screen app experience, and tap the **Sun icon** to keep the screen awake during takes.

---

## Updating Later (One Double-Click, No Git Needed)

- **macOS:** Open **`mac/`** → double-click **`Update.command`**
- **Windows:** Open **`windows/`** → double-click **`Update.bat`**

Then restart Ableton Live 12 if it was already open.

---

## Optional: Custom Port & Demo Mode

- **Change port (default `8080`)**: Create a file named `port.txt` inside Ableton's `Remote Scripts/AbletonWebRemote/` folder containing a port number (e.g. `8090`) and restart Live. If `8080` is busy, AbletonWebRemote automatically picks the next free port (`8081`–`8090`).
- **Demo Mode (without Ableton, requires Python 3)**: Run `python3 dev/server.py` (or double-click `dev/start_demo.command`) and open `http://127.0.0.1:8080/preview.html` for an interactive iPhone/iPad preview.

---

## Troubleshooting

- **Phone can't load the page**:
  - Confirm the phone and studio computer are on the **same Wi-Fi network** (not a guest Wi-Fi with client isolation).
  - Ensure **Ableton Live 12** is allowed through the macOS/Windows firewall on Private networks.
  - Use the IP address URL shown in the QR modal (`http://192.168.x.x:8080`) rather than `.local` on Android.
- **Custom Ableton User Library path**:
  - If you moved Ableton's User Library to a custom folder, copy `remote_script/AbletonWebRemote` into `<Your User Library>/Remote Scripts/AbletonWebRemote`.

---

## Built by Feeling Like A Million (Berlin)

We built Ableton Web Remote for our own Berlin rehearsal room because running back and forth to the studio Mac between drum, bass, and guitar takes drove us crazy. It is completely free and MIT-licensed for every band and home studio.

If this saved your rehearsal or tracking session, check out our music — we're currently working on Album #3 (heavy 90s grunge/stoner riffs & harmonies):

- **Listen & Support on Bandcamp:** [feeling-like-a-million.bandcamp.com](https://feeling-like-a-million.bandcamp.com)
- **Listen on Spotify:** [Feeling Like A Million](https://open.spotify.com/artist/2oFYkq6bFx58bcHyNle61B)
- **Follow on Instagram:** [@feeling_like_a_million](https://www.instagram.com/feeling_like_a_million)
- **Watch Live & Studio Clips:** [YouTube (@feelinglikeamillion1)](https://www.youtube.com/@feelinglikeamillion1)
