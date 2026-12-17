import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Globe, Laptop, Shield, ShieldAlert, ShieldCheck, Sparkles } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ConversationPanel } from "@/components/chat/ConversationPanel";
import { DevicesDrawer } from "@/components/chat/DevicesDrawer";
import { SessionsDrawer } from "@/components/chat/SessionsDrawer";
import { LeftStage } from "@/components/orb/LeftStage";
import { apiClient, DesktopAPIClient } from "@/services/apiClient";
import { DesktopWsClient } from "@/services/wsClient";
import {
  deriveAuthoritativeUIState,
  mapUIStateToOrb,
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
}) => {
  const [connectionState, setConnectionState] = useState<ConnectionState>("connecting");
  const [privacyMode, setPrivacyMode] = useState<PrivacyMode>("NORMAL");
  const [voiceState, setVoiceState] = useState<VoiceState>("IDLE");
  const [micCapturing, setMicCapturing] = useState<boolean>(false);
  const [micExplicitlyOff, setMicExplicitlyOff] = useState<boolean>(false);
  const [statusMessage, setStatusMessage] = useState<string>("Connecting…");
  const [audioLevel, setAudioLevel] = useState<number>(0);

  const [sessionId, setSessionId] = useState<string | null>(null);
  const [sessionTitle, setSessionTitle] = useState<string>("Today");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [inputValue, setInputValue] = useState<string>("");
  const [isStreaming, setIsStreaming] = useState<boolean>(false);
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
  const [browserState, setBrowserState] = useState<BrowserTaskState | null>(null);
  const [edgeStatus, setEdgeStatus] = useState<EdgeDetectionStatus | null>(null);
  const [browserWorkspaceOpen, setBrowserWorkspaceOpen] = useState<boolean>(false);
  const [browserActionBusy, setBrowserActionBusy] = useState<boolean>(false);

  const streamAbortRef = useRef<AbortController | null>(null);
  const wsRef = useRef<DesktopWsClient | null>(null);
  const micCapturingRef = useRef<boolean>(false);
  const sessionIdRef = useRef<string | null>(null);
  const lastSeqRef = useRef<number>(0);
  const activeVoiceSessionIdRef = useRef<string | null>(null);

  micCapturingRef.current = micCapturing;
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

  const orbState = useMemo(
    () => mapUIStateToOrb(authoritativeState),
    [authoritativeState]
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
      const health = await client.getHealth();
      if (!mounted) return;
      if (health.privacy_mode) {
        setPrivacyMode(health.privacy_mode as PrivacyMode);
      }
      await client.ensureToken();
      if (!mounted) return;
      setConnectionState("connected");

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
              if (!capturing) {
                setAudioLevel(0);
              }
              setVoiceState(evt.state);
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
          finalReply = fullText;
          setMessages((prev) =>
            prev.map((m) => (m.id === assistantMsgId ? { ...m, content: fullText } : m))
          );
        }
      );

      finalReply = result.fullText || finalReply;
      if (result.sessionId && !sessionId) {
        effectiveSessionId = result.sessionId;
        sessionIdRef.current = result.sessionId;
        setSessionId(result.sessionId);
      }
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantMsgId
            ? { ...m, content: finalReply || "Done.", streaming: false }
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
    void sendTextMessage("Yes, confirm and proceed", false);
  }, [sendTextMessage]);

  const handleCancelBrowserConfirmation = useCallback(() => {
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
      const created = await client.createSession("Desktop Session");
      sessionIdRef.current = created.session_id;
      setSessionId(created.session_id);
      setSessionTitle(created.title || "Desktop Session");
      setMessages([]);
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

  return (
    <TooltipProvider>
      <div className="relative flex h-screen w-screen flex-col overflow-hidden bg-[#050814] text-slate-100">
        {/* Ambient Top-Edge Glow */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-0 top-0 h-44 bg-gradient-to-b from-blue-600/10 via-indigo-500/5 to-transparent"
        />

        {/* Minimal Futuristic Header */}
        <header
          data-tauri-drag-region
          className="relative z-20 flex h-13 shrink-0 items-center justify-between border-b border-slate-800/70 bg-[#060918]/85 px-4 py-2 backdrop-blur-md"
        >
          <div className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-gradient-to-br from-blue-500 to-violet-600 shadow-md shadow-blue-600/30">
              <Sparkles className="h-4 w-4 text-white" />
            </div>
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold tracking-tight text-white">
                Hey Luck
              </span>
              <Badge data-testid="connection-badge" variant={connectionBadge.variant}>
                {connectionBadge.label}
              </Badge>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={!backendConnected}
              onClick={() => void handleCyclePrivacy()}
              title="Cycle privacy mode (NORMAL -> PRIVATE -> BLACKOUT)"
              className="h-8 gap-1.5 text-xs"
            >
              {privacyMode === "BLACKOUT" ? (
                <ShieldAlert className="h-3.5 w-3.5 text-rose-400" />
              ) : privacyMode === "PRIVATE" ? (
                <Shield className="h-3.5 w-3.5 text-amber-300" />
              ) : (
                <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
              )}
              <span>{privacyMode}</span>
            </Button>

            <Button
              data-testid="header-browser-btn"
              variant={browserWorkspaceOpen ? "secondary" : "ghost"}
              size="sm"
              disabled={!backendConnected || isBlackout}
              onClick={() => {
                setVisualizationOpen(false);
                const next = !browserWorkspaceOpen;
                setBrowserWorkspaceOpen(next);
                if (next) {
                  void handleDetectEdge();
                }
              }}
              className="h-8 gap-1.5 text-xs text-slate-300"
            >
              <Globe
                className={`h-3.5 w-3.5 ${
                  browserState?.control_active
                    ? "text-violet-300"
                    : browserState?.browser_authorized
                      ? "text-emerald-400"
                      : "text-slate-400"
                }`}
              />
              <span>Browser</span>
            </Button>

            <Button
              variant="ghost"
              size="sm"
              disabled={!backendConnected}
              onClick={() => {
                setDevicesOpen(true);
                void refreshDevices();
              }}
              className="h-8 gap-1.5 text-xs text-slate-300"
            >
              <Laptop className="h-3.5 w-3.5" />
              Devices
            </Button>
          </div>
        </header>

        {/* Two-Panel Desktop Workspace */}
        <main className="relative z-10 grid min-h-0 flex-1 grid-cols-1 gap-3 p-3 md:grid-cols-[minmax(0,1.25fr)_minmax(350px,0.92fr)]">
          {/* LEFT PANEL: Holographic 3D AI Orb <-> Dynamic Visualization Workspace */}
          <div className="min-h-[280px] min-w-0">
            <LeftStage
              orbState={orbState}
              authoritativeState={authoritativeState}
              micCapturing={micCapturing}
              statusMessage={statusMessage}
              audioLevel={audioLevel}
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

          {/* RIGHT PANEL: Always-Accessible Conversation Area */}
          <div className="min-h-0 min-w-0">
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
            />
          </div>
        </main>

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
