import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  Command,
  Globe,
  Laptop,
  LayoutGrid,
  Minimize2,
  Search,
  Settings,
  Shield,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Volume2,
  VolumeX,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ConversationPanel } from "@/components/chat/ConversationPanel";
import { DevicesDrawer } from "@/components/chat/DevicesDrawer";
import { SessionsDrawer } from "@/components/chat/SessionsDrawer";
import { FloatingAudioBar } from "@/components/FloatingAudioBar";
import { LeftStage } from "@/components/orb/LeftStage";
import { apiClient, DesktopAPIClient } from "@/services/apiClient";
import { DesktopWsClient } from "@/services/wsClient";
import {
  deriveAuthoritativeUIState,
  deriveOrbState,
  type AgentStepItem,
  type BrowserConnectionMode,
  type BrowserTaskState,
  type ChatMessage,
  type ConnectionState,
  type DeviceSummary,
  type EdgeDetectionStatus,
  type PrivacyMode,
  type SessionDetail,
  type SessionSummary,
  type VisualizationSpec,
  type VoiceState,
  type VoiceStatus,
} from "@/types/assistant";

interface AppProps {
  client?: DesktopAPIClient;
  disableWebSocket?: boolean;
  autoStartMic?: boolean;
}

function nowTimeLabel(): string {
  return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function formatIsoTime(iso?: string | null): string {
  if (!iso) return nowTimeLabel();
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return nowTimeLabel();
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function makeMessageId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `msg_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
}

export const App: React.FC<AppProps> = ({
  client = apiClient,
  disableWebSocket = false,
  autoStartMic = true,
}) => {
  const [connectionState, setConnectionState] = useState<ConnectionState>("connecting");
  const [privacyMode, setPrivacyMode] = useState<PrivacyMode>("NORMAL");
  const [voiceState, setVoiceState] = useState<VoiceState>("IDLE");
  const [micCapturing, setMicCapturing] = useState<boolean>(false);
  const [micExplicitlyOff, setMicExplicitlyOff] = useState<boolean>(false);
  const [wakeWordEnabled, setWakeWordEnabled] = useState<boolean>(false);
  const [isAwake, setIsAwake] = useState<boolean>(true);
  const [statusMessage, setStatusMessage] = useState<string>("Connecting…");
  const [audioLevel, setAudioLevel] = useState<number>(0);

  const [sessionId, setSessionId] = useState<string | null>(null);
  const [sessionTitle, setSessionTitle] = useState<string>("Today");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [inputValue, setInputValue] = useState<string>("");
  const [isStreaming, setIsStreaming] = useState<boolean>(false);
  const [isThinking, setIsThinking] = useState<boolean>(false);
  const [activeToolCalls, setActiveToolCalls] = useState<number>(0);
  const [permissionPendingWs, setPermissionPendingWs] = useState<boolean>(false);
  const [ttsEnabled, setTtsEnabled] = useState<boolean>(false);
  const [liveTranscript, setLiveTranscript] = useState<string>("");

  // Visualization Workspace state
  const [visualizationOpen, setVisualizationOpen] = useState<boolean>(false);
  const [activeVizId, setActiveVizId] = useState<string | null>(null);
  const [visualizationsById, setVisualizationsById] = useState<Record<string, VisualizationSpec>>({});
  const [visualizationLoading, setVisualizationLoading] = useState<boolean>(false);
  const [visualizationError, setVisualizationError] = useState<string | null>(null);
  const lastVizRequestRef = useRef<{ message: string; reply: string; msgId?: string } | null>(null);

  // Drawers
  const [sessionsOpen, setSessionsOpen] = useState<boolean>(false);
  const [activeSessions, setActiveSessions] = useState<SessionSummary[]>([]);
  const [archivedSessions, setArchivedSessions] = useState<SessionSummary[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState<boolean>(false);

  const [devicesOpen, setDevicesOpen] = useState<boolean>(false);
  const [devices, setDevices] = useState<DeviceSummary[]>([]);
  const [devicesLoading, setDevicesLoading] = useState<boolean>(false);
  const [isMinimized, setIsMinimized] = useState<boolean>(false);
  const [commandPaletteOpen, setCommandPaletteOpen] = useState<boolean>(false);
  const [settingsOpen, setSettingsOpen] = useState<boolean>(false);
  const [latencyMs, setLatencyMs] = useState<number | null>(null);
  const [systemCheckBusy, setSystemCheckBusy] = useState<boolean>(false);
  const [cameraOpen, setCameraOpen] = useState<boolean>(false);
  const [cameraAnalyzing, setCameraAnalyzing] = useState<boolean>(false);
  const [captureRequestId, setCaptureRequestId] = useState<string | null>(null);
  const [browserState, setBrowserState] = useState<BrowserTaskState | null>(null);
  const [edgeStatus, setEdgeStatus] = useState<EdgeDetectionStatus | null>(null);
  const [browserWorkspaceOpen, setBrowserWorkspaceOpen] = useState<boolean>(false);
  const [browserActionBusy, setBrowserActionBusy] = useState<boolean>(false);

  const composerRef = useRef<HTMLTextAreaElement | null>(null);

  const streamAbortRef = useRef<AbortController | null>(null);
  const wsRef = useRef<DesktopWsClient | null>(null);
  const micCapturingRef = useRef<boolean>(false);
  const privacyModeRef = useRef<PrivacyMode>("NORMAL");
  const autoStartAttemptedRef = useRef<boolean>(false);
  const sessionIdRef = useRef<string | null>(null);
  const lastSeqRef = useRef<number>(0);
  const activeVoiceSessionIdRef = useRef<string | null>(null);

  micCapturingRef.current = micCapturing;
  privacyModeRef.current = privacyMode;
  sessionIdRef.current = sessionId;

  const isBlackout = privacyMode === "BLACKOUT";
  const backendConnected = connectionState === "connected";

  const authoritativeState = useMemo(
    () =>
      deriveAuthoritativeUIState({
        connectionState,
        voiceState,
        micCapturing,
        micExplicitlyOff,
        isStreamingText: isStreaming,
      }),
    [connectionState, voiceState, micCapturing, micExplicitlyOff, isStreaming]
  );

  const isListening =
    backendConnected &&
    micCapturing &&
    (voiceState === "LISTENING" || voiceState === "STARTING" || voiceState === "INTERRUPTED");
  const isSpeaking = backendConnected && voiceState === "SPEAKING";
  const isExecuting =
    backendConnected &&
    (activeToolCalls > 0 ||
      voiceState === "ACTING" ||
      voiceState === "PERFORMING_TASK" ||
      browserState?.status === "executing");
  const permissionPending =
    Boolean(browserState?.pending_confirmation) ||
    browserState?.status === "waiting_confirmation" ||
    browserState?.status === "waiting_for_user" ||
    permissionPendingWs;
  const effectiveThinking = backendConnected && (isThinking || voiceState === "PROCESSING");

  const orbState = useMemo(
    () =>
      deriveOrbState({
        permissionPending,
        isSpeaking,
        isExecuting,
        isThinking: effectiveThinking,
        isListening,
      }),
    [permissionPending, isSpeaking, isExecuting, effectiveThinking, isListening]
  );

  const activeVisualization = activeVizId ? visualizationsById[activeVizId] || null : null;

  const applyAuthoritativeVoiceStatus = useCallback((vStatus: VoiceStatus) => {
    const incomingSeq = typeof vStatus.seq === "number" ? vStatus.seq : 0;
    const incomingVsid = vStatus.voice_session_id ?? null;

    if (
      incomingVsid &&
      activeVoiceSessionIdRef.current === incomingVsid &&
      incomingSeq > 0 &&
      incomingSeq < lastSeqRef.current
    ) {
      return;
    }

    activeVoiceSessionIdRef.current = incomingVsid;
    if (incomingSeq > 0) {
      lastSeqRef.current = incomingSeq;
    }

    const capturing = Boolean(vStatus.mic_capturing ?? (vStatus.active && !vStatus.paused));
    setMicCapturing(capturing);
    if (typeof vStatus.wake_word_enabled === "boolean") {
      setWakeWordEnabled(vStatus.wake_word_enabled);
    }
    if (typeof vStatus.awake === "boolean") {
      setIsAwake(vStatus.awake);
    }
    if (!capturing) {
      setAudioLevel(0);
    } else if (typeof vStatus.audio_level === "number") {
      setAudioLevel(vStatus.audio_level);
    }
    setVoiceState(vStatus.state);
    setStatusMessage(vStatus.last_error || vStatus.message || "Standby");
  }, []);

  const hydrateSessionDetail = useCallback((detail: SessionDetail) => {
    setSessionId(detail.session_id);
    setSessionTitle(detail.title || "Today");
    const hydrated: ChatMessage[] = (detail.history || [])
      .filter((t) => Boolean(t.content))
      .map((t, idx) => ({
        id: `${detail.session_id}_${idx}`,
        role: t.role,
        content: t.content,
        timestamp: formatIsoTime(t.timestamp),
      }));
    if (detail.needs_reconciliation) {
      hydrated.push({
        id: makeMessageId(),
        role: "system",
        content: "A previous background task was interrupted before verification completed.",
        timestamp: nowTimeLabel(),
      });
    }
    setMessages(hydrated);
  }, []);

  const triggerVisualizationGeneration = useCallback(
    async (userMsg: string, assistantReply: string, attachMessageId?: string) => {
      lastVizRequestRef.current = {
        message: userMsg,
        reply: assistantReply,
        msgId: attachMessageId,
      };
      setVisualizationOpen(true);
      setVisualizationLoading(true);
      setVisualizationError(null);

      try {
        const spec = await client.generateVisualization(userMsg, assistantReply);
        setVisualizationsById((prev) => ({ ...prev, [spec.id]: spec }));
        setActiveVizId(spec.id);
        if (attachMessageId) {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === attachMessageId ? { ...m, visualizationId: spec.id } : m
            )
          );
        }
      } catch (err) {
        const errMsg =
          err instanceof Error ? err.message : "Failed to generate visual explanation.";
        setVisualizationError(errMsg);
      } finally {
        setVisualizationLoading(false);
      }
    },
    [client]
  );

  // Initialize connection to independent Python backend, restore session, and bind WebSocket
  useEffect(() => {
    let mounted = true;
    let deviceHeartbeatTimer: number | null = null;
    let offlineRetryTimer: number | null = null;

    const syncFromBackend = async () => {
      await client.resolveRuntimeUrl();
      const t0 = performance.now();
      const health = await client.getHealth();
      if (!mounted) return;
      setLatencyMs(Math.max(1, Math.round(performance.now() - t0)));
      if (health.privacy_mode) {
        setPrivacyMode(health.privacy_mode as PrivacyMode);
      }
      await client.ensureToken();
      if (!mounted) return;
      setConnectionState("connected");

      let resolvedSessionForVoice: string | null = sessionIdRef.current;
      try {
        let resolvedSid: string | null = null;
        const existing = await client.listSessions(false);
        if (!mounted) return;
        if (existing.length > 0) {
          const detail = await client.resumeSession(existing[0].session_id);
          if (mounted) {
            hydrateSessionDetail(detail);
            resolvedSid = detail.session_id;
          }
        } else {
          const created = await client.createSession("Desktop Session");
          if (mounted) {
            setSessionId(created.session_id);
            setSessionTitle(created.title || "Desktop Session");
            resolvedSid = created.session_id;
          }
        }
        resolvedSessionForVoice = resolvedSid;
        try {
          const br = await client.getBrowserState(resolvedSid);
          if (mounted) {
            const nextBr = br.active ? br.browser_state : null;
            setBrowserState(nextBr);
            if (
              !nextBr ||
              (nextBr.status === "idle" &&
                !nextBr.browser_authorized &&
                (!nextBr.connection_state || nextBr.connection_state === "disconnected") &&
                !(nextBr.tabs && nextBr.tabs.length > 0))
            ) {
              setBrowserWorkspaceOpen(false);
            }
          }
        } catch {
          // Non-fatal if browser endpoint unavailable
        }
        if (mounted && resolvedSid) {
          wsRef.current?.sendSessionBind(resolvedSid);
        }
      } catch {
        // Session hydration failure does not block chat
      }

      try {
        const vStatus = await client.getVoiceStatus();
        if (mounted) {
          applyAuthoritativeVoiceStatus(vStatus);
          const effectivePrivacy =
            (health.privacy_mode as PrivacyMode | undefined) ?? privacyModeRef.current;
          // Auto-start mic once per desktop launch so offline wake-word detection works immediately
          if (
            autoStartMic &&
            !autoStartAttemptedRef.current &&
            effectivePrivacy !== "BLACKOUT" &&
            (!vStatus.active || vStatus.paused)
          ) {
            autoStartAttemptedRef.current = true;
            try {
              const started = await client.startVoice(resolvedSessionForVoice || undefined);
              if (mounted) {
                setMicExplicitlyOff(false);
                applyAuthoritativeVoiceStatus(started);
              }
            } catch {
              // Non-fatal: leave UI in accurate Standby state if mic unavailable or blocked
            }
          }
        }
      } catch {
        if (mounted) {
          setMicCapturing(false);
          setVoiceState("IDLE");
          setStatusMessage("Standby");
        }
      }
    };

    const scheduleOfflineRecovery = () => {
      if (!mounted || offlineRetryTimer !== null) return;
      offlineRetryTimer = window.setInterval(() => {
        void (async () => {
          try {
            await client.getHealth();
            if (offlineRetryTimer !== null) {
              window.clearInterval(offlineRetryTimer);
              offlineRetryTimer = null;
            }
            await syncFromBackend();
            wsRef.current?.connect();
          } catch {
            // Backend still offline
          }
        })();
      }, 4000);
    };

    async function init() {
      try {
        await syncFromBackend();
        if (!mounted) return;

        void client.sendHeartbeat().catch(() => {});
        deviceHeartbeatTimer = window.setInterval(() => {
          void client.sendHeartbeat().catch(() => {});
        }, 30000);

        if (!disableWebSocket) {
          const ws = new DesktopWsClient(client);
          wsRef.current = ws;
          ws.onConnectionChange((st) => {
            if (!mounted) return;
            setConnectionState(st);
            if (st === "offline" || st === "reconnecting") {
              setMicCapturing(false);
              setIsThinking(false);
              setActiveToolCalls(0);
              setAudioLevel(0);
              setStatusMessage(st === "offline" ? "Backend disconnected" : "Reconnecting…");
            } else if (st === "connected") {
              const activeSid = sessionIdRef.current;
              ws.sendSessionBind(activeSid);
              // Re-sync authoritative voice, privacy, and browser status after reconnect
              void client
                .getVoiceStatus()
                .then((vStatus) => {
                  if (mounted) applyAuthoritativeVoiceStatus(vStatus);
                })
                .catch(() => {});
              void client
                .getBrowserState(activeSid)
                .then((br) => {
                  if (mounted) {
                    const nextBr = br.active ? br.browser_state : null;
                    setBrowserState(nextBr);
                    if (
                      !nextBr ||
                      (nextBr.status === "idle" &&
                        !nextBr.browser_authorized &&
                        (!nextBr.connection_state || nextBr.connection_state === "disconnected") &&
                        !(nextBr.tabs && nextBr.tabs.length > 0))
                    ) {
                      setBrowserWorkspaceOpen(false);
                    }
                  }
                })
                .catch(() => {});
            }
          });
          ws.onEvent((evt) => {
            if (!mounted) return;
            if (evt.type === "privacy_mode") {
              setPrivacyMode(evt.mode);
              if (evt.mode === "BLACKOUT") {
                setMicCapturing(false);
                setCameraOpen(false);
                setCameraAnalyzing(false);
                setIsThinking(false);
                setActiveToolCalls(0);
                setPermissionPendingWs(false);
                setAudioLevel(0);
                setVoiceState("IDLE");
                setBrowserWorkspaceOpen(false);
                setBrowserState((prev) =>
                  prev ? { ...prev, last_screenshot_b64: null } : null
                );
                setStatusMessage("BLACKOUT active");
              }
            } else if (evt.type === "voice_state") {
              const evtSeq = typeof evt.seq === "number" ? evt.seq : 0;
              const evtVsid = evt.voice_session_id ?? null;
              if (evtVsid !== activeVoiceSessionIdRef.current) {
                activeVoiceSessionIdRef.current = evtVsid;
                lastSeqRef.current = evtSeq;
              } else if (evtSeq > 0 && evtSeq <= lastSeqRef.current) {
                // Ignore stale out-of-order WebSocket event
                return;
              } else if (evtSeq > 0) {
                lastSeqRef.current = evtSeq;
              }

              const capturing = Boolean(
                evt.details?.mic_capturing ?? (evt.details?.active && !evt.details?.paused)
              );
              setMicCapturing(capturing);
              if (typeof evt.details?.wake_word_enabled === "boolean") {
                setWakeWordEnabled(evt.details.wake_word_enabled);
              }
              if (typeof evt.details?.awake === "boolean") {
                setIsAwake(evt.details.awake);
              }
              if (!capturing) {
                setAudioLevel(0);
              }
              setVoiceState(evt.state);
              if (evt.state === "ERROR" || evt.state === "IDLE" || evt.state === "STOPPING") {
                setIsThinking(false);
              }
              if (evt.details?.message) {
                setStatusMessage(evt.details.message);
              }
            } else if (evt.type === "audio_level") {
              const evtVsid = evt.voice_session_id ?? null;
              const evtSeq = typeof evt.seq === "number" ? evt.seq : 0;
              if (
                evtVsid &&
                activeVoiceSessionIdRef.current &&
                evtVsid !== activeVoiceSessionIdRef.current
              ) {
                return;
              }
              if (evtSeq > 0 && evtSeq < lastSeqRef.current) {
                return;
              }
              setAudioLevel(evt.level);
            } else if (evt.type === "transcript_user") {
              setLiveTranscript("");
              const text = evt.text.trim();
              if (text) {
                setIsThinking(true);
                setMessages((prev) => [
                  ...prev,
                  {
                    id: makeMessageId(),
                    role: "user",
                    content: text,
                    timestamp: nowTimeLabel(),
                  },
                ]);
              }
            } else if (evt.type === "assistant_reply") {
              setIsThinking(false);
              const msgId = makeMessageId();
              setMessages((prev) => [
                ...prev,
                {
                  id: msgId,
                  role: "assistant",
                  content: evt.text,
                  timestamp: nowTimeLabel(),
                  toolsUsed: evt.tools_used,
                },
              ]);
              if (evt.visualization_intent?.requested && evt.user_text) {
                void triggerVisualizationGeneration(evt.user_text, evt.text, msgId);
              }
            } else if (evt.type === "tool_start" || evt.type === "tool_call") {
              const evtSid = evt.session_id;
              if (evtSid && sessionIdRef.current && evtSid !== sessionIdRef.current) {
                return;
              }
              if (evt.status === "completed" || evt.status === "failed") {
                setActiveToolCalls((count) => Math.max(0, count - 1));
              } else {
                setIsThinking(false);
                setActiveToolCalls((count) => count + 1);
              }
            } else if (evt.type === "tool_end") {
              const evtSid = evt.session_id;
              if (evtSid && sessionIdRef.current && evtSid !== sessionIdRef.current) {
                return;
              }
              setActiveToolCalls((count) => Math.max(0, count - 1));
            } else if (
              evt.type === "permission_request" ||
              evt.type === "approval_request"
            ) {
              const evtSid = evt.session_id;
              if (evtSid && sessionIdRef.current && evtSid !== sessionIdRef.current) {
                return;
              }
              setPermissionPendingWs(evt.pending !== false);
            } else if (evt.type === "camera_state") {
              if (evt.active && privacyModeRef.current !== "BLACKOUT") {
                setVisualizationOpen(false);
                setBrowserWorkspaceOpen(false);
                setCameraOpen(true);
              } else {
                setCameraOpen(false);
                setCameraAnalyzing(false);
                setCaptureRequestId(null);
              }
            } else if (evt.type === "camera_capture_request") {
              if (privacyModeRef.current !== "BLACKOUT" && evt.request_id) {
                setVisualizationOpen(false);
                setBrowserWorkspaceOpen(false);
                setCameraOpen(true);
                setCaptureRequestId(evt.request_id);
              }
            } else if (evt.type === "browser_state") {
              const evtSid = evt.session_id || evt.browser_state?.session_id;
              const curSid = sessionIdRef.current;
              if (evtSid && curSid && evtSid !== curSid) {
                return;
              }
              const nextBr = evt.browser_state || null;
              setBrowserState(nextBr);
              if (
                !nextBr ||
                (nextBr.status === "idle" &&
                  !nextBr.browser_authorized &&
                  (!nextBr.connection_state || nextBr.connection_state === "disconnected") &&
                  !(nextBr.tabs && nextBr.tabs.length > 0))
              ) {
                setBrowserWorkspaceOpen(false);
              }
            }
          });
          void ws.connect();
        }
      } catch {
        if (mounted) {
          setConnectionState("offline");
          setMicCapturing(false);
          setAudioLevel(0);
          setStatusMessage("Backend unreachable");
          scheduleOfflineRecovery();
        }
      }
    }

    void init();
    return () => {
      mounted = false;
      if (deviceHeartbeatTimer !== null) window.clearInterval(deviceHeartbeatTimer);
      if (offlineRetryTimer !== null) window.clearInterval(offlineRetryTimer);
      wsRef.current?.dispose();
      wsRef.current = null;
    };
  }, [
    applyAuthoritativeVoiceStatus,
    autoStartMic,
    client,
    disableWebSocket,
    hydrateSessionDetail,
    triggerVisualizationGeneration,
  ]);

  // Keep WebSocket session binding synchronized with the active desktop session
  useEffect(() => {
    wsRef.current?.sendSessionBind(sessionId);
  }, [sessionId]);

  // Voice session lease heartbeat while microphone capture is active
  useEffect(() => {
    if (!micCapturing || !backendConnected) return;
    const timer = window.setInterval(() => {
      const sentViaWs = wsRef.current?.sendVoiceHeartbeat() ?? false;
      if (!sentViaWs) {
        void client.heartbeatVoice().catch(() => {});
      }
    }, 4000);
    return () => window.clearInterval(timer);
  }, [backendConnected, client, micCapturing]);

  // Graceful frontend-close & BFCache lifecycle cleanup WITHOUT leaving stale sockets open
  useEffect(() => {
    const handlePageHide = () => {
      if (micCapturingRef.current) {
        client.stopVoiceKeepalive();
      }
      wsRef.current?.suspend();
    };
    const handleBeforeUnload = () => {
      if (micCapturingRef.current) {
        client.stopVoiceKeepalive();
      }
      wsRef.current?.dispose();
    };
    const handlePageShow = (evt: PageTransitionEvent) => {
      if (evt.persisted) {
        wsRef.current?.resume();
      }
    };
    const handleVisibilityOrOnline = () => {
      if (document.visibilityState === "visible" && navigator.onLine !== false) {
        wsRef.current?.resume();
      }
    };

    window.addEventListener("pagehide", handlePageHide);
    window.addEventListener("beforeunload", handleBeforeUnload);
    window.addEventListener("pageshow", handlePageShow);
    window.addEventListener("online", handleVisibilityOrOnline);
    document.addEventListener("visibilitychange", handleVisibilityOrOnline);

    let unlistenTauri: (() => void) | null = null;
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      void (async () => {
        try {
          const { getCurrentWindow } = await import("@tauri-apps/api/window");
          const win = getCurrentWindow();
          unlistenTauri = await win.onCloseRequested(async (event) => {
            if (micCapturingRef.current) {
              event.preventDefault();
              try {
                await Promise.race([
                  client.stopVoice(),
                  new Promise((resolve) => window.setTimeout(resolve, 1200)),
                ]);
              } catch {
                client.stopVoiceKeepalive();
              } finally {
                wsRef.current?.dispose();
                await win.destroy();
              }
            }
          });
        } catch {
          // Not running inside Tauri window
        }
      })();
    }

    return () => {
      window.removeEventListener("pagehide", handlePageHide);
      window.removeEventListener("beforeunload", handleBeforeUnload);
      window.removeEventListener("pageshow", handlePageShow);
      window.removeEventListener("online", handleVisibilityOrOnline);
      document.removeEventListener("visibilitychange", handleVisibilityOrOnline);
      unlistenTauri?.();
    };
  }, [client]);

  const sendTextMessage = useCallback(
    async (rawText: string, clearInput = false) => {
      const trimmed = rawText.trim();
      if (!trimmed || isStreaming || isBlackout || !backendConnected) return;

      const userMsg: ChatMessage = {
        id: makeMessageId(),
        role: "user",
        content: trimmed,
        timestamp: nowTimeLabel(),
      };
      const assistantMsgId = makeMessageId();
      const historySnapshot = messages
        .filter((m) => m.role === "user" || m.role === "assistant")
        .slice(-12)
        .map((m) => ({ role: m.role as "user" | "assistant", content: m.content }));

      if (clearInput) {
        setInputValue("");
      }
      setIsThinking(true);
      setIsStreaming(true);

    setMessages((prev) => [
      ...prev,
      userMsg,
      {
        id: assistantMsgId,
        role: "assistant",
        content: "",
        timestamp: nowTimeLabel(),
        streaming: true,
      },
    ]);

    const abortController = new AbortController();
    streamAbortRef.current = abortController;

    const turnStartedAt = performance.now();
    let finalReply = "";
    let effectiveSessionId = sessionId;
    try {
      const result = await client.chatStream(
        {
          message: trimmed,
          sessionId,
          history: historySnapshot,
          clientMessageId: userMsg.id,
          signal: abortController.signal,
        },
        (_chunk, fullText) => {
          setIsThinking(false);
          finalReply = fullText;
          setMessages((prev) =>
            prev.map((m) => (m.id === assistantMsgId ? { ...m, content: fullText } : m))
          );
        }
      );

      finalReply = result.fullText || finalReply;
      const elapsedMs = Math.max(1, Math.round(performance.now() - turnStartedAt));
      if (result.sessionId && !sessionId) {
        effectiveSessionId = result.sessionId;
        sessionIdRef.current = result.sessionId;
        setSessionId(result.sessionId);
      }
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantMsgId
            ? {
                ...m,
                content: finalReply || "Done.",
                streaming: false,
                agentSteps: [{ label: "Response completed", durationMs: elapsedMs, status: "done" }],
              }
            : m
        )
      );

      if (ttsEnabled && finalReply) {
        void client.speakVoice(finalReply).catch(() => {});
      }

      try {
        const intent = await client.detectVisualization(trimmed, finalReply);
        if (intent.requested) {
          void triggerVisualizationGeneration(trimmed, finalReply, assistantMsgId);
        }
      } catch {
        // Non-fatal if intent endpoint fails
      }
    } catch (err) {
      if (abortController.signal.aborted) {
        setMessages((prev) =>
          prev.map((m) => (m.id === assistantMsgId ? { ...m, streaming: false } : m))
        );
      } else {
        try {
          const resp = await client.chat({
            message: trimmed,
            sessionId,
            history: historySnapshot,
            clientMessageId: userMsg.id,
          });
          effectiveSessionId = resp.session_id;
          sessionIdRef.current = resp.session_id;
          setSessionId(resp.session_id);
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantMsgId
                ? {
                    ...m,
                    content: resp.reply,
                    toolsUsed: resp.tools_used,
                    streaming: false,
                  }
                : m
            )
          );
          if (ttsEnabled && resp.reply) {
            void client.speakVoice(resp.reply).catch(() => {});
          }
          if (resp.visualization_intent?.requested) {
            void triggerVisualizationGeneration(trimmed, resp.reply, assistantMsgId);
          }
        } catch (fallbackErr) {
          const errText =
            fallbackErr instanceof Error
              ? fallbackErr.message
              : err instanceof Error
                ? err.message
                : "Failed to reach Hey Luck backend.";
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantMsgId
                ? { ...m, content: `Error: ${errText}`, streaming: false }
                : m
            )
          );
        }
      }
    } finally {
      streamAbortRef.current = null;
      setIsThinking(false);
      setIsStreaming(false);
      void client
        .getBrowserState(effectiveSessionId || sessionIdRef.current)
        .then((br) => {
          const nextBr = br.active ? br.browser_state : null;
          setBrowserState(nextBr);
          if (
            !nextBr ||
            (nextBr.status === "idle" &&
              !nextBr.browser_authorized &&
              (!nextBr.connection_state || nextBr.connection_state === "disconnected") &&
              !(nextBr.tabs && nextBr.tabs.length > 0))
          ) {
            setBrowserWorkspaceOpen(false);
          }
        })
        .catch(() => {});
    }
  }, [
    backendConnected,
    client,
    isBlackout,
    isStreaming,
    messages,
    sessionId,
    triggerVisualizationGeneration,
    ttsEnabled,
  ]);

  const handleSend = useCallback(() => {
    void sendTextMessage(inputValue, true);
  }, [inputValue, sendTextMessage]);

  const handleApproveBrowserConfirmation = useCallback(() => {
    setPermissionPendingWs(false);
    void sendTextMessage("Yes, confirm and proceed", false);
  }, [sendTextMessage]);

  const handleCancelBrowserConfirmation = useCallback(() => {
    setPermissionPendingWs(false);
    void sendTextMessage("No, cancel", false);
  }, [sendTextMessage]);

  const handleCloseBrowserSession = useCallback(async () => {
    try {
      await client.closeBrowserSession(sessionIdRef.current);
      setBrowserState(null);
      setBrowserWorkspaceOpen(false);
    } catch {
      // Ignore close failure
    }
  }, [client]);

  const handleSwitchBrowserTab = useCallback(
    async (tabId: string) => {
      if (isBlackout || !backendConnected) return;
      setBrowserActionBusy(true);
      try {
        const res = await client.switchBrowserTab(tabId, sessionIdRef.current);
        if (res.browser_state) setBrowserState(res.browser_state);
      } catch {
        // Non-fatal
      } finally {
        setBrowserActionBusy(false);
      }
    },
    [backendConnected, client, isBlackout]
  );

  const handleCloseBrowserTab = useCallback(
    async (tabId: string) => {
      if (isBlackout || !backendConnected) return;
      setBrowserActionBusy(true);
      try {
        const res = await client.closeBrowserTab(tabId, sessionIdRef.current);
        setBrowserState(res.browser_state || null);
      } catch {
        // Non-fatal
      } finally {
        setBrowserActionBusy(false);
      }
    },
    [backendConnected, client, isBlackout]
  );

  const handleNavigateBrowser = useCallback(
    async (action: "back" | "refresh") => {
      if (isBlackout || !backendConnected) return;
      setBrowserActionBusy(true);
      try {
        const res = await client.navigateBrowser(action, sessionIdRef.current);
        if (res.browser_state) setBrowserState(res.browser_state);
      } catch {
        // Non-fatal
      } finally {
        setBrowserActionBusy(false);
      }
    },
    [backendConnected, client, isBlackout]
  );

  const handleSelectBrowserResult = useCallback(
    async (reference: string) => {
      if (isBlackout || !backendConnected) return;
      setBrowserActionBusy(true);
      try {
        const res = await client.selectBrowserResult(reference, sessionIdRef.current);
        if (res.browser_state) setBrowserState(res.browser_state);
      } catch {
        // Non-fatal
      } finally {
        setBrowserActionBusy(false);
      }
    },
    [backendConnected, client, isBlackout]
  );

  const handleDetectEdge = useCallback(async () => {
    if (isBlackout || !backendConnected || typeof client.getEdgeStatus !== "function") return;
    setBrowserActionBusy(true);
    try {
      const status = await client.getEdgeStatus();
      setEdgeStatus(status);
    } catch {
      // Non-fatal
    } finally {
      setBrowserActionBusy(false);
    }
  }, [backendConnected, client, isBlackout]);

  const handleConnectEdge = useCallback(
    async (mode?: BrowserConnectionMode, tabId?: string) => {
      if (isBlackout || !backendConnected || typeof client.connectBrowser !== "function") return;
      const targetMode: BrowserConnectionMode = mode || "managed_profile";
      setBrowserActionBusy(true);
      try {
        const res = await client.connectBrowser({
          mode: targetMode,
          authorized: true,
          tabId: tabId || undefined,
          sessionId: sessionIdRef.current,
        });
        if (res.browser_state) setBrowserState(res.browser_state);
        if (!res.connected && typeof client.getEdgeStatus === "function") {
          try {
            const det = await client.getEdgeStatus();
            setEdgeStatus(det);
          } catch {
            // Non-fatal
          }
        }
      } catch {
        // Non-fatal
      } finally {
        setBrowserActionBusy(false);
      }
    },
    [backendConnected, client, edgeStatus?.extension_connected, isBlackout]
  );

  const handleSelectControlledTab = useCallback(
    async (tabId: string) => {
      if (isBlackout || !backendConnected || typeof client.selectBrowserTab !== "function") return;
      setBrowserActionBusy(true);
      try {
        const res = await client.selectBrowserTab(tabId, sessionIdRef.current);
        if (res.browser_state) setBrowserState(res.browser_state);
      } catch {
        // Non-fatal
      } finally {
        setBrowserActionBusy(false);
      }
    },
    [backendConnected, client, isBlackout]
  );

  const handleStartBrowserControl = useCallback(async () => {
    if (isBlackout || !backendConnected || typeof client.startBrowserControl !== "function") return;
    setBrowserActionBusy(true);
    try {
      const res = await client.startBrowserControl(sessionIdRef.current);
      if (res.browser_state) setBrowserState(res.browser_state);
    } catch {
      // Non-fatal
    } finally {
      setBrowserActionBusy(false);
    }
  }, [backendConnected, client, isBlackout]);

  const handleDisconnectBrowser = useCallback(async () => {
    if (!backendConnected || typeof client.disconnectBrowser !== "function") return;
    setBrowserActionBusy(true);
    try {
      const res = await client.disconnectBrowser(sessionIdRef.current);
      if (res.browser_state) setBrowserState(res.browser_state);
    } catch {
      // Non-fatal
    } finally {
      setBrowserActionBusy(false);
    }
  }, [backendConnected, client]);

  const handleStopBrowserControl = useCallback(async () => {
    if (!backendConnected || typeof client.stopBrowserControl !== "function") return;
    setBrowserActionBusy(true);
    try {
      const res = await client.stopBrowserControl(sessionIdRef.current);
      if (res.browser_state) setBrowserState(res.browser_state);
    } catch {
      // Non-fatal
    } finally {
      setBrowserActionBusy(false);
    }
  }, [backendConnected, client]);

  const handlePauseBrowser = useCallback(async () => {
    if (!backendConnected || typeof client.pauseBrowserSession !== "function") return;
    setBrowserActionBusy(true);
    try {
      const res = await client.pauseBrowserSession(sessionIdRef.current);
      if (res.browser_state) setBrowserState(res.browser_state);
    } catch {
      // Non-fatal
    } finally {
      setBrowserActionBusy(false);
    }
  }, [backendConnected, client]);

  const handleResumeBrowser = useCallback(async () => {
    if (isBlackout || !backendConnected || typeof client.resumeBrowserSession !== "function") return;
    setBrowserActionBusy(true);
    try {
      const res = await client.resumeBrowserSession(sessionIdRef.current);
      if (res.browser_state) setBrowserState(res.browser_state);
    } catch {
      // Non-fatal
    } finally {
      setBrowserActionBusy(false);
    }
  }, [backendConnected, client, isBlackout]);

  const handleStopStream = useCallback(() => {
    streamAbortRef.current?.abort();
  }, []);

  const handleToggleCamera = useCallback(() => {
    if (isBlackout || !backendConnected) return;
    setCameraOpen((open) => {
      const next = !open;
      if (next) {
        setVisualizationOpen(false);
        setBrowserWorkspaceOpen(false);
      }
      return next;
    });
  }, [backendConnected, isBlackout]);

  const handleCaptureCameraFrame = useCallback(
    async (frameDataUrl: string, prompt?: string) => {
      if (isBlackout || !backendConnected || cameraAnalyzing) return;
      const userPrompt = (prompt || "What do you see?").trim();
      const userMsgId = makeMessageId();
      setMessages((prev) => [
        ...prev,
        {
          id: userMsgId,
          role: "user",
          content: userPrompt,
          timestamp: nowTimeLabel(),
          imageDataUrl: frameDataUrl,
        },
      ]);

      setCameraAnalyzing(true);
      setIsThinking(true);
      const t0 = performance.now();
      try {
        if (typeof client.analyzeCameraFrame !== "function") {
          setMessages((prev) => [
            ...prev,
            {
              id: makeMessageId(),
              role: "system",
              content: "Vision backend client is unavailable in this session.",
              timestamp: nowTimeLabel(),
            },
          ]);
          return;
        }
        const res = await client.analyzeCameraFrame(frameDataUrl, userPrompt);
        const elapsedMs = Math.max(1, Math.round(performance.now() - t0));
        if (res.status === "blackout") {
          setCameraOpen(false);
          setMessages((prev) => [
            ...prev,
            {
              id: makeMessageId(),
              role: "system",
              content: res.description || "Camera analysis disabled in BLACKOUT mode.",
              timestamp: nowTimeLabel(),
            },
          ]);
          return;
        }
        const replyText = res.description || "Frame captured.";
        const steps: AgentStepItem[] = [
          { label: "Vision analysis completed", durationMs: elapsedMs, status: "done" },
        ];
        if (res.ocr_text) {
          steps.push({ label: `OCR text extracted (${res.ocr_text.slice(0, 48)})`, status: "done" });
        }
        setMessages((prev) => [
          ...prev,
          {
            id: makeMessageId(),
            role: "assistant",
            content: replyText,
            timestamp: nowTimeLabel(),
            toolsUsed: ["analyze_camera_frame"],
            agentSteps: steps,
          },
        ]);
        if (ttsEnabled && replyText) {
          void client.speakVoice(replyText).catch(() => {});
        }
      } catch (err) {
        const msg =
          err instanceof Error ? err.message : "Failed to analyze captured camera frame.";
        setMessages((prev) => [
          ...prev,
          {
            id: makeMessageId(),
            role: "system",
            content: `Vision error: ${msg}`,
            timestamp: nowTimeLabel(),
          },
        ]);
      } finally {
        setCameraAnalyzing(false);
        setIsThinking(false);
      }
    },
    [backendConnected, cameraAnalyzing, client, isBlackout, ttsEnabled]
  );

  const handleToggleMic = useCallback(async () => {
    if (isBlackout || !backendConnected) return;
    try {
      if (micCapturing) {
        const res = await client.stopVoice();
        setMicExplicitlyOff(true);
        applyAuthoritativeVoiceStatus(res);
      } else {
        setMicExplicitlyOff(false);
        const res = await client.startVoice(sessionId);
        applyAuthoritativeVoiceStatus(res);
        if (res.last_error) {
          setMessages((prev) => [
            ...prev,
            {
              id: makeMessageId(),
              role: "system",
              content: `Voice microphone notice: ${res.last_error}`,
              timestamp: nowTimeLabel(),
            },
          ]);
        }
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Voice control failed.";
      setMicCapturing(false);
      setAudioLevel(0);
      setMessages((prev) => [
        ...prev,
        {
          id: makeMessageId(),
          role: "system",
          content: msg,
          timestamp: nowTimeLabel(),
        },
      ]);
    }
  }, [applyAuthoritativeVoiceStatus, backendConnected, client, isBlackout, micCapturing, sessionId]);

  const handleInterruptTts = useCallback(async () => {
    try {
      const res = await client.interruptVoice();
      applyAuthoritativeVoiceStatus(res);
    } catch {
      // Ignore
    }
  }, [applyAuthoritativeVoiceStatus, client]);

  const handleToggleWakeWord = useCallback(async () => {
    if (isBlackout || !backendConnected || typeof client.setWakeWordEnabled !== "function") {
      return;
    }
    try {
      const res = await client.setWakeWordEnabled(!wakeWordEnabled);
      applyAuthoritativeVoiceStatus(res);
    } catch (err) {
      const msg =
        err instanceof Error
          ? err.message
          : "Wake word toggle failed. Restart the Python backend to enable /api/v1/voice/wake-word.";
      setMessages((prev) => [
        ...prev,
        {
          id: makeMessageId(),
          role: "system",
          content: `Wake word notice: ${msg}`,
          timestamp: nowTimeLabel(),
        },
      ]);
    }
  }, [applyAuthoritativeVoiceStatus, backendConnected, client, isBlackout, wakeWordEnabled]);

  const handleSystemCheck = useCallback(async () => {
    if (systemCheckBusy) return;
    setSystemCheckBusy(true);
    try {
      const t0 = performance.now();
      const health = await client.getHealth();
      const rttMs = Math.max(1, Math.round(performance.now() - t0));
      setLatencyMs(rttMs);
      let sttLabel = "Unavailable";
      let wakeLabel = wakeWordEnabled ? "On" : "Off";
      try {
        const vs = await client.getVoiceStatus();
        applyAuthoritativeVoiceStatus(vs);
        sttLabel = vs.mic_capturing ? "Active (Mic On)" : "Ready (Mic Off)";
        if (typeof vs.wake_word_enabled === "boolean") {
          wakeLabel = vs.wake_word_enabled ? (vs.awake ? "On (Awake)" : "On (Standby)") : "Off";
        }
      } catch {
        // Voice endpoint optional
      }
      setMessages((prev) => [
        ...prev,
        {
          id: makeMessageId(),
          role: "assistant",
          content: `System check complete — backend status **${health.status || "ok"}**, privacy mode **${health.privacy_mode || privacyMode}**.`,
          timestamp: nowTimeLabel(),
          agentSteps: [
            { label: "Backend HTTP / Health RTT", durationMs: rttMs, status: "done" },
            { label: `Voice / STT: ${sttLabel}`, status: "done" },
            { label: `Wake word "Hey Luck": ${wakeLabel}`, status: "done" },
          ],
        },
      ]);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Backend unreachable.";
      setMessages((prev) => [
        ...prev,
        {
          id: makeMessageId(),
          role: "system",
          content: `System check failed: ${msg}`,
          timestamp: nowTimeLabel(),
        },
      ]);
    } finally {
      setSystemCheckBusy(false);
    }
  }, [applyAuthoritativeVoiceStatus, client, privacyMode, systemCheckBusy, wakeWordEnabled]);

  const focusComposerWithPrefix = useCallback((prefix: string) => {
    setIsMinimized(false);
    setInputValue((prev) => (prev.trim() ? prev : prefix));
    window.setTimeout(() => {
      composerRef.current?.focus();
    }, 0);
  }, []);

  // Global Ctrl+K / Cmd+K shortcut for Quick Command Bar
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCommandPaletteOpen((open) => !open);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const handleOrbClick = useCallback(() => {
    if (!backendConnected) return;
    if (isSpeaking) {
      void handleInterruptTts();
      return;
    }
    if (browserState?.control_active) {
      void handlePauseBrowser();
      return;
    }
    if (browserState?.status === "paused" && !isBlackout) {
      void handleResumeBrowser();
      return;
    }
    if (isStreaming) {
      handleStopStream();
      return;
    }
    void handleToggleMic();
  }, [
    backendConnected,
    browserState?.control_active,
    browserState?.status,
    handleInterruptTts,
    handlePauseBrowser,
    handleResumeBrowser,
    handleStopStream,
    handleToggleMic,
    isBlackout,
    isSpeaking,
    isStreaming,
  ]);

  const refreshSessions = useCallback(async () => {
    setSessionsLoading(true);
    try {
      const [active, archived] = await Promise.all([
        client.listSessions(false),
        client.listArchivedSessions(),
      ]);
      setActiveSessions(active);
      setArchivedSessions(archived);
    } catch {
      // Ignore
    } finally {
      setSessionsLoading(false);
    }
  }, [client]);

  const refreshDevices = useCallback(async () => {
    setDevicesLoading(true);
    try {
      const list = await client.listDevices();
      setDevices(list);
    } catch {
      // Ignore
    } finally {
      setDevicesLoading(false);
    }
  }, [client]);

  const handleNewSession = useCallback(async () => {
    try {
      const prevSid = sessionIdRef.current;
      const created = await client.createSession("Desktop Session", {
        previousSessionId: prevSid,
        resetBrowserState: true,
      });
      sessionIdRef.current = created.session_id;
      setSessionId(created.session_id);
      setSessionTitle(created.title || "Desktop Session");
      setMessages([]);
      setIsThinking(false);
      setActiveToolCalls(0);
      setPermissionPendingWs(false);
      setBrowserState(null);
      setBrowserWorkspaceOpen(false);
    } catch {
      // Ignore
    }
  }, [client]);

  const handleSelectSession = useCallback(
    async (sid: string, isArchived: boolean) => {
      try {
        const detail = isArchived
          ? await client.getSession(sid)
          : await client.resumeSession(sid);
        sessionIdRef.current = detail.session_id;
        hydrateSessionDetail(detail);
        setBrowserWorkspaceOpen(false);
        try {
          const br = await client.getBrowserState(detail.session_id);
          setBrowserState(br.active ? br.browser_state : null);
        } catch {
          setBrowserState(null);
        }
      } catch {
        // Ignore
      }
    },
    [client, hydrateSessionDetail]
  );

  const handleCyclePrivacy = useCallback(async () => {
    const order: PrivacyMode[] = ["NORMAL", "PRIVATE", "BLACKOUT"];
    const next = order[(order.indexOf(privacyMode) + 1) % order.length];
    try {
      const res = await client.setPrivacyMode(next);
      setPrivacyMode(res.privacy_mode);
      if (res.privacy_mode === "BLACKOUT") {
        setMicCapturing(false);
        setCameraOpen(false);
        setCameraAnalyzing(false);
        setIsThinking(false);
        setActiveToolCalls(0);
        setPermissionPendingWs(false);
        setAudioLevel(0);
        setVoiceState("IDLE");
        setStatusMessage("BLACKOUT active");
      }
    } catch {
      // Ignore
    }
  }, [client, privacyMode]);

  const connectionBadge =
    connectionState === "connected"
      ? { label: "Connected", variant: "emerald" as const }
      : connectionState === "offline"
        ? { label: "Disconnected", variant: "destructive" as const }
        : { label: "Connecting", variant: "amber" as const };

  const activeDockTab = devicesOpen
    ? "devices"
    : visualizationOpen
      ? "workspace"
      : browserWorkspaceOpen
        ? "browser"
        : "deck";

  const isTauriRuntime =
    typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

  const handleMinimizeToBar = useCallback(async () => {
    setIsMinimized(true);
    if (!isTauriRuntime) return;
    try {
      const { getCurrentWindow, LogicalSize, LogicalPosition } = await import(
        "@tauri-apps/api/window"
      );
      const appWindow = getCurrentWindow();
      await appWindow.unmaximize();
      await appWindow.setMinSize(new LogicalSize(320, 60));
      await appWindow.setDecorations(false);
      await appWindow.setAlwaysOnTop(true);
      await appWindow.setResizable(false);
      await appWindow.setSize(new LogicalSize(420, 76));

      const x = Math.round((window.screen.availWidth - 420) / 2);
      const y = Math.round(window.screen.availHeight - 100);
      await appWindow.setPosition(new LogicalPosition(x, y));
    } catch {
      // Non-fatal outside full Tauri desktop window capabilities
    }
  }, [isTauriRuntime]);

  const handleExpandDashboard = useCallback(async () => {
    setIsMinimized(false);
    if (!isTauriRuntime) return;
    try {
      const { getCurrentWindow, LogicalSize } = await import(
        "@tauri-apps/api/window"
      );
      const appWindow = getCurrentWindow();
      await appWindow.setAlwaysOnTop(false);
      await appWindow.setDecorations(true);
      await appWindow.setResizable(true);
      await appWindow.setMinSize(new LogicalSize(1024, 640));
      await appWindow.setSize(new LogicalSize(1280, 800));
      await appWindow.center();
    } catch {
      // Non-fatal outside full Tauri desktop window capabilities
    }
  }, [isTauriRuntime]);

  const commandActions = [
    {
      label: "Visualize a Concept or Image",
      hint: "Prompt",
      onRun: () => {
        setCommandPaletteOpen(false);
        if (inputValue.trim()) {
          void sendTextMessage(`Create a visual diagram of ${inputValue.trim()}`, true);
        } else {
          focusComposerWithPrefix("Explain visually: ");
        }
      },
    },
    {
      label: "Web Search & Summary",
      hint: "Research",
      onRun: () => {
        setCommandPaletteOpen(false);
        focusComposerWithPrefix("Search the web for ");
      },
    },
    {
      label: "Run System Check",
      hint: "Telemetry",
      onRun: () => {
        setCommandPaletteOpen(false);
        void handleSystemCheck();
      },
    },
    {
      label: micCapturing ? "Turn Microphone Off" : "Turn Microphone On",
      hint: "Voice",
      onRun: () => {
        setCommandPaletteOpen(false);
        void handleToggleMic();
      },
    },
    {
      label: wakeWordEnabled ? 'Disable "Hey Luck" Wake Word' : 'Enable "Hey Luck" Wake Word',
      hint: "Wake Word",
      onRun: () => {
        setCommandPaletteOpen(false);
        void handleToggleWakeWord();
      },
    },
    {
      label: "Open Browser Workspace",
      hint: "Nav",
      onRun: () => {
        setCommandPaletteOpen(false);
        setVisualizationOpen(false);
        setBrowserWorkspaceOpen(true);
        void handleDetectEdge();
      },
    },
    {
      label: "Open Devices",
      hint: "Nav",
      onRun: () => {
        setCommandPaletteOpen(false);
        setDevicesOpen(true);
        void refreshDevices();
      },
    },
    {
      label: "Minimize to Floating Audio Bar",
      hint: "View",
      onRun: () => {
        setCommandPaletteOpen(false);
        void handleMinimizeToBar();
      },
    },
    {
      label: "New Conversation",
      hint: "Session",
      onRun: () => {
        setCommandPaletteOpen(false);
        void handleNewSession();
      },
    },
  ];

  return (
    <TooltipProvider>
      <div
        className={
          isMinimized
            ? "flex h-screen w-screen items-center justify-center overflow-hidden bg-transparent text-[#f0f9ff]"
            : "bento-canvas relative flex min-h-screen h-screen w-screen flex-col overflow-hidden text-[#f0f9ff]"
        }
      >
        {/* Faint Luminous Dot Grid (dashboard only; hidden when minimized so desktop shows through) */}
        {!isMinimized && (
          <div
            aria-hidden="true"
            className="bento-dot-grid pointer-events-none fixed inset-0 opacity-[0.035]"
          />
        )}

        {isMinimized ? (
          <FloatingAudioBar
            orbState={orbState}
            audioLevel={audioLevel}
            micCapturing={micCapturing}
            wakeWordEnabled={wakeWordEnabled}
            isAwake={isAwake}
            backendConnected={backendConnected}
            isBlackout={isBlackout}
            standaloneWindow={isTauriRuntime}
            onToggleMic={() => void handleToggleMic()}
            onExpand={() => void handleExpandDashboard()}
          />
        ) : (
          <div className="relative z-10 flex h-full min-h-0 flex-1 flex-col gap-3 p-3 sm:gap-4 sm:p-4">
            {/* Floating Top Command Strip */}
            <header
              data-tauri-drag-region
              className="glass-panel relative z-20 flex shrink-0 items-center justify-between gap-3 rounded-2xl px-3.5 py-2 sm:px-4"
            >
              <div className="flex items-center gap-2.5">
                <div className="flex h-8 w-8 items-center justify-center rounded-xl border border-white/[0.14] bg-white/[0.08]">
                  <Sparkles className="h-4 w-4 text-sky-200" />
                </div>
                <span className="whitespace-nowrap text-sm font-semibold tracking-tight text-slate-50">
                  Hey Luck
                </span>
                <Badge
                  data-testid="connection-badge"
                  variant={connectionBadge.variant}
                  className={
                    connectionState === "connected"
                      ? "border-emerald-400/25 bg-emerald-500/15 text-emerald-300"
                      : undefined
                  }
                >
                  {connectionBadge.label}
                </Badge>
              </div>

              {/* Quick Command Bar Pill (Ctrl+K) */}
              <button
                type="button"
                onClick={() => setCommandPaletteOpen(true)}
                data-testid="quick-command-trigger"
                className="hidden h-8 min-w-[200px] items-center justify-between gap-3 rounded-xl border border-white/[0.12] bg-white/[0.05] px-3 text-xs text-slate-300 backdrop-blur-md transition-all hover:border-sky-300/35 hover:bg-white/[0.09] hover:text-white md:flex"
              >
                <span className="flex items-center gap-2">
                  <Search className="h-3.5 w-3.5 text-slate-400" />
                  <span>Quick command…</span>
                </span>
                <kbd className="inline-flex items-center gap-0.5 rounded-md border border-white/[0.14] bg-white/[0.06] px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                  <Command className="h-2.5 w-2.5" />K
                </kbd>
              </button>

              {/* Right Telemetry & Actions */}
              <div className="flex items-center gap-1.5 sm:gap-2">
                <span
                  data-testid="latency-pill"
                  title="Measured backend health round-trip latency"
                  className="hidden items-center gap-1.5 whitespace-nowrap rounded-full border border-white/[0.12] bg-white/[0.05] px-2.5 py-1 font-mono text-[11px] text-slate-200 sm:inline-flex"
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      backendConnected ? "bg-emerald-400" : "bg-rose-400"
                    }`}
                  />
                  {latencyMs !== null ? `${latencyMs}ms` : "—"}
                </span>

                <span className="hidden whitespace-nowrap rounded-full border border-white/[0.12] bg-white/[0.05] px-2.5 py-1 text-[11px] font-medium text-slate-300 xl:inline-flex">
                  {isTauriRuntime ? "Tauri Core" : "Desktop Core"}
                </span>

                <Button
                  variant="ghost"
                  size="sm"
                  disabled={!backendConnected}
                  onClick={() => void handleCyclePrivacy()}
                  title="Cycle privacy mode (NORMAL -> PRIVATE -> BLACKOUT)"
                  className="h-8 gap-1 rounded-xl border border-white/[0.1] bg-white/[0.04] px-2 text-xs text-slate-200 hover:border-sky-300/35 hover:bg-white/[0.09]"
                >
                  {privacyMode === "BLACKOUT" ? (
                    <ShieldAlert className="h-3.5 w-3.5 text-rose-300" />
                  ) : privacyMode === "PRIVATE" ? (
                    <Shield className="h-3.5 w-3.5 text-amber-300" />
                  ) : (
                    <ShieldCheck className="h-3.5 w-3.5 text-emerald-300" />
                  )}
                  <span className="hidden sm:inline">{privacyMode}</span>
                </Button>

                <Button
                  variant="ghost"
                  size="icon-sm"
                  data-testid="minimize-dashboard-btn"
                  aria-label="Minimize to Floating Audio Bar"
                  title="Minimize to Floating Audio Bar"
                  onClick={() => void handleMinimizeToBar()}
                  className="border border-white/[0.1] bg-white/[0.04] text-slate-200 hover:border-sky-300/35 hover:bg-white/[0.09]"
                >
                  <Minimize2 className="h-3.5 w-3.5" />
                </Button>

                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Settings"
                  title="Settings"
                  onClick={() => setSettingsOpen(true)}
                  className="border border-white/[0.1] bg-white/[0.04] text-slate-200 hover:border-sky-300/35 hover:bg-white/[0.09]"
                >
                  <Settings className="h-3.5 w-3.5" />
                </Button>
              </div>
            </header>

            {/* Asymmetric Main Bento Workspace Grid */}
            <main className="grid min-h-0 flex-1 grid-cols-1 gap-4 lg:grid-cols-12">
              {/* Left Area: Hero Stage + Bottom Bento Strip */}
              <div className="flex min-h-0 min-w-0 flex-col gap-4 lg:col-span-7 xl:col-span-8">
                <div className="min-h-0 flex-1">
                  <LeftStage
                    orbState={orbState}
                    authoritativeState={authoritativeState}
                    micCapturing={micCapturing}
                    wakeWordEnabled={wakeWordEnabled}
                    isAwake={isAwake}
                    backendConnected={backendConnected}
                    isBlackout={isBlackout}
                    statusMessage={statusMessage}
                    audioLevel={audioLevel}
                    onOrbClick={handleOrbClick}
                    onToggleMic={() => void handleToggleMic()}
                    onToggleWakeWord={() => void handleToggleWakeWord()}
                    orbDisabled={!backendConnected || (isBlackout && !browserState?.control_active)}
                    cameraOpen={cameraOpen}
                    cameraAnalyzing={cameraAnalyzing}
                    onToggleCamera={handleToggleCamera}
                    onCloseCamera={() => {
                      setCameraOpen(false);
                      setCameraAnalyzing(false);
                      setCaptureRequestId(null);
                      void client.releaseBackendCamera?.();
                    }}
                    onCaptureCameraFrame={(frame, prompt) => void handleCaptureCameraFrame(frame, prompt)}
                    onRequestCameraRelease={() => client.releaseBackendCamera()}
                    captureRequestId={captureRequestId}
                    onFulfillCaptureRequest={(reqId, frameDataUrl) => {
                      setCaptureRequestId((curr) => (curr === reqId ? null : curr));
                      void client.submitLiveCameraFrame?.(reqId, frameDataUrl);
                    }}
                    visualizationOpen={visualizationOpen}
                    visualizationSpec={activeVisualization}
                    visualizationLoading={visualizationLoading}
                    visualizationError={visualizationError}
                    onCloseVisualization={() => {
                      setVisualizationOpen(false);
                      setActiveVizId(null);
                      setVisualizationError(null);
                    }}
                    onMinimizeVisualization={() => {
                      setVisualizationOpen(false);
                    }}
                    onRestoreVisualization={() => {
                      if (activeVizId) setVisualizationOpen(true);
                    }}
                    onRetryVisualization={() => {
                      const last = lastVizRequestRef.current;
                      if (last) {
                        void triggerVisualizationGeneration(last.message, last.reply, last.msgId);
                      }
                    }}
                    browserState={browserState}
                    edgeStatus={edgeStatus}
                    browserWorkspaceOpen={browserWorkspaceOpen}
                    browserActionBusy={browserActionBusy}
                    onExpandBrowserWorkspace={() => {
                      setVisualizationOpen(false);
                      setBrowserWorkspaceOpen(true);
                    }}
                    onMinimizeBrowserWorkspace={() => {
                      setBrowserWorkspaceOpen(false);
                    }}
                    onSwitchBrowserTab={(tid) => void handleSwitchBrowserTab(tid)}
                    onCloseBrowserTab={(tid) => void handleCloseBrowserTab(tid)}
                    onNavigateBrowser={(act) => void handleNavigateBrowser(act)}
                    onSelectBrowserResult={(ref) => void handleSelectBrowserResult(ref)}
                    onDetectEdge={() => void handleDetectEdge()}
                    onConnectEdge={(mode, tabId) => void handleConnectEdge(mode, tabId)}
                    onDisconnectBrowser={() => void handleDisconnectBrowser()}
                    onStartBrowserControl={() => void handleStartBrowserControl()}
                    onStopBrowserControl={() => void handleStopBrowserControl()}
                    onSelectControlledTab={(tid) => void handleSelectControlledTab(tid)}
                    onPauseBrowser={() => void handlePauseBrowser()}
                    onResumeBrowser={() => void handleResumeBrowser()}
                    onApproveBrowserConfirmation={handleApproveBrowserConfirmation}
                    onCancelBrowserConfirmation={handleCancelBrowserConfirmation}
                    onCloseBrowserSession={() => void handleCloseBrowserSession()}
                  />
                </div>

                {/* Bottom Bento Action Strip */}
                <div className="grid shrink-0 grid-cols-1 gap-3 sm:grid-cols-3 sm:gap-4">
                  <button
                    type="button"
                    disabled={!backendConnected || isBlackout}
                    onClick={() => {
                      if (activeVizId) {
                        setBrowserWorkspaceOpen(false);
                        setVisualizationOpen(true);
                      } else if (inputValue.trim()) {
                        void sendTextMessage(
                          `Create a visual explanation of ${inputValue.trim()}`,
                          true
                        );
                      } else {
                        focusComposerWithPrefix("Create a visual diagram of ");
                      }
                    }}
                    className="glass-panel group flex flex-col items-start gap-1.5 rounded-2xl p-3.5 text-left transition-all duration-200 hover:border-[rgba(125,211,252,0.24)] hover:bg-[rgba(15,41,58,0.58)] focus-visible:border-[rgba(125,211,252,0.32)] focus-visible:outline-none disabled:pointer-events-none disabled:opacity-45"
                  >
                    <div className="flex w-full items-center justify-between">
                      <span className="flex h-7 w-7 items-center justify-center rounded-lg border border-[rgba(125,211,252,0.24)] bg-[rgba(14,165,233,0.12)] text-sky-300">
                        <Sparkles className="h-3.5 w-3.5" />
                      </span>
                      <span className="text-[10px] font-medium uppercase tracking-wider text-slate-400 group-hover:text-sky-200">
                        Stage
                      </span>
                    </div>
                    <span className="text-xs font-semibold text-[#f0f9ff]">Visualize</span>
                    <span className="text-[11px] leading-snug text-slate-400">
                      Live diagram, chart, or image
                    </span>
                  </button>

                  <button
                    type="button"
                    disabled={!backendConnected || isBlackout}
                    onClick={() => focusComposerWithPrefix("Search the web for ")}
                    className="glass-panel group flex flex-col items-start gap-1.5 rounded-2xl p-3.5 text-left transition-all duration-200 hover:border-[rgba(125,211,252,0.24)] hover:bg-[rgba(15,41,58,0.58)] focus-visible:border-[rgba(125,211,252,0.32)] focus-visible:outline-none disabled:pointer-events-none disabled:opacity-45"
                  >
                    <div className="flex w-full items-center justify-between">
                      <span className="flex h-7 w-7 items-center justify-center rounded-lg border border-[rgba(125,211,252,0.2)] bg-[rgba(15,41,58,0.55)] text-sky-200">
                        <Globe className="h-3.5 w-3.5" />
                      </span>
                      <span className="text-[10px] font-medium uppercase tracking-wider text-slate-400 group-hover:text-sky-200">
                        Research
                      </span>
                    </div>
                    <span className="text-xs font-semibold text-[#f0f9ff]">Web Search</span>
                    <span className="text-[11px] leading-snug text-slate-400">
                      Live research summary
                    </span>
                  </button>

                  <button
                    type="button"
                    disabled={systemCheckBusy}
                    onClick={() => void handleSystemCheck()}
                    data-testid="system-check-card"
                    className="glass-panel group flex flex-col items-start gap-1.5 rounded-2xl p-3.5 text-left transition-all duration-200 hover:border-[rgba(125,211,252,0.24)] hover:bg-[rgba(15,41,58,0.58)] focus-visible:border-[rgba(125,211,252,0.32)] focus-visible:outline-none disabled:pointer-events-none disabled:opacity-45"
                  >
                    <div className="flex w-full items-center justify-between">
                      <span className="flex h-7 w-7 items-center justify-center rounded-lg border border-emerald-300/25 bg-emerald-400/10 text-emerald-200">
                        <Activity className="h-3.5 w-3.5" />
                      </span>
                      <span className="font-mono text-[10px] text-slate-400 group-hover:text-emerald-200">
                        {systemCheckBusy ? "Checking…" : latencyMs !== null ? `${latencyMs}ms` : "Probe"}
                      </span>
                    </div>
                    <span className="text-xs font-semibold text-[#f0f9ff]">System Check</span>
                    <span className="text-[11px] leading-snug text-slate-400">
                      Health, STT &amp; wake-word RTT
                    </span>
                  </button>
                </div>
              </div>

              {/* Right Area: Glassy Session Chat Panel */}
              <div className="min-h-0 min-w-0 lg:col-span-5 xl:col-span-4">
                <ConversationPanel
                  messages={messages}
                  inputValue={inputValue}
                  onInputChange={setInputValue}
                  onSend={() => void handleSend()}
                  onStopStream={handleStopStream}
                  isStreaming={isStreaming}
                  micActive={micCapturing}
                  onToggleMic={() => void handleToggleMic()}
                  ttsEnabled={ttsEnabled}
                  onToggleTts={() => setTtsEnabled((v) => !v)}
                  onInterruptTts={() => void handleInterruptTts()}
                  authoritativeState={authoritativeState}
                  backendConnected={backendConnected}
                  liveTranscript={liveTranscript}
                  sessionTitle={sessionTitle}
                  onNewSession={() => void handleNewSession()}
                  onOpenSessions={() => {
                    setSessionsOpen(true);
                    void refreshSessions();
                  }}
                  visualizationsById={visualizationsById}
                  onOpenVisualization={(vizId) => {
                    setActiveVizId(vizId);
                    setVisualizationOpen(true);
                    setVisualizationError(null);
                  }}
                  isBlackout={isBlackout}
                  cameraOpen={cameraOpen}
                  onToggleCamera={handleToggleCamera}
                  composerRef={composerRef}
                />
              </div>
            </main>

            {/* Floating Bottom Glass Dock */}
            <nav
              aria-label="Workspace Navigation"
              className="glass-panel mx-auto flex shrink-0 items-center gap-1 rounded-2xl p-1.5"
            >
              <button
                type="button"
                onClick={() => {
                  setVisualizationOpen(false);
                  setBrowserWorkspaceOpen(false);
                  setDevicesOpen(false);
                }}
                className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-xl border px-3.5 py-1.5 text-xs font-medium transition-all ${
                  activeDockTab === "deck"
                    ? "border-white/[0.16] bg-white/[0.12] text-white"
                    : "border-transparent text-slate-300 hover:bg-white/[0.06] hover:text-white"
                }`}
              >
                <LayoutGrid className="h-3.5 w-3.5" />
                Deck
              </button>

              <button
                type="button"
                data-testid="header-browser-btn"
                disabled={!backendConnected || isBlackout}
                onClick={() => {
                  setVisualizationOpen(false);
                  const next = !browserWorkspaceOpen;
                  setBrowserWorkspaceOpen(next);
                  if (next) {
                    void handleDetectEdge();
                  }
                }}
                className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-xl border px-3.5 py-1.5 text-xs font-medium transition-all disabled:cursor-not-allowed disabled:opacity-45 ${
                  activeDockTab === "browser"
                    ? "border-white/[0.16] bg-white/[0.12] text-white"
                    : "border-transparent text-slate-300 hover:bg-white/[0.06] hover:text-white"
                }`}
              >
                <Globe
                  className={`h-3.5 w-3.5 ${
                    browserState?.control_active
                      ? "text-indigo-300"
                      : browserState?.browser_authorized
                        ? "text-emerald-300"
                        : ""
                  }`}
                />
                Browser
              </button>

              <button
                type="button"
                disabled={!backendConnected}
                onClick={() => {
                  setDevicesOpen(true);
                  void refreshDevices();
                }}
                className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-xl border px-3.5 py-1.5 text-xs font-medium transition-all disabled:cursor-not-allowed disabled:opacity-45 ${
                  activeDockTab === "devices"
                    ? "border-white/[0.16] bg-white/[0.12] text-white"
                    : "border-transparent text-slate-300 hover:bg-white/[0.06] hover:text-white"
                }`}
              >
                <Laptop className="h-3.5 w-3.5" />
                Devices
              </button>

              <button
                type="button"
                disabled={!activeVizId && !backendConnected}
                onClick={() => {
                  if (activeVizId) {
                    setBrowserWorkspaceOpen(false);
                    setVisualizationOpen(true);
                  } else {
                    focusComposerWithPrefix("Create a visual diagram of ");
                  }
                }}
                className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-xl border px-3.5 py-1.5 text-xs font-medium transition-all disabled:cursor-not-allowed disabled:opacity-45 ${
                  activeDockTab === "workspace"
                    ? "border-white/[0.16] bg-white/[0.12] text-white"
                    : "border-transparent text-slate-300 hover:bg-white/[0.06] hover:text-white"
                }`}
              >
                <Sparkles className="h-3.5 w-3.5" />
                Workspace
              </button>
            </nav>
          </div>
        )}

        {/* Quick Command Dialog (Ctrl+K) */}
        <Dialog open={commandPaletteOpen} onOpenChange={setCommandPaletteOpen}>
          <DialogContent className="max-w-md border-white/[0.14] bg-[#0f172a]/90 backdrop-blur-2xl">
            <DialogHeader>
              <DialogTitle>Quick Commands</DialogTitle>
              <DialogDescription>
                Jump to any Hey Luck action with Ctrl+K.
              </DialogDescription>
            </DialogHeader>
            <div className="flex max-h-[320px] flex-col gap-1 overflow-y-auto">
              {commandActions.map((act) => (
                <button
                  key={act.label}
                  type="button"
                  onClick={act.onRun}
                  className="flex items-center justify-between rounded-xl border border-transparent px-3 py-2 text-left text-xs text-slate-100 transition-colors hover:border-sky-300/30 hover:bg-white/[0.08]"
                >
                  <span>{act.label}</span>
                  <span className="text-[10px] text-slate-400">{act.hint}</span>
                </button>
              ))}
            </div>
          </DialogContent>
        </Dialog>

        {/* Settings Dialog */}
        <Dialog open={settingsOpen} onOpenChange={setSettingsOpen}>
          <DialogContent className="max-w-md border-white/[0.14] bg-[#0f172a]/90 backdrop-blur-2xl">
            <DialogHeader>
              <DialogTitle>Hey Luck Settings</DialogTitle>
              <DialogDescription>
                Voice, wake word, privacy mode, and live connection state.
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-3 text-xs">
              <div className="flex items-center justify-between rounded-xl border border-white/[0.12] bg-white/[0.05] px-3 py-2.5">
                <div>
                  <p className="font-medium text-slate-100">Wake Word (&ldquo;Hey Luck&rdquo;)</p>
                  <p className="text-[11px] text-slate-400">
                    {wakeWordEnabled
                      ? isAwake
                        ? "Active — currently awake"
                        : 'Standby — say "Hey Luck"'
                      : "Disabled — responds to all mic speech"}
                  </p>
                </div>
                <Button
                  size="sm"
                  variant={wakeWordEnabled ? "default" : "secondary"}
                  disabled={!backendConnected || isBlackout}
                  onClick={() => void handleToggleWakeWord()}
                >
                  {wakeWordEnabled ? "On" : "Off"}
                </Button>
              </div>

              <div className="flex items-center justify-between rounded-xl border border-white/[0.12] bg-white/[0.05] px-3 py-2.5">
                <div>
                  <p className="font-medium text-slate-100">Voice Output (TTS)</p>
                  <p className="text-[11px] text-slate-400">
                    Read chat responses aloud
                  </p>
                </div>
                <Button
                  size="sm"
                  variant={ttsEnabled ? "default" : "secondary"}
                  onClick={() => setTtsEnabled((v) => !v)}
                >
                  {ttsEnabled ? (
                    <>
                      <Volume2 className="h-3.5 w-3.5" /> On
                    </>
                  ) : (
                    <>
                      <VolumeX className="h-3.5 w-3.5" /> Off
                    </>
                  )}
                </Button>
              </div>

              <div className="flex items-center justify-between rounded-xl border border-white/[0.12] bg-white/[0.05] px-3 py-2.5">
                <div>
                  <p className="font-medium text-slate-100">Privacy Mode</p>
                  <p className="text-[11px] text-slate-400">Current: {privacyMode}</p>
                </div>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={!backendConnected}
                  onClick={() => void handleCyclePrivacy()}
                >
                  Cycle Mode
                </Button>
              </div>

              <div className="flex items-center justify-between rounded-xl border border-white/[0.12] bg-white/[0.05] px-3 py-2.5">
                <div>
                  <p className="font-medium text-slate-100">Backend Telemetry</p>
                  <p className="text-[11px] text-slate-400">
                    {connectionBadge.label}
                    {latencyMs !== null ? ` • ${latencyMs}ms RTT` : ""}
                  </p>
                </div>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => void handleSystemCheck()}
                >
                  Check
                </Button>
              </div>
            </div>
          </DialogContent>
        </Dialog>

        {/* Drawers */}
        <SessionsDrawer
          open={sessionsOpen}
          onOpenChange={setSessionsOpen}
          activeSessions={activeSessions}
          archivedSessions={archivedSessions}
          currentSessionId={sessionId}
          loading={sessionsLoading}
          onSelectSession={(sid, arch) => void handleSelectSession(sid, arch)}
          onNewSession={() => void handleNewSession()}
          onRenameSession={(sid, title) => {
            void client.renameSession(sid, title).then(() => {
              if (sid === sessionId) setSessionTitle(title);
              void refreshSessions();
            });
          }}
          onArchiveSession={(sid) => {
            void client.archiveSession(sid).then(() => {
              if (sid === sessionId) {
                sessionIdRef.current = null;
                setSessionId(null);
                setMessages([]);
                setSessionTitle("Today");
                setBrowserState(null);
                setBrowserWorkspaceOpen(false);
              }
              void refreshSessions();
            });
          }}
          onUnarchiveSession={(sid) => {
            void client.unarchiveSession(sid).then(() => void refreshSessions());
          }}
          onDeleteSession={(sid) => {
            void client.deleteSession(sid).then(() => {
              if (sid === sessionId) {
                sessionIdRef.current = null;
                setSessionId(null);
                setMessages([]);
                setSessionTitle("Today");
                setBrowserState(null);
                setBrowserWorkspaceOpen(false);
              }
              void refreshSessions();
            });
          }}
        />

        <DevicesDrawer
          open={devicesOpen}
          onOpenChange={setDevicesOpen}
          devices={devices}
          loading={devicesLoading}
          onRefresh={() => void refreshDevices()}
          onCreatePairingCode={() => client.createPairingCode()}
          onRevokeDevice={(did) => {
            void client.revokeDevice(did).then(() => void refreshDevices());
          }}
          onRemoveDevice={(did) => {
            void client.removeDevice(did).then(() => void refreshDevices());
          }}
        />
      </div>
    </TooltipProvider>
  );
};

export default App;
