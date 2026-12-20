"""
AbletonWebRemote — Lightweight, zero-dependency Control Surface for Ableton Live 12.

Communicates over localhost UDP JSON with the companion web server:
  - Listens for commands on 127.0.0.1:11000
  - Pushes live state snapshots (chunked safely under macOS UDP limits) to 127.0.0.1:11001

All Live Object Model (LOM) calls execute on Ableton Live's main thread via
Live.Base.Timer (with automatic fallback to update_display).
"""

import json
import socket
import time
import traceback

import Live

LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 11000
DEFAULT_REPLY_HOST = "127.0.0.1"
DEFAULT_REPLY_PORT = 11001

# macOS defaults net.inet.udp.maxdgram to 9216 bytes; keep chunks well below that.
MAX_CHUNK_CHARS = 3500


class AbletonWebRemoteSurface:
    """Framework-free Ableton Live Control Surface for remote web control."""

    def __init__(self, c_instance):
        self._c_instance = c_instance
        self._socket = None
        self._timer = None
        self._reply_addr = (DEFAULT_REPLY_HOST, DEFAULT_REPLY_PORT)

        self._seq = 0
        self._last_state_json = ""
        self._last_push_time = 0.0
        self._last_record_start_time = None
        self._is_paused = False
        self._paused_anchor = None
        self._paused_grace_until = 0.0
        self._disconnected = False

        self._setup_socket()
        self._setup_timer()
        self._log("AbletonWebRemote initialized (UDP listen %s:%d)" % (LISTEN_HOST, LISTEN_PORT))
        try:
            self._c_instance.show_message("AbletonWebRemote connected")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Lifecycle & Ableton C++ host hooks
    # ------------------------------------------------------------------

    def disconnect(self):
        self._disconnected = True
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
            self._timer = None
        if self._socket is not None:
            try:
                self._socket.close()
            except Exception:
                pass
            self._socket = None
        self._log("AbletonWebRemote disconnected")

    def refresh_state(self):
        self._push_state(force=True)

    def update_display(self):
        # Called automatically by Live ~every 100ms; acts as guaranteed fallback
        # even if Live.Base.Timer is unavailable.
        self._poll()

    def build_midi_map(self, midi_map_handle):
        pass

    def receive_midi(self, midi_bytes):
        pass

    def handle_sysex(self, midi_bytes):
        pass

    def can_lock_to_devices(self):
        return False

    def connect_script_instances(self, instanciated_scripts):
        pass

    def suggest_input_port(self):
        return ""

    def suggest_output_port(self):
        return ""

    def suggest_map_mode(self, cc_no, channel):
        try:
            return Live.MidiMap.MapMode.absolute
        except Exception:
            return 0

    def suggest_needs_takeover(self):
        return False

    def request_rebuild_midi_map(self):
        try:
            self._c_instance.request_rebuild_midi_map()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Networking & Polling
    # ------------------------------------------------------------------

    def _log(self, message):
        try:
            self._c_instance.log_message("[AbletonWebRemote] " + str(message))
        except Exception:
            pass

    def _setup_socket(self):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 262144)
            except Exception:
                pass
            sock.setblocking(False)
            sock.bind((LISTEN_HOST, LISTEN_PORT))
            self._socket = sock
        except Exception as exc:
            self._log("Failed to bind UDP socket: %s" % exc)
            self._socket = None

    def _setup_timer(self):
        # Try 30ms high-responsiveness timer; gracefully fall back to update_display()
        try:
            timer = Live.Base.Timer(callback=self._poll, interval=30, repeat=True)
            timer.start()
            self._timer = timer
            return
        except Exception:
            pass
        try:
            timer = Live.Base.Timer(self._poll)
            timer.start(30)
            self._timer = timer
        except Exception:
            self._timer = None

    def _poll(self):
        if self._disconnected or self._socket is None:
            return

        handled_any = False
        force_push = False

        # Drain all pending UDP command packets
        for _ in range(64):
            try:
                raw, addr = self._socket.recvfrom(65535)
            except BlockingIOError:
                break
            except Exception:
                break

            try:
                payload = json.loads(raw.decode("utf-8"))
                if not isinstance(payload, dict):
                    continue
                reply_port = payload.get("reply_port")
                if isinstance(reply_port, int) and 1 <= reply_port <= 65535:
                    self._reply_addr = (addr[0], reply_port)
                cmd = payload.get("cmd")
                if cmd in ("ping", "request_state"):
                    force_push = True
                elif cmd:
                    self._handle_command(cmd, payload)
                    handled_any = True
            except Exception as exc:
                self._log("Command error: %s\n%s" % (exc, traceback.format_exc()))

        now = time.monotonic()
        try:
            song = self._c_instance.song()
            is_playing = bool(song.is_playing)
            if is_playing:
                self._is_paused = False
                self._paused_anchor = None
            elif self._is_paused:
                cur_time = float(song.current_song_time)
                if now <= self._paused_grace_until or self._paused_anchor is None:
                    # Let Live settle current_song_time right after stop_playing()
                    self._paused_anchor = cur_time
                elif abs(cur_time - self._paused_anchor) > 0.25:
                    # User manually moved the cursor in Live while paused -> exit pause state
                    self._is_paused = False
                    self._paused_anchor = None
                    force_push = True
        except Exception:
            is_playing = False

        # Push immediately on command/ping, ~20Hz while playing, ~4Hz while stopped
        interval = 0.05 if is_playing else 0.25
        if force_push or handled_any or (now - self._last_push_time >= interval):
            self._push_state(force=force_push or handled_any)

    # ------------------------------------------------------------------
    # Command Handling
    # ------------------------------------------------------------------

    def _clear_pause(self):
        self._is_paused = False
        self._paused_anchor = None

    def _seek_to(self, song, target_time):
        """Move playhead to target_time (beats) and clear pause so Play starts here."""
        self._clear_pause()
        song.current_song_time = max(0.0, float(target_time))

    def _begin_playback(self, song, allow_resume=False):
        """Resume from pause if paused & unmoved, otherwise start from current playhead/marker."""
        should_resume = allow_resume and self._is_paused
        self._clear_pause()
        if should_resume:
            song.continue_playing()
        else:
            song.start_playing()

    def _handle_command(self, cmd, data):
        song = self._c_instance.song()

        # --- Transport & Recording ---
        if cmd == "play_toggle":
            if song.is_playing:
                song.stop_playing()
                self._is_paused = True
                self._paused_anchor = float(song.current_song_time)
                self._paused_grace_until = time.monotonic() + 0.15
            else:
                self._begin_playback(song, allow_resume=True)

        elif cmd == "start_playing":
            self._clear_pause()
            song.start_playing()

        elif cmd == "continue_playing":
            self._clear_pause()
            song.continue_playing()

        elif cmd == "stop":
            self._clear_pause()
            if song.is_playing:
                song.stop_playing()
            else:
                # Classic DAW behavior: pressing Stop while already stopped rewinds to bar 1
                self._seek_to(song, 0.0)

        elif cmd == "record":
            self._clear_pause()
            if song.record_mode and song.is_playing:
                song.record_mode = False
                song.stop_playing()
            else:
                self._last_record_start_time = float(song.current_song_time)
                song.record_mode = True
                if not song.is_playing:
                    self._begin_playback(song, allow_resume=False)

        elif cmd == "record_punch":
            song.record_mode = not bool(song.record_mode)

        elif cmd == "scrap_take":
            # Stop recording, undo the take, and rewind to where recording started
            was_recording = bool(song.record_mode) or bool(song.is_playing)
            if song.is_playing:
                song.stop_playing()
            if song.record_mode:
                song.record_mode = False
            if was_recording and song.can_undo:
                song.undo()
            if self._last_record_start_time is not None:
                self._seek_to(song, self._last_record_start_time)

        elif cmd == "restart":
            self._seek_to(song, 0.0)

        elif cmd == "jump_by":
            delta = float(data.get("beats", 0.0))
            self._seek_to(song, float(song.current_song_time) + delta)

        elif cmd == "jump_bars":
            bars = float(data.get("bars", 0.0))
            beat_unit = 4.0 / float(song.signature_denominator or 4)
            beats_per_bar = float(song.signature_numerator or 4) * beat_unit
            self._seek_to(song, float(song.current_song_time) + (bars * beats_per_bar))

        elif cmd == "jump_to_time":
            target = max(0.0, float(data.get("time", 0.0)))
            self._seek_to(song, target)

        elif cmd == "undo":
            if song.can_undo:
                song.undo()

        elif cmd == "redo":
            if song.can_redo:
                song.redo()

        elif cmd == "metronome":
            if "value" in data:
                song.metronome = bool(data["value"])
            else:
                song.metronome = not bool(song.metronome)

        elif cmd == "loop":
            if "value" in data:
                song.loop = bool(data["value"])
            else:
                song.loop = not bool(song.loop)

        elif cmd == "jump_to_loop_start":
            self._seek_to(song, float(song.loop_start))

        elif cmd == "loop_scale":
            factor = float(data.get("factor", 1.0))
            if factor > 0.0:
                bpb = self._beats_per_bar(song)
                cur = max(1.0, float(song.loop_length))
                nxt = max(1.0, min(bpb * 512.0, cur * factor))
                # Snap cleanly to nearest beat or bar when scaling
                if nxt >= bpb:
                    nxt = max(bpb, round(nxt / bpb) * bpb)
                else:
                    nxt = max(1.0, round(nxt))
                song.loop_length = float(nxt)

        elif cmd == "loop_nudge_length":
            bars = float(data.get("bars", 0.0))
            bpb = self._beats_per_bar(song)
            nxt = max(bpb, float(song.loop_length) + (bars * bpb))
            song.loop_length = float(round(nxt / bpb) * bpb)

        elif cmd == "loop_shift":
            bpb = self._beats_per_bar(song)
            if data.get("by_length"):
                direction = -1.0 if float(data.get("dir", 1)) < 0 else 1.0
                delta = direction * float(song.loop_length)
            else:
                delta = float(data.get("bars", 0.0)) * bpb
            song.loop_start = max(0.0, float(song.loop_start) + delta)

        elif cmd == "loop_set_start_here":
            bpb = self._beats_per_bar(song)
            snapped = max(0.0, round(float(song.current_song_time) / bpb) * bpb)
            song.loop_start = float(snapped)

        elif cmd == "loop_section":
            idx = int(data.get("index", -1))
            cues = list(song.cue_points)
            if 0 <= idx < len(cues):
                cue = cues[idx]
                start_t = float(cue.time)
                bpb = self._beats_per_bar(song)
                later = sorted([float(c.time) for c in cues if float(c.time) > start_t + 0.01])
                if later:
                    length = max(bpb, later[0] - start_t)
                else:
                    length = max(bpb, float(song.loop_length) or (8.0 * bpb))
                song.loop_start = start_t
                song.loop_length = float(length)
                song.loop = True
                if not song.is_playing:
                    self._seek_to(song, start_t)

        elif cmd == "tap_tempo":
            song.tap_tempo()

        elif cmd == "set_tempo":
            tempo = max(20.0, min(999.0, float(data.get("tempo", song.tempo))))
            song.tempo = tempo

        elif cmd == "nudge_tempo":
            delta = float(data.get("delta", 0.0))
            song.tempo = max(20.0, min(999.0, float(song.tempo) + delta))

        elif cmd == "back_to_arranger":
            try:
                song.back_to_arranger = False
            except Exception:
                pass

        # --- Arrangement Cue Points / Locators ---
        elif cmd == "jump_to_cue":
            idx = int(data.get("index", -1))
            and_play = bool(data.get("play", False))
            cues = song.cue_points
            if 0 <= idx < len(cues):
                cue = cues[idx]
                cue_time = float(cue.time)
                self._seek_to(song, cue_time)
                if and_play and not song.is_playing:
                    self._begin_playback(song)

        elif cmd == "jump_prev_cue":
            song.jump_to_prev_cue()
            if not song.is_playing:
                self._seek_to(song, float(song.current_song_time))

        elif cmd == "jump_next_cue":
            song.jump_to_next_cue()
            if not song.is_playing:
                self._seek_to(song, float(song.current_song_time))

        elif cmd == "set_or_delete_cue":
            if not song.is_playing and data.get("snap", True):
                bpb = self._beats_per_bar(song)
                snapped = max(0.0, round(float(song.current_song_time) / bpb) * bpb)
                song.current_song_time = float(snapped)
            song.set_or_delete_cue()

        elif cmd == "rename_cue":
            idx = int(data.get("index", -1))
            new_name = str(data.get("name", "")).strip()
            cues = list(song.cue_points)
            if 0 <= idx < len(cues) and new_name:
                cues[idx].name = new_name

        elif cmd == "move_cue":
            if song.is_playing:
                return
            idx = int(data.get("index", -1))
            cues = list(song.cue_points)
            if 0 <= idx < len(cues):
                cue = cues[idx]
                old_time = float(cue.time)
                old_name = str(cue.name)
                bpb = self._beats_per_bar(song)
                if data.get("to_playhead"):
                    target_time = max(0.0, round(float(song.current_song_time) / bpb) * bpb)
                else:
                    delta_bars = float(data.get("delta_bars", 0.0))
                    base_bar = round(old_time / bpb)
                    target_time = max(0.0, (base_bar + delta_bars) * bpb)
                if abs(target_time - old_time) < 0.01:
                    return
                # Do not collide with another locator already at target_time
                for other_idx, other in enumerate(cues):
                    if other_idx != idx and abs(float(other.time) - target_time) < 0.01:
                        return
                prev_time = float(song.current_song_time)
                song.current_song_time = old_time
                song.set_or_delete_cue()
                song.current_song_time = float(target_time)
                song.set_or_delete_cue()
                # Restore original locator name on newly created cue point
                new_cues = list(song.cue_points)
                if new_cues:
                    created = min(new_cues, key=lambda c: abs(float(c.time) - target_time))
                    if abs(float(created.time) - target_time) < 0.1:
                        try:
                            created.name = old_name
                        except Exception:
                            pass
                was_on_cue = abs(prev_time - old_time) < 0.1
                self._clear_pause()
                song.current_song_time = float(target_time) if (data.get("to_playhead") or was_on_cue) else prev_time

        elif cmd == "delete_cue":
            if song.is_playing:
                return
            idx = int(data.get("index", -1))
            cues = list(song.cue_points)
            if 0 <= idx < len(cues):
                prev_time = float(song.current_song_time)
                song.current_song_time = float(cues[idx].time)
                song.set_or_delete_cue()
                song.current_song_time = prev_time

        # --- Tracks & Mixer ---
        elif cmd == "track_arm":
            idx = int(data.get("index", -1))
            tracks = list(song.tracks)
            if 0 <= idx < len(tracks):
                track = tracks[idx]
                if getattr(track, "is_foldable", False):
                    self._handle_group_arm(tracks, idx, data.get("value", None))
                elif getattr(track, "can_be_armed", False):
                    if "value" in data:
                        track.arm = bool(data["value"])
                    else:
                        track.arm = not bool(track.arm)

        elif cmd == "group_arm":
            idx = int(data.get("index", -1))
            tracks = list(song.tracks)
            if 0 <= idx < len(tracks):
                self._handle_group_arm(tracks, idx, data.get("value", None))

        elif cmd == "track_mute":
            idx = int(data.get("index", -1))
            tracks = song.tracks
            if 0 <= idx < len(tracks):
                track = tracks[idx]
                if "value" in data:
                    track.mute = bool(data["value"])
                else:
                    track.mute = not bool(track.mute)

        elif cmd == "track_solo":
            idx = int(data.get("index", -1))
            tracks = song.tracks
            if 0 <= idx < len(tracks):
                track = tracks[idx]
                if "value" in data:
                    track.solo = bool(data["value"])
                else:
                    track.solo = not bool(track.solo)

        elif cmd == "track_volume":
            idx = int(data.get("index", -1))
            val = max(0.0, min(1.0, float(data.get("value", 0.85))))
            tracks = song.tracks
            if 0 <= idx < len(tracks):
                tracks[idx].mixer_device.volume.value = val

        elif cmd == "master_volume":
            val = max(0.0, min(1.0, float(data.get("value", 0.85))))
            song.master_track.mixer_device.volume.value = val

        elif cmd == "disarm_all":
            for track in song.tracks:
                if getattr(track, "can_be_armed", False) and track.arm:
                    track.arm = False

        elif cmd == "unsolo_all":
            for track in song.tracks:
                if track.solo:
                    track.solo = False

        elif cmd == "unmute_all":
            for track in song.tracks:
                if track.mute:
                    track.mute = False

    # ------------------------------------------------------------------
    # Group Hierarchy Helpers
    # ------------------------------------------------------------------

    def _build_group_parents(self, tracks_list):
        """Return list mapping each track index -> parent group index (or None)."""
        ptr_to_idx = {}
        for i, candidate in enumerate(tracks_list):
            ptr = getattr(candidate, "_live_ptr", None)
            if ptr is not None:
                ptr_to_idx[ptr] = i

        parents = []
        for track in tracks_list:
            parent_idx = None
            try:
                parent = getattr(track, "group_track", None)
                if parent is not None:
                    p_ptr = getattr(parent, "_live_ptr", None)
                    if p_ptr is not None and p_ptr in ptr_to_idx:
                        parent_idx = ptr_to_idx[p_ptr]
                    else:
                        for i, candidate in enumerate(tracks_list):
                            if candidate == parent:
                                parent_idx = i
                                break
            except Exception:
                parent_idx = None
            parents.append(parent_idx)
        return parents

    def _track_ancestors(self, parents, idx):
        """Return list of ancestor group indices from immediate parent to root."""
        ancestors = []
        seen = set()
        cur = parents[idx]
        while cur is not None and cur not in seen and 0 <= cur < len(parents):
            seen.add(cur)
            ancestors.append(cur)
            cur = parents[cur]
        return ancestors

    def _handle_group_arm(self, tracks_list, group_idx, explicit_value=None):
        """Arm or disarm all armable tracks inside a group (including nested sub-groups)."""
        parents = self._build_group_parents(tracks_list)
        descendants = []
        for idx, track in enumerate(tracks_list):
            if group_idx in self._track_ancestors(parents, idx):
                if getattr(track, "can_be_armed", False):
                    descendants.append(track)
        if not descendants:
            return
        if explicit_value is not None:
            target = bool(explicit_value)
        else:
            all_armed = all(bool(t.arm) for t in descendants)
            target = not all_armed
        for track in descendants:
            if bool(track.arm) != target:
                track.arm = target

    # ------------------------------------------------------------------
    # State Snapshot & Chunked UDP Push
    # ------------------------------------------------------------------

    def _beats_per_bar(self, song):
        sig_num = int(getattr(song, "signature_numerator", 4) or 4)
        sig_den = int(getattr(song, "signature_denominator", 4) or 4)
        return float(sig_num) * (4.0 / float(sig_den))

    def _beats_to_bar_beat(self, beats, sig_num, sig_den):
        beat_unit = 4.0 / float(sig_den or 4)
        beats_per_bar = float(sig_num or 4) * beat_unit
        if beats < 0:
            beats = 0.0
        bar = int(beats // beats_per_bar) + 1
        rem_in_bar = beats % beats_per_bar
        beat = int(rem_in_bar // beat_unit) + 1
        sub = int(((rem_in_bar % beat_unit) / beat_unit) * 4.0) + 1
        return bar, beat, sub

    def _build_state(self):
        song = self._c_instance.song()
        sig_num = int(getattr(song, "signature_numerator", 4) or 4)
        sig_den = int(getattr(song, "signature_denominator", 4) or 4)
        current_time = float(song.current_song_time)
        bar, beat, sub = self._beats_to_bar_beat(current_time, sig_num, sig_den)

        # Cue points sorted chronologically while preserving Live's index
        cues = []
        for idx, cue in enumerate(song.cue_points):
            c_time = float(cue.time)
            c_bar, c_beat, _ = self._beats_to_bar_beat(c_time, sig_num, sig_den)
            cues.append({
                "index": idx,
                "name": str(cue.name),
                "time": round(c_time, 3),
                "bar": c_bar,
                "beat": c_beat,
            })
        cues.sort(key=lambda item: item["time"])

        # Tracks & Group hierarchy
        tracks_list = list(song.tracks)
        parents = self._build_group_parents(tracks_list)
        ancestors_map = [self._track_ancestors(parents, i) for i in range(len(tracks_list))]

        armable_counts = [0] * len(tracks_list)
        armed_counts = [0] * len(tracks_list)
        for idx, track in enumerate(tracks_list):
            if getattr(track, "can_be_armed", False):
                is_armed = bool(track.arm)
                for anc_idx in ancestors_map[idx]:
                    armable_counts[anc_idx] += 1
                    if is_armed:
                        armed_counts[anc_idx] += 1

        tracks = []
        for idx, track in enumerate(tracks_list):
            can_arm = bool(getattr(track, "can_be_armed", False))
            is_group = bool(getattr(track, "is_foldable", False))
            vol_param = track.mixer_device.volume
            vol_val = float(vol_param.value)
            try:
                vol_db = str(vol_param.str_for_value(vol_val))
            except Exception:
                vol_db = ""
            color_int = int(getattr(track, "color", 0x555555) or 0x555555)

            armable_ch = armable_counts[idx] if is_group else 0
            armed_ch = armed_counts[idx] if is_group else 0
            if not is_group or armable_ch == 0:
                group_arm_state = "none"
            elif armed_ch == armable_ch:
                group_arm_state = "all"
            elif armed_ch > 0:
                group_arm_state = "partial"
            else:
                group_arm_state = "none"

            tracks.append({
                "index": idx,
                "name": str(track.name),
                "color": "#%06x" % (color_int & 0xFFFFFF),
                "can_arm": can_arm,
                "arm": bool(track.arm) if can_arm else False,
                "mute": bool(track.mute),
                "solo": bool(track.solo),
                "is_group": is_group,
                "is_grouped": bool(getattr(track, "is_grouped", False)),
                "group_index": parents[idx],
                "depth": len(ancestors_map[idx]),
                "armable_children": armable_ch,
                "armed_children": armed_ch,
                "group_arm_state": group_arm_state,
                "volume": round(vol_val, 4),
                "volume_db": vol_db,
            })

        # Master track
        master_vol_param = song.master_track.mixer_device.volume
        master_vol = float(master_vol_param.value)
        try:
            master_db = str(master_vol_param.str_for_value(master_vol))
        except Exception:
            master_db = ""

        loop_start = float(song.loop_start)
        loop_length = float(song.loop_length)
        bpb = self._beats_per_bar(song)
        loop_start_bar, _, _ = self._beats_to_bar_beat(loop_start, sig_num, sig_den)
        loop_length_bars = round(loop_length / bpb, 2)

        return {
            "transport": {
                "is_playing": bool(song.is_playing),
                "is_paused": bool(self._is_paused and not song.is_playing),
                "record_mode": bool(song.record_mode),
                "is_counting_in": bool(getattr(song, "is_counting_in", False)),
                "metronome": bool(song.metronome),
                "loop": bool(song.loop),
                "loop_start": round(loop_start, 3),
                "loop_length": round(loop_length, 3),
                "loop_start_bar": loop_start_bar,
                "loop_length_bars": loop_length_bars,
                "tempo": round(float(song.tempo), 2),
                "sig_num": sig_num,
                "sig_den": sig_den,
                "current_time": round(current_time, 3),
                "bar": bar,
                "beat": beat,
                "sub": sub,
                "can_undo": bool(song.can_undo),
                "can_redo": bool(song.can_redo),
                "back_to_arranger": bool(getattr(song, "back_to_arranger", False)),
                "has_last_rec_pos": self._last_record_start_time is not None,
            },
            "cues": cues,
            "tracks": tracks,
            "master": {
                "volume": round(master_vol, 4),
                "volume_db": master_db,
            },
        }

    def _push_state(self, force=False):
        if self._socket is None or self._disconnected:
            return
        try:
            state = self._build_state()
            encoded = json.dumps(state, ensure_ascii=True, separators=(",", ":"))
        except Exception as exc:
            self._log("State snapshot error: %s" % exc)
            return

        now = time.monotonic()
        # Deduplicate unchanged snapshots, but always send a heartbeat every 1.0s
        if not force and encoded == self._last_state_json and (now - self._last_push_time < 1.0):
            return

        self._last_state_json = encoded
        self._last_push_time = now
        self._seq += 1

        total = max(1, (len(encoded) + MAX_CHUNK_CHARS - 1) // MAX_CHUNK_CHARS)
        for part in range(total):
            chunk = encoded[part * MAX_CHUNK_CHARS : (part + 1) * MAX_CHUNK_CHARS]
            packet = json.dumps(
                {"id": self._seq, "p": part, "n": total, "d": chunk},
                ensure_ascii=True,
                separators=(",", ":"),
            ).encode("ascii")
            try:
                self._socket.sendto(packet, self._reply_addr)
            except Exception:
                break
