import type { ConnectionState, WsServerEvent } from "@/types/assistant";
import type { DesktopAPIClient } from "./apiClient";

export type WsEventHandler = (event: WsServerEvent) => void;
export type ConnectionChangeHandler = (state: ConnectionState) => void;

const MAX_RECONNECT_ATTEMPTS = 12;

export class DesktopWsClient {
  private api: DesktopAPIClient;
  private ws: WebSocket | null = null;
  private reconnectTimer: number | null = null;
  private pingTimer: number | null = null;
  private reconnectAttempts = 0;
  private authFailureCount = 0;
  private disposed = false;
  private suspended = false;
  private forceTokenRefreshNext = false;
  private activeSessionId: string | null = null;
  private eventHandlers = new Set<WsEventHandler>();
  private connectionHandlers = new Set<ConnectionChangeHandler>();

  constructor(api: DesktopAPIClient) {
    this.api = api;
  }

  onEvent(handler: WsEventHandler): () => void {
    this.eventHandlers.add(handler);
    return () => this.eventHandlers.delete(handler);
  }

  onConnectionChange(handler: ConnectionChangeHandler): () => void {
    this.connectionHandlers.add(handler);
    return () => this.connectionHandlers.delete(handler);
  }

  private emitConnection(state: ConnectionState): void {
    for (const handler of this.connectionHandlers) {
      handler(state);
    }
  }

  private emitEvent(event: WsServerEvent): void {
    for (const handler of this.eventHandlers) {
      handler(event);
    }
  }

  sendVoiceHeartbeat(): boolean {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(
        JSON.stringify({
          type: "voice_heartbeat",
          client_id: this.api.getClientId(),
        })
      );
      return true;
    }
    return false;
  }

  sendSessionBind(sessionId: string | null): boolean {
    this.activeSessionId = sessionId;
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(
        JSON.stringify({
          type: "session_bind",
          session_id: sessionId || "",
        })
      );
      return true;
    }
    return false;
  }

  async connect(): Promise<void> {
    if (this.disposed || this.suspended) return;
    if (typeof navigator !== "undefined" && navigator.onLine === false) {
      this.emitConnection("offline");
      return;
    }
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }

    this.emitConnection(this.reconnectAttempts > 0 ? "reconnecting" : "connecting");

    try {
      const forceRefresh = this.forceTokenRefreshNext;
      this.forceTokenRefreshNext = false;
      const token = await this.api.ensureToken(forceRefresh);
      if (this.disposed || this.suspended) return;
      const baseUrl = this.api.getBaseUrl();
      const wsBase = baseUrl.replace(/^http:/i, "ws:").replace(/^https:/i, "wss:");
      const clientId = encodeURIComponent(this.api.getClientId());
      const sidParam = this.activeSessionId
        ? `&session_id=${encodeURIComponent(this.activeSessionId)}`
        : "";
      const wsUrl = `${wsBase}/api/v1/stream?client_id=${clientId}${sidParam}`;

      const socket = new WebSocket(wsUrl, ["hey-luck-v1", `bearer.${token}`]);
      this.ws = socket;
      let didOpen = false;

      socket.onopen = () => {
        if (this.disposed || this.suspended || this.ws !== socket) {
          try {
            socket.close(1000, "superseded");
          } catch {
            // Ignore close error
          }
          return;
        }
        didOpen = true;
        this.reconnectAttempts = 0;
        this.authFailureCount = 0;
        socket.send(
          JSON.stringify({
            type: "voice_client_bind",
            client_id: this.api.getClientId(),
          })
        );
        if (this.activeSessionId) {
          socket.send(
            JSON.stringify({
              type: "session_bind",
              session_id: this.activeSessionId,
            })
          );
        }
        this.emitConnection("connected");
        this.startPing();
      };

      socket.onmessage = (msg) => {
        try {
          const parsed = JSON.parse(String(msg.data)) as WsServerEvent;
          if (parsed && typeof parsed.type === "string") {
            this.emitEvent(parsed);
          }
        } catch {
          // Ignore non-JSON frames
        }
      };

      socket.onerror = () => {
        // Handled by onclose reconnect flow
      };

      socket.onclose = (ev?: CloseEvent) => {
        this.stopPing();
        if (this.ws === socket) {
          this.ws = null;
        }
        if (this.disposed || this.suspended || ev?.code === 1000) {
          return;
        }
        if (ev?.code === 1008 || !didOpen) {
          this.forceTokenRefreshNext = true;
          if (ev?.code === 1008) {
            this.authFailureCount += 1;
            if (this.authFailureCount >= 3) {
              this.emitConnection("offline");
              return;
            }
          }
        }
        this.scheduleReconnect();
      };
    } catch {
      if (!this.disposed && !this.suspended) {
        this.scheduleReconnect();
      }
    }
  }

  private startPing(): void {
    this.stopPing();
    this.pingTimer = window.setInterval(() => {
      if (this.suspended || this.disposed) {
        this.stopPing();
        return;
      }
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify({ type: "client_ping", timestamp: Date.now() / 1000 }));
      }
    }, 10000);
  }

  private stopPing(): void {
    if (this.pingTimer !== null) {
      window.clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
  }

  private scheduleReconnect(): void {
    if (this.disposed || this.suspended || this.reconnectTimer !== null) return;
    if (typeof document !== "undefined" && document.visibilityState === "hidden" && this.reconnectAttempts >= 2) {
      // Wait for visibilitychange/pageshow instead of spamming background console errors
      return;
    }
    if (this.reconnectAttempts >= MAX_RECONNECT_ATTEMPTS) {
      this.emitConnection("offline");
      return;
    }
    this.reconnectAttempts += 1;
    this.emitConnection(this.reconnectAttempts > 2 ? "offline" : "reconnecting");
    const delayMs = Math.min(30000, 1000 * Math.pow(2, Math.min(this.reconnectAttempts - 1, 5)));
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      void this.connect();
    }, delayMs);
  }

  /** Cleanly close any active/connecting socket before entering Back-Forward Cache (BFCache). */
  suspend(): void {
    this.suspended = true;
    this.stopPing();
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.ws) {
      const sock = this.ws;
      this.ws = null;
      try {
        sock.onclose = null;
        sock.onerror = null;
        sock.onopen = null;
        sock.close(1000, "pagehide");
      } catch {
        // Ignore close error
      }
    }
  }

  /** Resume cleanly when page restores from Back-Forward Cache or becomes active again. */
  resume(): void {
    if (this.disposed) return;
    this.suspended = false;
    this.reconnectAttempts = 0;
    this.authFailureCount = 0;
    if (!this.ws || (this.ws.readyState !== WebSocket.OPEN && this.ws.readyState !== WebSocket.CONNECTING)) {
      void this.connect();
    }
  }

  dispose(): void {
    this.disposed = true;
    this.suspend();
  }
}
