# Ableton Web Remote

A zero-dependency local Wi-Fi web remote that runs **directly inside Ableton Live 12** (macOS & Windows) — no external Python installation, no background server to launch, and no apps to install on bandmates' phones.

## Features
- **Zero-Launcher Built-In Server**: Runs inside Ableton Live 12's own bundled Python 3.11. Just open Ableton Live 12 and the web remote is immediately live on your rehearsal Wi-Fi.
- **Transport & Recording**: Giant **Play / Pause / Resume**, **Stop**, **Record** (with glowing REC alert), **Start (Bar 1)**, **Undo / Redo**, **Click (Metronome)**, **Loop**, **Tap Tempo**, BPM nudges/editor, and ±1 / ±4 bar jumps.
- **Scrap Take (2-tap safe)**: Stops recording, undoes the botched take, and rewinds straight back to where you started recording.
- **Arrangement Locators / Cue Points**: Tap any song section to jump (with optional **Jump & Play**), or **press and hold** a locator card to **rename**, **move on the bar grid** (`-4 / -1 / +1 / +4 Bars` or `Move to Playhead`), **delete**, or one-tap **Loop This Section**.
- **Loop Control Strip**: Appears when Loop is active — adjust length with **`÷2` / `−1` / `+1` / `×2`**, shift **`◀` / `▶`**, **`Jump`** to loop start, or snap **`Start Here`** to the playhead.
- **Tracks, Groups & Mixer**: Actual Ableton track colors, **Arm (`R`)**, **One-Tap Group Arm** (arm/disarm an entire group including nested sub-groups, with armed ratio badge like `3/4`), foldable nested groups, **Mute (`M`)**, **Solo (`S`)**, touch volume faders with live dB readouts (double-tap dB readout to reset to `0.0 dB`), **Master** fader, **`All` / `Groups` / `Armed` / `Unarmed`** filter pills, and `Disarm All` / `Unsolo All` / `Unmute All`.
- **Multi-Phone Real-Time Sync**: Anyone on the rehearsal Wi-Fi can scan the QR code and control Ableton simultaneously.

---

## First-Time Setup (macOS & Windows — No Python or Git Needed)

1. **Download the latest zip** from GitHub:
   - [Direct ZIP download](https://github.com/skrohn/ableton-web-remote/archive/refs/heads/main.zip) (or go to [github.com/skrohn/ableton-web-remote](https://github.com/skrohn/ableton-web-remote) → **Code → Download ZIP**).
   - Unzip it somewhere permanent (e.g. `Documents/ableton-web-remote`).
2. **Run the 1-click installer**:
   - **macOS:** Double-click **`install.command`** *(if macOS warns about an unidentified developer, right-click → **Open**)*.
   - **Windows:** Double-click **`install.bat`**.
3. **Enable it in Ableton Live 12**:
   - Restart Ableton Live 12 if it was already open.
   - Open **Settings (`Cmd/Ctrl + ,`) → Link, Tempo & MIDI**.
   - Under **Control Surface**, select **`AbletonWebRemote`** (leave Input & Output as `None`).
   - *(If your firewall asks whether Ableton Live 12 may accept incoming network connections on your private Wi-Fi, click **Allow**.)*

---

## Every Rehearsal

1. **Just open Ableton Live 12** — Ableton's bottom status bar shows the address (e.g. `AbletonWebRemote: http://192.168.1.42:8080`).
2. Double-click **`open_remote.command`** (Mac) or **`open_remote.bat`** (Windows) to open it in your browser, then tap the **QR icon** in the top-right so bandmates can scan it with their phone cameras.
   - *Tip:* On iPhone/Android, tap **Share → Add to Home Screen** for a full-screen app experience, and tap the **Sun icon** in the top-right to keep the screen awake during takes.

---

## Updating Later (One Double-Click, No Git Needed)

- **macOS:** Double-click **`update.command`**
- **Windows:** Double-click **`update.bat`**

Then restart Ableton Live 12 if it was already open.

---

## Optional: Custom Port & Demo Mode

- **Change port (default `8080`)**: Create a file named `port.txt` inside Ableton's `Remote Scripts/AbletonWebRemote/` folder containing a port number (e.g. `8090`) and restart Live. If `8080` is busy, AbletonWebRemote automatically picks the next free port (`8081`–`8090`).
- **Demo Mode (without Ableton, requires Python 3)**: Run `python3 server.py` (or double-click `start_demo.command`) and open `http://127.0.0.1:8080/preview.html` for an interactive iPhone/iPad preview.

---

## Troubleshooting

- **Phone can't load the page**:
  - Confirm the phone and studio computer are on the **same Wi-Fi network** (not a guest Wi-Fi with client isolation).
  - Ensure **Ableton Live 12** is allowed through the macOS/Windows firewall on Private networks.
  - Use the IP address URL shown in the QR modal (`http://192.168.x.x:8080`) rather than `.local` on Android.
- **Custom Ableton User Library path**:
  - If you moved Ableton's User Library to a custom folder, copy `remote_script/AbletonWebRemote` into `<Your User Library>/Remote Scripts/AbletonWebRemote`.
