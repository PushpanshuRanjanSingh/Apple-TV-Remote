(() => {
  const els = {
    connectedControls: document.getElementById("connected-controls"),
    connectedDeviceName: document.getElementById("connected-device-name"),
    moreBtn: document.getElementById("more-btn"),
    disconnectBtn: document.getElementById("disconnect-btn"),
    wsStatus: document.getElementById("ws-status"),
    pairingPanel: document.getElementById("pairing-panel"),
    scanBtn: document.getElementById("scan-btn"),
    hostInput: document.getElementById("host-input"),
    deviceList: document.getElementById("device-list"),
    lanHint: document.getElementById("lan-hint"),
    controllerStage: document.getElementById("controller-stage"),
    tabRemote: document.getElementById("tab-remote"),
    tabApps: document.getElementById("tab-apps"),
    remoteView: document.getElementById("remote-view"),
    appsView: document.getElementById("apps-view"),
    appSearchInput: document.getElementById("app-search-input"),
    appsGrid: document.getElementById("apps-grid"),
    nowPlayingPanel: document.getElementById("now-playing-panel"),
    artworkTile: document.getElementById("artwork-tile"),
    artworkImg: document.getElementById("artwork-img"),
    artworkFallback: document.getElementById("artwork-fallback"),
    artworkGlyph: document.getElementById("artwork-glyph"),
    npTitle: document.getElementById("np-title"),
    npSubtitle: document.getElementById("np-subtitle"),
    npApp: document.getElementById("np-app"),
    playbackBadge: document.getElementById("playback-badge"),
    mediaPlayBtn: document.getElementById("media-play-btn"),
    npProgressFill: document.getElementById("np-progress-fill"),
    npPos: document.getElementById("np-pos"),
    npDur: document.getElementById("np-dur"),
    powerBtn: document.getElementById("power-btn"),
    powerBadge: document.getElementById("power-badge"),
    muteBtn: document.getElementById("mute-btn"),
    volumeValue: document.getElementById("volume-value"),
    dpadPad: document.getElementById("dpad-pad"),
    kbdToggleBtn: document.getElementById("kbd-toggle-btn"),
    kbdInline: document.getElementById("kbd-inline"),
    morePopover: document.getElementById("more-popover"),
    textForm: document.getElementById("text-form"),
    textInput: document.getElementById("text-input"),
    textHistory: document.getElementById("text-history"),
    pinModal: document.getElementById("pin-modal"),
    pinModalDesc: document.getElementById("pin-modal-desc"),
    pinForm: document.getElementById("pin-form"),
    pinInput: document.getElementById("pin-input"),
    pinError: document.getElementById("pin-error"),
    pinCancel: document.getElementById("pin-cancel"),
    toast: document.getElementById("toast"),
  };

  let currentState = null;
  let devicesCache = [];
  let appsCache = [];
  let pairingDeviceId = null;
  let ws = null;
  let toastTimer = null;
  let progressPos = 0;
  let progressDur = 0;
  let progressPlaying = false;

  function showToast(msg, isError = false) {
    els.toast.textContent = msg;
    els.toast.style.borderColor = isError
      ? "rgba(255, 69, 58, 0.65)"
      : "rgba(255, 255, 255, 0.2)";
    els.toast.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => els.toast.classList.add("hidden"), 3200);
  }

  async function api(path, options = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const text = await res.text();
    let payload = null;
    try {
      payload = text ? JSON.parse(text) : null;
    } catch {
      payload = { detail: text };
    }
    if (!res.ok) {
      throw new Error((payload && payload.detail) || `HTTP ${res.status}`);
    }
    return payload;
  }

  function formatSeconds(total) {
    const sec = Math.max(0, Math.floor(Number(total) || 0));
    const mins = Math.floor(sec / 60);
    const rem = sec % 60;
    return `${mins}:${String(rem).padStart(2, "0")}`;
  }

  function renderProgress(pos, dur) {
    const pct = dur > 0 ? Math.min(100, Math.round((pos / dur) * 100)) : 0;
    els.npProgressFill.style.width = `${pct}%`;
    els.npPos.textContent = formatSeconds(pos);
    els.npDur.textContent = formatSeconds(dur);
  }

  setInterval(() => {
    if (!progressPlaying || progressDur <= 0) return;
    if (progressPos < progressDur) {
      progressPos += 1;
      renderProgress(progressPos, progressDur);
    }
  }, 1000);

  function setWsStatus(status, label) {
    els.wsStatus.className = `connection-pill ${status}`;
    els.wsStatus.querySelector(".label").textContent = label;
  }

  function connectWebSocket() {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${window.location.host}/ws`;
    setWsStatus("", "Connecting…");
    ws = new WebSocket(url);

    ws.onopen = () => {
      setWsStatus("online", "Live Sync");
    };

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data && typeof data === "object" && "mode" in data) {
          applyState(data);
        }
      } catch {
        // ignore non-JSON frames
      }
    };

    ws.onclose = () => {
      setWsStatus("offline", "Reconnecting…");
      setTimeout(connectWebSocket, 2000);
    };

    ws.onerror = () => {
      setWsStatus("offline", "Offline");
    };
  }

  function setActiveTab(tab) {
    const isRemote = tab === "remote";
    els.tabRemote.classList.toggle("active", isRemote);
    els.tabApps.classList.toggle("active", !isRemote);
    els.remoteView.classList.toggle("hidden", !isRemote);
    els.appsView.classList.toggle("hidden", isRemote);
    els.controllerStage.classList.toggle("apps-mode", !isRemote);
    els.morePopover.classList.add("hidden");
    if (!isRemote) {
      refreshApps();
    }
  }

  function renderDevices() {
    if (!devicesCache.length) {
      els.deviceList.innerHTML = `<div class="empty-state">No Apple TVs found. Click Scan.</div>`;
      return;
    }

    els.deviceList.innerHTML = "";
    devicesCache.forEach((dev) => {
      const item = document.createElement("div");
      item.className = "device-item";

      const badge = dev.paired
        ? `<span class="badge paired">Paired</span>`
        : `<span class="badge">Unpaired</span>`;

      item.innerHTML = `
        <div class="device-top">
          <div>
            <div class="device-name">${escapeHtml(dev.name)}</div>
            <div class="device-meta">${escapeHtml(dev.model)} &bull; tvOS ${escapeHtml(dev.os_version)} &bull; ${escapeHtml(dev.address)}</div>
          </div>
          ${badge}
        </div>
        <div class="device-actions"></div>
      `;

      const actions = item.querySelector(".device-actions");
      if (!dev.paired) {
        const pairBtn = document.createElement("button");
        pairBtn.className = "mini-pill-btn primary";
        pairBtn.type = "button";
        pairBtn.textContent = "Pair with PIN";
        pairBtn.onclick = () => startPairing(dev);
        actions.appendChild(pairBtn);
      } else {
        const connBtn = document.createElement("button");
        connBtn.className = "mini-pill-btn primary";
        connBtn.type = "button";
        connBtn.textContent = "Connect";
        connBtn.onclick = () => connectDevice(dev.id);
        actions.appendChild(connBtn);

        const forgetBtn = document.createElement("button");
        forgetBtn.className = "mini-pill-btn";
        forgetBtn.type = "button";
        forgetBtn.textContent = "Forget";
        forgetBtn.onclick = () => unpairDevice(dev.id);
        actions.appendChild(forgetBtn);
      }

      els.deviceList.appendChild(item);
    });
  }

  async function refreshDevices() {
    try {
      els.scanBtn.disabled = true;
      els.scanBtn.textContent = "Scanning…";
      const host = els.hostInput ? els.hostInput.value.trim() : "";
      const path = host
        ? `/api/devices?host=${encodeURIComponent(host)}`
        : "/api/devices";
      devicesCache = await api(path);
      renderDevices();
    } catch (err) {
      devicesCache = [];
      els.deviceList.innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
      showToast(err.message, true);
    } finally {
      els.scanBtn.disabled = false;
      els.scanBtn.textContent = "Scan";
    }
  }

  async function refreshLanHint() {
    try {
      const health = await api("/api/health");
      if (health && Array.isArray(health.lan_urls) && health.lan_urls.length) {
        els.lanHint.textContent = `Phone / Wi-Fi URL: ${health.lan_urls[0]}`;
        els.lanHint.classList.remove("hidden");
      }
    } catch {
      // optional hint
    }
  }

  function getAppTileStyle(app) {
    const id = (app.id || "").toLowerCase();
    const name = (app.name || "").toLowerCase();
    if (id.includes("netflix") || name === "netflix") {
      return { bg: "#ffffff", fg: "#e50914", text: "NETFLIX" };
    }
    if (id.includes("youtube") || name === "youtube") {
      return { bg: "#ffffff", fg: "#ff0000", text: "▶ YouTube" };
    }
    if (id.includes("aiv") || name.includes("prime")) {
      return { bg: "#0078ff", fg: "#ffffff", text: "prime video" };
    }
    if (id.includes("spotify") || name === "spotify") {
      return { bg: "#121212", fg: "#1ed760", text: "Spotify" };
    }
    if (id.includes("hotstar") || name.includes("hotstar")) {
      return { bg: "linear-gradient(135deg,#0864d8,#e01164)", fg: "#ffffff", text: "JioHotstar" };
    }
    if (id.includes("amazon") && name.includes("music")) {
      return { bg: "#3ad7e6", fg: "#0b1116", text: "amazon music" };
    }
    if (id.includes("tvwatchlist") || name.includes("apple tv") || name === "tv") {
      return { bg: "#3a3d43", fg: "#ffffff", text: "tv+" };
    }
    if (id.includes("settings") || name === "settings") {
      return { bg: "#3a3d43", fg: "#d8dce6", text: "⚙" };
    }
    const initials = (app.name || "TV")
      .split(/\s+/)
      .map((w) => w[0])
      .join("")
      .slice(0, 3)
      .toUpperCase();
    return { bg: "#3a3d43", fg: "#e5e9f2", text: initials };
  }

  function renderApps() {
    if (!currentState || !currentState.connected) {
      els.appsGrid.innerHTML = `<div class="empty-state">Connect to view apps.</div>`;
      return;
    }
    const query = (els.appSearchInput.value || "").trim().toLowerCase();
    const filtered = appsCache.filter((a) =>
      a.name.toLowerCase().includes(query) || a.id.toLowerCase().includes(query)
    );
    if (!filtered.length) {
      els.appsGrid.innerHTML = `<div class="empty-state">No matching apps.</div>`;
      return;
    }

    els.appsGrid.innerHTML = "";
    filtered.forEach((app) => {
      const style = getAppTileStyle(app);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `app-tile${app.active ? " active" : ""}`;
      btn.innerHTML = `
        <div class="app-tile-card" style="background: ${style.bg}; color: ${style.fg};">
          <span class="app-brand-badge">${escapeHtml(style.text)}</span>
        </div>
        <span class="app-tile-label">${escapeHtml(app.name)}</span>
      `;
      btn.onclick = () => launchApp(app.id);
      els.appsGrid.appendChild(btn);
    });
  }

  async function refreshApps() {
    if (!currentState || !currentState.connected) {
      appsCache = [];
      renderApps();
      return;
    }
    try {
      appsCache = await api("/api/apps");
      renderApps();
    } catch (err) {
      els.appsGrid.innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
    }
  }

  function updateArtwork(np, state) {
    const artUrl = state.connected && np.artwork_url ? np.artwork_url : "";
    const glyph = (np.app_name || (state.active_app && state.active_app.name) || "TV")
      .slice(0, 2)
      .toUpperCase();
    els.artworkGlyph.textContent = glyph;

    if (artUrl) {
      if (els.artworkImg.getAttribute("src") !== artUrl) {
        els.artworkImg.setAttribute("src", artUrl);
      }
      els.artworkImg.classList.remove("hidden");
      els.artworkFallback.classList.add("hidden");
    } else {
      els.artworkImg.removeAttribute("src");
      els.artworkImg.classList.add("hidden");
      els.artworkFallback.classList.remove("hidden");
    }
  }

  function updatePlayButtonIcon(pbState) {
    if (pbState === "playing") {
      els.mediaPlayBtn.innerHTML = `<svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor"><path d="M7 5h3.5v14H7V5zm6.5 0H17v14h-3.5V5z" /></svg>`;
    } else {
      els.mediaPlayBtn.innerHTML = `<svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor"><path d="M7 5l12 7-12 7V5z" /></svg>`;
    }
  }

  function applyState(state) {
    const prevConnected = currentState ? currentState.connected : false;
    const prevActiveAppId = currentState && currentState.active_app ? currentState.active_app.id : null;
    currentState = state;

    const isConnected = Boolean(state.connected);
    els.pairingPanel.classList.toggle("hidden", isConnected);
    els.controllerStage.classList.toggle("hidden", !isConnected);
    els.connectedControls.classList.toggle("hidden", !isConnected);

    if (isConnected && state.device) {
      els.connectedDeviceName.textContent = state.device.name;
    } else {
      els.morePopover.classList.add("hidden");
    }

    const isOn = state.power_state === "on";
    els.powerBtn.dataset.cmd = isOn ? "turn_off" : "turn_on";
    els.powerBtn.classList.toggle("is-on", isOn);
    els.powerBadge.textContent = isConnected ? (isOn ? "On" : "Standby") : "Off";

    els.muteBtn.classList.toggle("muted-active", Boolean(state.muted));
    els.volumeValue.textContent = state.volume;

    const np = state.now_playing || {};
    const pb = np.playback_state || "idle";
    els.playbackBadge.textContent = pb;
    updatePlayButtonIcon(pb);

    if (!isConnected) {
      els.npTitle.textContent = "Not Connected";
      els.npSubtitle.textContent = "Pair an Apple TV to view playback";
      els.npApp.textContent = "Apple TV";
    } else {
      els.npTitle.textContent = np.title || (state.active_app ? state.active_app.name : "Apple TV Ready");
      els.npSubtitle.textContent = [np.artist, np.album].filter(Boolean).join(" — ") || (np.app_name || "Nothing Playing");
      els.npApp.textContent = np.app_name || (state.active_app ? state.active_app.name : "Apple TV");
    }

    updateArtwork(np, state);

    progressPos = Number(np.position) || 0;
    progressDur = Number(np.duration) || 0;
    progressPlaying = isConnected && pb === "playing";
    renderProgress(progressPos, progressDur);

    const history = (state.text_history || []).slice(-4);
    els.textHistory.innerHTML = "";
    els.textHistory.classList.toggle("hidden", history.length === 0);
    history.forEach((entry) => {
      const chip = document.createElement("span");
      chip.className = "history-chip";
      chip.textContent = entry;
      els.textHistory.appendChild(chip);
    });

    if (!isConnected) {
      renderDevices();
    }
    const newActiveAppId = state.active_app ? state.active_app.id : null;
    if (isConnected && (state.connected !== prevConnected || newActiveAppId !== prevActiveAppId)) {
      refreshApps();
    }
    if (prevConnected && !isConnected) {
      refreshDevices();
    }
  }

  async function startPairing(dev, protocol = null) {
    try {
      const res = await api(`/api/devices/${encodeURIComponent(dev.id)}/pair/start`, {
        method: "POST",
        body: JSON.stringify(protocol ? { protocol } : {}),
      });
      pairingDeviceId = dev.id;
      if (protocol === "airplay") {
        els.pinModalDesc.textContent =
          `Step 2: AirPlay pairing is needed for artwork & Now Playing sync.\n` +
          `A new PIN will appear on ${dev.name}. Enter it below.`;
      } else {
        els.pinModalDesc.textContent = res.message || `Enter the PIN displayed on ${dev.name}.`;
      }
      els.pinInput.value = "";
      els.pinError.classList.add("hidden");
      els.pinModal.classList.remove("hidden");
      els.pinInput.focus();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function connectDevice(deviceId) {
    try {
      const state = await api(`/api/devices/${encodeURIComponent(deviceId)}/connect`, {
        method: "POST",
      });
      applyState(state);
      await refreshApps();
      showToast(`Connected to ${state.device ? state.device.name : deviceId}`);
      if (state.needs_airplay_pairing && state.device) {
        showToast("AirPlay pairing needed for artwork & Now Playing sync");
        // Short delay so user sees the connection success before the PIN modal
        setTimeout(() => {
          if (currentState && currentState.needs_airplay_pairing && currentState.device) {
            startPairing(currentState.device, "airplay");
          }
        }, 1500);
      }
    } catch (err) {
      await refreshDevices();
      showToast(err.message, true);
    }
  }

  async function disconnectCurrent() {
    if (!currentState || !currentState.device) return;
    try {
      const state = await api(
        `/api/devices/${encodeURIComponent(currentState.device.id)}/disconnect`,
        { method: "POST" }
      );
      applyState(state);
      await refreshDevices();
      showToast("Disconnected");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function unpairDevice(deviceId) {
    try {
      const state = await api(`/api/devices/${encodeURIComponent(deviceId)}/unpair`, {
        method: "POST",
      });
      applyState(state);
      await refreshDevices();
      showToast("Forgot device pairing");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function sendCommand(command) {
    try {
      const state = await api("/api/command", {
        method: "POST",
        body: JSON.stringify({ command }),
      });
      applyState(state);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function toggleMute() {
    try {
      const state = await api("/api/mute", { method: "POST" });
      applyState(state);
      showToast(state.muted ? "Muted" : "Unmuted");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function launchApp(appId) {
    try {
      const state = await api("/api/apps/launch", {
        method: "POST",
        body: JSON.stringify({ app_id: appId }),
      });
      applyState(state);
      await refreshApps();
      setActiveTab("remote");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function flashButton(btn) {
    if (!btn) return;
    btn.classList.add("key-active");
    setTimeout(() => btn.classList.remove("key-active"), 160);
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // Event bindings
  els.disconnectBtn.addEventListener("click", disconnectCurrent);
  els.scanBtn.addEventListener("click", refreshDevices);
  els.tabRemote.addEventListener("click", () => setActiveTab("remote"));
  els.tabApps.addEventListener("click", () => setActiveTab("apps"));
  els.appSearchInput.addEventListener("input", renderApps);
  els.muteBtn.addEventListener("click", () => {
    flashButton(els.muteBtn);
    toggleMute();
  });

  els.artworkImg.addEventListener("error", () => {
    els.artworkImg.classList.add("hidden");
    els.artworkFallback.classList.remove("hidden");
  });

  if (els.hostInput) {
    els.hostInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        refreshDevices();
      }
    });
  }

  els.kbdToggleBtn.addEventListener("click", () => {
    els.morePopover.classList.add("hidden");
    els.kbdInline.classList.toggle("hidden");
    const visible = !els.kbdInline.classList.contains("hidden");
    els.kbdToggleBtn.classList.toggle("active", visible);
    if (visible) {
      // On mobile, focus() must run synchronously inside the user gesture handler
      // to trigger the software keyboard. Remove readonly if present, then focus.
      els.textInput.readOnly = false;
      els.textInput.focus();
      // Some mobile browsers need a click() to reliably raise the keyboard
      if ("ontouchstart" in window) {
        els.textInput.click();
      }
    }
  });

  // Also auto-focus keyboard when user taps directly on the text input
  els.textInput.addEventListener("touchstart", () => {
    els.textInput.readOnly = false;
    els.textInput.focus();
  }, { passive: true });

  els.moreBtn.addEventListener("click", () => {
    els.morePopover.classList.toggle("hidden");
  });

  // Trackpad swipe gesture support on circular clickpad
  let swipeStart = null;
  els.dpadPad.addEventListener("pointerdown", (e) => {
    swipeStart = { x: e.clientX, y: e.clientY };
  });
  els.dpadPad.addEventListener("pointerup", (e) => {
    if (!swipeStart) return;
    const dx = e.clientX - swipeStart.x;
    const dy = e.clientY - swipeStart.y;
    swipeStart = null;
    if (Math.hypot(dx, dy) < 34) return;
    const cmd =
      Math.abs(dx) > Math.abs(dy)
        ? dx > 0
          ? "right"
          : "left"
        : dy > 0
        ? "down"
        : "up";
    sendCommand(cmd);
  });

  document.querySelectorAll("[data-cmd]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cmd = btn.dataset.cmd;
      flashButton(btn);
      sendCommand(cmd);
    });
  });

  els.textForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = els.textInput.value.trim();
    if (!text) return;
    try {
      const state = await api("/api/text", {
        method: "POST",
        body: JSON.stringify({
          text,
          clear_existing: false,
        }),
      });
      els.textInput.value = "";
      applyState(state);
      showToast(`Sent: "${text}"`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  els.pinCancel.addEventListener("click", () => {
    pairingDeviceId = null;
    els.pinModal.classList.add("hidden");
  });

  els.pinForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!pairingDeviceId) return;
    const pin = els.pinInput.value.trim();
    try {
      await api(`/api/devices/${encodeURIComponent(pairingDeviceId)}/pair/finish`, {
        method: "POST",
        body: JSON.stringify({ pin }),
      });
      const devId = pairingDeviceId;
      pairingDeviceId = null;
      els.pinModal.classList.add("hidden");
      showToast("Pairing succeeded!");
      await refreshDevices();
      await connectDevice(devId);
    } catch (err) {
      els.pinError.textContent = err.message;
      els.pinError.classList.remove("hidden");
    }
  });

  // Mac Keyboard Shortcuts
  const keyMap = {
    ArrowUp: "up",
    ArrowDown: "down",
    ArrowLeft: "left",
    ArrowRight: "right",
    Enter: "select",
    Escape: "menu",
    " ": "play_pause",
    h: "home",
    H: "home",
    "+": "volume_up",
    "=": "volume_up",
    "-": "volume_down",
    _: "volume_down",
  };

  window.addEventListener("keydown", (e) => {
    const tag = document.activeElement ? document.activeElement.tagName : "";
    if (tag === "INPUT" || tag === "TEXTAREA") return;
    if (!els.pinModal.classList.contains("hidden")) return;
    if (!currentState || !currentState.connected) return;

    if (e.key === "m" || e.key === "M") {
      e.preventDefault();
      flashButton(els.muteBtn);
      toggleMute();
      return;
    }

    const cmd = keyMap[e.key];
    if (!cmd) return;
    e.preventDefault();
    const btn = document.querySelector(`[data-cmd="${cmd}"]`);
    flashButton(btn);
    sendCommand(cmd);
  });

  // Bootstrap
  (async () => {
    try {
      const state = await api("/api/state");
      applyState(state);
    } catch (err) {
      showToast(err.message, true);
    }
    await refreshDevices();
    await refreshLanHint();
    connectWebSocket();
  })();
})();
