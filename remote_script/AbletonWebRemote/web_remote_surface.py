"""
AbletonWebRemote — Self-contained Control Surface & Embedded Web Server for Ableton Live 12.

Runs directly inside Ableton Live 12's bundled Python 3.11 interpreter on both
macOS and Windows — no external Python installation or launcher script needed.

All Live Object Model (LOM) calls execute strictly on Ableton Live's main thread
via Live.Base.Timer (with automatic fallback to update_display), while the embedded
HTTP/SSE server runs on daemon threads communicating through thread-safe queues.
"""

import json
import queue
import time
import traceback

import Live

from .embedded_http import EmbeddedWebServer, StateHub, load_config, open_qr_in_browser

# Tracks how many times AbletonWebRemote was instantiated in this Live process.
# 1 = initial Ableton startup (respects auto_open_qr);
# >= 2 = user manually toggled Control Surface off -> on in Live Settings (always show QR).
_SESSION_INIT_COUNT = 0


class AbletonWebRemoteSurface:
    """Framework-free Ableton Live Control Surface with embedded Wi-Fi web remote."""

    def __init__(self, c_instance):
        self._c_instance = c_instance
        self._timer = None
        self._hub = StateHub()
        self._cmd_queue = queue.Queue(maxsize=256)
        self._web = EmbeddedWebServer(self._hub, self._cmd_queue)

        self._last_state_json = ""
        self._last_push_time = 0.0
        self._last_record_start_time = None
        self._was_recording = False
        self._had_recent_recording = False
        self._scrap_pending = None
        self._last_start_target = None
        self._pending_play_target = None
        self._post_play_snap = None
        self._stop_snap_target = None
        self._seek_guard_until = 0.0
        self._pending_cue_op = None
        self._disconnected = False

        # Publish initial snapshot before opening HTTP port
        self._push_state(force=True)
        self._start_web_server()
        self._setup_timer()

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
        if self._web is not None:
            try:
                self._web.stop()
            except Exception:
                pass
            self._web = None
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

    def _start_web_server(self):
        global _SESSION_INIT_COUNT
        try:
            url = self._web.start()
            _SESSION_INIT_COUNT += 1
            self._log("AbletonWebRemote listening at %s (init #%d)" % (url, _SESSION_INIT_COUNT))
            try:
                self._c_instance.show_message("AbletonWebRemote: %s" % url)
            except Exception:
                pass
            cfg = load_config()
            if cfg.get("auto_open_qr", True) or _SESSION_INIT_COUNT >= 2:
                open_qr_in_browser(self._web.port)
        except Exception as exc:
            self._log("Failed to start embedded HTTP server: %s\n%s" % (exc, traceback.format_exc()))
            try:
                self._c_instance.show_message("AbletonWebRemote failed to start web server (see Log.txt)")
            except Exception:
                pass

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
        if self._disconnected:
            return

        handled_any = False
        force_push = False

        # Drain all pending commands enqueued by the embedded HTTP server
        for _ in range(64):
            try:
                payload = self._cmd_queue.get_nowait()
            except queue.Empty:
                break

            try:
                if not isinstance(payload, dict):
                    continue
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
            is_recording_now = is_playing and bool(song.record_mode)
            cur_time = float(song.current_song_time)
            is_counting_in = bool(getattr(song, "is_counting_in", False))

            # Track recording sessions even if started directly inside Ableton Live
            if is_recording_now and not self._was_recording:
                if self._last_record_start_time is None or abs(cur_time - self._last_record_start_time) > 2.0:
                    self._last_record_start_time = cur_time
                self._had_recent_recording = True
            self._was_recording = is_recording_now

            # Complete deferred Scrap Take once Live finishes stopping & commits clip to Undo stack
            if self._scrap_pending is not None:
                if not is_playing:
                    if self._scrap_pending["stopped_at"] is None:
                        self._scrap_pending["stopped_at"] = now
                    elif (now - self._scrap_pending["stopped_at"]) >= 0.25:
                        rewind_to = self._scrap_pending["rewind_to"]
                        self._scrap_pending = None
                        self._had_recent_recording = False
                        if song.can_undo:
                            song.undo()
                        if rewind_to is not None:
                            self._seek_to(song, rewind_to)
                        force_push = True
                elif now > self._scrap_pending["deadline"]:
                    self._scrap_pending = None

            # Step multi-tick cue delete/move operations (Live 12 checks cue-at-playhead on next tick)
            if self._pending_cue_op is not None and not is_playing:
                if self._step_pending_cue_op(song, now):
                    force_push = True
            elif is_playing:
                self._pending_cue_op = None
                # Confirm Live 12 stayed at our post-start seek target once playback is active
                if self._post_play_snap is not None:
                    snap_target, snap_ts = self._post_play_snap
                    if is_counting_in:
                        self._post_play_snap = (snap_target, now)
                    else:
                        if abs(cur_time - snap_target) > 0.5:
                            song.current_song_time = snap_target
                            force_push = True
                        if (now - snap_ts) > 0.35:
                            self._post_play_snap = None
            else:
                self._post_play_snap = None

                # After STOP finishes stopping asynchronously, park playhead cleanly at start target
                if self._stop_snap_target is not None:
                    target = self._stop_snap_target
                    self._stop_snap_target = None
                    song.current_song_time = target
                    self._pending_play_target = target
                    self._seek_guard_until = now + 0.25
                    force_push = True
                elif self._pending_play_target is not None:
                    if now > self._seek_guard_until and abs(cur_time - self._pending_play_target) > 0.25:
                        # User manually moved cursor in Live while stopped -> honor Live's cursor
                        self._pending_play_target = None
                        self._last_start_target = None
        except Exception:
            is_playing = False

        # Push immediately on command/ping, ~20Hz while playing, ~4Hz while stopped
        interval = 0.05 if is_playing else 0.25
        if force_push or handled_any or (now - self._last_push_time >= interval):
            self._push_state(force=force_push or handled_any)

    # ------------------------------------------------------------------
    # Command Handling
    # ------------------------------------------------------------------

    def _seek_to(self, song, target_time):
        """Move playhead to target_time (beats) and remember it so Play/Rec starts here in Live 12."""
        target = max(0.0, float(target_time))
        self._stop_snap_target = None
        self._post_play_snap = None
        self._last_start_target = target
        song.current_song_time = target
        if not song.is_playing:
            self._pending_play_target = target
            self._seek_guard_until = time.monotonic() + 0.25
        else:
            self._pending_play_target = None

    def _begin_playback(self, song):
        """
        Live 12 verified playback start (no Pause mode — matches Ableton Live):
          - If a seek happened while stopped -> song.start_playing() THEN set current_song_time = target.
          - Otherwise -> song.start_playing() from Live's own Play Start Marker.
        """
        target = self._pending_play_target
        self._pending_play_target = None
        self._stop_snap_target = None

        song.start_playing()
        if target is not None:
            self._last_start_target = target
            if not getattr(song, "is_counting_in", False):
                song.current_song_time = target
            self._post_play_snap = (target, time.monotonic())
        else:
            self._last_start_target = float(song.current_song_time)
            self._post_play_snap = None

    def _step_pending_cue_op(self, song, now):
        """Execute multi-tick delete_cue / move_cue state machine cleanly on Live's main thread."""
        op = self._pending_cue_op
        if op is None or now < op["due"]:
            return False

        self._seek_guard_until = now + 0.3
        kind = op["kind"]
        stage = op["stage"]

        if kind == "delete":
            if stage == "toggle":
                song.set_or_delete_cue()
                op["stage"] = "restore"
                op["due"] = now + 0.06
                return True
            elif stage == "restore":
                song.current_song_time = op["prev_time"]
                self._pending_cue_op = None
                self._seek_guard_until = now + 0.25
                return True

        elif kind == "move":
            if stage == "delete_old":
                song.set_or_delete_cue()
                op["stage"] = "seek_target"
                op["due"] = now + 0.06
                return True
            elif stage == "seek_target":
                song.current_song_time = float(op["target_time"])
                op["stage"] = "create_new"
                op["due"] = now + 0.06
                return True
            elif stage == "create_new":
                song.set_or_delete_cue()
                op["stage"] = "rename_and_finish"
                op["due"] = now + 0.06
                return True
            elif stage == "rename_and_finish":
                target_time = float(op["target_time"])
                old_name = op["old_name"]
                new_cues = list(song.cue_points)
                if new_cues:
                    created = min(new_cues, key=lambda c: abs(float(c.time) - target_time))
                    if abs(float(created.time) - target_time) < 0.1:
                        try:
                            created.name = old_name
                        except Exception:
                            pass
                final_time = float(op["final_time"])
                self._pending_cue_op = None
                self._seek_to(song, final_time)
                return True

        self._pending_cue_op = None
        return False

    def _stop_playback(self, song):
        """Stop playback and return playhead to the start target once Live finishes stopping."""
        self._post_play_snap = None
        song.stop_playing()
        if self._last_start_target is not None:
            self._stop_snap_target = self._last_start_target
            self._seek_guard_until = time.monotonic() + 0.3

    def _handle_command(self, cmd, data):
        song = self._c_instance.song()

        # --- Transport & Recording ---
        if cmd == "play_toggle":
            if song.is_playing:
                self._stop_playback(song)
            else:
                self._begin_playback(song)

        elif cmd == "start_playing":
            self._begin_playback(song)

        elif cmd == "continue_playing":
            self._pending_play_target = None
            self._stop_snap_target = None
            self._post_play_snap = None
            song.continue_playing()

        elif cmd == "stop":
            if song.is_playing:
                self._stop_playback(song)
            else:
                # Classic DAW behavior: pressing Stop while already stopped rewinds to bar 1
                self._seek_to(song, 0.0)

        elif cmd == "record":
            self._scrap_pending = None
            if song.record_mode and song.is_playing:
                song.record_mode = False
                self._stop_playback(song)
            else:
                self._last_record_start_time = (
                    self._pending_play_target
                    if self._pending_play_target is not None
                    else float(song.current_song_time)
                )
                self._had_recent_recording = True
                song.record_mode = True
                if not song.is_playing:
                    self._begin_playback(song)

        elif cmd == "record_punch":
            song.record_mode = not bool(song.record_mode)

        elif cmd == "scrap_take":
            # Stop recording, wait for Live to commit the clip to Undo history, then undo & rewind
            was_active_rec = bool(song.is_playing) and bool(song.record_mode)
            rewind_to = self._last_record_start_time
            self._post_play_snap = None
            self._stop_snap_target = None

            if song.is_playing:
                song.stop_playing()
            if song.record_mode:
                song.record_mode = False

            if was_active_rec:
                # Defer undo until Live finishes stopping and pushes the recorded take onto Undo stack
                self._scrap_pending = {
                    "rewind_to": rewind_to,
                    "stopped_at": None if song.is_playing else time.monotonic(),
                    "deadline": time.monotonic() + 2.5,
                }
            elif self._had_recent_recording:
                # User stopped recording a moment ago and now tapped Scrap Take
                self._had_recent_recording = False
                if song.can_undo:
                    song.undo()
                if rewind_to is not None:
                    self._seek_to(song, rewind_to)
            elif rewind_to is not None:
                self._seek_to(song, rewind_to)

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
            cur = (
                self._pending_play_target
                if (not song.is_playing and self._pending_play_target is not None)
                else float(song.current_song_time)
            )
            earlier = [float(c.time) for c in song.cue_points if float(c.time) < cur - 0.5]
            self._seek_to(song, max(earlier) if earlier else 0.0)

        elif cmd == "jump_next_cue":
            cur = (
                self._pending_play_target
                if (not song.is_playing and self._pending_play_target is not None)
                else float(song.current_song_time)
            )
            later = [float(c.time) for c in song.cue_points if float(c.time) > cur + 0.1]
            if later:
                self._seek_to(song, min(later))

        elif cmd == "set_or_delete_cue":
            prev_time = float(song.current_song_time)
            if not song.is_playing and data.get("snap", True):
                bpb = self._beats_per_bar(song)
                snapped = max(0.0, round(prev_time / bpb) * bpb)
                song.current_song_time = float(snapped)
                self._seek_guard_until = time.monotonic() + 0.25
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
                was_on_cue = abs(prev_time - old_time) < 0.1
                final_time = float(target_time) if (data.get("to_playhead") or was_on_cue) else prev_time
                # Seek now, then delete/create/rename on subsequent ticks so Live 12 registers cue-at-playhead
                song.current_song_time = old_time
                now = time.monotonic()
                self._seek_guard_until = now + 0.3
                self._pending_cue_op = {
                    "kind": "move",
                    "stage": "delete_old",
                    "old_time": old_time,
                    "target_time": float(target_time),
                    "old_name": old_name,
                    "final_time": final_time,
                    "due": now + 0.06,
                }

        elif cmd == "delete_cue":
            if song.is_playing:
                return
            idx = int(data.get("index", -1))
            cues = list(song.cue_points)
            if 0 <= idx < len(cues):
                prev_time = float(song.current_song_time)
                old_time = float(cues[idx].time)
                song.current_song_time = old_time
                now = time.monotonic()
                self._seek_guard_until = now + 0.3
                self._pending_cue_op = {
                    "kind": "delete",
                    "stage": "toggle",
                    "old_time": old_time,
                    "prev_time": prev_time,
                    "due": now + 0.06,
                }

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
            "connected": True,
            "mode": "live",
            "transport": {
                "is_playing": bool(song.is_playing),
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
        if self._disconnected or self._hub is None:
            return
        try:
            state = self._build_state()
            encoded = json.dumps(state, ensure_ascii=True, separators=(",", ":"))
        except Exception as exc:
            self._log("State snapshot error: %s" % exc)
            return

        now = time.monotonic()
        if not force and encoded == self._last_state_json and (now - self._last_push_time < 1.0):
            return

        self._last_state_json = encoded
        self._last_push_time = now
        self._hub.publish_json(encoded)
