/**
 * Hey Luck Mobile Web / PWA Client
 * Bi-directional Wi-Fi connection, chat, in-memory camera vision, voice, and TTS.
 */

(function () {
  "use strict";

  // --- State Variables ---
  let backendUrl = window.location.origin;
  if (!backendUrl || backendUrl.startsWith("file:")) {
    backendUrl = "http://localhost:8000";
  }

  let ws = null;
  let wsPingInterval = null;
  let reconnectTimer = null;
  let reconnectAttempts = 0;
  const MAX_RECONNECT_DELAY = 15000;

  let isConnected = false;
  let privacyMode = "NORMAL";
  let ttsEnabled = true;
  const AUTH_TOKEN_STORAGE_KEY = "hey_luck_auth_token";
  const SESSION_ID_STORAGE_KEY = "hey_luck_session_id";
  const DEVICE_ID_STORAGE_KEY = "hey_luck_device_id";
  const DEVICE_HEARTBEAT_INTERVAL_MS = 30000;
  let authToken = "";
  let currentSessionId = "";
  let hydratedSessionId = "";
  let localDeviceId = "";
  let deviceTokenBound = false;
  let deviceHeartbeatTimer = null;

  function generateUuid4() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    const bytes = new Uint8Array(16);
    if (window.crypto && typeof window.crypto.getRandomValues === "function") {
      window.crypto.getRandomValues(bytes);
    } else {
      for (let i = 0; i < 16; i++) bytes[i] = Math.floor(Math.random() * 256);
    }
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  }

  function detectDeviceInfo() {
    const ua = navigator.userAgent || "";
    let os = "Mobile Web";
    if (/Android/i.test(ua)) os = "Android";
    else if (/iPhone|iPad|iPod/i.test(ua)) os = "iOS";
    else if (/Windows/i.test(ua)) os = "Windows";
    else if (/Mac OS/i.test(ua)) os = "macOS";
    else if (/Linux/i.test(ua)) os = "Linux";

    const isTablet = /iPad|Tablet/i.test(ua) || (Math.min(window.screen.width, window.screen.height) >= 700 && /Mobile|Android/i.test(ua));
    const deviceType = isTablet ? "tablet" : "mobile";
    const defaultName = `${os} ${isTablet ? "Tablet" : "Phone"}`;
    return { os, deviceType, defaultName };
  }

  try {
    authToken = localStorage.getItem(AUTH_TOKEN_STORAGE_KEY) || "";
    currentSessionId = localStorage.getItem(SESSION_ID_STORAGE_KEY) || "";
    localDeviceId = localStorage.getItem(DEVICE_ID_STORAGE_KEY) || "";
    if (!localDeviceId) {
      localDeviceId = generateUuid4();
      localStorage.setItem(DEVICE_ID_STORAGE_KEY, localDeviceId);
    }
  } catch (e) {
    if (!localDeviceId) localDeviceId = generateUuid4();
  }

  // History buffer for multi-turn context
  const conversationHistory = [];

  // Camera state (in-memory only)
  let cameraStream = null;
  let currentFacingMode = "environment"; // default to back camera for vision analysis
  let cameraActive = false;

  // Voice state
  let speechRecognizer = null;
  let isListening = false;

  // --- DOM Elements ---
  const connectionBadge = document.getElementById("connectionBadge");
  const connectionText = document.getElementById("connectionText");
  const privacyBadge = document.getElementById("privacyBadge");
  const blackoutBanner = document.getElementById("blackoutBanner");
  const errorBanner = document.getElementById("errorBanner");
  const errorMessage = document.getElementById("errorMessage");
  const btnRetryConnection = document.getElementById("btnRetryConnection");

  const settingsDrawer = document.getElementById("settingsDrawer");
  const btnToggleSettings = document.getElementById("btnToggleSettings");
  const btnCloseSettings = document.getElementById("btnCloseSettings");
  const sessionsDrawer = document.getElementById("sessionsDrawer");
  const btnToggleSessions = document.getElementById("btnToggleSessions");
  const btnCloseSessions = document.getElementById("btnCloseSessions");
  const btnNewSession = document.getElementById("btnNewSession");
  const tabActiveSessions = document.getElementById("tabActiveSessions");
  const tabArchivedSessions = document.getElementById("tabArchivedSessions");
  const sessionsList = document.getElementById("sessionsList");
  const sessionsMessage = document.getElementById("sessionsMessage");
  const archivedViewBanner = document.getElementById("archivedViewBanner");
  const btnBannerUnarchive = document.getElementById("btnBannerUnarchive");
  const renameSessionModal = document.getElementById("renameSessionModal");
  const renameSessionInput = document.getElementById("renameSessionInput");
  const renameSessionError = document.getElementById("renameSessionError");
  const btnCancelRename = document.getElementById("btnCancelRename");
  const btnConfirmRename = document.getElementById("btnConfirmRename");
  const deleteSessionModal = document.getElementById("deleteSessionModal");
  const deleteSessionPrompt = document.getElementById("deleteSessionPrompt");
  const btnCancelDelete = document.getElementById("btnCancelDelete");
  const btnConfirmDelete = document.getElementById("btnConfirmDelete");
  const devicesDrawer = document.getElementById("devicesDrawer");
  const btnToggleDevices = document.getElementById("btnToggleDevices");
  const btnCloseDevices = document.getElementById("btnCloseDevices");
  const btnRefreshDevices = document.getElementById("btnRefreshDevices");
  const btnPairAnotherDevice = document.getElementById("btnPairAnotherDevice");
  const devicesSummary = document.getElementById("devicesSummary");
  const devicesMessage = document.getElementById("devicesMessage");
  const devicesList = document.getElementById("devicesList");
  const pairDeviceModal = document.getElementById("pairDeviceModal");
  const pairCodeDisplay = document.getElementById("pairCodeDisplay");
  const pairUrlDisplay = document.getElementById("pairUrlDisplay");
  const pairCodeStatus = document.getElementById("pairCodeStatus");
  const btnCopyPairCode = document.getElementById("btnCopyPairCode");
  const btnRefreshPairCode = document.getElementById("btnRefreshPairCode");
  const btnClosePairModal = document.getElementById("btnClosePairModal");
  const renameDeviceModal = document.getElementById("renameDeviceModal");
  const renameDeviceInput = document.getElementById("renameDeviceInput");
  const renameDeviceError = document.getElementById("renameDeviceError");
  const btnCancelDeviceRename = document.getElementById("btnCancelDeviceRename");
  const btnConfirmDeviceRename = document.getElementById("btnConfirmDeviceRename");
  const confirmDeviceModal = document.getElementById("confirmDeviceModal");
  const confirmDeviceTitle = document.getElementById("confirmDeviceTitle");
  const confirmDevicePrompt = document.getElementById("confirmDevicePrompt");
  const btnCancelDeviceAction = document.getElementById("btnCancelDeviceAction");
  const btnConfirmDeviceAction = document.getElementById("btnConfirmDeviceAction");
  const systemWelcome = document.querySelector(".system-welcome");
  const inputWrapper = document.querySelector(".input-wrapper");
  const backendUrlInput = document.getElementById("backendUrlInput");
  const authCredentialInput = document.getElementById("authCredentialInput");
  const btnConnect = document.getElementById("btnConnect");
  const btnTestHealth = document.getElementById("btnTestHealth");
  const settingsMessage = document.getElementById("settingsMessage");

  const chatContainer = document.getElementById("chatContainer");
  const messagesList = document.getElementById("messagesList");
  const thinkingIndicator = document.getElementById("thinkingIndicator");
  const chatInput = document.getElementById("chatInput");
  const btnSend = document.getElementById("btnSend");

  const cameraViewfinder = document.getElementById("cameraViewfinder");
  const cameraVideo = document.getElementById("cameraVideo");
  const cameraLoading = document.getElementById("cameraLoading");
  const btnToggleCamera = document.getElementById("btnToggleCamera");
  const btnCloseCamera = document.getElementById("btnCloseCamera");
  const btnSwitchCamera = document.getElementById("btnSwitchCamera");
  const btnCaptureAnalyze = document.getElementById("btnCaptureAnalyze");
  const captureCanvas = document.getElementById("captureCanvas");

  const btnToggleMic = document.getElementById("btnToggleMic");
  const speechStatus = document.getElementById("speechStatus");
  const btnToggleTTS = document.getElementById("btnToggleTTS");
  const ttsIcon = document.getElementById("ttsIcon");
  const ttsAudioPlayer = document.getElementById("ttsAudioPlayer");
  const voiceFileInput = document.getElementById("voiceFileInput");
  const voiceModal = document.getElementById("voiceModal");
  const voiceModalBackdrop = document.getElementById("voiceModalBackdrop");
  const btnCloseVoiceModal = document.getElementById("btnCloseVoiceModal");
  const btnFocusChatInput = document.getElementById("btnFocusChatInput");
  const btnCardKeyboardVoice = document.getElementById("btnCardKeyboardVoice");
  const btnStartRecordingClip = document.getElementById("btnStartRecordingClip");
  const btnCardRecordClip = document.getElementById("btnCardRecordClip");

  // Pre-fill backend input with current origin
  backendUrlInput.value = backendUrl;

  // =========================================================================
  // 1. Connection & WebSocket Manager
  // =========================================================================

  function normalizeUrl(url) {
    let clean = (url || "").trim().replace(/\/+$/, "");
    if (!clean.startsWith("http://") && !clean.startsWith("https://")) {
      clean = "http://" + clean;
    }
    return clean;
  }

  function setConnectionStatus(status, text) {
    connectionBadge.className = "badge";
    if (status === "connected") {
      isConnected = true;
      connectionBadge.classList.add("badge-connected");
      connectionText.textContent = text || "Connected";
      errorBanner.classList.add("hidden");
    } else if (status === "connecting") {
      isConnected = false;
      connectionBadge.classList.add("badge-connecting");
      connectionText.textContent = text || "Connecting…";
    } else {
      isConnected = false;
      connectionBadge.classList.add("badge-error");
      connectionText.textContent = text || "Unreachable";
      errorBanner.classList.remove("hidden");
      errorMessage.textContent = "Backend unreachable at " + backendUrl;
    }
  }

  function updatePrivacyBadge(mode) {
    privacyMode = (mode || "NORMAL").toUpperCase();
    privacyBadge.textContent = privacyMode;
    privacyBadge.className = "badge badge-privacy";

    if (privacyMode === "BLACKOUT") {
      privacyBadge.classList.add("badge-blackout");
      blackoutBanner.classList.remove("hidden");
      // Immediate blackout enforcement: halt active camera and mic
      stopCamera();
      stopListening();
    } else {
      blackoutBanner.classList.add("hidden");
    }
  }

  async function checkHealth(targetUrl) {
    const url = normalizeUrl(targetUrl);
    try {
      const resp = await fetch(url + "/api/v1/health", { method: "GET" });
      if (resp.ok) {
        const data = await resp.json();
        if (data.privacy_mode) {
          updatePrivacyBadge(data.privacy_mode);
        }
        return true;
      }
    } catch (e) {
      // Fallback to legacy /health
      try {
        const resp2 = await fetch(url + "/health", { method: "GET" });
        return resp2.ok;
      } catch (err) {
        return false;
      }
    }
    return false;
  }

  function getAuthHeaders(extraHeaders = {}) {
    const headers = Object.assign({}, extraHeaders);
    if (authToken) {
      headers["Authorization"] = `Bearer ${authToken}`;
    }
    if (deviceTokenBound && localDeviceId) {
      headers["X-Device-Id"] = localDeviceId;
    }
    return headers;
  }

  function saveAuthToken(token, isDeviceBound = false) {
    authToken = (token || "").trim();
    deviceTokenBound = Boolean(authToken && isDeviceBound);
    try {
      if (authToken) {
        localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, authToken);
      } else {
        localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
      }
    } catch (e) { }
  }

  function stopDeviceHeartbeat(sendOffline = false) {
    if (deviceHeartbeatTimer) {
      clearInterval(deviceHeartbeatTimer);
      deviceHeartbeatTimer = null;
    }
    if (sendOffline && authToken && deviceTokenBound && localDeviceId) {
      try {
        fetch(backendUrl + `/api/v1/devices/${encodeURIComponent(localDeviceId)}/heartbeat`, {
          method: "POST",
          headers: getAuthHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ connection_status: "offline" }),
          keepalive: true,
        }).catch(() => { });
      } catch (e) { }
    }
  }

  function startDeviceHeartbeat() {
    stopDeviceHeartbeat(false);
    if (!authToken || !localDeviceId) return;
    deviceHeartbeatTimer = setInterval(async function () {
      if (!authToken || !localDeviceId) {
        stopDeviceHeartbeat(false);
        return;
      }
      if (document.visibilityState === "hidden") return;
      try {
        const resp = await fetch(
          backendUrl + `/api/v1/devices/${encodeURIComponent(localDeviceId)}/heartbeat`,
          {
            method: "POST",
            headers: getAuthHeaders({ "Content-Type": "application/json" }),
            body: JSON.stringify({ connection_status: "online" }),
          }
        );
        if (resp.status === 401) {
          stopDeviceHeartbeat(false);
          handleUnauthorized("This device has been revoked. Open ⚙️ Settings to re-pair.");
        }
      } catch (e) { }
    }, DEVICE_HEARTBEAT_INTERVAL_MS);
  }

  async function ensureDeviceRegistered(targetUrl) {
    if (!authToken || !localDeviceId) return;
    const url = normalizeUrl(targetUrl || backendUrl);
    try {
      const verifyResp = await fetch(url + "/api/v1/auth/verify", {
        headers: { Authorization: `Bearer ${authToken}` },
      });
      if (verifyResp.status === 401) {
        handleUnauthorized("Device credential expired or revoked. Open ⚙️ Settings to re-pair.");
        return;
      }
      if (verifyResp.ok) {
        const vData = await verifyResp.json();
        if (vData && vData.device_id === localDeviceId) {
          deviceTokenBound = true;
          return;
        }
      }
      const info = detectDeviceInfo();
      const regResp = await fetch(url + "/api/v1/devices/register", {
        method: "POST",
        headers: {
          Authorization: `Bearer ${authToken}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          device_id: localDeviceId,
          device_name: info.defaultName,
          device_type: info.deviceType,
          platform_os: info.os,
          app_version: "0.2.0",
          capabilities: ["voice", "chat", "tts", "camera"],
        }),
      });
      if (regResp.ok) {
        const regData = await regResp.json();
        if (regData && regData.token) {
          saveAuthToken(regData.token, true);
        }
      }
    } catch (e) {
      console.debug("[DEVICE] Auto-registration deferred:", e);
    }
  }

  function handleUnauthorized(reasonText) {
    stopDeviceHeartbeat(false);
    saveAuthToken("", false);
    setConnectionStatus("error", "Auth Required");
    if (errorBanner && errorMessage) {
      errorBanner.classList.remove("hidden");
      errorMessage.textContent = reasonText || "Authentication required. Open ⚙️ Settings to pair.";
    }
    if (settingsMessage) {
      settingsMessage.textContent = "🔑 Enter pairing code, PIN, or API token to connect.";
      settingsMessage.style.color = "var(--status-error)";
    }
  }

  async function verifyBearerToken(targetUrl, candidateToken) {
    const url = normalizeUrl(targetUrl);
    const resp = await fetch(url + "/api/v1/auth/verify", {
      method: "GET",
      headers: { Authorization: `Bearer ${candidateToken}` },
    });
    return resp.ok;
  }

  async function pairWithCredential(targetUrl, rawCredential) {
    const url = normalizeUrl(targetUrl);
    const cred = (rawCredential || "").trim();
    if (!cred) {
      return { ok: false, error: "Please enter a pairing code, PIN, or token." };
    }

    // 1. Already a signed hlk. token -> verify directly
    if (cred.startsWith("hlk.")) {
      try {
        const valid = await verifyBearerToken(url, cred);
        if (valid) {
          saveAuthToken(cred);
          return { ok: true };
        }
        return { ok: false, error: "Token is invalid or expired." };
      } catch (e) {
        return { ok: false, error: "Cannot reach backend to verify token." };
      }
    }

    const info = detectDeviceInfo();
    // 2. Numeric 4-12 digits -> try PIN exchange first, then pairing code
    const baseFields = {
      device_id: localDeviceId,
      device_name: info.defaultName,
      device_type: info.deviceType,
      platform_os: info.os,
      app_version: "0.2.0",
      capabilities: ["voice", "chat", "tts", "camera"],
    };
    const body = /^\d{4,12}$/.test(cred)
      ? Object.assign({ pin: cred }, baseFields)
      : Object.assign({ pairing_code: cred }, baseFields);

    try {
      const resp = await fetch(url + "/api/v1/auth/pair", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (resp.ok) {
        const data = await resp.json();
        if (data && data.token) {
          if (data.device_id) {
            localDeviceId = data.device_id;
            try { localStorage.setItem(DEVICE_ID_STORAGE_KEY, localDeviceId); } catch (e) { }
          }
          saveAuthToken(data.token, Boolean(data.device_id));
          return { ok: true };
        }
      }

      // 3. Fallback: user pasted a configured static API key directly
      if (await verifyBearerToken(url, cred)) {
        saveAuthToken(cred);
        return { ok: true };
      }

      let errMsg = "Invalid pairing code, PIN, or token.";
      try {
        const errData = await resp.json();
        if (errData && errData.detail) errMsg = errData.detail;
      } catch (e) { }
      return { ok: false, error: errMsg };
    } catch (err) {
      return { ok: false, error: "Pairing request failed. Check Wi-Fi connection." };
    }
  }

  function connectWebSocket() {
    if (ws) {
      try {
        ws.close();
      } catch (e) { }
      ws = null;
    }
    clearInterval(wsPingInterval);

    if (!authToken) {
      handleUnauthorized("Pairing required. Scan QR code or enter token in ⚙️ Settings.");
      return;
    }

    const wsProto = backendUrl.startsWith("https:") ? "wss:" : "ws:";
    const hostPart = backendUrl.replace(/^https?:\/\//, "");
    const wsUrl = `${wsProto}//${hostPart}/api/v1/stream`;

    try {
      // Authenticate via Sec-WebSocket-Protocol so tokens do not appear in URL logs
      ws = new WebSocket(wsUrl, ["hey-luck-v1", `bearer.${authToken}`]);

      ws.onopen = function () {
        console.log("[WS] Connected to", wsUrl);
        setConnectionStatus("connected", "Connected");
        reconnectAttempts = 0;

        // Start 15s heartbeat
        wsPingInterval = setInterval(function () {
          if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ type: "client_ping", timestamp: Date.now() / 1000 }));
          }
        }, 15000);
      };

      ws.onmessage = function (event) {
        try {
          const msg = JSON.parse(event.data);
          handleServerEvent(msg);
        } catch (err) {
          console.warn("[WS] Non-JSON message:", event.data);
        }
      };

      ws.onerror = function (err) {
        console.warn("[WS] Error:", err);
      };

      ws.onclose = function (evt) {
        clearInterval(wsPingInterval);
        if (evt && evt.code === 1008) {
          console.warn("[WS] Rejected (1008 Unauthorized). Stopping reconnect until re-paired.");
          handleUnauthorized("Session expired or unauthorized. Open ⚙️ Settings to re-pair.");
          return;
        }
        console.log("[WS] Closed. Scheduling reconnect...");
        scheduleReconnect();
      };
    } catch (e) {
      console.warn("[WS] Connection attempt failed:", e);
      scheduleReconnect();
    }
  }

  function scheduleReconnect() {
    if (!authToken) {
      return;
    }
    clearTimeout(reconnectTimer);
    reconnectAttempts++;
    const delay = Math.min(1000 * Math.pow(1.5, reconnectAttempts), MAX_RECONNECT_DELAY);
    reconnectTimer = setTimeout(async function () {
      console.log(`[RECONNECT] Attempt ${reconnectAttempts}...`);
      const alive = await checkHealth(backendUrl);
      if (alive) {
        connectWebSocket();
      } else {
        setConnectionStatus("error", "Unreachable");
        scheduleReconnect();
      }
    }, delay);
  }

  async function establishConnection(targetUrl) {
    backendUrl = normalizeUrl(targetUrl);
    setConnectionStatus("connecting", "Checking backend…");

    const alive = await checkHealth(backendUrl);
    if (!alive) {
      setConnectionStatus("error", "Unreachable");
      return;
    }

    if (!authToken) {
      handleUnauthorized("Pairing required. Scan QR code or enter token in ⚙️ Settings.");
      return;
    }

    await ensureDeviceRegistered(backendUrl);
    if (!authToken) return;
    startDeviceHeartbeat();
    await syncPersistentSession();
    connectWebSocket();
  }

  function saveSessionId(sessionId) {
    currentSessionId = (sessionId || "").trim();
    try {
      if (currentSessionId) {
        localStorage.setItem(SESSION_ID_STORAGE_KEY, currentSessionId);
      } else {
        localStorage.removeItem(SESSION_ID_STORAGE_KEY);
      }
    } catch (e) { }
  }

  function generateClientMessageId() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    return `msg-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
  }

  async function syncPersistentSession() {
    if (!authToken) return;
    try {
      let detail = null;
      if (currentSessionId) {
        const res = await fetch(
          backendUrl + `/api/v1/sessions/${encodeURIComponent(currentSessionId)}/resume`,
          { method: "POST", headers: getAuthHeaders() }
        );
        if (res.ok) {
          detail = await res.json();
        } else if (res.status === 404 || res.status === 403) {
          saveSessionId("");
        }
      }
      if (!detail) {
        const listRes = await fetch(
          backendUrl + "/api/v1/sessions?status=active&include_archived=false&limit=1",
          { headers: getAuthHeaders() }
        );
        if (listRes.ok) {
          const sessions = await listRes.json();
          if (Array.isArray(sessions) && sessions.length > 0 && sessions[0].session_id) {
            const resumeRes = await fetch(
              backendUrl + `/api/v1/sessions/${encodeURIComponent(sessions[0].session_id)}/resume`,
              { method: "POST", headers: getAuthHeaders() }
            );
            if (resumeRes.ok) {
              detail = await resumeRes.json();
            }
          }
        }
      }
      if (!detail) {
        const createRes = await fetch(backendUrl + "/api/v1/sessions", {
          method: "POST",
          headers: getAuthHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({}),
        });
        if (createRes.ok) {
          detail = await createRes.json();
        }
      }
      if (detail && detail.session_id) {
        saveSessionId(detail.session_id);
        void syncBrowserState();
        const turns = Array.isArray(detail.history) ? detail.history : [];
        if (hydratedSessionId !== detail.session_id && turns.length > 0) {
          hydratedSessionId = detail.session_id;
          messagesList.innerHTML = "";
          conversationHistory.length = 0;
          turns.forEach(function (t) {
            if (t && t.content) {
              addMessage(t.role === "user" ? "user" : "assistant", t.content);
            }
          });
          if (detail.needs_reconciliation) {
            addMessage(
              "assistant",
              "⚠️ An earlier task was interrupted before completion could be verified."
            );
          }
          updateArchivedBanner("", false);
          updateWelcomeVisibility();
        }
      }
    } catch (e) {
      console.warn("[SESSION] Failed synchronizing persistent session:", e);
    }
  }

  let currentSessionsTab = "active";
  let viewingArchivedSessionId = "";
  let pendingRenameSessionId = "";
  let pendingDeleteSessionId = "";
  let sessionActionInFlight = false;

  function updateWelcomeVisibility() {
    if (!systemWelcome) return;
    const hasMessages = messagesList && messagesList.children.length > 0;
    if (hasMessages) {
      systemWelcome.classList.add("hidden");
    } else {
      systemWelcome.classList.remove("hidden");
    }
  }

  function formatSessionTime(rawIso) {
    if (!rawIso) return "";
    const parsed = new Date(rawIso);
    if (Number.isNaN(parsed.getTime())) {
      return String(rawIso).slice(0, 16).replace("T", " ");
    }
    const now = new Date();
    const sameDay = parsed.toDateString() === now.toDateString();
    if (sameDay) {
      return `Today, ${parsed.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`;
    }
    return parsed.toLocaleDateString([], { month: "short", day: "numeric" }) +
      ", " + parsed.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  }

  function setSessionsStatus(msg, isError = false) {
    if (!sessionsMessage) return;
    sessionsMessage.textContent = msg || "";
    sessionsMessage.style.color = isError ? "var(--status-error)" : "var(--status-connected)";
  }

  function updateArchivedBanner(sessionId, isArchived) {
    viewingArchivedSessionId = isArchived ? sessionId : "";
    if (archivedViewBanner) {
      if (isArchived) {
        archivedViewBanner.classList.remove("hidden");
      } else {
        archivedViewBanner.classList.add("hidden");
      }
    }
    if (chatInput) {
      chatInput.disabled = isArchived;
      chatInput.placeholder = isArchived
        ? "Archived conversation (read-only) — click Unarchive to reply"
        : "Type a message or speak…";
    }
    if (btnSend) btnSend.disabled = isArchived;
    if (btnToggleMic) btnToggleMic.disabled = isArchived;
    if (inputWrapper) {
      if (isArchived) {
        inputWrapper.classList.add("input-disabled");
      } else {
        inputWrapper.classList.remove("input-disabled");
      }
    }
  }

  function renderSessionTurns(detail, isArchivedReadOnly = false) {
    messagesList.innerHTML = "";
    conversationHistory.length = 0;
    const turns = Array.isArray(detail.history) ? detail.history : [];
    turns.forEach(function (t) {
      if (t && t.content) {
        addMessage(t.role === "user" ? "user" : "assistant", t.content);
      }
    });
    if (isArchivedReadOnly) {
      updateArchivedBanner(detail.session_id, true);
    } else {
      updateArchivedBanner("", false);
      saveSessionId(detail.session_id);
      hydratedSessionId = detail.session_id;
    }
    updateWelcomeVisibility();
  }

  async function refreshSessionsDrawer() {
    if (!authToken || !sessionsList) return;
    setSessionsStatus("");
    sessionsList.innerHTML = "<div class='sessions-empty-box'><div class='sessions-empty-sub'>Loading conversations…</div></div>";
    try {
      const [activeResp, archivedResp] = await Promise.all([
        fetch(backendUrl + "/api/v1/sessions", { headers: getAuthHeaders() }),
        fetch(backendUrl + "/api/v1/sessions/archived", { headers: getAuthHeaders() }),
      ]);
      if (!activeResp.ok || !archivedResp.ok) {
        setSessionsStatus("Failed to load conversations.", true);
        sessionsList.innerHTML = "";
        return;
      }
      const activeItems = await activeResp.json();
      const archivedItems = await archivedResp.json();
      if (tabActiveSessions && Array.isArray(activeItems)) {
        tabActiveSessions.textContent = `Active (${activeItems.length})`;
      }
      if (tabArchivedSessions && Array.isArray(archivedItems)) {
        tabArchivedSessions.textContent = `Archived (${archivedItems.length})`;
      }

      const items = currentSessionsTab === "archived" ? archivedItems : activeItems;
      sessionsList.innerHTML = "";
      if (!Array.isArray(items) || items.length === 0) {
        const emptyTitle = currentSessionsTab === "archived"
          ? "No archived conversations"
          : "No active conversations yet";
        const emptySub = currentSessionsTab === "archived"
          ? "Archived chats remain safely stored without modifying long-term memories."
          : "Tap + New or send a message to start a conversation.";
        sessionsList.innerHTML =
          `<div class='sessions-empty-box'><div class='sessions-empty-title'>${emptyTitle}</div><div class='sessions-empty-sub'>${emptySub}</div></div>`;
        return;
      }

      items.forEach(function (item) {
        const sid = String(item.session_id || "");
        const title = (item.title || "").trim() || "Untitled Conversation";
        const ts = formatSessionTime(item.last_activity_at || item.started_at);
        const isCurrent = sid === currentSessionId && currentSessionsTab === "active";

        const card = document.createElement("div");
        card.className = "session-card" + (isCurrent ? " current" : "");

        const headEl = document.createElement("div");
        headEl.className = "session-card-head";

        const titleEl = document.createElement("div");
        titleEl.className = "session-card-title";
        titleEl.textContent = title;
        headEl.appendChild(titleEl);

        if (isCurrent) {
          const pill = document.createElement("span");
          pill.className = "session-pill active";
          pill.textContent = "Current";
          headEl.appendChild(pill);
        } else if (currentSessionsTab === "archived") {
          const pill = document.createElement("span");
          pill.className = "session-pill archived";
          pill.textContent = "Archived";
          headEl.appendChild(pill);
        }
        card.appendChild(headEl);

        const metaEl = document.createElement("div");
        metaEl.className = "session-card-meta";
        metaEl.textContent = ts || sid.slice(0, 12);
        card.appendChild(metaEl);

        const actionsEl = document.createElement("div");
        actionsEl.className = "session-card-actions";

        if (currentSessionsTab === "active") {
          const openBtn = document.createElement("button");
          openBtn.className = "session-action-btn primary";
          openBtn.textContent = "Open";
          openBtn.disabled = sessionActionInFlight;
          openBtn.addEventListener("click", () => openActiveConversation(sid));
          actionsEl.appendChild(openBtn);

          const renameBtn = document.createElement("button");
          renameBtn.className = "session-action-btn";
          renameBtn.textContent = "Rename";
          renameBtn.disabled = sessionActionInFlight;
          renameBtn.addEventListener("click", () => promptRenameConversation(sid, title));
          actionsEl.appendChild(renameBtn);

          const archiveBtn = document.createElement("button");
          archiveBtn.className = "session-action-btn";
          archiveBtn.textContent = "Archive";
          archiveBtn.disabled = sessionActionInFlight;
          archiveBtn.addEventListener("click", () => archiveConversation(sid));
          actionsEl.appendChild(archiveBtn);
        } else {
          const openBtn = document.createElement("button");
          openBtn.className = "session-action-btn";
          openBtn.textContent = "Open";
          openBtn.disabled = sessionActionInFlight;
          openBtn.addEventListener("click", () => openArchivedConversation(sid));
          actionsEl.appendChild(openBtn);

          const unarchiveBtn = document.createElement("button");
          unarchiveBtn.className = "session-action-btn primary";
          unarchiveBtn.textContent = "Unarchive";
          unarchiveBtn.disabled = sessionActionInFlight;
          unarchiveBtn.addEventListener("click", () => unarchiveConversation(sid));
          actionsEl.appendChild(unarchiveBtn);
        }

        const delBtn = document.createElement("button");
        delBtn.className = "session-action-btn danger";
        delBtn.textContent = "Delete";
        delBtn.disabled = sessionActionInFlight;
        delBtn.addEventListener("click", () => promptDeleteConversation(sid, title));
        actionsEl.appendChild(delBtn);

        card.appendChild(actionsEl);
        sessionsList.appendChild(card);
      });
    } catch (e) {
      setSessionsStatus("Network error loading conversations.", true);
      sessionsList.innerHTML = "";
    }
  }

  async function openActiveConversation(sessionId) {
    if (sessionActionInFlight) return;
    sessionActionInFlight = true;
    try {
      const resp = await fetch(
        backendUrl + `/api/v1/sessions/${encodeURIComponent(sessionId)}/resume`,
        { method: "POST", headers: getAuthHeaders() }
      );
      if (!resp.ok) {
        setSessionsStatus("Could not open conversation.", true);
        return;
      }
      const detail = await resp.json();
      renderSessionTurns(detail, false);
      if (sessionsDrawer) sessionsDrawer.classList.add("hidden");
    } catch (e) {
      setSessionsStatus("Error opening conversation.", true);
    } finally {
      sessionActionInFlight = false;
    }
  }

  async function openArchivedConversation(sessionId) {
    if (sessionActionInFlight) return;
    sessionActionInFlight = true;
    try {
      const resp = await fetch(
        backendUrl + `/api/v1/sessions/${encodeURIComponent(sessionId)}`,
        { headers: getAuthHeaders() }
      );
      if (!resp.ok) {
        setSessionsStatus("Could not load archived conversation.", true);
        return;
      }
      const detail = await resp.json();
      renderSessionTurns(detail, true);
      if (sessionsDrawer) sessionsDrawer.classList.add("hidden");
    } catch (e) {
      setSessionsStatus("Error loading archived conversation.", true);
    } finally {
      sessionActionInFlight = false;
    }
  }

  async function createNewConversation() {
    if (sessionActionInFlight) return;
    sessionActionInFlight = true;
    if (btnNewSession) btnNewSession.disabled = true;
    try {
      const resp = await fetch(backendUrl + "/api/v1/sessions", {
        method: "POST",
        headers: getAuthHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({}),
      });
      if (!resp.ok) {
        setSessionsStatus("Could not create conversation.", true);
        return;
      }
      const created = await resp.json();
      renderSessionTurns({ session_id: created.session_id, history: [] }, false);
      if (sessionsDrawer) sessionsDrawer.classList.add("hidden");
    } catch (e) {
      setSessionsStatus("Error creating conversation.", true);
    } finally {
      sessionActionInFlight = false;
      if (btnNewSession) btnNewSession.disabled = false;
    }
  }

  async function archiveConversation(sessionId) {
    if (sessionActionInFlight) return;
    sessionActionInFlight = true;
    setSessionsStatus("Archiving…");
    try {
      const resp = await fetch(
        backendUrl + `/api/v1/sessions/${encodeURIComponent(sessionId)}/archive`,
        { method: "POST", headers: getAuthHeaders() }
      );
      if (!resp.ok) {
        setSessionsStatus("Failed to archive conversation.", true);
        return;
      }
      if (currentSessionId === sessionId) {
        saveSessionId("");
        hydratedSessionId = "";
        messagesList.innerHTML = "";
        conversationHistory.length = 0;
        updateWelcomeVisibility();
      }
      await refreshSessionsDrawer();
      setSessionsStatus("Conversation archived.");
    } catch (e) {
      setSessionsStatus("Error archiving conversation.", true);
    } finally {
      sessionActionInFlight = false;
    }
  }

  async function unarchiveConversation(sessionId) {
    if (sessionActionInFlight) return;
    sessionActionInFlight = true;
    setSessionsStatus("Restoring…");
    if (btnBannerUnarchive) btnBannerUnarchive.disabled = true;
    try {
      const resp = await fetch(
        backendUrl + `/api/v1/sessions/${encodeURIComponent(sessionId)}/unarchive`,
        { method: "POST", headers: getAuthHeaders() }
      );
      if (!resp.ok) {
        setSessionsStatus("Failed to unarchive conversation.", true);
        return;
      }
      if (viewingArchivedSessionId === sessionId) {
        updateArchivedBanner("", false);
        saveSessionId(sessionId);
        hydratedSessionId = sessionId;
      }
      await refreshSessionsDrawer();
      setSessionsStatus("Conversation restored to Active.");
    } catch (e) {
      setSessionsStatus("Error restoring conversation.", true);
    } finally {
      sessionActionInFlight = false;
      if (btnBannerUnarchive) btnBannerUnarchive.disabled = false;
    }
  }

  function promptRenameConversation(sessionId, currentTitle) {
    if (sessionActionInFlight) return;
    pendingRenameSessionId = sessionId;
    if (renameSessionError) renameSessionError.textContent = "";
    if (renameSessionInput) {
      renameSessionInput.value = currentTitle || "";
    }
    if (renameSessionModal) {
      renameSessionModal.classList.remove("hidden");
      if (renameSessionInput) {
        renameSessionInput.focus();
        renameSessionInput.select();
      }
    }
  }

  async function confirmRenameConversation() {
    const title = (renameSessionInput ? renameSessionInput.value : "").trim();
    const sid = pendingRenameSessionId;
    if (!sid) return;
    if (!title) {
      if (renameSessionError) renameSessionError.textContent = "Please enter a conversation title.";
      return;
    }
    if (sessionActionInFlight) return;
    sessionActionInFlight = true;
    if (btnConfirmRename) btnConfirmRename.disabled = true;
    try {
      const resp = await fetch(
        backendUrl + `/api/v1/sessions/${encodeURIComponent(sid)}`,
        {
          method: "PATCH",
          headers: getAuthHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ title }),
        }
      );
      if (!resp.ok) {
        setSessionsStatus("Rename failed.", true);
      } else {
        await refreshSessionsDrawer();
        setSessionsStatus("Conversation renamed.");
      }
    } catch (e) {
      setSessionsStatus("Rename failed.", true);
    } finally {
      sessionActionInFlight = false;
      pendingRenameSessionId = "";
      if (btnConfirmRename) btnConfirmRename.disabled = false;
      if (renameSessionModal) renameSessionModal.classList.add("hidden");
    }
  }

  function promptDeleteConversation(sessionId, title) {
    if (sessionActionInFlight) return;
    pendingDeleteSessionId = sessionId;
    if (deleteSessionPrompt) {
      deleteSessionPrompt.textContent =
        `"${title}" and all of its messages will be permanently deleted. Long-term extracted memories will NOT be deleted.`;
    }
    if (deleteSessionModal) {
      deleteSessionModal.classList.remove("hidden");
    }
  }

  async function confirmDeleteConversation() {
    const sid = pendingDeleteSessionId;
    if (!sid || sessionActionInFlight) return;
    sessionActionInFlight = true;
    if (btnConfirmDelete) btnConfirmDelete.disabled = true;
    try {
      const resp = await fetch(
        backendUrl + `/api/v1/sessions/${encodeURIComponent(sid)}`,
        { method: "DELETE", headers: getAuthHeaders() }
      );
      if (!resp.ok) {
        let msg = "Delete failed.";
        try {
          const err = await resp.json();
          if (err && err.detail) msg = err.detail;
        } catch (e) { }
        setSessionsStatus(msg, true);
      } else {
        if (currentSessionId === sid || viewingArchivedSessionId === sid) {
          saveSessionId("");
          hydratedSessionId = "";
          updateArchivedBanner("", false);
          messagesList.innerHTML = "";
          conversationHistory.length = 0;
          updateWelcomeVisibility();
        }
        await refreshSessionsDrawer();
        setSessionsStatus("Conversation permanently deleted.");
      }
    } catch (e) {
      setSessionsStatus("Error deleting conversation.", true);
    } finally {
      sessionActionInFlight = false;
      pendingDeleteSessionId = "";
      if (btnConfirmDelete) btnConfirmDelete.disabled = false;
      if (deleteSessionModal) deleteSessionModal.classList.add("hidden");
    }
  }

  let pendingDeviceRenameId = "";
  let pendingDeviceAction = null;
  let deviceActionInFlight = false;
  let latestPairCodeValue = "";

  const DEVICE_TYPE_ICONS = {
    desktop: "💻",
    mobile: "📱",
    tablet: "📲",
    tv: "📺",
    smartwatch: "⌚",
    other: "🔌",
  };

  function setDevicesStatus(msg, isError = false) {
    if (!devicesMessage) return;
    devicesMessage.textContent = msg || "";
    devicesMessage.style.color = isError ? "var(--status-error)" : "var(--status-connected)";
  }

  async function refreshDevicesDrawer() {
    if (!authToken || !devicesList) return;
    setDevicesStatus("");
    devicesList.innerHTML = "<div class='sessions-empty-box'><div class='sessions-empty-sub'>Loading registered devices…</div></div>";
    try {
      const resp = await fetch(backendUrl + "/api/v1/devices", { headers: getAuthHeaders() });
      if (resp.status === 401) {
        handleUnauthorized("This device has been revoked or credential expired.");
        if (devicesDrawer) devicesDrawer.classList.add("hidden");
        return;
      }
      if (!resp.ok) {
        setDevicesStatus("Failed to load registered devices.", true);
        devicesList.innerHTML = "";
        return;
      }
      const items = await resp.json();
      devicesList.innerHTML = "";
      const activeCount = Array.isArray(items) ? items.filter((d) => d.status === "active").length : 0;
      const onlineCount = Array.isArray(items) ? items.filter((d) => d.is_online).length : 0;
      if (devicesSummary) {
        devicesSummary.textContent = `${activeCount} active device(s) • ${onlineCount} online now`;
      }
      if (!Array.isArray(items) || items.length === 0) {
        devicesList.innerHTML =
          "<div class='sessions-empty-box'><div class='sessions-empty-title'>No devices registered</div><div class='sessions-empty-sub'>Tap + Pair to link another device securely.</div></div>";
        return;
      }

      items.forEach(function (dev) {
        const did = String(dev.device_id || "");
        const name = String(dev.device_name || "Device");
        const dtype = String(dev.device_type || "other").toLowerCase();
        const icon = DEVICE_TYPE_ICONS[dtype] || "🔌";
        const isCurrent = Boolean(dev.is_current_device || (localDeviceId && did === localDeviceId));
        const statusVal = String(dev.status || "active").toLowerCase();
        const isOnline = Boolean(dev.is_online);
        const lastSeen = formatSessionTime(dev.last_seen_at);

        const card = document.createElement("div");
        card.className = "session-card" + (isCurrent ? " current" : "") + (statusVal === "revoked" ? " revoked" : "");

        const headEl = document.createElement("div");
        headEl.className = "session-card-head";

        const titleEl = document.createElement("div");
        titleEl.className = "session-card-title";
        titleEl.textContent = `${icon} ${name}`;
        headEl.appendChild(titleEl);

        const pill = document.createElement("span");
        if (isCurrent) {
          pill.className = "session-pill active";
          pill.textContent = "This Device";
        } else if (statusVal === "revoked") {
          pill.className = "session-pill revoked";
          pill.textContent = "Revoked";
        } else if (isOnline) {
          pill.className = "session-pill active";
          pill.textContent = "● Online";
        } else {
          pill.className = "session-pill offline";
          pill.textContent = "○ Offline";
        }
        headEl.appendChild(pill);
        card.appendChild(headEl);

        const metaEl = document.createElement("div");
        metaEl.className = "session-card-meta";
        const metaParts = [dtype.toUpperCase()];
        if (dev.platform_os) metaParts.push(dev.platform_os);
        if (lastSeen) metaParts.push(`Seen ${lastSeen}`);
        metaEl.textContent = metaParts.join(" • ");
        card.appendChild(metaEl);

        const actionsEl = document.createElement("div");
        actionsEl.className = "session-card-actions";

        const renameBtn = document.createElement("button");
        renameBtn.className = "session-action-btn";
        renameBtn.textContent = "Rename";
        renameBtn.disabled = deviceActionInFlight;
        renameBtn.addEventListener("click", () => promptRenameDevice(did, name));
        actionsEl.appendChild(renameBtn);

        if (statusVal === "active") {
          const revokeBtn = document.createElement("button");
          revokeBtn.className = "session-action-btn warn";
          revokeBtn.textContent = "Revoke";
          revokeBtn.disabled = deviceActionInFlight;
          revokeBtn.addEventListener("click", () => promptDeviceAction("revoke", did, name));
          actionsEl.appendChild(revokeBtn);
        }

        const removeBtn = document.createElement("button");
        removeBtn.className = "session-action-btn danger";
        removeBtn.textContent = "Remove";
        removeBtn.disabled = deviceActionInFlight;
        removeBtn.addEventListener("click", () => promptDeviceAction("remove", did, name));
        actionsEl.appendChild(removeBtn);

        card.appendChild(actionsEl);
        devicesList.appendChild(card);
      });
    } catch (e) {
      setDevicesStatus("Network error loading devices.", true);
      devicesList.innerHTML = "";
    }
  }

  async function openPairDeviceModal() {
    if (!pairDeviceModal) return;
    pairDeviceModal.classList.remove("hidden");
    if (pairCodeDisplay) pairCodeDisplay.textContent = "Generating…";
    if (pairUrlDisplay) pairUrlDisplay.textContent = "";
    if (pairCodeStatus) pairCodeStatus.textContent = "";
    latestPairCodeValue = "";
    try {
      const resp = await fetch(backendUrl + "/api/v1/devices/pairing-code", {
        method: "POST",
        headers: getAuthHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({}),
      });
      if (!resp.ok) {
        let detail = "Unable to generate pairing code.";
        try {
          const err = await resp.json();
          if (err && err.detail) detail = err.detail;
        } catch (e) { }
        if (pairCodeDisplay) pairCodeDisplay.textContent = "Blocked / Failed";
        if (pairCodeStatus) pairCodeStatus.textContent = detail;
        return;
      }
      const data = await resp.json();
      latestPairCodeValue = String(data.pairing_code || "");
      if (pairCodeDisplay) pairCodeDisplay.textContent = latestPairCodeValue;
      if (pairUrlDisplay) pairUrlDisplay.textContent = data.pairing_url || "";
      if (pairCodeStatus) {
        pairCodeStatus.style.color = "var(--text-muted)";
        pairCodeStatus.textContent = `Single-use code • expires in ${Math.round((data.expires_in || 300) / 60)} min`;
      }
    } catch (e) {
      if (pairCodeDisplay) pairCodeDisplay.textContent = "Error";
      if (pairCodeStatus) pairCodeStatus.textContent = "Check backend connection.";
    }
  }

  function promptRenameDevice(deviceId, currentName) {
    if (deviceActionInFlight) return;
    pendingDeviceRenameId = deviceId;
    if (renameDeviceError) renameDeviceError.textContent = "";
    if (renameDeviceInput) renameDeviceInput.value = currentName || "";
    if (renameDeviceModal) {
      renameDeviceModal.classList.remove("hidden");
      if (renameDeviceInput) {
        renameDeviceInput.focus();
        renameDeviceInput.select();
      }
    }
  }

  async function confirmRenameDevice() {
    const newName = (renameDeviceInput ? renameDeviceInput.value : "").trim();
    const did = pendingDeviceRenameId;
    if (!did) return;
    if (!newName) {
      if (renameDeviceError) renameDeviceError.textContent = "Please enter a device name.";
      return;
    }
    if (deviceActionInFlight) return;
    deviceActionInFlight = true;
    if (btnConfirmDeviceRename) btnConfirmDeviceRename.disabled = true;
    try {
      const resp = await fetch(
        backendUrl + `/api/v1/devices/${encodeURIComponent(did)}`,
        {
          method: "PATCH",
          headers: getAuthHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ device_name: newName }),
        }
      );
      if (!resp.ok) {
        setDevicesStatus("Rename failed.", true);
      } else {
        await refreshDevicesDrawer();
        setDevicesStatus("Device renamed.");
      }
    } catch (e) {
      setDevicesStatus("Rename failed.", true);
    } finally {
      deviceActionInFlight = false;
      pendingDeviceRenameId = "";
      if (btnConfirmDeviceRename) btnConfirmDeviceRename.disabled = false;
      if (renameDeviceModal) renameDeviceModal.classList.add("hidden");
    }
  }

  function promptDeviceAction(kind, deviceId, name) {
    if (deviceActionInFlight) return;
    pendingDeviceAction = { kind, deviceId };
    if (confirmDeviceTitle) {
      confirmDeviceTitle.textContent = kind === "revoke" ? `Revoke "${name}"?` : `Remove "${name}"?`;
    }
    if (confirmDevicePrompt) {
      confirmDevicePrompt.textContent = kind === "revoke"
        ? "This device will lose access on its next request until re-paired with a new code."
        : "Remove this device permanently from the registry? Shared conversation history will remain intact.";
    }
    if (btnConfirmDeviceAction) {
      btnConfirmDeviceAction.textContent = kind === "revoke" ? "Revoke Access" : "Remove Device";
    }
    if (confirmDeviceModal) confirmDeviceModal.classList.remove("hidden");
  }

  async function executeDeviceAction() {
    const act = pendingDeviceAction;
    if (!act || deviceActionInFlight) return;
    deviceActionInFlight = true;
    if (btnConfirmDeviceAction) btnConfirmDeviceAction.disabled = true;
    try {
      const isRevoke = act.kind === "revoke";
      const url = isRevoke
        ? backendUrl + `/api/v1/devices/${encodeURIComponent(act.deviceId)}/revoke`
        : backendUrl + `/api/v1/devices/${encodeURIComponent(act.deviceId)}`;
      const resp = await fetch(url, {
        method: isRevoke ? "POST" : "DELETE",
        headers: getAuthHeaders({ "Content-Type": "application/json" }),
        body: isRevoke ? JSON.stringify({ reason: "Revoked from mobile UI" }) : undefined,
      });
      if (!resp.ok) {
        setDevicesStatus(isRevoke ? "Failed to revoke device." : "Failed to remove device.", true);
      } else {
        if (act.deviceId === localDeviceId) {
          if (devicesDrawer) devicesDrawer.classList.add("hidden");
          handleUnauthorized("Current device access was revoked or removed. Re-pair in ⚙️ Settings.");
          return;
        }
        await refreshDevicesDrawer();
        setDevicesStatus(isRevoke ? "Device access revoked." : "Device removed.");
      }
    } catch (e) {
      setDevicesStatus("Device operation failed.", true);
    } finally {
      deviceActionInFlight = false;
      pendingDeviceAction = null;
      if (btnConfirmDeviceAction) btnConfirmDeviceAction.disabled = false;
      if (confirmDeviceModal) confirmDeviceModal.classList.add("hidden");
    }
  }

  function handleServerEvent(msg) {
    if (!msg || !msg.type) return;

    if (msg.type === "privacy_mode") {
      updatePrivacyBadge(msg.mode);
    } else if (msg.type === "tts_chunk") {
      if (ttsEnabled && msg.audio) {
        playBase64Audio(msg.audio, msg.format || "wav");
      }
    } else if (msg.type === "camera_analysis") {
      hideThinking();
      if (msg.status === "blackout") {
        addMessage("assistant", "⚠️ Camera observation is prohibited in BLACKOUT mode.");
      } else {
        addMessage("assistant", "📷 Vision Analysis: " + (msg.description || "Scene inspected."));
      }
    } else if (msg.type === "voice_state") {
      if (typeof setVoiceState === "function") {
        const incoming = (msg.state || "").toUpperCase();
        // Do not let backend WS state transitions overwrite active local mobile TTS playback
        if (isTtsPlaying() && incoming !== "SPEAKING" && incoming !== "IDLE") {
          return;
        }
        setVoiceState(msg.state, msg.details || {});
      }
    } else if (msg.type === "notification") {
      showToast(`${msg.title}: ${msg.message}`);
    } else if (msg.type === "browser_state") {
      const evtSid = msg.session_id || (msg.browser_state && msg.browser_state.session_id);
      if (evtSid && currentSessionId && evtSid !== currentSessionId) {
        return;
      }
      renderBrowserState(msg.browser_state || null);
    }
  }

  function renderBrowserState(state) {
    const banner = document.getElementById("browserTaskBanner");
    if (!banner) return;
    if (!state || state.status === "idle") {
      banner.classList.add("hidden");
      return;
    }
    banner.classList.remove("hidden");
    const badge = document.getElementById("browserTaskStatusBadge");
    const titleEl = document.getElementById("browserTaskTitle");
    const urlEl = document.getElementById("browserTaskUrl");
    const goalEl = document.getElementById("browserTaskGoal");
    const summaryEl = document.getElementById("browserTaskSummary");
    const confirmBox = document.getElementById("browserConfirmBox");
    const confirmText = document.getElementById("browserConfirmText");

    if (badge) {
      const connLabel = state.connection_state
        ? ` (${String(state.connection_state).replace(/_/g, " ")})`
        : "";
      badge.textContent = String(state.status || "idle").replace(/_/g, " ") + connLabel;
      badge.className = "browser-task-badge " + String(state.status || "idle");
    }
    if (titleEl) titleEl.textContent = state.current_title || "Browser Session";
    if (urlEl) urlEl.textContent = state.current_url || "";
    if (goalEl) {
      const doneCount = Array.isArray(state.completed_steps) ? state.completed_steps.length : 0;
      const tabCount = Array.isArray(state.tabs) ? state.tabs.length : 0;
      goalEl.textContent = state.original_goal
        ? `Goal: ${state.original_goal} • ${doneCount} step(s) • ${tabCount} tab(s)`
        : `${doneCount} step(s) • ${tabCount} tab(s)`;
    }
    if (summaryEl) {
      const parts = [];
      if (state.controller_role) {
        parts.push(state.controller_role === "hey_luck" ? "Hey Luck Controlling" : "User-Controlled");
      }
      if (state.cart_or_form_state && Object.keys(state.cart_or_form_state).length > 0) {
        parts.push("Cart/Form: " + JSON.stringify(state.cart_or_form_state));
      }
      if (state.has_blocker && state.blocker_reason) {
        parts.push("⚠️ " + state.blocker_reason);
      } else if (state.final_outcome && state.status === "completed") {
        parts.push("✓ " + state.final_outcome);
      }
      summaryEl.textContent = parts.join(" • ");
      summaryEl.style.display = parts.length > 0 ? "block" : "none";
    }
    if (confirmBox && confirmText) {
      if (state.status === "waiting_confirmation" && state.pending_confirmation) {
        confirmBox.classList.remove("hidden");
        confirmText.textContent =
          state.pending_confirmation.prompt ||
          "Confirm final browser action before proceeding?";
      } else {
        confirmBox.classList.add("hidden");
      }
    }
  }

  async function syncBrowserState() {
    if (!authToken) return;
    try {
      const query = currentSessionId ? `?session_id=${encodeURIComponent(currentSessionId)}` : "";
      const res = await fetch(backendUrl + `/api/v1/browser/state${query}`, {
        headers: getAuthHeaders(),
      });
      if (res.ok) {
        const data = await res.json();
        renderBrowserState(data && data.active ? data.browser_state : null);
      }
    } catch (e) { }
  }

  (function bindBrowserBannerControls() {
    const closeBtn = document.getElementById("btnCloseBrowserTask");
    const approveBtn = document.getElementById("btnApproveBrowserConfirm");
    const cancelBtn = document.getElementById("btnCancelBrowserConfirm");
    if (closeBtn) {
      closeBtn.addEventListener("click", async function () {
        if (!authToken) return;
        const query = currentSessionId ? `?session_id=${encodeURIComponent(currentSessionId)}` : "";
        try {
          await fetch(backendUrl + `/api/v1/browser/close${query}`, {
            method: "POST",
            headers: getAuthHeaders(),
          });
          renderBrowserState(null);
        } catch (e) { }
      });
    }
    if (approveBtn) {
      approveBtn.addEventListener("click", function () {
        sendMessage("Yes, confirm and proceed");
      });
    }
    if (cancelBtn) {
      cancelBtn.addEventListener("click", function () {
        sendMessage("No, cancel");
      });
    }
  })();

  // =========================================================================
  // 2. Chat & Messaging Controller
  // =========================================================================

  function addMessage(role, text, toolsUsed = [], imageUrl = null) {
    const msgDiv = document.createElement("div");
    msgDiv.className = `message ${role}`;

    const avatar = document.createElement("div");
    avatar.className = "avatar";
    avatar.textContent = role === "user" ? "👤" : "⚡";

    const bubble = document.createElement("div");
    bubble.className = "bubble";

    if (imageUrl) {
      const thumbDiv = document.createElement("div");
      thumbDiv.className = "chat-photo-thumb";
      const img = document.createElement("img");
      img.src = imageUrl;
      img.alt = "Captured photo";
      thumbDiv.appendChild(img);
      bubble.appendChild(thumbDiv);
    }

    if (toolsUsed && toolsUsed.length > 0) {
      const toolPill = document.createElement("div");
      toolPill.className = "tool-pill";
      toolPill.textContent = "🔧 Executed: " + toolsUsed.join(", ");
      bubble.appendChild(toolPill);
    }

    const textSpan = document.createElement("div");
    textSpan.textContent = text;
    bubble.appendChild(textSpan);

    const timeSpan = document.createElement("span");
    timeSpan.className = "bubble-time";
    const now = new Date();
    timeSpan.textContent = `${now.getHours().toString().padStart(2, "0")}:${now.getMinutes().toString().padStart(2, "0")}`;
    bubble.appendChild(timeSpan);

    msgDiv.appendChild(avatar);
    msgDiv.appendChild(bubble);
    messagesList.appendChild(msgDiv);

    // Keep history bounded to 20 turns
    conversationHistory.push({ role: role, content: text });
    if (conversationHistory.length > 20) {
      conversationHistory.shift();
    }

    updateWelcomeVisibility();
    scrollToBottom();
  }

  function showThinking() {
    thinkingIndicator.classList.remove("hidden");
    scrollToBottom();
  }

  function hideThinking() {
    thinkingIndicator.classList.add("hidden");
  }

  function scrollToBottom() {
    setTimeout(function () {
      chatContainer.scrollTop = chatContainer.scrollHeight;
    }, 50);
  }

  async function sendMessage(text) {
    const cleaned = (text || "").trim();
    if (!cleaned) return;

    chatInput.value = "";
    addMessage("user", cleaned);
    showThinking();
    if (typeof setVoiceState === "function") {
      setVoiceState("THINKING");
    }

    try {
      const payload = {
        message: cleaned,
        history: conversationHistory.slice(0, -1),
        client_message_id: generateClientMessageId(),
      };
      if (currentSessionId) {
        payload.session_id = currentSessionId;
      }

      const resp = await fetch(backendUrl + "/api/v1/chat", {
        method: "POST",
        headers: getAuthHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify(payload),
      });

      hideThinking();

      if (resp.status === 401) {
        handleUnauthorized("Unauthorized or session expired. Re-pair in ⚙️ Settings.");
        addMessage("assistant", "🔑 Authentication required or expired. Open ⚙️ Settings to enter pairing code or token.");
        setVoiceState("IDLE");
        return;
      }
      if (resp.status === 429) {
        addMessage("assistant", "⏳ Too many requests. Please wait a moment and try again.");
        setVoiceState("IDLE");
        return;
      }

      if (!resp.ok) {
        let errDetail = "Chat request failed.";
        try {
          const errData = await resp.json();
          errDetail = errData.detail || errDetail;
        } catch (e) { }
        addMessage("assistant", `⚠️ Error: ${errDetail}`);
        if (typeof setVoiceState === "function") {
          setVoiceState("IDLE");
        }
        return;
      }

      const data = await resp.json();
      if (data.session_id) {
        saveSessionId(data.session_id);
      }
      void syncBrowserState();
      const reply = data.reply || "";
      const toolsUsed = data.tools_used || [];
      addMessage("assistant", reply, toolsUsed);

      // Play synthesized speech if speaker enabled
      if (ttsEnabled && reply) {
        synthesizeSpeech(reply);
      } else {
        if (typeof setVoiceState === "function") {
          setVoiceState("LISTENING");
        }
      }
    } catch (err) {
      hideThinking();
      addMessage("assistant", "⚠️ Cannot connect to backend brain. Check your Wi-Fi connection.");
      if (typeof setVoiceState === "function") {
        setVoiceState("IDLE");
      }
    }
  }

  // =========================================================================
  // 3. Mobile Camera Controller (Rule 12 & Rule 16: Zero-Disk-Write)
  // =========================================================================

  function isSecureConnection() {
    return (
      window.isSecureContext ||
      window.location.protocol === "https:" ||
      window.location.hostname === "localhost" ||
      window.location.hostname === "127.0.0.1"
    );
  }

  async function startCamera() {
    if (privacyMode === "BLACKOUT") {
      alert("Camera access is blocked in BLACKOUT mode.");
      return;
    }

    // If not in a secure context (plain HTTP over LAN) or getUserMedia unsupported:
    if (!isSecureConnection() || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      console.log("[CAMERA] HTTP LAN connection detected. Triggering native phone camera directly.");
      triggerNativeCameraCapture();
      return;
    }

    cameraLoading.classList.remove("hidden");
    cameraViewfinder.classList.remove("hidden");
    btnToggleCamera.classList.add("active");

    const constraints = {
      video: {
        facingMode: currentFacingMode,
        width: { ideal: 640 },
        height: { ideal: 480 },
      },
      audio: false,
    };

    try {
      if (cameraStream) {
        stopCameraTracks();
      }
      cameraStream = await navigator.mediaDevices.getUserMedia(constraints);
      cameraVideo.srcObject = cameraStream;
      await cameraVideo.play();
      cameraActive = true;
      cameraLoading.classList.add("hidden");
    } catch (err) {
      console.warn("Live camera stream unavailable or permission denied. Launching native phone camera:", err);
      cameraLoading.classList.add("hidden");
      stopCamera();
      triggerNativeCameraCapture();
    }
  }

  function triggerNativeCameraCapture() {
    const fileInput = document.getElementById("cameraFileInput");
    if (fileInput) {
      fileInput.value = "";
      fileInput.click();
    }
  }

  function stopCameraTracks() {
    if (cameraStream) {
      cameraStream.getTracks().forEach((track) => track.stop());
      cameraStream = null;
    }
  }

  function stopCamera() {
    stopCameraTracks();
    if (cameraVideo.srcObject) {
      cameraVideo.srcObject = null;
    }
    cameraActive = false;
    cameraViewfinder.classList.add("hidden");
    btnToggleCamera.classList.remove("active");
  }

  async function switchCamera() {
    currentFacingMode = currentFacingMode === "environment" ? "user" : "environment";
    if (cameraActive) {
      await startCamera();
    }
  }

  async function sendFrameForAnalysis(base64Jpeg, userPrompt = "") {
    const finalPrompt = (userPrompt || "").trim() || "Analyze this image and describe what you see, including key objects and text.";
    const statusPill = document.getElementById("cameraStatusPill");
    if (statusPill) {
      statusPill.className = "camera-status-pill analyzing";
      statusPill.textContent = "● Analyzing...";
    }

    try {
      const resp = await fetch(backendUrl + "/api/v1/mobile/camera/analyze", {
        method: "POST",
        headers: getAuthHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({
          frame: base64Jpeg,
          prompt: finalPrompt,
        }),
      });

      hideThinking();
      if (statusPill) {
        statusPill.className = "camera-status-pill ready";
        statusPill.textContent = "● Ready";
      }

      if (resp.status === 401) {
        handleUnauthorized("Unauthorized or session expired. Re-pair in ⚙️ Settings.");
        addMessage("assistant", "🔑 Authentication required for camera vision. Open ⚙️ Settings to pair.");
        return;
      }

      if (!resp.ok) {
        let errDetail = "Vision analysis failed.";
        try {
          const errData = await resp.json();
          errDetail = errData.detail || errDetail;
        } catch (e) { }
        addMessage("assistant", `⚠️ Vision error: ${errDetail}`);
        return;
      }

      const result = await resp.json();
      if (result.status === "blackout") {
        addMessage("assistant", "⚠️ Camera observation is disabled in BLACKOUT privacy mode.");
      } else {
        const desc = result.description || "Scene analyzed successfully.";
        let textOutput = desc;
        if (result.ocr_text && result.ocr_text.trim()) {
          textOutput += `\n\n📄 **Extracted Text:**\n\`\`\`\n${result.ocr_text.trim()}\n\`\`\``;
        }
        addMessage("assistant", "📷 Vision Analysis:\n" + textOutput);
        if (ttsEnabled && desc) {
          synthesizeSpeech(desc);
        }
      }
    } catch (err) {
      hideThinking();
      if (statusPill) {
        statusPill.className = "camera-status-pill ready";
        statusPill.textContent = "● Ready";
      }
      addMessage("assistant", "⚠️ Vision analysis failed. Check your connection.");
    }
  }

  async function captureAndAnalyzeFrame() {
    if (!cameraActive || !cameraVideo.videoWidth) {
      alert("Camera is not ready yet.");
      return;
    }

    if (privacyMode === "BLACKOUT") {
      alert("Vision capture is blocked in BLACKOUT mode.");
      return;
    }

    // Capture single frame directly to in-memory canvas
    const width = cameraVideo.videoWidth;
    const height = cameraVideo.videoHeight;
    captureCanvas.width = width;
    captureCanvas.height = height;

    const ctx = captureCanvas.getContext("2d");
    ctx.drawImage(cameraVideo, 0, 0, width, height);

    // Base64 JPEG frame (in-memory only, discarded immediately after)
    const base64Jpeg = captureCanvas.toDataURL("image/jpeg", 0.82);
    const customPrompt = (chatInput && chatInput.value ? chatInput.value.trim() : "");
    if (chatInput) chatInput.value = "";

    const userText = customPrompt ? `📸 ${customPrompt}` : "📸 [Captured camera frame for vision analysis]";
    addMessage("user", userText, [], base64Jpeg);
    showThinking();
    await sendFrameForAnalysis(base64Jpeg, customPrompt);
  }

  // Handle native camera photo selection (universal Android/iOS support on HTTP and HTTPS)
  const cameraFileInput = document.getElementById("cameraFileInput");
  if (cameraFileInput) {
    cameraFileInput.addEventListener("change", function (e) {
      const file = e.target.files && e.target.files[0];
      if (!file) return;

      const reader = new FileReader();
      reader.onload = function (evt) {
        const img = new Image();
        img.onload = function () {
          // Scale to max 800px to maintain crisp vision while staying well within 1MB
          let w = img.width;
          let h = img.height;
          const maxDim = 800;
          if (w > maxDim || h > maxDim) {
            if (w > h) {
              h = Math.round((h * maxDim) / w);
              w = maxDim;
            } else {
              w = Math.round((w * maxDim) / h);
              h = maxDim;
            }
          }
          captureCanvas.width = w;
          captureCanvas.height = h;
          const ctx = captureCanvas.getContext("2d");
          ctx.drawImage(img, 0, 0, w, h);
          const base64Jpeg = captureCanvas.toDataURL("image/jpeg", 0.82);

          const customPrompt = (chatInput && chatInput.value ? chatInput.value.trim() : "");
          if (chatInput) chatInput.value = "";
          const userText = customPrompt ? `📸 ${customPrompt}` : "📸 [Captured photo from camera]";
          addMessage("user", userText, [], base64Jpeg);
          showThinking();
          sendFrameForAnalysis(base64Jpeg, customPrompt);
        };
        img.src = evt.target.result;
      };
      reader.readAsDataURL(file);
    });
  }

  // =========================================================================
  // 4. Voice & Speech Controller (Hey Luck Voice Lifecycle & State Machine)
  // =========================================================================

  let currentVoiceState = "IDLE";
  let mediaRecorder = null;
  let audioChunks = [];
  let mediaStream = null;
  let isSpeechRecognizing = false;
  let ttsAudioUnlocked = false;
  let ttsRequestSeq = 0;
  let currentTtsBlobUrl = null;
  let activeUtterance = null;
  const SILENT_WAV_DATA_URI = "data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA";

  function detectSpeechLang(text) {
    const sample = text || "";
    if (/[\u0C00-\u0C7F]/.test(sample)) return "te-IN";
    if (/\b(?:nenu|nuvvu|meeru|manam|cheppu|cheppandi|chestunnanu|chesanu|konchem|ivvandi|ippudu|eroju|kavali|vaddu|undi|unnaru|bagundi|namaskaram|samayam)\b/i.test(sample)) {
      return "te-IN";
    }
    if (/[\u0900-\u097F]/.test(sample)) return "hi-IN";
    if (/[\u0B80-\u0BFF]/.test(sample)) return "ta-IN";
    if (/[\u0C80-\u0CFF]/.test(sample)) return "kn-IN";
    if (/[\u0D00-\u0D7F]/.test(sample)) return "ml-IN";
    if (/[\u0980-\u09FF]/.test(sample)) return "bn-IN";
    if (/[\u0A80-\u0AFF]/.test(sample)) return "gu-IN";
    return "en-IN";
  }

  function isTtsPlaying() {
    if (currentVoiceState === "SPEAKING") {
      return true;
    }
    if (ttsAudioPlayer && !ttsAudioPlayer.paused && !ttsAudioPlayer.ended && ttsAudioPlayer.currentSrc) {
      return true;
    }
    if (window.speechSynthesis && window.speechSynthesis.speaking) {
      return true;
    }
    return false;
  }

  function closeVoiceModal() {
    if (voiceModal) {
      voiceModal.classList.add("hidden");
    }
  }

  function unlockAudioPlayback() {
    if (!ttsAudioPlayer || ttsAudioUnlocked || isTtsPlaying()) {
      return;
    }
    try {
      const prevMuted = ttsAudioPlayer.muted;
      ttsAudioPlayer.onended = null;
      ttsAudioPlayer.onerror = null;
      ttsAudioPlayer.muted = true;
      ttsAudioPlayer.src = SILENT_WAV_DATA_URI;
      const playPromise = ttsAudioPlayer.play();
      if (playPromise && typeof playPromise.then === "function") {
        playPromise
          .then(function () {
            ttsAudioPlayer.pause();
            ttsAudioPlayer.currentTime = 0;
            ttsAudioPlayer.muted = prevMuted;
            ttsAudioUnlocked = true;
          })
          .catch(function () {
            ttsAudioPlayer.muted = prevMuted;
          });
      } else {
        ttsAudioPlayer.muted = prevMuted;
      }
    } catch (e) {
      // Ignore unlock failures; Web SpeechSynthesis fallback remains available
    }
  }

  function stopTtsPlayback() {
    ttsRequestSeq++;
    if (ttsAudioPlayer) {
      ttsAudioPlayer.onended = null;
      ttsAudioPlayer.onerror = null;
      try {
        ttsAudioPlayer.pause();
        ttsAudioPlayer.currentTime = 0;
        ttsAudioPlayer.removeAttribute("src");
        ttsAudioPlayer.load();
      } catch (e) { }
    }
    if (currentTtsBlobUrl) {
      try {
        URL.revokeObjectURL(currentTtsBlobUrl);
      } catch (e) { }
      currentTtsBlobUrl = null;
    }
    if (activeUtterance) {
      activeUtterance.onend = null;
      activeUtterance.onerror = null;
      activeUtterance = null;
    }
    if (window.speechSynthesis) {
      try {
        window.speechSynthesis.pause();
        window.speechSynthesis.cancel();
      } catch (e) { }
    }
  }

  const micBtnIcon = document.getElementById("micBtnIcon") || (btnToggleMic ? btnToggleMic.querySelector(".btn-icon") : null);
  const speechStateIcon = document.getElementById("speechStateIcon");
  const speechStateText = document.getElementById("speechStateText");

  function setVoiceState(state, details = {}) {
    currentVoiceState = (state || "IDLE").toUpperCase();
    console.log(`[VOICE_STATE] Transition -> ${currentVoiceState}`, details);

    if (btnToggleMic) {
      btnToggleMic.classList.remove(
        "state-idle", "state-listening", "state-processing", "state-thinking",
        "state-planning", "state-executing", "state-verifying", "state-speaking", "state-sleeping", "active"
      );
      btnToggleMic.classList.add(`state-${currentVoiceState.toLowerCase()}`);
    }

    let iconChar = "🎙";
    let statusText = "Listening… speak naturally";
    let showStatus = true;

    switch (currentVoiceState) {
      case "LISTENING":
        iconChar = "🎙";
        statusText = "Listening… speak naturally";
        if (btnToggleMic) btnToggleMic.classList.add("active");
        break;
      case "PROCESSING":
        iconChar = "⚡";
        statusText = "Processing speech…";
        break;
      case "THINKING":
        iconChar = "🧠";
        statusText = "Thinking & Orchestrating…";
        break;
      case "PLANNING":
        iconChar = "📋";
        statusText = "Planning actions…";
        break;
      case "EXECUTING":
        iconChar = "⚙️";
        const toolLabel = details.tool || details.app || "";
        statusText = toolLabel ? `Executing on PC (${toolLabel})…` : "Executing on PC…";
        break;
      case "VERIFYING":
        iconChar = "🔍";
        statusText = "Verifying outcome…";
        break;
      case "SPEAKING":
        iconChar = "🔊";
        statusText = "Speaking…";
        break;
      case "SLEEPING":
        iconChar = "😴";
        statusText = "Sleeping";
        break;
      case "ERROR":
        iconChar = "⚠️";
        statusText = details.error || "Voice error";
        break;
      case "IDLE":
      default:
        iconChar = "🎙";
        showStatus = false;
        break;
    }

    if (micBtnIcon) micBtnIcon.textContent = iconChar;
    if (speechStateIcon) speechStateIcon.textContent = iconChar;
    if (speechStateText) speechStateText.textContent = statusText;

    if (speechStatus) {
      if (showStatus) {
        speechStatus.classList.remove("hidden");
      } else {
        speechStatus.classList.add("hidden");
      }
    }
  }

  function handleMicButtonClick() {
    if (privacyMode === "BLACKOUT") {
      alert("Microphone is blocked in BLACKOUT mode.");
      return;
    }

    // Interruption handling: tapping mic while SPEAKING or audio playing immediately halts TTS
    if (isTtsPlaying()) {
      console.log("[VOICE] Tapped mic while SPEAKING — interrupting TTS playback.");
      stopTtsPlayback();
      unlockAudioPlayback();
      setVoiceState("LISTENING");
      startListening();
      return;
    }

    unlockAudioPlayback();

    const activelyRecording =
      (mediaRecorder && mediaRecorder.state !== "inactive") || isSpeechRecognizing;
    if (currentVoiceState === "LISTENING" && activelyRecording) {
      stopListening();
      return;
    }

    startListening();
  }

  async function startListening() {
    if (privacyMode === "BLACKOUT") {
      alert("Microphone is blocked in BLACKOUT mode.");
      return;
    }

    // Always halt any residual TTS playback before listening
    stopTtsPlayback();
    setVoiceState("LISTENING");

    // 1. Try Live MediaRecorder via getUserMedia
    if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
      try {
        if (mediaStream) {
          mediaStream.getTracks().forEach((t) => t.stop());
        }
        mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        audioChunks = [];
        mediaRecorder = new MediaRecorder(mediaStream);

        mediaRecorder.ondataavailable = function (e) {
          if (e.data && e.data.size > 0) {
            audioChunks.push(e.data);
          }
        };

        mediaRecorder.onstop = async function () {
          if (mediaStream) {
            mediaStream.getTracks().forEach((t) => t.stop());
            mediaStream = null;
          }

          if (audioChunks.length === 0) {
            setVoiceState("IDLE");
            return;
          }

          setVoiceState("PROCESSING");
          const audioBlob = new Blob(audioChunks, { type: mediaRecorder.mimeType || "audio/webm" });
          const reader = new FileReader();
          reader.onloadend = async function () {
            await sendAudioForTranscription(reader.result);
          };
          reader.readAsDataURL(audioBlob);
        };

        mediaRecorder.start(250);
        console.log("[VOICE] MediaRecorder live capture started.");
        return;
      } catch (err) {
        console.warn("[VOICE] getUserMedia unavailable or blocked:", err);
      }
    }

    // 2. Try Web Speech API if supported
    if (!speechRecognizer) {
      speechRecognizer = initSpeechRecognition();
    }
    if (speechRecognizer) {
      try {
        speechRecognizer.start();
        return;
      } catch (e) {
        console.warn("[VOICE] Web Speech start failed:", e);
      }
    }

    // 3. Fallback on restricted HTTP: seamlessly trigger native recording input
    if (voiceFileInput) {
      voiceFileInput.value = "";
      voiceFileInput.click();
    }
  }

  function stopListening() {
    if (mediaRecorder && mediaRecorder.state !== "inactive") {
      try {
        mediaRecorder.stop();
      } catch (e) { }
    }
    if (speechRecognizer) {
      try {
        speechRecognizer.stop();
      } catch (e) { }
    }
    if (currentVoiceState === "LISTENING") {
      setVoiceState("PROCESSING");
    }
  }

  function initSpeechRecognition() {
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) return null;

    const recognizer = new SpeechRecognition();
    recognizer.continuous = false;
    recognizer.interimResults = false;
    recognizer.lang = "en-US";

    recognizer.onstart = function () {
      isSpeechRecognizing = true;
      setVoiceState("LISTENING");
    };

    recognizer.onresult = function (event) {
      isSpeechRecognizing = false;
      if (event.results && event.results[0] && event.results[0][0]) {
        const transcript = event.results[0][0].transcript;
        console.log("[STT] Spoken:", transcript);
        setVoiceState("PROCESSING");
        setTimeout(function () {
          sendMessage(transcript);
        }, 200);
      }
    };

    recognizer.onerror = function (event) {
      isSpeechRecognizing = false;
      console.warn("[STT] Speech recognition error:", event.error);
      if (currentVoiceState === "LISTENING") {
        setVoiceState("IDLE");
      }
    };

    recognizer.onend = function () {
      isSpeechRecognizing = false;
      if (currentVoiceState === "LISTENING") {
        setVoiceState("PROCESSING");
      }
    };

    return recognizer;
  }

  async function sendAudioForTranscription(base64Audio) {
    try {
      setVoiceState("PROCESSING");
      showThinking();

      const resp = await fetch(backendUrl + "/api/v1/mobile/voice/transcribe", {
        method: "POST",
        headers: getAuthHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ audio: base64Audio }),
      });

      hideThinking();
      if (resp.status === 401) {
        handleUnauthorized("Unauthorized or session expired. Re-pair in ⚙️ Settings.");
        addMessage("assistant", "🔑 Authentication required for voice transcription. Open ⚙️ Settings to pair.");
        setVoiceState("IDLE");
        return;
      }
      if (resp.ok) {
        const data = await resp.json();
        if (data.transcript && data.transcript.trim()) {
          const spoken = data.transcript.trim();
          console.log("[STT] Transcribed verbatim:", spoken);
          setVoiceState("THINKING");
          sendMessage(spoken);
          return;
        } else {
          addMessage("assistant", "⚠️ Could not clearly transcribe audio. Please try speaking again.");
          setVoiceState("LISTENING");
        }
      } else {
        addMessage("assistant", "⚠️ Voice transcription failed. Please check connection.");
        setVoiceState("LISTENING");
      }
    } catch (err) {
      hideThinking();
      console.warn("[STT] Transmission error:", err);
      addMessage("assistant", "⚠️ Audio transmission failed.");
      setVoiceState("IDLE");
    }
  }

  // Handle native audio recording file input
  if (voiceFileInput) {
    voiceFileInput.addEventListener("change", function (e) {
      const file = e.target.files && e.target.files[0];
      if (!file) return;

      const reader = new FileReader();
      reader.onload = async function (evt) {
        const base64Audio = evt.target.result;
        addMessage("user", "🎙 [Voice recording captured]");
        await sendAudioForTranscription(base64Audio);
      };
      reader.readAsDataURL(file);
    });
  }

  // =========================================================================
  // 5. Text-to-Speech (TTS) Output Controller
  // =========================================================================

  function speakWithWebSpeech(text, requestId) {
    if (!window.speechSynthesis || typeof SpeechSynthesisUtterance === "undefined") {
      return false;
    }
    try {
      window.speechSynthesis.pause();
      window.speechSynthesis.cancel();
      const langTag = detectSpeechLang(text);
      const utter = new SpeechSynthesisUtterance(text);
      utter.lang = langTag;

      const voices = window.speechSynthesis.getVoices ? window.speechSynthesis.getVoices() : [];
      if (voices && voices.length > 0) {
        const prefix = langTag.split("-")[0].toLowerCase();
        const match =
          voices.find((v) => (v.lang || "").toLowerCase() === langTag.toLowerCase()) ||
          voices.find((v) => (v.lang || "").toLowerCase().startsWith(prefix));
        if (match) {
          utter.voice = match;
        }
      }

      activeUtterance = utter;
      utter.onend = function () {
        if (activeUtterance === utter) {
          activeUtterance = null;
        }
        if (requestId === ttsRequestSeq) {
          console.log("[TTS] Web SpeechSynthesis ended -> transitioning to LISTENING");
          setVoiceState("LISTENING");
        }
      };
      utter.onerror = function (err) {
        if (activeUtterance === utter) {
          activeUtterance = null;
        }
        console.warn("[TTS] Web SpeechSynthesis error -> transitioning to LISTENING", err);
        if (requestId === ttsRequestSeq) {
          setVoiceState("LISTENING");
        }
      };
      window.speechSynthesis.speak(utter);
      return true;
    } catch (err) {
      console.warn("[TTS] Web SpeechSynthesis unavailable:", err);
      return false;
    }
  }

  async function synthesizeSpeech(text) {
    if (!ttsEnabled || privacyMode === "BLACKOUT") {
      setVoiceState("LISTENING");
      return;
    }

    stopTtsPlayback();
    const requestId = ttsRequestSeq;
    const langTag = detectSpeechLang(text);
    setVoiceState("SPEAKING");

    try {
      const resp = await fetch(backendUrl + "/api/v1/mobile/tts", {
        method: "POST",
        headers: getAuthHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ text: text, language: langTag }),
      });

      if (requestId !== ttsRequestSeq) {
        return;
      }

      if (resp.ok) {
        const audioBlob = await resp.blob();
        if (requestId !== ttsRequestSeq) {
          return;
        }
        if (audioBlob && audioBlob.size > 0) {
          const audioUrl = URL.createObjectURL(audioBlob);
          currentTtsBlobUrl = audioUrl;
          ttsAudioPlayer.muted = false;
          ttsAudioPlayer.src = audioUrl;

          ttsAudioPlayer.onended = function () {
            if (currentTtsBlobUrl === audioUrl) {
              URL.revokeObjectURL(audioUrl);
              currentTtsBlobUrl = null;
            }
            if (requestId === ttsRequestSeq) {
              console.log("[TTS] Audio playback ended -> transitioning to LISTENING");
              setVoiceState("LISTENING");
            }
          };

          ttsAudioPlayer.onerror = function () {
            if (currentTtsBlobUrl === audioUrl) {
              URL.revokeObjectURL(audioUrl);
              currentTtsBlobUrl = null;
            }
            if (requestId === ttsRequestSeq) {
              console.warn("[TTS] Audio error -> attempting SpeechSynthesis fallback");
              if (!speakWithWebSpeech(text, requestId)) {
                setVoiceState("LISTENING");
              }
            }
          };

          try {
            await ttsAudioPlayer.play();
            return;
          } catch (playErr) {
            console.warn("[TTS] Audio autoplay/playback blocked by browser, falling back to SpeechSynthesis:", playErr);
            ttsAudioPlayer.onended = null;
            ttsAudioPlayer.onerror = null;
            if (currentTtsBlobUrl === audioUrl) {
              URL.revokeObjectURL(audioUrl);
              currentTtsBlobUrl = null;
            }
          }
        }
      } else {
        console.warn(`[TTS] Backend TTS returned HTTP ${resp.status}; falling back to SpeechSynthesis.`);
      }
    } catch (err) {
      console.debug("Backend TTS fetch failed; using Web SpeechSynthesis fallback:", err);
    }

    if (requestId !== ttsRequestSeq) {
      return;
    }

    if (!speakWithWebSpeech(text, requestId)) {
      setVoiceState("LISTENING");
    }
  }

  function playBase64Audio(b64Data, format) {
    try {
      stopTtsPlayback();
      const requestId = ttsRequestSeq;
      const mime = format === "mp3" ? "audio/mpeg" : "audio/wav";
      const audioUrl = `data:${mime};base64,${b64Data}`;
      setVoiceState("SPEAKING");
      ttsAudioPlayer.muted = false;
      ttsAudioPlayer.onended = function () {
        if (requestId === ttsRequestSeq) {
          setVoiceState("LISTENING");
        }
      };
      ttsAudioPlayer.onerror = function () {
        if (requestId === ttsRequestSeq) {
          setVoiceState("LISTENING");
        }
      };
      ttsAudioPlayer.src = audioUrl;
      ttsAudioPlayer.play().catch((e) => {
        console.warn("TTS chunk playback failed:", e);
        if (requestId === ttsRequestSeq) {
          setVoiceState("LISTENING");
        }
      });
    } catch (e) {
      console.warn("Error playing audio chunk:", e);
    }
  }

  function showToast(msg) {
    const toast = document.createElement("div");
    toast.className = "toast-message";
    toast.textContent = msg;
    document.body.appendChild(toast);
    setTimeout(() => toast.remove(), 4000);
  }

  // =========================================================================
  // 6. UI Event Handlers
  // =========================================================================

  // Send message on Enter or Click
  btnSend.addEventListener("click", function () {
    unlockAudioPlayback();
    sendMessage(chatInput.value);
  });

  chatInput.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      unlockAudioPlayback();
      sendMessage(chatInput.value);
    }
  });

  // Settings Drawer Toggle
  btnToggleSettings.addEventListener("click", function () {
    if (sessionsDrawer) sessionsDrawer.classList.add("hidden");
    if (devicesDrawer) devicesDrawer.classList.add("hidden");
    settingsDrawer.classList.toggle("hidden");
  });

  btnCloseSettings.addEventListener("click", function () {
    settingsDrawer.classList.add("hidden");
  });

  // Registered Devices Drawer & Modals
  if (btnToggleDevices && devicesDrawer) {
    btnToggleDevices.addEventListener("click", function () {
      settingsDrawer.classList.add("hidden");
      if (sessionsDrawer) sessionsDrawer.classList.add("hidden");
      const opening = devicesDrawer.classList.contains("hidden");
      devicesDrawer.classList.toggle("hidden");
      if (opening) refreshDevicesDrawer();
    });
  }
  if (btnCloseDevices && devicesDrawer) {
    btnCloseDevices.addEventListener("click", () => devicesDrawer.classList.add("hidden"));
  }
  if (btnRefreshDevices) {
    btnRefreshDevices.addEventListener("click", refreshDevicesDrawer);
  }
  if (btnPairAnotherDevice) {
    btnPairAnotherDevice.addEventListener("click", openPairDeviceModal);
  }
  if (btnRefreshPairCode) {
    btnRefreshPairCode.addEventListener("click", openPairDeviceModal);
  }
  if (btnCopyPairCode) {
    btnCopyPairCode.addEventListener("click", function () {
      if (latestPairCodeValue && navigator.clipboard) {
        navigator.clipboard.writeText(latestPairCodeValue).then(() => {
          if (pairCodeStatus) {
            pairCodeStatus.style.color = "var(--status-connected)";
            pairCodeStatus.textContent = "Pairing code copied!";
          }
        }).catch(() => { });
      }
    });
  }
  if (btnClosePairModal && pairDeviceModal) {
    btnClosePairModal.addEventListener("click", () => pairDeviceModal.classList.add("hidden"));
  }
  if (btnCancelDeviceRename && renameDeviceModal) {
    btnCancelDeviceRename.addEventListener("click", function () {
      pendingDeviceRenameId = "";
      renameDeviceModal.classList.add("hidden");
    });
  }
  if (btnConfirmDeviceRename) {
    btnConfirmDeviceRename.addEventListener("click", confirmRenameDevice);
  }
  if (renameDeviceInput) {
    renameDeviceInput.addEventListener("keydown", function (e) {
      if (e.key === "Enter") {
        e.preventDefault();
        confirmRenameDevice();
      }
    });
  }
  if (btnCancelDeviceAction && confirmDeviceModal) {
    btnCancelDeviceAction.addEventListener("click", function () {
      pendingDeviceAction = null;
      confirmDeviceModal.classList.add("hidden");
    });
  }
  if (btnConfirmDeviceAction) {
    btnConfirmDeviceAction.addEventListener("click", executeDeviceAction);
  }
  window.addEventListener("pagehide", function () {
    stopDeviceHeartbeat(true);
    clearTimeout(reconnectTimer);
    clearInterval(wsPingInterval);
    if (ws) {
      try {
        ws.onclose = null;
        ws.onerror = null;
        ws.close(1000, "pagehide");
      } catch (e) { }
      ws = null;
    }
  });
  window.addEventListener("pageshow", function (evt) {
    if (evt && evt.persisted && authToken) {
      connectWebSocket();
    }
  });

  // Conversations Management Drawer & Modals
  if (btnToggleSessions && sessionsDrawer) {
    btnToggleSessions.addEventListener("click", function () {
      settingsDrawer.classList.add("hidden");
      if (devicesDrawer) devicesDrawer.classList.add("hidden");
      const opening = sessionsDrawer.classList.contains("hidden");
      sessionsDrawer.classList.toggle("hidden");
      if (opening) {
        refreshSessionsDrawer();
      }
    });
  }
  if (btnCloseSessions && sessionsDrawer) {
    btnCloseSessions.addEventListener("click", function () {
      sessionsDrawer.classList.add("hidden");
    });
  }
  if (btnNewSession) {
    btnNewSession.addEventListener("click", createNewConversation);
  }
  if (tabActiveSessions && tabArchivedSessions) {
    tabActiveSessions.addEventListener("click", function () {
      currentSessionsTab = "active";
      tabActiveSessions.classList.add("active");
      tabArchivedSessions.classList.remove("active");
      refreshSessionsDrawer();
    });
    tabArchivedSessions.addEventListener("click", function () {
      currentSessionsTab = "archived";
      tabArchivedSessions.classList.add("active");
      tabActiveSessions.classList.remove("active");
      refreshSessionsDrawer();
    });
  }
  if (btnBannerUnarchive) {
    btnBannerUnarchive.addEventListener("click", function () {
      if (viewingArchivedSessionId) {
        unarchiveConversation(viewingArchivedSessionId);
      }
    });
  }
  if (btnCancelRename && renameSessionModal) {
    btnCancelRename.addEventListener("click", function () {
      pendingRenameSessionId = "";
      renameSessionModal.classList.add("hidden");
    });
  }
  if (btnConfirmRename) {
    btnConfirmRename.addEventListener("click", confirmRenameConversation);
  }
  if (btnCancelDelete && deleteSessionModal) {
    btnCancelDelete.addEventListener("click", function () {
      pendingDeleteSessionId = "";
      deleteSessionModal.classList.add("hidden");
    });
  }
  if (btnConfirmDelete) {
    btnConfirmDelete.addEventListener("click", confirmDeleteConversation);
  }
  if (renameSessionInput) {
    renameSessionInput.addEventListener("keydown", function (e) {
      if (e.key === "Enter") {
        e.preventDefault();
        confirmRenameConversation();
      }
    });
  }
  if (renameSessionModal) {
    renameSessionModal.addEventListener("click", function (e) {
      if (e.target === renameSessionModal) {
        pendingRenameSessionId = "";
        renameSessionModal.classList.add("hidden");
      }
    });
  }
  if (deleteSessionModal) {
    deleteSessionModal.addEventListener("click", function (e) {
      if (e.target === deleteSessionModal) {
        pendingDeleteSessionId = "";
        deleteSessionModal.classList.add("hidden");
      }
    });
  }
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      if (renameSessionModal && !renameSessionModal.classList.contains("hidden")) {
        pendingRenameSessionId = "";
        renameSessionModal.classList.add("hidden");
      } else if (deleteSessionModal && !deleteSessionModal.classList.contains("hidden")) {
        pendingDeleteSessionId = "";
        deleteSessionModal.classList.add("hidden");
      } else if (pairDeviceModal && !pairDeviceModal.classList.contains("hidden")) {
        pairDeviceModal.classList.add("hidden");
      } else if (renameDeviceModal && !renameDeviceModal.classList.contains("hidden")) {
        pendingDeviceRenameId = "";
        renameDeviceModal.classList.add("hidden");
      } else if (confirmDeviceModal && !confirmDeviceModal.classList.contains("hidden")) {
        pendingDeviceAction = null;
        confirmDeviceModal.classList.add("hidden");
      } else if (devicesDrawer && !devicesDrawer.classList.contains("hidden")) {
        devicesDrawer.classList.add("hidden");
      } else if (sessionsDrawer && !sessionsDrawer.classList.contains("hidden")) {
        sessionsDrawer.classList.add("hidden");
      } else if (settingsDrawer && !settingsDrawer.classList.contains("hidden")) {
        settingsDrawer.classList.add("hidden");
      }
    }
  });

  btnConnect.addEventListener("click", async function () {
    const url = backendUrlInput.value.trim();
    const cred = authCredentialInput ? authCredentialInput.value.trim() : "";
    if (!url) return;

    if (cred) {
      settingsMessage.textContent = "Authenticating…";
      settingsMessage.style.color = "var(--status-connecting)";
      const res = await pairWithCredential(url, cred);
      if (!res.ok) {
        settingsMessage.textContent = `🔴 ${res.error}`;
        settingsMessage.style.color = "var(--status-error)";
        return;
      }
      if (authCredentialInput) {
        authCredentialInput.value = "";
      }
      settingsMessage.textContent = "🟢 Paired & authenticated!";
      settingsMessage.style.color = "var(--status-connected)";
    }

    settingsDrawer.classList.add("hidden");
    establishConnection(url);
  });

  btnTestHealth.addEventListener("click", async function () {
    const url = normalizeUrl(backendUrlInput.value.trim());
    settingsMessage.textContent = "Testing connection…";
    settingsMessage.style.color = "var(--status-connecting)";
    const ok = await checkHealth(url);
    if (ok) {
      settingsMessage.textContent = "🟢 Backend reachable and healthy!";
      settingsMessage.style.color = "var(--status-connected)";
    } else {
      settingsMessage.textContent = "🔴 Backend unreachable. Verify IP & port.";
      settingsMessage.style.color = "var(--status-error)";
    }
  });

  btnRetryConnection.addEventListener("click", function () {
    establishConnection(backendUrl);
  });

  // Camera Controls
  btnToggleCamera.addEventListener("click", function () {
    unlockAudioPlayback();
    if (cameraActive) {
      stopCamera();
    } else {
      startCamera();
    }
  });

  btnCloseCamera.addEventListener("click", stopCamera);
  btnSwitchCamera.addEventListener("click", switchCamera);
  btnCaptureAnalyze.addEventListener("click", function () {
    unlockAudioPlayback();
    captureAndAnalyzeFrame();
  });

  // Microphone Controls
  btnToggleMic.addEventListener("click", handleMicButtonClick);

  // Voice Modal Controls
  if (btnCloseVoiceModal) {
    btnCloseVoiceModal.addEventListener("click", closeVoiceModal);
  }
  if (voiceModalBackdrop) {
    voiceModalBackdrop.addEventListener("click", closeVoiceModal);
  }
  if (btnFocusChatInput) {
    btnFocusChatInput.addEventListener("click", function () {
      unlockAudioPlayback();
      closeVoiceModal();
      chatInput.focus();
      chatInput.placeholder = "Tap 🎙️ on phone keyboard to speak…";
    });
  }
  if (btnCardKeyboardVoice) {
    btnCardKeyboardVoice.addEventListener("click", function (e) {
      if (e.target !== btnFocusChatInput) {
        unlockAudioPlayback();
        closeVoiceModal();
        chatInput.focus();
        chatInput.placeholder = "Tap 🎙️ on phone keyboard to speak…";
      }
    });
  }
  if (btnStartRecordingClip) {
    btnStartRecordingClip.addEventListener("click", function () {
      unlockAudioPlayback();
      closeVoiceModal();
      if (voiceFileInput) {
        voiceFileInput.value = "";
        voiceFileInput.click();
      }
    });
  }
  if (btnCardRecordClip) {
    btnCardRecordClip.addEventListener("click", function (e) {
      if (e.target !== btnStartRecordingClip) {
        unlockAudioPlayback();
        closeVoiceModal();
        if (voiceFileInput) {
          voiceFileInput.value = "";
          voiceFileInput.click();
        }
      }
    });
  }

  // TTS Toggle
  btnToggleTTS.addEventListener("click", function () {
    ttsEnabled = !ttsEnabled;
    ttsIcon.textContent = ttsEnabled ? "🔊" : "🔇";
    if (!ttsEnabled) {
      stopTtsPlayback();
    } else {
      unlockAudioPlayback();
    }
  });

  // =========================================================================
  // 7. Initial Auto-Connect & QR Pairing Exchange
  // =========================================================================
  (async function bootstrapConnection() {
    try {
      const params = new URLSearchParams(window.location.search);
      const pairCode = params.get("pair");
      if (pairCode) {
        // Strip pairing code from address bar immediately
        window.history.replaceState({}, document.title, window.location.pathname);
        await pairWithCredential(backendUrl, pairCode);
      }
    } catch (e) {
      console.warn("[AUTH] URL pairing failed:", e);
    }
    establishConnection(backendUrl);
  })();

})();