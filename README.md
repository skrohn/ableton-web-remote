# Ableton Web Remote

A zero-dependency local Wi-Fi web remote for **Ableton Live 12**, built for band rehearsals and recording demos from any phone, tablet, or laptop in the room — no app installs required for bandmates.

## Features
- **Transport & Recording**: Giant **Play / Pause / Resume**, **Stop**, **Record** (with glowing REC alert), **Start (Bar 1)**, **Undo / Redo**, **Click (Metronome)**, **Loop**, **Tap Tempo**, BPM nudges/editor, and ±1 / ±4 bar jumps.
- **Scrap Take (2-tap safe)**: Stops recording, undoes the botched take, and rewinds straight back to where you started recording.
- **Arrangement Locators / Cue Points**: Tap any song section to jump (with optional **Jump & Play**), or **press and hold** a locator card to **rename**, **move on the bar grid** (`-4 / -1 / +1 / +4 Bars` or `Move to Playhead`), **delete**, or one-tap **Loop This Section**.
- **Loop Control Strip**: Appears when Loop is active — adjust length with **`÷2` / `−1` / `+1` / `×2`**, shift **`◀` / `▶`**, **`Jump`** to loop start, or snap **`Start Here`** to the playhead.
- **Tracks, Groups & Mixer**: Actual Ableton track colors, **Arm (`R`)**, **One-Tap Group Arm** (arm/disarm an entire group including nested sub-groups, with armed ratio badge like `3/4`), foldable nested groups, **Mute (`M`)**, **Solo (`S`)**, touch volume faders with live dB readouts (double-tap dB readout to reset to `0.0 dB`), **Master** fader, **`All` / `Groups` / `Armed` / `Unarmed`** filter pills, and `Disarm All` / `Unsolo All` / `Unmute All`.
- **Multi-Phone Real-Time Sync**: Anyone on the rehearsal Wi-Fi can scan the QR code and control Ableton simultaneously.
- **Zero Dependencies**: Uses only macOS built-in Python 3 standard library + a tiny self-contained Ableton Live 12 Remote Script.

---

## First-Time Setup on a Mac (No Git Required)

1. **Download the latest zip** from GitHub:
   - Go to [github.com/skrohn/ableton-web-remote](https://github.com/skrohn/ableton-web-remote) → click **Code → Download ZIP** (or use [direct download link](https://github.com/skrohn/ableton-web-remote/archive/refs/heads/main.zip)).
   - Unzip it and move the folder somewhere permanent on the rehearsal Mac (e.g. `~/Documents/ableton-web-remote`).
2. **Install the Ableton Remote Script**:
   - Double-click **`install.command`** *(if macOS warns about an unidentified developer, right-click `install.command` → **Open**)*.
3. **Enable it in Ableton Live 12**:
   - Restart Ableton Live 12 if it was already open.
   - Open **Settings (`Cmd + ,`) → Link, Tempo & MIDI**.
   - Under **Control Surface**, choose **`AbletonWebRemote`** (leave Input & Output as `None`).

---

## Every Rehearsal

1. Open your Live 12 project on the studio Mac.
2. Double-click **`start.command`** (or run `python3 server.py` in Terminal).
3. A **QR code** and local URL (e.g. `http://192.168.1.42:8080`) appear in Terminal.
4. Any bandmate on the same Wi-Fi scans the QR code with their phone camera (or taps the QR icon inside the web app to share with others).
   - *Tip:* On iPhone/Android, tap **Share → Add to Home Screen** for a full-screen app experience, and tap the **Sun icon** in the top-right to keep the phone screen awake during takes.

---

## Updating Later (One Double-Click, No Git Needed)

Whenever new features or fixes are pushed to GitHub:
1. Double-click **`update.command`** on the rehearsal Mac — it automatically downloads the latest version from GitHub and updates both the web app and Ableton's Remote Script.
2. If Ableton Live 12 was already open, restart Live once (and restart `start.command`).

---

## Preview Without Ableton (Demo Mode)

Test the interface on any Mac without Ableton Live installed:
- Double-click **`start_demo.command`** or run `python3 server.py --demo`.
- Open `http://127.0.0.1:8080/preview.html` for an interactive iPhone/iPad portrait & landscape previewer.

---

## Troubleshooting

- **Phone can't load the page**:
  - Confirm the phone and studio Mac are on the **same Wi-Fi network** (not a guest Wi-Fi with client isolation).
  - If macOS asks *"Do you want the application Python to accept incoming network connections?"*, click **Allow**.
  - Try the IP address URL (`http://192.168.x.x:8080`) instead of `.local` if Android doesn't resolve `.local`.
- **Page says "Waiting for Ableton Live 12"**:
  - Confirm `AbletonWebRemote` is selected in Ableton Live 12 → **Settings → Link, Tempo & MIDI → Control Surface**.
  - If you moved your Ableton **User Library** to a custom folder, copy `remote_script/AbletonWebRemote` into `<Your User Library>/Remote Scripts/AbletonWebRemote`.
- **`.command` file won't run after downloading a zip**:
  - Right-click the `.command` file → **Open** once, or run `chmod +x *.command` in Terminal inside the folder.
- **Port 8080 already in use**:
  - Launch with a different port: `PORT=8090 ./start.command` or `python3 server.py --port 8090`.
