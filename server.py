#!/usr/bin/env python3
"""
Ableton Web Remote — Zero-dependency Local Wi-Fi Remote Server for Ableton Live 12.

Usage:
  python3 server.py                 # Connect to Ableton Live 12 on this Mac (port 8080)
  python3 server.py --port 8080     # Custom HTTP port
  python3 server.py --demo          # Preview with built-in band rehearsal simulator
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import mimetypes
import os
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from qr import render_svg_qr, render_terminal_qr

WEB_DIR = Path(__file__).resolve().parent / "web"


# ----------------------------------------------------------------------
# Network discovery helpers (macOS friendly)
# ----------------------------------------------------------------------

def get_lan_ip() -> str:
    """Best-effort detection of the Mac's local Wi-Fi / Ethernet IP address."""
    # Try macOS ipconfig for en0 / en1 first
    for iface in ("en0", "en1", "en2"):
        try:
            out = subprocess.check_output(
                ["ipconfig", "getifaddr", iface],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=1.0,
            ).strip()
            if out and not out.startswith("127."):
                return out
        except Exception:
            pass

    # Cross-platform UDP route probe (no packets actually sent)
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        sock.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass

    return "127.0.0.1"


def get_bonjour_hostname() -> str | None:
    """Return macOS Bonjour .local hostname if available."""
    try:
        name = subprocess.check_output(
            ["scutil", "--get", "LocalHostName"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1.0,
        ).strip()
        if name:
            return f"{name}.local"
    except Exception:
        pass
    host = socket.gethostname()
    if host:
        return host if host.endswith(".local") else f"{host}.local"
    return None


# ----------------------------------------------------------------------
# Subscriber hub for Server-Sent Events (SSE)
# ----------------------------------------------------------------------

class StateHub:
    """Thread-safe pub/sub hub broadcasting live state snapshots to all connected phones."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue[str]] = set()
        self._latest_json: str = ""

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=4)
        with self._lock:
            self._subscribers.add(q)
            if self._latest_json:
                q.put_nowait(self._latest_json)
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def publish(self, state: dict[str, Any]) -> None:
        payload = json.dumps(state, separators=(",", ":"))
        with self._lock:
            self._latest_json = payload
            dead: list[queue.Queue[str]] = []
            for q in self._subscribers:
                try:
                    if q.full():
                        try:
                            q.get_nowait()
                        except queue.Empty:
                            pass
                    q.put_nowait(payload)
                except Exception:
                    dead.append(q)
            for q in dead:
                self._subscribers.discard(q)

    def latest(self) -> str:
        with self._lock:
            return self._latest_json

    def client_count(self) -> int:
        with self._lock:
            return len(self._subscribers)


# ----------------------------------------------------------------------
# Live UDP Bridge to Ableton Live 12 Remote Script
# ----------------------------------------------------------------------

class AbletonBridge:
    """Bridges HTTP/SSE clients to AbletonWebRemote over localhost chunked UDP."""

    def __init__(
        self,
        hub: StateHub,
        ableton_host: str = "127.0.0.1",
        ableton_port: int = 11000,
        reply_port: int = 11001,
    ) -> None:
        self.hub = hub
        self.ableton_addr = (ableton_host, ableton_port)
        self.reply_port = reply_port
        self.mode = "live"

        self._stop_event = threading.Event()
        self._state_lock = threading.Lock()
        self._last_rx = 0.0
        self._was_connected = False
        self._state: dict[str, Any] = self._empty_state(connected=False)

        self._rx_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._rx_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self._rx_sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
        except Exception:
            pass
        self._rx_sock.bind(("127.0.0.1", reply_port))
        self._rx_sock.settimeout(0.25)

        self._tx_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

        self._buffers: dict[int, dict[str, Any]] = {}
        self.hub.publish(self._state)

        self._rx_thread = threading.Thread(target=self._rx_loop, daemon=True)
        self._hb_thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
        self._rx_thread.start()
        self._hb_thread.start()

    def _empty_state(self, connected: bool) -> dict[str, Any]:
        return {
            "connected": connected,
            "mode": "live",
            "transport": {
                "is_playing": False,
                "record_mode": False,
                "is_counting_in": False,
                "metronome": False,
                "loop": False,
                "loop_start": 0.0,
                "loop_length": 16.0,
                "tempo": 120.0,
                "sig_num": 4,
                "sig_den": 4,
                "current_time": 0.0,
                "bar": 1,
                "beat": 1,
                "sub": 1,
                "can_undo": False,
                "can_redo": False,
                "back_to_arranger": False,
                "has_last_rec_pos": False,
            },
            "cues": [],
            "tracks": [],
            "master": {"volume": 0.85, "volume_db": "0.0 dB"},
        }

    def get_state(self) -> dict[str, Any]:
        with self._state_lock:
            return copy.deepcopy(self._state)

    def send_command(self, cmd_payload: dict[str, Any]) -> None:
        packet = dict(cmd_payload)
        packet["reply_port"] = self.reply_port
        raw = json.dumps(packet, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        try:
            self._tx_sock.sendto(raw, self.ableton_addr)
        except Exception:
            pass

    def stop(self) -> None:
        self._stop_event.set()
        try:
            self._rx_sock.close()
        except Exception:
            pass
        try:
            self._tx_sock.close()
        except Exception:
            pass

    def _rx_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                raw, _ = self._rx_sock.recvfrom(65535)
            except socket.timeout:
                self._check_disconnect()
                continue
            except OSError:
                break

            try:
                chunk = json.loads(raw.decode("ascii"))
                msg_id = int(chunk["id"])
                part = int(chunk["p"])
                total = int(chunk["n"])
                data = str(chunk["d"])
            except Exception:
                continue

            now = time.monotonic()
            if total <= 1:
                full_str = data
            else:
                entry = self._buffers.get(msg_id)
                if entry is None:
                    entry = {"total": total, "parts": {}, "ts": now}
                    self._buffers[msg_id] = entry
                entry["parts"][part] = data
                if len(entry["parts"]) < total:
                    self._prune_buffers(now)
                    continue
                full_str = "".join(entry["parts"][i] for i in range(total))
                self._buffers.pop(msg_id, None)
                self._prune_buffers(now)

            try:
                parsed = json.loads(full_str)
            except Exception:
                continue

            parsed["connected"] = True
            parsed["mode"] = "live"
            with self._state_lock:
                self._last_rx = now
                self._was_connected = True
                self._state = parsed
            self.hub.publish(parsed)

    def _prune_buffers(self, now: float) -> None:
        stale = [k for k, v in self._buffers.items() if now - v["ts"] > 2.0]
        for k in stale:
            self._buffers.pop(k, None)

    def _check_disconnect(self) -> None:
        now = time.monotonic()
        with self._state_lock:
            if self._was_connected and (now - self._last_rx) > 3.0:
                self._was_connected = False
                self._state["connected"] = False
                snapshot = copy.deepcopy(self._state)
            else:
                return
        self.hub.publish(snapshot)

    def _heartbeat_loop(self) -> None:
        # Immediately ping Ableton on startup so state appears instantaneously
        self.send_command({"cmd": "ping"})
        while not self._stop_event.wait(1.5):
            with self._state_lock:
                connected = self._was_connected
            if not connected:
                self.send_command({"cmd": "ping"})
            else:
                # Periodic gentle ping keeps reply_port fresh if Ableton reloads script
                self.send_command({"cmd": "ping"})


# ----------------------------------------------------------------------
# Built-in Demo / Simulator Engine (for testing without Ableton Live)
# ----------------------------------------------------------------------

def _ableton_vol_to_db(val: float) -> str:
    """Approximate Ableton Live's volume fader curve (0.85 ~= 0.0 dB, 1.0 ~= +6.0 dB)."""
    if val <= 0.001:
        return "-inf dB"
    if val >= 0.85:
        db = ((val - 0.85) / 0.15) * 6.0
    else:
        # Smooth perceptual curve down to -70 dB
        ratio = val / 0.85
        db = 20.0 * math.log10(ratio ** 2.15)
        if db < -70.0:
            return "-inf dB"
    return f"{db:+.1f} dB" if db > 0.05 else f"{db:.1f} dB"


class DemoAbletonEngine:
    """Realistic Ableton Live 12 rehearsal session simulator for previewing and testing."""

    def __init__(self, hub: StateHub) -> None:
        self.hub = hub
        self.mode = "demo"
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._tap_times: list[float] = []
        self._undo_stack: list[dict[str, Any]] = []
        self._redo_stack: list[dict[str, Any]] = []
        self._last_rec_pos: float | None = None

        self._transport: dict[str, Any] = {
            "is_playing": False,
            "is_paused": False,
            "record_mode": False,
            "is_counting_in": False,
            "metronome": True,
            "loop": False,
            "loop_start": 32.0,
            "loop_length": 32.0,
            "tempo": 124.0,
            "sig_num": 4,
            "sig_den": 4,
            "current_time": 0.0,
            "back_to_arranger": False,
        }
        self._start_marker: float = 0.0
        self._cues: list[dict[str, Any]] = [
            {"index": 0, "name": "Intro", "time": 0.0},
            {"index": 1, "name": "Verse 1", "time": 32.0},
            {"index": 2, "name": "Pre-Chorus", "time": 64.0},
            {"index": 3, "name": "Chorus 1", "time": 80.0},
            {"index": 4, "name": "Verse 2", "time": 112.0},
            {"index": 5, "name": "Bridge", "time": 176.0},
            {"index": 6, "name": "Outro", "time": 208.0},
        ]
        self._tracks: list[dict[str, Any]] = [
            {"index": 0, "name": "Drums", "color": "#f39420", "can_arm": False, "arm": False, "mute": False, "solo": False, "is_group": True, "is_grouped": False, "group_index": None, "volume": 0.85},
            {"index": 1, "name": "Kick", "color": "#f59e0b", "can_arm": True, "arm": True, "mute": False, "solo": False, "is_group": False, "is_grouped": True, "group_index": 0, "volume": 0.84},
            {"index": 2, "name": "Snare", "color": "#f59e0b", "can_arm": True, "arm": True, "mute": False, "solo": False, "is_group": False, "is_grouped": True, "group_index": 0, "volume": 0.82},
            {"index": 3, "name": "Overheads", "color": "#fbbf24", "can_arm": True, "arm": True, "mute": False, "solo": False, "is_group": False, "is_grouped": True, "group_index": 0, "volume": 0.78},
            {"index": 4, "name": "Room Mic", "color": "#d97706", "can_arm": True, "arm": False, "mute": False, "solo": False, "is_group": False, "is_grouped": True, "group_index": 0, "volume": 0.70},
            {"index": 5, "name": "Bass DI", "color": "#3d8bfd", "can_arm": True, "arm": True, "mute": False, "solo": False, "is_group": False, "is_grouped": False, "group_index": None, "volume": 0.80},
            {"index": 6, "name": "Guitars", "color": "#e5484d", "can_arm": False, "arm": False, "mute": False, "solo": False, "is_group": True, "is_grouped": False, "group_index": None, "volume": 0.82},
            {"index": 7, "name": "Guitar L", "color": "#ef4444", "can_arm": True, "arm": True, "mute": False, "solo": False, "is_group": False, "is_grouped": True, "group_index": 6, "volume": 0.78},
            {"index": 8, "name": "Guitar R", "color": "#f76b15", "can_arm": True, "arm": True, "mute": False, "solo": False, "is_group": False, "is_grouped": True, "group_index": 6, "volume": 0.78},
            {"index": 9, "name": "Vocals", "color": "#22c55e", "can_arm": False, "arm": False, "mute": False, "solo": False, "is_group": True, "is_grouped": False, "group_index": None, "volume": 0.85},
            {"index": 10, "name": "Lead Vocals", "color": "#22c55e", "can_arm": True, "arm": True, "mute": False, "solo": False, "is_group": False, "is_grouped": True, "group_index": 9, "volume": 0.86},
            {"index": 11, "name": "Backing Vox", "color": "#14b8a6", "can_arm": True, "arm": False, "mute": False, "solo": False, "is_group": False, "is_grouped": True, "group_index": 9, "volume": 0.72},
            {"index": 12, "name": "Guide / Scratch", "color": "#71717a", "can_arm": False, "arm": False, "mute": True, "solo": False, "is_group": False, "is_grouped": False, "group_index": None, "volume": 0.65},
        ]
        self._master_vol = 0.85

        self._publish_locked()
        self._thread = threading.Thread(target=self._tick_loop, daemon=True)
        self._thread.start()

    def _beats_to_bar_beat(self, beats: float) -> tuple[int, int, int]:
        sig_num = self._transport["sig_num"]
        sig_den = self._transport["sig_den"]
        beat_unit = 4.0 / float(sig_den)
        beats_per_bar = float(sig_num) * beat_unit
        t = max(0.0, beats)
        bar = int(t // beats_per_bar) + 1
        rem = t % beats_per_bar
        beat = int(rem // beat_unit) + 1
        sub = int(((rem % beat_unit) / beat_unit) * 4.0) + 1
        return bar, beat, sub

    def _track_ancestors_locked(self, idx: int) -> list[int]:
        ancestors: list[int] = []
        seen: set[int] = set()
        cur = self._tracks[idx].get("group_index")
        while cur is not None and cur not in seen and 0 <= cur < len(self._tracks):
            seen.add(cur)
            ancestors.append(cur)
            cur = self._tracks[cur].get("group_index")
        return ancestors

    def _toggle_group_arm_locked(self, group_idx: int, explicit_value: Any = None) -> None:
        descendants = [
            tr for i, tr in enumerate(self._tracks)
            if group_idx in self._track_ancestors_locked(i) and tr["can_arm"]
        ]
        if not descendants:
            return
        self._push_undo_locked()
        if explicit_value is not None:
            target = bool(explicit_value)
        else:
            target = not all(tr["arm"] for tr in descendants)
        for tr in descendants:
            tr["arm"] = target

    def _beats_per_bar(self) -> float:
        sig_num = self._transport["sig_num"]
        sig_den = self._transport["sig_den"]
        return float(sig_num) * (4.0 / float(sig_den))

    def _build_snapshot_locked(self) -> dict[str, Any]:
        bar, beat, sub = self._beats_to_bar_beat(self._transport["current_time"])
        bpb = self._beats_per_bar()
        loop_start_bar, _, _ = self._beats_to_bar_beat(self._transport["loop_start"])
        t = dict(self._transport)
        t["current_time"] = round(t["current_time"], 3)
        t["tempo"] = round(t["tempo"], 2)
        t["loop_start_bar"] = loop_start_bar
        t["loop_length_bars"] = round(t["loop_length"] / bpb, 2)
        t["bar"] = bar
        t["beat"] = beat
        t["sub"] = sub
        t["can_undo"] = len(self._undo_stack) > 0
        t["can_redo"] = len(self._redo_stack) > 0
        t["has_last_rec_pos"] = self._last_rec_pos is not None

        cues_out = []
        for cue in sorted(self._cues, key=lambda c: c["time"]):
            cb, cbt, _ = self._beats_to_bar_beat(cue["time"])
            cues_out.append({
                "index": cue["index"],
                "name": cue["name"],
                "time": round(cue["time"], 3),
                "bar": cb,
                "beat": cbt,
            })

        ancestors_map = [self._track_ancestors_locked(i) for i in range(len(self._tracks))]
        armable_counts = [0] * len(self._tracks)
        armed_counts = [0] * len(self._tracks)
        for i, tr in enumerate(self._tracks):
            if tr["can_arm"]:
                for anc in ancestors_map[i]:
                    armable_counts[anc] += 1
                    if tr["arm"]:
                        armed_counts[anc] += 1

        tracks_out = []
        for i, tr in enumerate(self._tracks):
            item = dict(tr)
            is_grp = bool(tr.get("is_group", False))
            armable_ch = armable_counts[i] if is_grp else 0
            armed_ch = armed_counts[i] if is_grp else 0
            if not is_grp or armable_ch == 0:
                grp_state = "none"
            elif armed_ch == armable_ch:
                grp_state = "all"
            elif armed_ch > 0:
                grp_state = "partial"
            else:
                grp_state = "none"

            item["depth"] = len(ancestors_map[i])
            item["armable_children"] = armable_ch
            item["armed_children"] = armed_ch
            item["group_arm_state"] = grp_state
            item["volume"] = round(tr["volume"], 4)
            item["volume_db"] = _ableton_vol_to_db(tr["volume"])
            tracks_out.append(item)

        return {
            "connected": True,
            "mode": "demo",
            "transport": t,
            "cues": cues_out,
            "tracks": tracks_out,
            "master": {
                "volume": round(self._master_vol, 4),
                "volume_db": _ableton_vol_to_db(self._master_vol),
            },
        }

    def _publish_locked(self) -> None:
        self.hub.publish(self._build_snapshot_locked())

    def _push_undo_locked(self) -> None:
        self._undo_stack.append({
            "tempo": self._transport["tempo"],
            "cues": copy.deepcopy(self._cues),
            "tracks": copy.deepcopy(self._tracks),
            "master_vol": self._master_vol,
        })
        if len(self._undo_stack) > 30:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            return self._build_snapshot_locked()

    def stop(self) -> None:
        self._stop_event.set()

    def _tick_loop(self) -> None:
        last = time.monotonic()
        while not self._stop_event.wait(0.05):
            now = time.monotonic()
            dt = now - last
            last = now
            with self._lock:
                if self._transport["is_playing"]:
                    beats_per_sec = self._transport["tempo"] / 60.0
                    nxt = self._transport["current_time"] + dt * beats_per_sec
                    if self._transport["loop"]:
                        ls = self._transport["loop_start"]
                        le = ls + self._transport["loop_length"]
                        if nxt >= le:
                            nxt = ls + ((nxt - ls) % max(1.0, self._transport["loop_length"]))
                    self._transport["current_time"] = nxt
                    self._publish_locked()

    def send_command(self, data: dict[str, Any]) -> None:
        cmd = data.get("cmd")
        with self._lock:
            t = self._transport
            if cmd == "play_toggle":
                if t["is_playing"]:
                    t["is_playing"] = False
                    t["is_paused"] = True
                    t["record_mode"] = False
                else:
                    if not t["is_paused"]:
                        t["current_time"] = self._start_marker
                    t["is_paused"] = False
                    t["is_playing"] = True
            elif cmd == "start_playing":
                t["is_paused"] = False
                t["current_time"] = self._start_marker
                t["is_playing"] = True
            elif cmd == "continue_playing":
                t["is_paused"] = False
                t["is_playing"] = True
            elif cmd == "stop":
                t["is_paused"] = False
                if t["is_playing"]:
                    t["is_playing"] = False
                    t["record_mode"] = False
                    t["current_time"] = self._start_marker
                else:
                    t["current_time"] = 0.0
                    self._start_marker = 0.0
            elif cmd == "record":
                t["is_paused"] = False
                if t["record_mode"] and t["is_playing"]:
                    t["record_mode"] = False
                    t["is_playing"] = False
                else:
                    self._push_undo_locked()
                    self._last_rec_pos = t["current_time"]
                    self._start_marker = t["current_time"]
                    t["record_mode"] = True
                    t["is_playing"] = True
            elif cmd == "record_punch":
                t["record_mode"] = not t["record_mode"]
            elif cmd == "scrap_take":
                was_active = t["record_mode"] or t["is_playing"]
                t["is_playing"] = False
                t["is_paused"] = False
                t["record_mode"] = False
                if was_active and self._undo_stack:
                    self._undo_stack.pop()
                if self._last_rec_pos is not None:
                    t["current_time"] = self._last_rec_pos
                    self._start_marker = self._last_rec_pos
            elif cmd == "restart":
                t["is_paused"] = False
                t["current_time"] = 0.0
                self._start_marker = 0.0
            elif cmd == "jump_bars":
                bars = float(data.get("bars", 0.0))
                beat_unit = 4.0 / float(t["sig_den"])
                bpb = float(t["sig_num"]) * beat_unit
                t["is_paused"] = False
                t["current_time"] = max(0.0, t["current_time"] + bars * bpb)
                self._start_marker = t["current_time"]
            elif cmd == "jump_to_time":
                t["is_paused"] = False
                t["current_time"] = max(0.0, float(data.get("time", 0.0)))
                self._start_marker = t["current_time"]
            elif cmd == "undo":
                if self._undo_stack:
                    self._redo_stack.append({
                        "tempo": t["tempo"],
                        "cues": copy.deepcopy(self._cues),
                        "tracks": copy.deepcopy(self._tracks),
                        "master_vol": self._master_vol,
                    })
                    prev = self._undo_stack.pop()
                    t["tempo"] = prev["tempo"]
                    self._cues = prev["cues"]
                    self._tracks = prev["tracks"]
                    self._master_vol = prev["master_vol"]
            elif cmd == "redo":
                if self._redo_stack:
                    self._undo_stack.append({
                        "tempo": t["tempo"],
                        "cues": copy.deepcopy(self._cues),
                        "tracks": copy.deepcopy(self._tracks),
                        "master_vol": self._master_vol,
                    })
                    nxt = self._redo_stack.pop()
                    t["tempo"] = nxt["tempo"]
                    self._cues = nxt["cues"]
                    self._tracks = nxt["tracks"]
                    self._master_vol = nxt["master_vol"]
            elif cmd == "metronome":
                t["metronome"] = bool(data["value"]) if "value" in data else (not t["metronome"])
            elif cmd == "loop":
                t["loop"] = bool(data["value"]) if "value" in data else (not t["loop"])
            elif cmd == "jump_to_loop_start":
                t["current_time"] = t["loop_start"]
            elif cmd == "loop_scale":
                factor = float(data.get("factor", 1.0))
                if factor > 0.0:
                    bpb = self._beats_per_bar()
                    cur = max(1.0, float(t["loop_length"]))
                    nxt = max(1.0, min(bpb * 512.0, cur * factor))
                    if nxt >= bpb:
                        nxt = max(bpb, round(nxt / bpb) * bpb)
                    else:
                        nxt = max(1.0, round(nxt))
                    t["loop_length"] = float(nxt)
            elif cmd == "loop_nudge_length":
                bars = float(data.get("bars", 0.0))
                bpb = self._beats_per_bar()
                nxt = max(bpb, float(t["loop_length"]) + bars * bpb)
                t["loop_length"] = float(round(nxt / bpb) * bpb)
            elif cmd == "loop_shift":
                bpb = self._beats_per_bar()
                if data.get("by_length"):
                    direction = -1.0 if float(data.get("dir", 1)) < 0 else 1.0
                    delta = direction * float(t["loop_length"])
                else:
                    delta = float(data.get("bars", 0.0)) * bpb
                t["loop_start"] = max(0.0, float(t["loop_start"]) + delta)
            elif cmd == "loop_set_start_here":
                bpb = self._beats_per_bar()
                t["loop_start"] = float(max(0.0, round(t["current_time"] / bpb) * bpb))
            elif cmd == "loop_section":
                idx = int(data.get("index", -1))
                cue = next((c for c in self._cues if c["index"] == idx), None)
                if cue is not None:
                    start_t = float(cue["time"])
                    bpb = self._beats_per_bar()
                    later = sorted(float(c["time"]) for c in self._cues if float(c["time"]) > start_t + 0.01)
                    length = max(bpb, later[0] - start_t) if later else max(bpb, float(t["loop_length"]))
                    t["loop_start"] = start_t
                    t["loop_length"] = float(length)
                    t["loop"] = True
                    if not t["is_playing"]:
                        t["current_time"] = start_t
            elif cmd == "tap_tempo":
                now = time.monotonic()
                if self._tap_times and (now - self._tap_times[-1]) > 2.2:
                    self._tap_times.clear()
                self._tap_times.append(now)
                if len(self._tap_times) > 6:
                    self._tap_times.pop(0)
                if len(self._tap_times) >= 2:
                    intervals = [
                        self._tap_times[i] - self._tap_times[i - 1]
                        for i in range(1, len(self._tap_times))
                    ]
                    avg = sum(intervals) / len(intervals)
                    if avg > 0.05:
                        t["tempo"] = max(20.0, min(300.0, round(60.0 / avg, 1)))
            elif cmd == "set_tempo":
                self._push_undo_locked()
                t["tempo"] = max(20.0, min(999.0, float(data.get("tempo", t["tempo"]))))
            elif cmd == "nudge_tempo":
                t["tempo"] = max(20.0, min(999.0, t["tempo"] + float(data.get("delta", 0.0))))
            elif cmd == "jump_to_cue":
                idx = int(data.get("index", -1))
                and_play = bool(data.get("play", False))
                for cue in self._cues:
                    if cue["index"] == idx:
                        t["is_paused"] = False
                        t["current_time"] = cue["time"]
                        self._start_marker = cue["time"]
                        if and_play:
                            t["is_playing"] = True
                        break
            elif cmd == "jump_prev_cue":
                cur = t["current_time"]
                earlier = [c for c in self._cues if c["time"] < cur - 0.5]
                t["is_paused"] = False
                if earlier:
                    t["current_time"] = max(earlier, key=lambda c: c["time"])["time"]
                else:
                    t["current_time"] = 0.0
                self._start_marker = t["current_time"]
            elif cmd == "jump_next_cue":
                cur = t["current_time"]
                later = [c for c in self._cues if c["time"] > cur + 0.1]
                if later:
                    t["is_paused"] = False
                    t["current_time"] = min(later, key=lambda c: c["time"])["time"]
                    self._start_marker = t["current_time"]
            elif cmd == "set_or_delete_cue":
                self._push_undo_locked()
                bpb = self._beats_per_bar()
                cur = float(max(0.0, round(t["current_time"] / bpb) * bpb)) if (not t["is_playing"] and data.get("snap", True)) else round(t["current_time"])
                existing = [c for c in self._cues if abs(c["time"] - cur) < 0.5]
                if existing:
                    self._cues.remove(existing[0])
                else:
                    nxt_idx = max((c["index"] for c in self._cues), default=-1) + 1
                    bar, _, _ = self._beats_to_bar_beat(float(cur))
                    self._cues.append({"index": nxt_idx, "name": f"Marker {bar}", "time": float(cur)})
            elif cmd == "rename_cue":
                idx = int(data.get("index", -1))
                new_name = str(data.get("name", "")).strip()
                cue = next((c for c in self._cues if c["index"] == idx), None)
                if cue is not None and new_name:
                    self._push_undo_locked()
                    cue["name"] = new_name
            elif cmd == "move_cue":
                if not t["is_playing"]:
                    idx = int(data.get("index", -1))
                    cue = next((c for c in self._cues if c["index"] == idx), None)
                    if cue is not None:
                        bpb = self._beats_per_bar()
                        old_time = float(cue["time"])
                        if data.get("to_playhead"):
                            target_time = float(max(0.0, round(t["current_time"] / bpb) * bpb))
                        else:
                            delta_bars = float(data.get("delta_bars", 0.0))
                            base_bar = round(old_time / bpb)
                            target_time = float(max(0.0, (base_bar + delta_bars) * bpb))
                        collision = any(
                            c["index"] != idx and abs(float(c["time"]) - target_time) < 0.01
                            for c in self._cues
                        )
                        if abs(target_time - old_time) >= 0.01 and not collision:
                            self._push_undo_locked()
                            cue["time"] = target_time
                            if data.get("to_playhead"):
                                t["current_time"] = target_time
            elif cmd == "delete_cue":
                if not t["is_playing"]:
                    idx = int(data.get("index", -1))
                    cue = next((c for c in self._cues if c["index"] == idx), None)
                    if cue is not None:
                        self._push_undo_locked()
                        self._cues.remove(cue)
            elif cmd == "track_arm":
                idx = int(data.get("index", -1))
                if 0 <= idx < len(self._tracks):
                    tr = self._tracks[idx]
                    if tr.get("is_group"):
                        self._toggle_group_arm_locked(idx, data.get("value", None))
                    elif tr["can_arm"]:
                        self._push_undo_locked()
                        tr["arm"] = bool(data["value"]) if "value" in data else (not tr["arm"])
            elif cmd == "group_arm":
                idx = int(data.get("index", -1))
                if 0 <= idx < len(self._tracks) and self._tracks[idx].get("is_group"):
                    self._toggle_group_arm_locked(idx, data.get("value", None))
            elif cmd == "track_mute":
                idx = int(data.get("index", -1))
                if 0 <= idx < len(self._tracks):
                    self._push_undo_locked()
                    tr = self._tracks[idx]
                    tr["mute"] = bool(data["value"]) if "value" in data else (not tr["mute"])
            elif cmd == "track_solo":
                idx = int(data.get("index", -1))
                if 0 <= idx < len(self._tracks):
                    self._push_undo_locked()
                    tr = self._tracks[idx]
                    tr["solo"] = bool(data["value"]) if "value" in data else (not tr["solo"])
            elif cmd == "track_volume":
                idx = int(data.get("index", -1))
                if 0 <= idx < len(self._tracks):
                    self._tracks[idx]["volume"] = max(0.0, min(1.0, float(data.get("value", 0.85))))
            elif cmd == "master_volume":
                self._master_vol = max(0.0, min(1.0, float(data.get("value", 0.85))))
            elif cmd == "disarm_all":
                self._push_undo_locked()
                for tr in self._tracks:
                    tr["arm"] = False
            elif cmd == "unsolo_all":
                self._push_undo_locked()
                for tr in self._tracks:
                    tr["solo"] = False
            elif cmd == "unmute_all":
                self._push_undo_locked()
                for tr in self._tracks:
                    tr["mute"] = False
            self._publish_locked()


# ----------------------------------------------------------------------
# HTTP & SSE Request Handler
# ----------------------------------------------------------------------

class RemoteHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple[str, int], engine: Any, hub: StateHub, server_info: dict[str, Any]):
        self.engine = engine
        self.hub = hub
        self.server_info = server_info
        super().__init__(addr, RemoteRequestHandler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        # Mobile browsers (especially iOS Safari) routinely reset idle keep-alive
        # or speculative sockets on sleep/background/refresh — suppress noisy tracebacks.
        exc_type = sys.exc_info()[0]
        if exc_type in (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, TimeoutError):
            return
        super().handle_error(request, client_address)


class RemoteRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        # Suppress noisy per-request logs in rehearsal terminal
        pass

    def _send_bytes(self, body: bytes, content_type: str, status: int = HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        self.wfile.write(body)

    def _send_json(self, obj: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status=status)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        srv: RemoteHTTPServer = self.server  # type: ignore[assignment]

        if path == "/api/state":
            self._send_json(srv.engine.get_state())
            return

        if path == "/api/info":
            info = dict(srv.server_info)
            info["clients"] = srv.hub.client_count()
            self._send_json(info)
            return

        if path == "/api/qr.svg":
            qs = parse_qs(parsed.query)
            target_url = qs.get("url", [srv.server_info["url"]])[0]
            try:
                svg = render_svg_qr(target_url).encode("utf-8")
                self._send_bytes(svg, "image/svg+xml; charset=utf-8")
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/events":
            self._handle_sse()
            return

        # Serve static frontend files from web/
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        if ".." in rel or rel.startswith("/"):
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        file_path = (WEB_DIR / rel).resolve()
        if not str(file_path).startswith(str(WEB_DIR.resolve())) or not file_path.is_file():
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return

        ctype, _ = mimetypes.guess_type(str(file_path))
        if not ctype:
            ctype = "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send_bytes(file_path.read_bytes(), ctype)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        srv: RemoteHTTPServer = self.server  # type: ignore[assignment]

        if parsed.path != "/api/cmd":
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(min(length, 65536))
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict) or "cmd" not in payload:
                self._send_json({"ok": False, "error": "Missing cmd"}, status=HTTPStatus.BAD_REQUEST)
                return
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return

        srv.engine.send_command(payload)
        self._send_json({"ok": True})

    def _handle_sse(self) -> None:
        srv: RemoteHTTPServer = self.server  # type: ignore[assignment]
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        q = srv.hub.subscribe()
        try:
            while True:
                try:
                    data = q.get(timeout=15.0)
                    msg = f"data: {data}\n\n".encode("utf-8")
                except queue.Empty:
                    msg = b": keepalive\n\n"
                self.wfile.write(msg)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            srv.hub.unsubscribe(q)


# ----------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Ableton Web Remote Server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8080, help="HTTP port (default: 8080)")
    parser.add_argument("--ableton-host", default="127.0.0.1", help="Ableton UDP host")
    parser.add_argument("--ableton-port", type=int, default=11000, help="Ableton UDP command port")
    parser.add_argument("--reply-port", type=int, default=11001, help="Local UDP state reply port")
    parser.add_argument("--demo", action="store_true", help="Run built-in rehearsal simulator without Ableton")
    args = parser.parse_args()

    lan_ip = get_lan_ip()
    bonjour = get_bonjour_hostname()
    lan_url = f"http://{lan_ip}:{args.port}"
    bonjour_url = f"http://{bonjour}:{args.port}" if bonjour else None

    server_info = {
        "url": lan_url,
        "bonjour_url": bonjour_url,
        "ip": lan_ip,
        "port": args.port,
        "mode": "demo" if args.demo else "live",
    }

    hub = StateHub()
    if args.demo:
        engine: Any = DemoAbletonEngine(hub)
    else:
        engine = AbletonBridge(
            hub=hub,
            ableton_host=args.ableton_host,
            ableton_port=args.ableton_port,
            reply_port=args.reply_port,
        )

    httpd = RemoteHTTPServer((args.host, args.port), engine, hub, server_info)

    def _shutdown(signum: int, frame: Any) -> None:
        print("\nShutting down Ableton Web Remote...")
        engine.stop()
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    mode_label = "DEMO SIMULATOR MODE (no Ableton required)" if args.demo else "LIVE MODE (listening for Ableton Live 12)"
    print("=" * 60)
    print("  ABLETON WEB REMOTE")
    print(f"  {mode_label}")
    print("=" * 60)
    print(f"  Open on any phone/tablet on the same Wi-Fi:")
    print(f"    ->  {lan_url}")
    if bonjour_url:
        print(f"    ->  {bonjour_url}")
    print()
    try:
        print("  Scan with your phone camera:")
        print()
        for line in render_terminal_qr(lan_url).splitlines():
            print("    " + line)
        print()
    except Exception:
        pass
    print("  Press Ctrl+C to stop.")
    print("=" * 60)
    sys.stdout.flush()

    try:
        httpd.serve_forever()
    finally:
        engine.stop()
        httpd.server_close()


if __name__ == "__main__":
    main()
