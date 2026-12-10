import type { ConnectionState, WsServerEvent } from "@/types/assistant";
import type { DesktopAPIClient } from "./apiClient";

export type WsEventHandler = (event: WsServerEvent) => void;
export type ConnectionChangeHandler = (state: ConnectionState) => void;

export class DesktopWsClient {
  private api: DesktopAPIClient;
  private ws: WebSocket | null = null;
  private reconnectTimer: number | null = null;
  private pingTimer: number | null = null;
  private reconnectAttempts = 0;
  private disposed = false;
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
    if (this.disposed) return;
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }

    this.emitConnection(this.reconnectAttempts > 0 ? "reconnecting" : "connecting");

    try {
      const token = await this.api.ensureToken();
      if (this.disposed) return;
      const baseUrl = this.api.getBaseUrl();
      const wsBase = baseUrl.replace(/^http:/i, "ws:").replace(/^https:/i, "wss:");
      const clientId = encodeURIComponent(this.api.getClientId());
      const sidParam = this.activeSessionId
        ? `&session_id=${encodeURIComponent(this.activeSessionId)}`
        : "";
      const wsUrl = `${wsBase}/api/v1/stream?client_id=${clientId}${sidParam}`;

      const socket = new WebSocket(wsUrl, ["hey-luck-v1", `bearer.${token}`]);
      this.ws = socket;

      socket.onopen = () => {
        if (this.disposed || this.ws !== socket) {
          socket.close();
          return;
        }
        this.reconnectAttempts = 0;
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

      socket.onclose = () => {
        this.stopPing();
        if (this.ws === socket) {
          this.ws = null;
        }
        if (!this.disposed) {
          this.scheduleReconnect();
        }
      };
    } catch {
      this.scheduleReconnect();
    }
  }

  private startPing(): void {
    this.stopPing();
    this.pingTimer = window.setInterval(() => {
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
    if (this.disposed || this.reconnectTimer !== null) return;
    this.reconnectAttempts += 1;
    this.emitConnection(this.reconnectAttempts > 2 ? "offline" : "reconnecting");
    const delayMs = Math.min(10000, 1000 * Math.pow(1.5, Math.min(this.reconnectAttempts, 5)));
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      void this.connect();
    }, delayMs);
  }

  dispose(): void {
    this.disposed = true;
    this.stopPing();
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.ws) {
      try {
        this.ws.close();
      } catch {
        // Ignore close error
      }
      this.ws = null;
    }
  }
}
