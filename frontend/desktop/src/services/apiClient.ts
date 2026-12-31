import type {
  BrowserConnectionMode,
  BrowserTaskState,
  CameraAnalyzeResponse,
  ChatResponse,
  DeviceSummary,
  EdgeDetectionStatus,
  PrivacyMode,
  SessionDetail,
  SessionSummary,
  VisualizationIntent,
  VisualizationSpec,
  VoiceStatus,
} from "@/types/assistant";

const DEVICE_ID_KEY = "hey_luck_desktop_device_id";
const TOKEN_KEY = "hey_luck_desktop_token";
const TOKEN_EXP_KEY = "hey_luck_desktop_token_exp";

export class APIClientError extends Error {
  status?: number;
  constructor(message: string, status?: number) {
    super(message);
    this.name = "APIClientError";
    this.status = status;
  }
}

function generateUuid4(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function getOrCreateDeviceId(): string {
  try {
    const existing = localStorage.getItem(DEVICE_ID_KEY);
    if (existing) return existing;
    const created = generateUuid4();
    localStorage.setItem(DEVICE_ID_KEY, created);
    return created;
  } catch {
    return generateUuid4();
  }
}

export function resolveInitialBackendUrl(): string {
  const envUrl = import.meta.env?.VITE_BACKEND_URL as string | undefined;
  if (envUrl && envUrl.trim()) {
    return envUrl.trim().replace(/\/+$/, "");
  }
  if (typeof window !== "undefined") {
    const { protocol, hostname, port, origin } = window.location;
    if ((protocol === "http:" || protocol === "https:") && port === "8000") {
      return origin.replace(/\/+$/, "");
    }
    if (hostname === "localhost" || hostname === "127.0.0.1") {
      return "http://127.0.0.1:8000";
    }
  }
  return "http://127.0.0.1:8000";
}

export class DesktopAPIClient {
  private baseUrl: string;
  private deviceId: string;
  private clientId: string;
  private token: string | null = null;
  private tokenExp = 0;
  private bootstrapPromise: Promise<string> | null = null;

  constructor(baseUrl?: string) {
    this.baseUrl = (baseUrl || resolveInitialBackendUrl()).replace(/\/+$/, "");
    this.deviceId = getOrCreateDeviceId();
    this.clientId = `win_${generateUuid4()}`;
    try {
      const savedToken = localStorage.getItem(TOKEN_KEY);
      const savedExp = Number(localStorage.getItem(TOKEN_EXP_KEY) || "0");
      if (savedToken && savedExp > Date.now() / 1000 + 60) {
        this.token = savedToken;
        this.tokenExp = savedExp;
      }
    } catch {
      // Ignore storage access errors in restricted contexts
    }
  }

  getBaseUrl(): string {
    return this.baseUrl;
  }

  getDeviceId(): string {
    return this.deviceId;
  }

  getClientId(): string {
    return this.clientId;
  }

  async resolveRuntimeUrl(): Promise<string> {
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        const url = await invoke<string>("get_backend_url");
        if (url && url.trim()) {
          this.baseUrl = url.trim().replace(/\/+$/, "");
        }
      } catch {
        // Fallback to default URL
      }
    }
    return this.baseUrl;
  }

  async getHealth(): Promise<{ status: string; privacy_mode?: string; platform?: string }> {
    const res = await fetch(`${this.baseUrl}/api/v1/health`);
    if (!res.ok) {
      throw new APIClientError("Backend health check failed", res.status);
    }
    return res.json();
  }

  async ensureToken(forceRefresh = false): Promise<string> {
    const nowSec = Date.now() / 1000;
    if (!forceRefresh && this.token && nowSec < this.tokenExp - 45) {
      return this.token;
    }
    if (this.bootstrapPromise) {
      return this.bootstrapPromise;
    }

    this.bootstrapPromise = (async () => {
      const res = await fetch(`${this.baseUrl}/api/v1/auth/desktop-bootstrap`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          device_id: this.deviceId,
          device_name: "Hey Luck Desktop",
          platform_os: "Windows",
          platform_arch: "x64",
          app_version: "2.0.0",
          capabilities: ["desktop_ui", "voice", "visualization"],
        }),
      });
      if (!res.ok) {
        const err = await this.parseError(res);
        throw new APIClientError(err, res.status);
      }
      const data = (await res.json()) as { token: string; expires_in: number };
      this.token = data.token;
      this.tokenExp = Date.now() / 1000 + Number(data.expires_in || 3600);
      try {
        localStorage.setItem(TOKEN_KEY, this.token);
        localStorage.setItem(TOKEN_EXP_KEY, String(this.tokenExp));
      } catch {
        // Ignore storage errors
      }
      return this.token;
    })();

    try {
      return await this.bootstrapPromise;
    } finally {
      this.bootstrapPromise = null;
    }
  }

  private async parseError(res: Response): Promise<string> {
    try {
      const data = await res.json();
      if (data?.detail) return String(data.detail);
      if (data?.message) return String(data.message);
    } catch {
      // Fallback to status text
    }
    return res.statusText || `HTTP ${res.status}`;
  }

  private async requestJson<T>(
    method: string,
    path: string,
    body?: unknown,
    retryOnUnauthorized = true
  ): Promise<T> {
    const token = await this.ensureToken();
    const res = await fetch(`${this.baseUrl}${path}`, {
      method,
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
        "X-Device-Id": this.deviceId,
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });

    if (res.status === 401 && retryOnUnauthorized) {
      this.token = null;
      await this.ensureToken(true);
      return this.requestJson<T>(method, path, body, false);
    }

    if (!res.ok) {
      throw new APIClientError(await this.parseError(res), res.status);
    }
    return res.json() as Promise<T>;
  }

  async chat(params: {
    message: string;
    sessionId?: string | null;
    history?: Array<{ role: "user" | "assistant"; content: string }>;
    language?: string | null;
    clientMessageId?: string;
  }): Promise<ChatResponse> {
    return this.requestJson<ChatResponse>("POST", "/api/v1/chat", {
      message: params.message,
      history: params.history || [],
      session_id: params.sessionId || undefined,
      language: params.language || undefined,
      client_message_id: params.clientMessageId,
    });
  }

  async chatStream(
    params: {
      message: string;
      sessionId?: string | null;
      history?: Array<{ role: "user" | "assistant"; content: string }>;
      language?: string | null;
      clientMessageId?: string;
      signal?: AbortSignal;
    },
    onChunk: (chunkText: string, fullText: string) => void
  ): Promise<{ fullText: string; sessionId: string | null }> {
    const token = await this.ensureToken();
    const res = await fetch(`${this.baseUrl}/api/v1/chat/stream`, {
      method: "POST",
      signal: params.signal,
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
        "X-Device-Id": this.deviceId,
      },
      body: JSON.stringify({
        message: params.message,
        history: params.history || [],
        session_id: params.sessionId || undefined,
        language: params.language || undefined,
        client_message_id: params.clientMessageId,
      }),
    });

    if (res.status === 401) {
      this.token = null;
      await this.ensureToken(true);
      return this.chatStream(params, onChunk);
    }

    if (!res.ok) {
      throw new APIClientError(await this.parseError(res), res.status);
    }

    const sessionId = res.headers.get("X-Session-Id");
    const reader = res.body?.getReader();
    if (!reader) {
      throw new APIClientError("Streaming response body is unavailable.");
    }

    const decoder = new TextDecoder();
    let buffer = "";
    let fullText = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const events = buffer.split("\n\n");
      buffer = events.pop() || "";

      for (const evt of events) {
        const lines = evt.split("\n");
        for (const line of lines) {
          if (!line.startsWith("data:")) continue;
          const chunk = line.slice(5).replace(/^\s/, "");
          if (!chunk) continue;
          fullText += fullText && !fullText.endsWith(" ") && !chunk.startsWith(" ")
            ? ` ${chunk}`
            : chunk;
          onChunk(chunk, fullText);
        }
      }
    }

    if (buffer.trim()) {
      for (const line of buffer.split("\n")) {
        if (!line.startsWith("data:")) continue;
        const chunk = line.slice(5).replace(/^\s/, "");
        if (chunk) {
          fullText += fullText && !fullText.endsWith(" ") ? ` ${chunk}` : chunk;
          onChunk(chunk, fullText);
        }
      }
    }

    return { fullText: fullText.trim(), sessionId };
  }

  async detectVisualization(message: string, assistantReply = ""): Promise<VisualizationIntent> {
    return this.requestJson<VisualizationIntent>("POST", "/api/v1/visualizations/detect", {
      message,
      assistant_reply: assistantReply,
    });
  }

  async generateVisualization(
    message: string,
    assistantReply = "",
    preferredKind?: string
  ): Promise<VisualizationSpec> {
    return this.requestJson<VisualizationSpec>("POST", "/api/v1/visualizations/generate", {
      message,
      assistant_reply: assistantReply,
      preferred_kind: preferredKind,
    });
  }

  async getVoiceStatus(): Promise<VoiceStatus> {
    return this.requestJson<VoiceStatus>("GET", "/api/v1/voice/status");
  }

  async startVoice(sessionId?: string | null): Promise<VoiceStatus> {
    return this.requestJson<VoiceStatus>("POST", "/api/v1/voice/start", {
      session_id: sessionId || undefined,
      client_id: this.clientId,
    });
  }

  async heartbeatVoice(): Promise<VoiceStatus> {
    return this.requestJson<VoiceStatus>("POST", "/api/v1/voice/heartbeat", {
      client_id: this.clientId,
    });
  }

  async pauseVoice(): Promise<VoiceStatus> {
    return this.requestJson<VoiceStatus>("POST", "/api/v1/voice/pause", {
      client_id: this.clientId,
    });
  }

  async stopVoice(force = false): Promise<VoiceStatus> {
    return this.requestJson<VoiceStatus>("POST", "/api/v1/voice/stop", {
      client_id: this.clientId,
      force,
    });
  }

  stopVoiceKeepalive(): void {
    if (!this.token) return;
    try {
      void fetch(`${this.baseUrl}/api/v1/voice/stop`, {
        method: "POST",
        keepalive: true,
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${this.token}`,
          "X-Device-Id": this.deviceId,
        },
        body: JSON.stringify({ client_id: this.clientId }),
      });
    } catch {
      // Best-effort keepalive on window unload
    }
  }

  async interruptVoice(): Promise<VoiceStatus> {
    return this.requestJson<VoiceStatus>("POST", "/api/v1/voice/interrupt");
  }

  async setWakeWordEnabled(enabled: boolean): Promise<VoiceStatus> {
    return this.requestJson<VoiceStatus>("POST", "/api/v1/voice/wake-word", {
      enabled,
    });
  }

  async speakVoice(text: string, language?: string | null): Promise<VoiceStatus> {
    return this.requestJson<VoiceStatus>("POST", "/api/v1/voice/speak", {
      text,
      language: language || undefined,
    });
  }

  async transcribeAudio(base64Audio: string, language?: string | null): Promise<{ status: string; transcript: string; detail?: string }> {
    return this.requestJson("POST", "/api/v1/mobile/voice/transcribe", {
      audio: base64Audio,
      language: language || undefined,
    });
  }

  async analyzeCameraFrame(
    frameDataUrl: string,
    prompt?: string
  ): Promise<CameraAnalyzeResponse> {
    return this.requestJson<CameraAnalyzeResponse>(
      "POST",
      "/api/v1/mobile/camera/analyze",
      {
        frame: frameDataUrl,
        prompt: prompt || "Analyze this image and describe what you see, including key objects and text.",
      }
    );
  }

  async releaseBackendCamera(): Promise<void> {
    await this.requestJson<{ released?: boolean }>(
      "POST",
      "/api/v1/mobile/camera/release",
      {}
    ).catch(() => undefined);
  }

  async submitLiveCameraFrame(requestId: string, frameDataUrl: string): Promise<void> {
    await this.requestJson<{ delivered?: boolean }>(
      "POST",
      "/api/v1/mobile/camera/frame",
      {
        request_id: requestId,
        frame: frameDataUrl,
      }
    ).catch(() => undefined);
  }

  async listSessions(includeArchived = false): Promise<SessionSummary[]> {
    return this.requestJson<SessionSummary[]>(
      "GET",
      `/api/v1/sessions?include_archived=${includeArchived ? "true" : "false"}&limit=50`
    );
  }

  async listArchivedSessions(): Promise<SessionSummary[]> {
    return this.requestJson<SessionSummary[]>("GET", "/api/v1/sessions/archived?limit=50");
  }

  async createSession(
    title = "Desktop Session",
    options?: { previousSessionId?: string | null; resetBrowserState?: boolean }
  ): Promise<SessionSummary> {
    const payload: Record<string, unknown> = { title };
    if (options?.previousSessionId) {
      payload.previous_session_id = options.previousSessionId;
    }
    if (options?.resetBrowserState) {
      payload.reset_browser_state = true;
    }
    return this.requestJson<SessionSummary>("POST", "/api/v1/sessions", payload);
  }

  async getSession(sessionId: string): Promise<SessionDetail> {
    return this.requestJson<SessionDetail>("GET", `/api/v1/sessions/${encodeURIComponent(sessionId)}`);
  }

  async resumeSession(sessionId: string): Promise<SessionDetail> {
    return this.requestJson<SessionDetail>("POST", `/api/v1/sessions/${encodeURIComponent(sessionId)}/resume`);
  }

  async renameSession(sessionId: string, title: string): Promise<SessionSummary> {
    return this.requestJson<SessionSummary>("PATCH", `/api/v1/sessions/${encodeURIComponent(sessionId)}`, { title });
  }

  async archiveSession(sessionId: string): Promise<SessionSummary> {
    return this.requestJson<SessionSummary>("POST", `/api/v1/sessions/${encodeURIComponent(sessionId)}/archive`);
  }

  async unarchiveSession(sessionId: string): Promise<SessionSummary> {
    return this.requestJson<SessionSummary>("POST", `/api/v1/sessions/${encodeURIComponent(sessionId)}/unarchive`);
  }

  async deleteSession(sessionId: string): Promise<{ deleted: boolean; session_id: string }> {
    return this.requestJson("DELETE", `/api/v1/sessions/${encodeURIComponent(sessionId)}`);
  }

  async listDevices(): Promise<DeviceSummary[]> {
    return this.requestJson<DeviceSummary[]>("GET", "/api/v1/devices?include_revoked=true");
  }

  async createPairingCode(): Promise<{ pairing_code: string; expires_in: number; pairing_url: string }> {
    return this.requestJson("POST", "/api/v1/devices/pairing-code", {});
  }

  async renameDevice(deviceId: string, deviceName: string): Promise<DeviceSummary> {
    return this.requestJson("PATCH", `/api/v1/devices/${encodeURIComponent(deviceId)}`, {
      device_name: deviceName,
    });
  }

  async revokeDevice(deviceId: string): Promise<DeviceSummary> {
    return this.requestJson("POST", `/api/v1/devices/${encodeURIComponent(deviceId)}/revoke`, {
      reason: "Revoked from Desktop UI",
    });
  }

  async removeDevice(deviceId: string): Promise<{ removed: boolean; device_id: string }> {
    return this.requestJson("DELETE", `/api/v1/devices/${encodeURIComponent(deviceId)}`);
  }

  async sendHeartbeat(): Promise<void> {
    await this.requestJson("POST", `/api/v1/devices/${encodeURIComponent(this.deviceId)}/heartbeat`, {
      connection_status: "online",
    });
  }

  async setPrivacyMode(mode: PrivacyMode): Promise<{ privacy_mode: PrivacyMode }> {
    return this.requestJson("POST", "/api/v1/security/privacy-mode", { mode });
  }

  async getBrowserState(
    sessionId?: string | null
  ): Promise<{ active: boolean; browser_state: BrowserTaskState | null }> {
    const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    return this.requestJson("GET", `/api/v1/browser/state${query}`);
  }

  async getEdgeStatus(cdpUrl?: string | null): Promise<EdgeDetectionStatus> {
    const query = cdpUrl ? `?cdp_url=${encodeURIComponent(cdpUrl)}` : "";
    return this.requestJson("GET", `/api/v1/browser/edge/status${query}`);
  }

  async connectBrowser(params?: {
    mode?: BrowserConnectionMode;
    authorized?: boolean;
    cdpUrl?: string | null;
    tabId?: string | null;
    sessionId?: string | null;
  }): Promise<{
    active: boolean;
    connected: boolean;
    message: string;
    browser_state: BrowserTaskState | null;
  }> {
    return this.requestJson("POST", "/api/v1/browser/connect", {
      mode: params?.mode ?? "user_edge_cdp",
      authorized: params?.authorized ?? true,
      cdp_url: params?.cdpUrl || undefined,
      tab_id: params?.tabId || undefined,
      session_id: params?.sessionId || undefined,
    });
  }

  async startBrowserControl(
    sessionId?: string | null
  ): Promise<{
    active: boolean;
    started: boolean;
    message: string;
    browser_state: BrowserTaskState | null;
  }> {
    const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    return this.requestJson("POST", `/api/v1/browser/start-control${query}`, {});
  }

  async disconnectBrowser(
    sessionId?: string | null
  ): Promise<{
    active: boolean;
    disconnected: boolean;
    message?: string;
    browser_state: BrowserTaskState | null;
  }> {
    const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    return this.requestJson("POST", `/api/v1/browser/disconnect${query}`, {});
  }

  async stopBrowserControl(
    sessionId?: string | null
  ): Promise<{
    active: boolean;
    stopped: boolean;
    browser_state: BrowserTaskState | null;
  }> {
    const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    return this.requestJson("POST", `/api/v1/browser/stop-control${query}`, {});
  }

  async pauseBrowserSession(
    sessionId?: string | null,
    reason?: string
  ): Promise<{ active: boolean; browser_state: BrowserTaskState | null }> {
    const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    return this.requestJson("POST", `/api/v1/browser/pause${query}`, {
      reason: reason || "Paused by user",
    });
  }

  async resumeBrowserSession(
    sessionId?: string | null
  ): Promise<{ active: boolean; browser_state: BrowserTaskState | null }> {
    const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    return this.requestJson("POST", `/api/v1/browser/resume${query}`, {});
  }

  async selectBrowserTab(
    tabId: string,
    sessionId?: string | null
  ): Promise<{
    active: boolean;
    success: boolean;
    message: string;
    browser_state: BrowserTaskState | null;
  }> {
    return this.requestJson("POST", "/api/v1/browser/tabs/select", {
      tab_id: tabId,
      session_id: sessionId || undefined,
    });
  }

  async closeBrowserSession(
    sessionId?: string | null
  ): Promise<{ closed: boolean; session_id: string }> {
    const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    return this.requestJson("POST", `/api/v1/browser/close${query}`, {});
  }

  async switchBrowserTab(
    tabId: string,
    sessionId?: string | null
  ): Promise<{ active: boolean; success: boolean; message: string; browser_state: BrowserTaskState | null }> {
    return this.requestJson("POST", "/api/v1/browser/tabs/switch", {
      tab_id: tabId,
      session_id: sessionId || undefined,
    });
  }

  async closeBrowserTab(
    tabId: string,
    sessionId?: string | null
  ): Promise<{ active: boolean; success: boolean; message: string; browser_state: BrowserTaskState | null }> {
    return this.requestJson("POST", "/api/v1/browser/tabs/close", {
      tab_id: tabId,
      session_id: sessionId || undefined,
    });
  }

  async navigateBrowser(
    action: "back" | "refresh",
    sessionId?: string | null
  ): Promise<{ active: boolean; success: boolean; message: string; browser_state: BrowserTaskState | null }> {
    return this.requestJson("POST", "/api/v1/browser/navigate", {
      action,
      session_id: sessionId || undefined,
    });
  }

  async selectBrowserResult(
    reference: string,
    sessionId?: string | null
  ): Promise<{ active: boolean; success: boolean; message: string; browser_state: BrowserTaskState | null }> {
    return this.requestJson("POST", "/api/v1/browser/select-result", {
      reference,
      session_id: sessionId || undefined,
    });
  }
}

export const apiClient = new DesktopAPIClient();
