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
  const backendUrlInput = document.getElementById("backendUrlInput");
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

  function connectWebSocket() {
    if (ws) {
      try {
        ws.close();
      } catch (e) {}
      ws = null;
    }
    clearInterval(wsPingInterval);

    const wsProto = backendUrl.startsWith("https:") ? "wss:" : "ws:";
    const hostPart = backendUrl.replace(/^https?:\/\//, "");
    const wsUrl = `${wsProto}//${hostPart}/api/v1/stream`;

    try {
      ws = new WebSocket(wsUrl);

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

      ws.onclose = function () {
        console.log("[WS] Closed. Scheduling reconnect...");
        clearInterval(wsPingInterval);
        scheduleReconnect();
      };
    } catch (e) {
      console.warn("[WS] Connection attempt failed:", e);
      scheduleReconnect();
    }
  }

  function scheduleReconnect() {
    clearTimeout(reconnectTimer);
    reconnectAttempts++;
    const delay = Math.min(1000 * Math.pow(1.5, reconnectAttempts), MAX_RECONNECT_DELAY);
    reconnectTimer = setTimeout(async function () {
      console.log(`[RECONNECT] Attempt ${reconnectAttempts}...`);
      const alive = await checkHealth(backendUrl);
      if (alive) {
        setConnectionStatus("connected", "Connected");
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
    if (alive) {
      setConnectionStatus("connected", "Connected");
      connectWebSocket();
    } else {
      setConnectionStatus("error", "Unreachable");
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
    }
  }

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
      };

      const resp = await fetch(backendUrl + "/api/v1/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      hideThinking();

      if (!resp.ok) {
        let errDetail = "Chat request failed.";
        try {
          const errData = await resp.json();
          errDetail = errData.detail || errDetail;
        } catch (e) {}
        addMessage("assistant", `⚠️ Error: ${errDetail}`);
        if (typeof setVoiceState === "function") {
          setVoiceState("IDLE");
        }
        return;
      }

      const data = await resp.json();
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
        headers: { "Content-Type": "application/json" },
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

      if (!resp.ok) {
        let errDetail = "Vision analysis failed.";
        try {
          const errData = await resp.json();
          errDetail = errData.detail || errDetail;
        } catch (e) {}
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
      } catch (e) {}
    }
    if (currentTtsBlobUrl) {
      try {
        URL.revokeObjectURL(currentTtsBlobUrl);
      } catch (e) {}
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
      } catch (e) {}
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
      } catch (e) {}
    }
    if (speechRecognizer) {
      try {
        speechRecognizer.stop();
      } catch (e) {}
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
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ audio: base64Audio }),
      });

      hideThinking();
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
        headers: { "Content-Type": "application/json" },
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
    settingsDrawer.classList.toggle("hidden");
  });

  btnCloseSettings.addEventListener("click", function () {
    settingsDrawer.classList.add("hidden");
  });

  btnConnect.addEventListener("click", function () {
    const url = backendUrlInput.value.trim();
    if (url) {
      settingsDrawer.classList.add("hidden");
      establishConnection(url);
    }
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
  // 7. Initial Auto-Connect
  // =========================================================================
  establishConnection(backendUrl);

})();