(() => {
  "use strict";

  let latestState = null;
  let trackFilter = "all";
  let scrapConfirmTimer = null;
  let toastTimer = null;
  let wakeLock = null;
  let wakeLockDesired = false;
  const collapsedGroups = new Set(); // Local phone-only collapse state for "All" view (default expanded)
  const expandedInGroups = new Set(); // Local phone-only expand state for "Groups" view (default folded)
  let editingCue = null; // { index, name, expectedTime } while Locator Edit Modal is open

  // Prevent incoming SSE frames from snapping a slider the user is actively dragging
  const activeSliders = new Map(); // key ("master" or track index) -> timestamp ms
  const sliderSendTimers = new Map();

  // Cached DOM references
  const el = {
    connBadge: document.getElementById("conn-badge"),
    connLabel: document.getElementById("conn-label"),
    recIndicator: document.getElementById("rec-indicator"),
    offlineBanner: document.getElementById("offline-banner"),
    tcBar: document.getElementById("tc-bar"),
    tcBeat: document.getElementById("tc-beat"),
    tcSub: document.getElementById("tc-sub"),
    beatDots: document.getElementById("beat-dots"),
    btnWakeLock: document.getElementById("btn-wakelock"),
    btnQr: document.getElementById("btn-qr"),
    btnStop: document.getElementById("btn-stop"),
    iconStop: document.getElementById("icon-stop"),
    iconStart: document.getElementById("icon-start"),
    labelStop: document.getElementById("label-stop"),
    btnPlay: document.getElementById("btn-play"),
    labelPlay: document.getElementById("label-play"),
    btnRecord: document.getElementById("btn-record"),
    labelRec: document.getElementById("label-rec"),
    btnScrap: document.getElementById("btn-scrap"),
    scrapLabel: document.getElementById("scrap-label"),
    btnUndo: document.getElementById("btn-undo"),
    btnRedo: document.getElementById("btn-redo"),
    btnMetro: document.getElementById("btn-metro"),
    btnLoop: document.getElementById("btn-loop"),
    btnTap: document.getElementById("btn-tap"),
    btnBpmDown: document.getElementById("btn-bpm-down"),
    btnBpmUp: document.getElementById("btn-bpm-up"),
    btnBpmEdit: document.getElementById("btn-bpm-edit"),
    bpmVal: document.getElementById("bpm-val"),
    sigVal: document.getElementById("sig-val"),
    badgeCues: document.getElementById("badge-cues"),
    badgeArmed: document.getElementById("badge-armed"),
    countGroups: document.getElementById("count-groups"),
    countArmed: document.getElementById("count-armed"),
    countUnarmed: document.getElementById("count-unarmed"),
    pillArmed: document.querySelector('[data-track-filter="armed"]'),
    pillUnarmed: document.querySelector('[data-track-filter="unarmed"]'),
    chkAutoLoopCue: document.getElementById("chk-autoloop-cue"),
    btnPrevCue: document.getElementById("btn-prev-cue"),
    btnNextCue: document.getElementById("btn-next-cue"),
    btnDropCue: document.getElementById("btn-drop-cue"),
    cueList: document.getElementById("cue-list"),
    cueEmpty: document.getElementById("cue-empty"),
    masterSlider: document.getElementById("master-slider"),
    masterDb: document.getElementById("master-db"),
    btnDisarmAll: document.getElementById("btn-disarm-all"),
    btnUnsoloAll: document.getElementById("btn-unsolo-all"),
    btnUnmuteAll: document.getElementById("btn-unmute-all"),
    trackList: document.getElementById("track-list"),
    trackEmpty: document.getElementById("track-empty"),
    qrModal: document.getElementById("qr-modal"),
    btnCloseQr: document.getElementById("btn-close-qr"),
    qrUrlLan: document.getElementById("qr-url-lan"),
    qrUrlBonjour: document.getElementById("qr-url-bonjour"),
    qrAutoOpenRow: document.getElementById("qr-auto-open-row"),
    chkAutoOpenQr: document.getElementById("chk-auto-open-qr"),
    appVersion: document.getElementById("app-version"),
    bpmModal: document.getElementById("bpm-modal"),
    btnCloseBpm: document.getElementById("btn-close-bpm"),
    bpmForm: document.getElementById("bpm-form"),
    bpmInput: document.getElementById("bpm-input"),
    loopBar: document.getElementById("loop-bar"),
    loopRange: document.getElementById("loop-range"),
    btnLoopJump: document.getElementById("btn-loop-jump"),
    btnLoopStartHere: document.getElementById("btn-loop-start-here"),
    btnLoopHalve: document.getElementById("btn-loop-halve"),
    btnLoopLenMinus: document.getElementById("btn-loop-len-minus"),
    btnLoopLenPlus: document.getElementById("btn-loop-len-plus"),
    btnLoopDouble: document.getElementById("btn-loop-double"),
    btnLoopShiftLeft: document.getElementById("btn-loop-shift-left"),
    btnLoopShiftRight: document.getElementById("btn-loop-shift-right"),
    cueModal: document.getElementById("cue-modal"),
    cueModalTitle: document.getElementById("cue-modal-title"),
    cueModalPos: document.getElementById("cue-modal-pos"),
    btnCloseCue: document.getElementById("btn-close-cue"),
    cueRenameForm: document.getElementById("cue-rename-form"),
    cueNameInput: document.getElementById("cue-name-input"),
    btnCueLoopSection: document.getElementById("btn-cue-loop-section"),
    cueMoveWarning: document.getElementById("cue-move-warning"),
    btnCueToPlayhead: document.getElementById("btn-cue-to-playhead"),
    btnCueDelete: document.getElementById("btn-cue-delete"),
    toast: document.getElementById("toast"),
  };

  // Restore saved preference for Auto-Loop on locators
  try {
    el.chkAutoLoopCue.checked = localStorage.getItem("ableton_autoloop_cue") === "1";
  } catch (_) {}
  el.chkAutoLoopCue.addEventListener("change", () => {
    try {
      localStorage.setItem("ableton_autoloop_cue", el.chkAutoLoopCue.checked ? "1" : "0");
    } catch (_) {}
  });

  function vibrate(ms = 12) {
    if (navigator.vibrate) {
      try { navigator.vibrate(ms); } catch (_) {}
    }
  }

  function showToast(msg) {
    el.toast.textContent = msg;
    el.toast.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.toast.classList.add("hidden"), 2000);
  }

  async function sendCmd(cmd, extra = {}) {
    try {
      await fetch("/api/cmd", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cmd, ...extra }),
      });
    } catch (_) {
      showToast("Connection lost — retrying...");
    }
  }

  function sendVolumeThrottled(key, cmd, payload) {
    activeSliders.set(key, Date.now());
    const prev = sliderSendTimers.get(key);
    if (prev) clearTimeout(prev);
    sliderSendTimers.set(
      key,
      setTimeout(() => {
        sliderSendTimers.delete(key);
        sendCmd(cmd, payload);
      }, 45)
    );
  }

  function isSliderLocked(key) {
    const ts = activeSliders.get(key);
    if (!ts) return false;
    if (Date.now() - ts < 350) return true;
    activeSliders.delete(key);
    return false;
  }

  // ---------------- Wake Lock (keep rehearsal screen on) ----------------
  async function toggleWakeLock() {
    if (!("wakeLock" in navigator)) {
      showToast("Screen Wake Lock requires HTTPS or newer browser");
      return;
    }
    if (wakeLock) {
      wakeLockDesired = false;
      try { await wakeLock.release(); } catch (_) {}
      wakeLock = null;
      el.btnWakeLock.classList.remove("active");
      showToast("Screen auto-lock restored");
      return;
    }
    wakeLockDesired = true;
    await acquireWakeLock();
  }

  async function acquireWakeLock() {
    if (!wakeLockDesired || !("wakeLock" in navigator)) return;
    try {
      wakeLock = await navigator.wakeLock.request("screen");
      el.btnWakeLock.classList.add("active");
      showToast("Screen will stay awake");
      wakeLock.addEventListener("release", () => {
        wakeLock = null;
        if (!wakeLockDesired) el.btnWakeLock.classList.remove("active");
      });
    } catch (_) {
      el.btnWakeLock.classList.remove("active");
    }
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && wakeLockDesired && !wakeLock) {
      acquireWakeLock();
    }
  });

  // ---------------- Render Functions ----------------
  let lastBeatDotsSig = 0;

  function renderState(state) {
    latestState = state;
    const tr = state.transport || {};
    const connected = Boolean(state.connected);
    const isDemo = state.mode === "demo";
    const isPlaying = Boolean(tr.is_playing);
    const isRecordMode = Boolean(tr.record_mode);
    const isActivelyRecording = isPlaying && isRecordMode;

    // Header connection pill
    el.connBadge.classList.remove("online", "offline", "demo");
    if (isDemo) {
      el.connBadge.classList.add("demo");
      el.connLabel.textContent = "DEMO MODE";
    } else if (connected) {
      el.connBadge.classList.add("online");
      el.connLabel.textContent = "LIVE 12";
    } else {
      el.connBadge.classList.add("offline");
      el.connLabel.textContent = "WAITING";
    }

    el.offlineBanner.classList.toggle("hidden", connected || isDemo);
    el.recIndicator.classList.toggle("hidden", !isActivelyRecording);
    document.body.classList.toggle("is-recording", isActivelyRecording);
    if (el.appVersion && state.version) {
      el.appVersion.textContent = `v${state.version} · `;
    }

    // Timecode
    const bar = tr.bar || 1;
    const beat = tr.beat || 1;
    const sub = tr.sub || 1;
    const sigNum = Math.max(1, Math.min(16, tr.sig_num || 4));
    const sigDen = tr.sig_den || 4;

    el.tcBar.textContent = String(bar).padStart(3, "0");
    el.tcBeat.textContent = String(beat);
    el.tcSub.textContent = "." + String(sub);

    if (lastBeatDotsSig !== sigNum) {
      lastBeatDotsSig = sigNum;
      el.beatDots.innerHTML = "";
      for (let i = 1; i <= sigNum; i++) {
        const dot = document.createElement("span");
        dot.className = "beat-dot" + (i === 1 ? " downbeat" : "");
        el.beatDots.appendChild(dot);
      }
    }
    const dots = el.beatDots.children;
    for (let i = 0; i < dots.length; i++) {
      dots[i].classList.toggle("active", i + 1 === beat);
    }

    // Primary transport buttons (Live-native: Stop/Start + Play/Playing + Rec)
    el.iconStop.classList.toggle("hidden", !isPlaying);
    el.iconStart.classList.toggle("hidden", isPlaying);
    el.labelStop.textContent = isPlaying ? "STOP" : "START";
    el.btnStop.title = isPlaying ? "Stop playback" : "Back to Bar 1";

    el.btnPlay.classList.toggle("active", isPlaying);
    el.labelPlay.textContent = isPlaying ? "PLAYING" : "PLAY";

    el.btnRecord.classList.toggle("active", isActivelyRecording);
    el.btnRecord.classList.toggle("armed-only", isRecordMode && !isPlaying);
    el.labelRec.textContent = isActivelyRecording ? "STOP REC" : "REC";

    // Secondary toggles
    el.btnUndo.disabled = !tr.can_undo;
    el.btnRedo.disabled = !tr.can_redo;
    el.btnMetro.classList.toggle("active-amber", Boolean(tr.metronome));
    el.btnLoop.classList.toggle("active-cyan", Boolean(tr.loop));

    // BPM & Signature
    el.bpmVal.textContent = Number(tr.tempo || 120).toFixed(1);
    el.sigVal.textContent = `${sigNum}/${sigDen}`;

    // Loop Control Strip (visible when Loop is active)
    const loopOn = Boolean(tr.loop);
    el.loopBar.classList.toggle("hidden", !loopOn);
    if (loopOn) {
      const bpb = sigNum * (4 / sigDen);
      const startBar = tr.loop_start_bar || Math.floor((tr.loop_start || 0) / bpb) + 1;
      const lenBarsRaw = tr.loop_length_bars ?? ((tr.loop_length || bpb * 4) / bpb);
      const lenBars = Number.isInteger(lenBarsRaw) ? lenBarsRaw : Number(lenBarsRaw.toFixed(2));
      const endBar = Number((startBar + lenBars).toFixed(2));
      const unit = lenBars === 1 ? "bar" : "bars";
      el.loopRange.textContent = `Bar ${startBar} → ${endBar} (${lenBars} ${unit})`;
    }

    // Render Cues & Tracks
    renderCues(state.cues || [], tr.current_time || 0);
    syncCueModal(state);
    renderMaster(state.master || { volume: 0.85, volume_db: "0.0 dB" });
    renderTracks(state.tracks || []);
  }

  let lastCuesSignature = "";

  function attachCueCardInteractions(btn, cue) {
    let holdTimer = null;
    let startX = 0;
    let startY = 0;
    let didLongPress = false;

    const cancelHold = () => {
      if (holdTimer) {
        clearTimeout(holdTimer);
        holdTimer = null;
      }
      btn.classList.remove("holding");
    };

    btn.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 && e.pointerType === "mouse") return;
      didLongPress = false;
      startX = e.clientX;
      startY = e.clientY;
      btn.classList.add("holding");
      holdTimer = setTimeout(() => {
        holdTimer = null;
        didLongPress = true;
        btn.classList.remove("holding");
        vibrate(25);
        openCueModal(cue.index);
      }, 420);
    });

    btn.addEventListener("pointermove", (e) => {
      if (!holdTimer) return;
      if (Math.hypot(e.clientX - startX, e.clientY - startY) > 10) {
        cancelHold();
      }
    });

    btn.addEventListener("pointerup", cancelHold);
    btn.addEventListener("pointercancel", cancelHold);
    btn.addEventListener("pointerleave", cancelHold);

    btn.addEventListener("contextmenu", (e) => {
      e.preventDefault();
    });

    btn.addEventListener("click", (e) => {
      if (didLongPress) {
        didLongPress = false;
        e.preventDefault();
        return;
      }
      vibrate(14);
      const autoLoop = el.chkAutoLoopCue.checked;
      const tr = latestState?.transport || {};
      const alreadyAtCue = !tr.is_playing && Math.abs((tr.current_time || 0) - cue.time) < 0.25;
      sendCmd("jump_to_cue", { index: cue.index, auto_loop: autoLoop, play_if_active: true });
      if (alreadyAtCue) {
        showToast(`Playing from ${cue.name}`);
      } else if (autoLoop) {
        showToast(`Looping ${cue.name}`);
      } else {
        showToast(`Jumped to ${cue.name}`);
      }
    });
  }

  function resolveEditingCue(cues) {
    if (!editingCue || !Array.isArray(cues) || cues.length === 0) return null;
    if (editingCue.expectedTime !== null && editingCue.expectedTime !== undefined) {
      const byTime = cues.find((c) => Math.abs(c.time - editingCue.expectedTime) < 0.15);
      if (byTime) {
        editingCue.index = byTime.index;
        editingCue.name = byTime.name;
        editingCue.expectedTime = null;
        return byTime;
      }
    }
    const byIdx = cues.find((c) => c.index === editingCue.index);
    if (byIdx) return byIdx;
    return cues.find((c) => c.name === editingCue.name) || null;
  }

  function openCueModal(cueIndex) {
    const cues = latestState?.cues || [];
    const cue = cues.find((c) => c.index === cueIndex);
    if (!cue) return;
    editingCue = { index: cue.index, name: cue.name, expectedTime: null };
    el.cueNameInput.value = cue.name || "";
    el.cueModal.classList.remove("hidden");
    syncCueModal(latestState);
  }

  function closeCueModal() {
    editingCue = null;
    el.cueModal.classList.add("hidden");
  }

  function syncCueModal(state) {
    if (!editingCue || el.cueModal.classList.contains("hidden")) return;
    const cues = state?.cues || [];
    const tr = state?.transport || {};
    const cue = resolveEditingCue(cues);
    if (!cue) {
      closeCueModal();
      return;
    }

    const sigNum = tr.sig_num || 4;
    const sigDen = tr.sig_den || 4;
    const bpb = sigNum * (4 / sigDen);
    const isPlaying = Boolean(tr.is_playing);

    el.cueModalTitle.textContent = cue.name || `Cue ${cue.index + 1}`;
    el.cueModalPos.textContent = `Bar ${cue.bar}.${cue.beat}`;
    if (document.activeElement !== el.cueNameInput) {
      el.cueNameInput.value = cue.name || "";
    }

    // Show section length preview on Loop This Section button
    const nextCue = cues.find((c) => c.time > cue.time + 0.01);
    if (nextCue) {
      const secBars = Number(((nextCue.time - cue.time) / bpb).toFixed(2));
      el.btnCueLoopSection.textContent = `Loop Section (Bar ${cue.bar} → ${nextCue.bar} · ${secBars} ${secBars === 1 ? "bar" : "bars"})`;
    } else {
      el.btnCueLoopSection.textContent = `Loop from Bar ${cue.bar}`;
    }

    // Playhead grid-snapped bar preview
    const snappedBar = Math.max(1, Math.round((tr.current_time || 0) / bpb) + 1);
    el.btnCueToPlayhead.textContent = `Move to Playhead (Bar ${snappedBar}.1)`;

    // Guard move & delete while playing
    el.cueMoveWarning.classList.toggle("hidden", !isPlaying);
    el.cueModal.querySelectorAll(".cue-move-btn").forEach((b) => {
      b.disabled = isPlaying;
    });
  }

  function renderCues(cues, currentTime) {
    el.badgeCues.textContent = String(cues.length);
    el.cueEmpty.classList.toggle("hidden", cues.length > 0);

    // Find which cue section the playhead is currently inside
    let activeCueIndex = -1;
    for (let i = 0; i < cues.length; i++) {
      if (currentTime + 0.05 >= cues[i].time) {
        activeCueIndex = cues[i].index;
      }
    }

    const sig = cues.map((c) => `${c.index}:${c.name}:${c.bar}.${c.beat}`).join("|");
    if (sig !== lastCuesSignature) {
      lastCuesSignature = sig;
      el.cueList.innerHTML = "";
      for (const cue of cues) {
        const btn = document.createElement("button");
        btn.className = "cue-card";
        btn.dataset.cueIndex = String(cue.index);

        const nameEl = document.createElement("div");
        nameEl.className = "cue-name";
        nameEl.textContent = cue.name || `Cue ${cue.index + 1}`;

        const metaEl = document.createElement("div");
        metaEl.className = "cue-meta";
        metaEl.textContent = `Bar ${cue.bar}.${cue.beat}`;

        btn.appendChild(nameEl);
        btn.appendChild(metaEl);
        attachCueCardInteractions(btn, cue);
        el.cueList.appendChild(btn);
      }
    }

    // Update current section highlight without rebuilding DOM
    const cards = el.cueList.children;
    for (let i = 0; i < cards.length; i++) {
      const card = cards[i];
      card.classList.toggle("current", Number(card.dataset.cueIndex) === activeCueIndex);
    }
  }

  function renderMaster(master) {
    el.masterDb.textContent = master.volume_db || "0.0 dB";
    if (!isSliderLocked("master")) {
      el.masterSlider.value = String(master.volume ?? 0.85);
    }
  }

  let lastTracksStructure = "";

  function isHiddenByCollapsedAncestor(tr, trackByIndex, mode) {
    let cur = tr.group_index;
    let guard = 0;
    while (cur !== null && cur !== undefined && guard < 16) {
      if (mode === "groups") {
        if (!expandedInGroups.has(cur)) return true;
      } else {
        if (collapsedGroups.has(cur)) return true;
      }
      const parent = trackByIndex.get(cur);
      if (!parent) break;
      cur = parent.group_index;
      guard++;
    }
    return false;
  }

  function renderTracks(tracks) {
    const trackByIndex = new Map();
    const groupsWithAnyChildren = new Set();
    const groupsWithNestedGroups = new Set();
    for (const tr of tracks) {
      trackByIndex.set(tr.index, tr);
      if (tr.group_index !== null && tr.group_index !== undefined) {
        groupsWithAnyChildren.add(tr.group_index);
        if (tr.is_group) {
          groupsWithNestedGroups.add(tr.group_index);
        }
      }
    }

    const groupCount = tracks.filter((t) => t.is_group).length;
    const armedCount = tracks.filter((t) => t.can_arm && t.arm).length;
    const unarmedCount = tracks.filter((t) => t.can_arm && !t.arm).length;

    el.badgeArmed.textContent = String(armedCount);
    el.badgeArmed.classList.toggle("has-armed", armedCount > 0);
    if (el.countGroups) el.countGroups.textContent = String(groupCount);
    if (el.countArmed) el.countArmed.textContent = String(armedCount);
    if (el.countUnarmed) el.countUnarmed.textContent = String(unarmedCount);
    if (el.pillArmed) el.pillArmed.classList.toggle("has-armed", armedCount > 0);
    if (el.pillUnarmed) el.pillUnarmed.classList.toggle("has-unarmed", unarmedCount > 0);

    let visible;
    if (trackFilter === "groups") {
      visible = tracks.filter(
        (t) => t.is_group && !isHiddenByCollapsedAncestor(t, trackByIndex, "groups")
      );
    } else if (trackFilter === "armed") {
      visible = tracks.filter(
        (t) =>
          (t.can_arm && t.arm) ||
          (t.is_group && (t.armed_children || 0) > 0)
      );
    } else if (trackFilter === "unarmed") {
      visible = tracks.filter(
        (t) =>
          (t.can_arm && !t.arm) ||
          (t.is_group && (t.armable_children || 0) > (t.armed_children || 0))
      );
    } else {
      visible = tracks.filter((t) => !isHiddenByCollapsedAncestor(t, trackByIndex, "all"));
    }

    el.trackEmpty.classList.toggle("hidden", visible.length > 0);
    if (visible.length === 0) {
      if (trackFilter === "groups") {
        el.trackEmpty.textContent = "No group tracks in this Live set.";
      } else if (trackFilter === "armed") {
        el.trackEmpty.textContent = "No tracks are currently armed.";
      } else if (trackFilter === "unarmed") {
        el.trackEmpty.textContent =
          armedCount > 0
            ? "All armable tracks are armed — ready to record!"
            : "No armable tracks in this Live set.";
      } else {
        el.trackEmpty.textContent = "No tracks found.";
      }
    }

    const foldableSet =
      trackFilter === "groups"
        ? groupsWithNestedGroups
        : trackFilter === "all"
          ? groupsWithAnyChildren
          : null;

    const isFolded = (idx) =>
      trackFilter === "groups" ? !expandedInGroups.has(idx) : collapsedGroups.has(idx);

    const structSig =
      trackFilter +
      "|" +
      visible
        .map((t) => {
          const canFold = Boolean(foldableSet && foldableSet.has(t.index));
          return `${t.index}:${t.name}:${t.color}:${t.can_arm}:${t.is_group}:${t.is_grouped}:${t.depth || 0}:${t.armable_children || 0}:${canFold ? 1 : 0}:${canFold && isFolded(t.index) ? 1 : 0}`;
        })
        .join("|");

    if (structSig !== lastTracksStructure) {
      lastTracksStructure = structSig;
      el.trackList.innerHTML = "";
      for (const tr of visible) {
        const canFold = Boolean(foldableSet && foldableSet.has(tr.index));
        el.trackList.appendChild(createTrackCard(tr, canFold, canFold && isFolded(tr.index)));
      }
    }

    // Patch dynamic state (arm, group arm ratio, mute, solo, volume) without interrupting touch drags
    for (const tr of visible) {
      const card = el.trackList.querySelector(`[data-track-index="${tr.index}"]`);
      if (!card) continue;

      const isGrp = Boolean(tr.is_group);
      const grpState = tr.group_arm_state || "none";
      const isFullyArmed = isGrp ? grpState === "all" : Boolean(tr.arm);
      const isPartialArmed = isGrp && grpState === "partial";

      card.classList.toggle("is-armed", isFullyArmed);
      card.classList.toggle("is-partial-armed", isPartialArmed);
      card.classList.toggle("is-muted", Boolean(tr.mute));

      const armBtn = card.querySelector(".tr-btn.arm");
      const muteBtn = card.querySelector(".tr-btn.mute");
      const soloBtn = card.querySelector(".tr-btn.solo");
      const ratioEl = card.querySelector(".group-ratio");
      const slider = card.querySelector(".vol-slider");
      const dbEl = card.querySelector(".db-readout");

      if (armBtn) {
        armBtn.classList.toggle("active", isFullyArmed);
        armBtn.classList.toggle("partial", isPartialArmed);
      }
      if (ratioEl && isGrp) {
        const armedCh = tr.armed_children || 0;
        const totalCh = tr.armable_children || 0;
        ratioEl.textContent = `${armedCh}/${totalCh}`;
        ratioEl.classList.toggle("all", grpState === "all");
        ratioEl.classList.toggle("partial", grpState === "partial");
      }
      if (muteBtn) muteBtn.classList.toggle("active", Boolean(tr.mute));
      if (soloBtn) soloBtn.classList.toggle("active", Boolean(tr.solo));
      if (dbEl) dbEl.textContent = tr.volume_db || "";
      if (slider && !isSliderLocked(tr.index)) {
        slider.value = String(tr.volume ?? 0.85);
      }
    }
  }

  function createTrackCard(tr, canFold, isCollapsed) {
    const depth = tr.depth || (tr.is_grouped ? 1 : 0);
    const card = document.createElement("div");
    let cls = "track-card";
    if (tr.is_group) cls += " is-group";
    if (depth >= 2) cls += " is-grouped depth-2";
    else if (depth === 1) cls += " is-grouped";
    card.className = cls;
    card.dataset.trackIndex = String(tr.index);

    const colorBar = document.createElement("div");
    colorBar.className = "track-color-bar";
    colorBar.style.background = tr.color || "#64748b";
    card.appendChild(colorBar);

    const top = document.createElement("div");
    top.className = "track-top";

    const info = document.createElement("div");
    info.className = "track-info";

    if (tr.is_group && canFold) {
      const foldBtn = document.createElement("button");
      foldBtn.className = "fold-btn";
      foldBtn.textContent = isCollapsed ? "▸" : "▾";
      foldBtn.title = isCollapsed ? "Expand nested tracks" : "Collapse nested tracks";
      foldBtn.setAttribute("aria-label", foldBtn.title);
      foldBtn.addEventListener("click", () => {
        vibrate(8);
        if (trackFilter === "groups") {
          if (expandedInGroups.has(tr.index)) {
            expandedInGroups.delete(tr.index);
          } else {
            expandedInGroups.add(tr.index);
          }
        } else {
          if (collapsedGroups.has(tr.index)) {
            collapsedGroups.delete(tr.index);
          } else {
            collapsedGroups.add(tr.index);
          }
        }
        lastTracksStructure = "";
        if (latestState) renderTracks(latestState.tracks || []);
      });
      info.appendChild(foldBtn);
    }

    const nameEl = document.createElement("span");
    nameEl.className = "track-name";
    nameEl.textContent = tr.name;
    info.appendChild(nameEl);

    if (tr.is_group) {
      const tag = document.createElement("span");
      tag.className = "group-tag";
      tag.textContent = "GRP";
      info.appendChild(tag);

      if ((tr.armable_children || 0) > 0) {
        const ratio = document.createElement("span");
        ratio.className = "group-ratio";
        ratio.textContent = `${tr.armed_children || 0}/${tr.armable_children}`;
        info.appendChild(ratio);
      }
    }

    const btns = document.createElement("div");
    btns.className = "track-btns";

    const armBtn = document.createElement("button");
    armBtn.className = "tr-btn arm";
    armBtn.textContent = "R";
    if (tr.is_group) {
      const hasArmable = (tr.armable_children || 0) > 0;
      armBtn.title = hasArmable ? "Arm / Disarm entire group" : "No armable tracks in group";
      armBtn.disabled = !hasArmable;
      armBtn.addEventListener("click", () => {
        vibrate(18);
        const cur = (latestState?.tracks || []).find((x) => x.index === tr.index) || tr;
        const willDisarm = cur.group_arm_state === "all";
        sendCmd("group_arm", { index: tr.index });
        showToast(
          willDisarm
            ? `Disarmed group: ${cur.name}`
            : `Armed all ${cur.armable_children} tracks in ${cur.name}`
        );
      });
    } else {
      armBtn.title = "Record Arm";
      armBtn.disabled = !tr.can_arm;
      armBtn.addEventListener("click", () => {
        vibrate(14);
        sendCmd("track_arm", { index: tr.index });
      });
    }

    const muteBtn = document.createElement("button");
    muteBtn.className = "tr-btn mute";
    muteBtn.textContent = "M";
    muteBtn.title = "Mute";
    muteBtn.addEventListener("click", () => {
      vibrate(10);
      sendCmd("track_mute", { index: tr.index });
    });

    const soloBtn = document.createElement("button");
    soloBtn.className = "tr-btn solo";
    soloBtn.textContent = "S";
    soloBtn.title = "Solo";
    soloBtn.addEventListener("click", () => {
      vibrate(10);
      sendCmd("track_solo", { index: tr.index });
    });

    btns.appendChild(armBtn);
    btns.appendChild(muteBtn);
    btns.appendChild(soloBtn);

    top.appendChild(info);
    top.appendChild(btns);
    card.appendChild(top);

    const bottom = document.createElement("div");
    bottom.className = "track-bottom";

    const faderWrap = document.createElement("div");
    faderWrap.className = "fader-wrap";

    const tick = document.createElement("div");
    tick.className = "fader-zero-tick";
    faderWrap.appendChild(tick);

    const slider = document.createElement("input");
    slider.className = "vol-slider";
    slider.type = "range";
    slider.min = "0";
    slider.max = "1";
    slider.step = "0.002";
    slider.value = String(tr.volume ?? 0.85);
    slider.setAttribute("aria-label", `${tr.name} volume`);
    slider.addEventListener("input", () => {
      sendVolumeThrottled(tr.index, "track_volume", {
        index: tr.index,
        value: parseFloat(slider.value),
      });
    });
    faderWrap.appendChild(slider);

    const dbBtn = document.createElement("button");
    dbBtn.className = "db-readout";
    dbBtn.textContent = tr.volume_db || "0.0 dB";
    dbBtn.title = "Double-tap to reset to 0.0 dB";
    let lastTap = 0;
    dbBtn.addEventListener("click", () => {
      const now = Date.now();
      if (now - lastTap < 380) {
        slider.value = "0.85";
        sendCmd("track_volume", { index: tr.index, value: 0.85 });
        showToast(`${tr.name} → 0.0 dB`);
      }
      lastTap = now;
    });

    bottom.appendChild(faderWrap);
    bottom.appendChild(dbBtn);
    card.appendChild(bottom);

    return card;
  }

  // ---------------- Button Bindings ----------------
  el.btnStop.addEventListener("click", () => {
    vibrate(14);
    const wasPlaying = Boolean(latestState?.transport?.is_playing);
    sendCmd("stop");
    if (!wasPlaying) {
      showToast("Back to Bar 1");
    }
  });

  el.btnPlay.addEventListener("click", () => {
    vibrate(14);
    sendCmd("play_toggle");
  });

  el.btnRecord.addEventListener("click", () => {
    vibrate(25);
    sendCmd("record");
  });

  // Two-tap safe Scrap Take (stops, undoes take, rewinds to record start)
  el.btnScrap.addEventListener("click", () => {
    if (el.btnScrap.classList.contains("confirming")) {
      clearTimeout(scrapConfirmTimer);
      el.btnScrap.classList.remove("confirming");
      el.scrapLabel.textContent = "SCRAP TAKE";
      vibrate(30);
      sendCmd("scrap_take");
      showToast("Take scrapped & rewound");
    } else {
      vibrate(12);
      el.btnScrap.classList.add("confirming");
      el.scrapLabel.textContent = "TAP TO SCRAP";
      clearTimeout(scrapConfirmTimer);
      scrapConfirmTimer = setTimeout(() => {
        el.btnScrap.classList.remove("confirming");
        el.scrapLabel.textContent = "SCRAP TAKE";
      }, 3000);
    }
  });

  el.btnUndo.addEventListener("click", () => {
    vibrate(12);
    sendCmd("undo");
    showToast("Undo");
  });

  el.btnRedo.addEventListener("click", () => {
    vibrate(12);
    sendCmd("redo");
    showToast("Redo");
  });

  el.btnMetro.addEventListener("click", () => {
    vibrate(10);
    sendCmd("metronome");
  });

  el.btnLoop.addEventListener("click", () => {
    vibrate(10);
    sendCmd("loop");
  });

  el.btnTap.addEventListener("pointerdown", () => {
    vibrate(10);
    el.btnTap.classList.add("flash");
    setTimeout(() => el.btnTap.classList.remove("flash"), 100);
    sendCmd("tap_tempo");
  });

  document.querySelectorAll("[data-jump-bars]").forEach((btn) => {
    btn.addEventListener("click", () => {
      vibrate(8);
      sendCmd("jump_bars", { bars: Number(btn.dataset.jumpBars) });
    });
  });

  el.btnBpmDown.addEventListener("click", () => {
    vibrate(8);
    sendCmd("nudge_tempo", { delta: -1 });
  });

  el.btnBpmUp.addEventListener("click", () => {
    vibrate(8);
    sendCmd("nudge_tempo", { delta: 1 });
  });

  // BPM modal
  el.btnBpmEdit.addEventListener("click", () => {
    el.bpmInput.value = latestState?.transport?.tempo ?? 120;
    el.bpmModal.classList.remove("hidden");
    setTimeout(() => {
      el.bpmInput.focus();
      el.bpmInput.select();
    }, 30);
  });

  el.btnCloseBpm.addEventListener("click", () => el.bpmModal.classList.add("hidden"));
  el.bpmModal.addEventListener("click", (e) => {
    if (e.target === el.bpmModal) el.bpmModal.classList.add("hidden");
  });

  el.bpmForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const val = parseFloat(el.bpmInput.value);
    if (!Number.isNaN(val) && val >= 20 && val <= 300) {
      sendCmd("set_tempo", { tempo: val });
      showToast(`Tempo → ${val.toFixed(1)} BPM`);
    }
    el.bpmModal.classList.add("hidden");
  });

  // Cue bar actions
  el.btnPrevCue.addEventListener("click", () => {
    vibrate(10);
    sendCmd("jump_prev_cue");
  });

  el.btnNextCue.addEventListener("click", () => {
    vibrate(10);
    sendCmd("jump_next_cue");
  });

  el.btnDropCue.addEventListener("click", () => {
    vibrate(14);
    sendCmd("set_or_delete_cue", { snap: true });
    showToast("Toggled locator on bar grid");
  });

  // Loop bar controls
  el.btnLoopJump.addEventListener("click", () => {
    vibrate(10);
    sendCmd("jump_to_loop_start");
    showToast("Jumped to loop start");
  });

  el.btnLoopStartHere.addEventListener("click", () => {
    vibrate(12);
    sendCmd("loop_set_start_here");
    showToast("Loop start set to playhead");
  });

  el.btnLoopHalve.addEventListener("click", () => {
    vibrate(10);
    sendCmd("loop_scale", { factor: 0.5 });
  });

  el.btnLoopDouble.addEventListener("click", () => {
    vibrate(10);
    sendCmd("loop_scale", { factor: 2.0 });
  });

  el.btnLoopLenMinus.addEventListener("click", () => {
    vibrate(8);
    sendCmd("loop_nudge_length", { bars: -1 });
  });

  el.btnLoopLenPlus.addEventListener("click", () => {
    vibrate(8);
    sendCmd("loop_nudge_length", { bars: 1 });
  });

  el.btnLoopShiftLeft.addEventListener("click", () => {
    vibrate(8);
    sendCmd("loop_shift", { bars: -1 });
  });

  el.btnLoopShiftRight.addEventListener("click", () => {
    vibrate(8);
    sendCmd("loop_shift", { bars: 1 });
  });

  // Locator Edit Modal bindings
  el.btnCloseCue.addEventListener("click", closeCueModal);
  el.cueModal.addEventListener("click", (e) => {
    if (e.target === el.cueModal) closeCueModal();
  });

  el.cueRenameForm.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!editingCue) return;
    const newName = el.cueNameInput.value.trim();
    if (!newName) return;
    editingCue.name = newName;
    sendCmd("rename_cue", { index: editingCue.index, name: newName });
    showToast(`Renamed → ${newName}`);
    el.cueNameInput.blur();
  });

  el.btnCueLoopSection.addEventListener("click", () => {
    if (!editingCue) return;
    vibrate(14);
    const label = editingCue.name;
    sendCmd("loop_section", { index: editingCue.index });
    closeCueModal();
    showToast(`Looping ${label}`);
  });

  el.cueModal.querySelectorAll("[data-cue-move]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!editingCue || latestState?.transport?.is_playing) return;
      vibrate(12);
      const deltaBars = Number(btn.dataset.cueMove);
      const cue = resolveEditingCue(latestState?.cues || []);
      const tr = latestState?.transport || {};
      const bpb = (tr.sig_num || 4) * (4 / (tr.sig_den || 4));
      if (cue) {
        const baseBar = Math.round(cue.time / bpb);
        const targetTime = Math.max(0, (baseBar + deltaBars) * bpb);
        editingCue.expectedTime = targetTime;
        sendCmd("move_cue", { index: cue.index, delta_bars: deltaBars });
      }
    });
  });

  el.btnCueToPlayhead.addEventListener("click", () => {
    if (!editingCue || latestState?.transport?.is_playing) return;
    vibrate(14);
    const cue = resolveEditingCue(latestState?.cues || []);
    const tr = latestState?.transport || {};
    const bpb = (tr.sig_num || 4) * (4 / (tr.sig_den || 4));
    if (cue) {
      const targetTime = Math.max(0, Math.round((tr.current_time || 0) / bpb) * bpb);
      editingCue.expectedTime = targetTime;
      sendCmd("move_cue", { index: cue.index, to_playhead: true });
      showToast(`Moved ${cue.name} to Bar ${Math.round(targetTime / bpb) + 1}.1`);
    }
  });

  el.btnCueDelete.addEventListener("click", () => {
    if (!editingCue || latestState?.transport?.is_playing) return;
    vibrate(20);
    const cue = resolveEditingCue(latestState?.cues || []);
    if (cue) {
      sendCmd("delete_cue", { index: cue.index });
      showToast(`Deleted ${cue.name}`);
      closeCueModal();
    }
  });

  // Master slider + double-tap 0 dB
  el.masterSlider.addEventListener("input", () => {
    sendVolumeThrottled("master", "master_volume", {
      value: parseFloat(el.masterSlider.value),
    });
  });

  let masterLastTap = 0;
  el.masterDb.addEventListener("click", () => {
    const now = Date.now();
    if (now - masterLastTap < 380) {
      el.masterSlider.value = "0.85";
      sendCmd("master_volume", { value: 0.85 });
      showToast("Master → 0.0 dB");
    }
    masterLastTap = now;
  });

  // Bulk track buttons
  el.btnDisarmAll.addEventListener("click", () => {
    vibrate(14);
    sendCmd("disarm_all");
    showToast("All tracks disarmed");
  });

  el.btnUnsoloAll.addEventListener("click", () => {
    vibrate(12);
    sendCmd("unsolo_all");
    showToast("All tracks unsoloed");
  });

  el.btnUnmuteAll.addEventListener("click", () => {
    vibrate(12);
    sendCmd("unmute_all");
    showToast("All tracks unmuted");
  });

  // Track filter pills
  document.querySelectorAll("[data-track-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      trackFilter = btn.dataset.trackFilter;
      document.querySelectorAll("[data-track-filter]").forEach((b) =>
        b.classList.toggle("active", b === btn)
      );
      lastTracksStructure = "";
      if (latestState) renderTracks(latestState.tracks || []);
    });
  });

  // Mobile tabs
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      document.querySelectorAll(".tab-btn").forEach((b) => {
        const active = b === btn;
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", String(active));
      });
      document.getElementById("panel-locators").classList.toggle("active-panel", target === "locators");
      document.getElementById("panel-tracks").classList.toggle("active-panel", target === "tracks");
    });
  });

  // Wake Lock & QR Modal
  el.btnWakeLock.addEventListener("click", toggleWakeLock);

  async function openQrModal() {
    el.qrModal.classList.remove("hidden");
    try {
      const res = await fetch("/api/info");
      const info = await res.json();
      el.qrUrlLan.textContent = info.url || window.location.href;
      el.qrUrlBonjour.textContent = info.bonjour_url || "";
      el.qrUrlBonjour.classList.toggle("hidden", !info.bonjour_url);
      const supportsSetting = info.mode === "live" && typeof info.auto_open_qr === "boolean";
      if (el.qrAutoOpenRow) el.qrAutoOpenRow.classList.toggle("hidden", !supportsSetting);
      if (supportsSetting && el.chkAutoOpenQr) {
        el.chkAutoOpenQr.checked = Boolean(info.auto_open_qr);
      }
    } catch (_) {
      el.qrUrlLan.textContent = window.location.href;
    }
  }

  if (el.chkAutoOpenQr) {
    el.chkAutoOpenQr.addEventListener("change", async () => {
      const enabled = el.chkAutoOpenQr.checked;
      try {
        await fetch("/api/settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ auto_open_qr: enabled }),
        });
        showToast(enabled ? "Auto-open QR on startup: ON" : "Auto-open QR on startup: OFF");
      } catch (_) {
        showToast("Could not save setting");
      }
    });
  }

  el.btnQr.addEventListener("click", openQrModal);

  if (new URLSearchParams(window.location.search).get("qr") === "1") {
    openQrModal();
    try {
      window.history.replaceState({}, "", "/");
    } catch (_) {}
  }

  el.btnCloseQr.addEventListener("click", () => el.qrModal.classList.add("hidden"));
  el.qrModal.addEventListener("click", (e) => {
    if (e.target === el.qrModal) el.qrModal.classList.add("hidden");
  });

  // Keyboard shortcuts when using a laptop across the room
  document.addEventListener("keydown", (e) => {
    if (e.target && (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA")) return;
    if (e.code === "Space") {
      e.preventDefault();
      sendCmd("play_toggle");
    } else if (e.key === "r" || e.key === "R") {
      sendCmd("record");
    } else if (e.key === "m" || e.key === "M") {
      sendCmd("metronome");
    } else if (e.key === "l" || e.key === "L") {
      sendCmd("loop");
    } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z") {
      e.preventDefault();
      sendCmd(e.shiftKey ? "redo" : "undo");
    }
  });

  // ---------------- Live SSE Connection ----------------
  let evtSource = null;

  function connectSSE() {
    if (evtSource) {
      try { evtSource.close(); } catch (_) {}
    }
    evtSource = new EventSource("/api/events");
    evtSource.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        renderState(data);
      } catch (_) {}
    };
    evtSource.onerror = () => {
      el.connBadge.classList.remove("online", "demo");
      el.connBadge.classList.add("offline");
      el.connLabel.textContent = "RECONNECTING";
    };
  }

  // Initial fetch + SSE stream
  fetch("/api/state")
    .then((r) => r.json())
    .then(renderState)
    .catch(() => {});
  connectSSE();
})();
