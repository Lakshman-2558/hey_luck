export type VoiceState =
  | "IDLE"
  | "STARTING"
  | "LISTENING"
  | "PROCESSING"
  | "ACTING"
  | "PERFORMING_TASK"
  | "SPEAKING"
  | "INTERRUPTED"
  | "STOPPING"
  | "ERROR";

export type OrbVisualState =
  | "idle"
  | "listening"
  | "thinking"
  | "executing"
  | "speaking"
  | "awaiting";

export type PrivacyMode = "NORMAL" | "PRIVATE" | "BLACKOUT";

export type ConnectionState = "connecting" | "connected" | "reconnecting" | "offline";

export type VisualizationKind =
  | "diagram"
  | "flowchart"
  | "architecture"
  | "sequence"
  | "mindmap"
  | "chart"
  | "visual_explanation"
  | "image"
  | "none";

export type VisualizationRenderType = "mermaid" | "chart" | "svg" | "image" | "steps";

export interface VisualizationStep {
  step_number: number;
  title: string;
  description: string;
  tag?: string | null;
}

export interface VisualizationIntent {
  requested: boolean;
  kind: VisualizationKind;
  reason: string;
  confidence: number;
}

export interface ChartSeriesItem {
  key: string;
  label: string;
  color: string;
}

export interface VisualizationSpec {
  id: string;
  title: string;
  subtitle: string;
  type: VisualizationRenderType;
  kind: string;
  mermaid_code?: string | null;
  chart_type?: "bar" | "line" | "area" | "pie" | null;
  chart_data?: Array<Record<string, string | number>> | null;
  chart_x_key?: string | null;
  chart_series?: ChartSeriesItem[] | null;
  chart_unit?: string | null;
  svg_markup?: string | null;
  image_url?: string | null;
  steps?: VisualizationStep[] | null;
  summary?: string;
  source?: string;
}

export interface AgentStepItem {
  label: string;
  durationMs?: number;
  status?: "done" | "error";
}

export interface CameraAnalyzeResponse {
  status: string;
  description: string;
  elements?: Array<{
    element_type: string;
    label: string;
    confidence?: number;
  }>;
  ocr_text?: string;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  timestamp: string;
  toolsUsed?: string[];
  agentSteps?: AgentStepItem[];
  streaming?: boolean;
  visualizationId?: string;
  imageDataUrl?: string;
}

export interface ChatResponse {
  reply: string;
  tools_used: string[];
  metadata?: Record<string, unknown> | null;
  task_state: string;
  session_id: string;
  clarification_pending: boolean;
  needs_reconciliation: boolean;
  visualization_intent?: VisualizationIntent | null;
}

export interface VoiceStatus {
  active: boolean;
  paused: boolean;
  mic_capturing?: boolean;
  state: VoiceState;
  message: string;
  session_id?: string | null;
  owner_client_id?: string | null;
  voice_session_id?: string | null;
  seq?: number;
  audio_level: number;
  wake_word_enabled?: boolean;
  awake?: boolean;
  last_error?: string | null;
}

export interface SessionSummary {
  session_id: string;
  owner_id: string;
  device_id?: string | null;
  title?: string | null;
  status: string;
  started_at: string;
  ended_at?: string | null;
  last_activity_at: string;
  summary?: string | null;
  has_pending_confirmation: boolean;
  updated_at: string;
}

export interface SessionDetail extends SessionSummary {
  history: Array<{
    role: "user" | "assistant";
    content: string;
    session_id?: string | null;
    timestamp: string;
  }>;
  needs_reconciliation: boolean;
}

export interface DeviceSummary {
  device_id: string;
  owner_id: string;
  device_name: string;
  device_type: string;
  platform_os: string;
  status: string;
  connection_status: string;
  is_online: boolean;
  is_current_device: boolean;
  last_seen_at: string;
}

export type BrowserTaskStatus =
  | "idle"
  | "planning"
  | "executing"
  | "paused"
  | "waiting_for_user"
  | "waiting_confirmation"
  | "completed"
  | "failed"
  | "cancelled"
  | "blocked";

export type BrowserConnectionState =
  | "disconnected"
  | "detecting_browser"
  | "awaiting_authorization"
  | "connected"
  | "tab_selected"
  | "controlling"
  | "paused"
  | "reconnecting"
  | "disconnected_after_failure";

export type BrowserConnectionMode =
  | "user_edge_extension"
  | "user_edge_cdp"
  | "managed_profile";

export interface EdgeDetectionStatus {
  cdp_reachable: boolean;
  extension_connected?: boolean;
  extension_id?: string;
  preferred_mode?: string;
  edge_running: boolean;
  cdp_url: string;
  browser_version?: string;
  discovered_tabs: BrowserTabInfo[];
  message: string;
  setup_instructions?: string;
}

export interface BrowserTabInfo {
  tab_id: string;
  url: string;
  title: string;
  is_active: boolean;
  created_at: string;
}

export interface BrowserSearchResultItem {
  index: number;
  title: string;
  subtitle: string;
  url: string;
  element_ref: string;
  price: string;
  rating: string;
}

export interface BrowserTaskState {
  task_id: string;
  session_id: string;
  owner_id: string;
  task_category?: string;
  original_goal: string;
  latest_instruction?: string;
  requested_items?: string[];
  baseline_cart_items?: string[];
  newly_added_items?: string[];
  restaurant_context?: string;
  cart_baseline_captured?: boolean;
  plan_steps: string[];
  current_step_index: number;
  completed_steps: string[];
  pending_steps: string[];
  current_url: string;
  current_title: string;
  active_tab_id?: string | null;
  tabs: BrowserTabInfo[];
  last_search_query: string;
  search_results: BrowserSearchResultItem[];
  selected_options: Record<string, unknown>;
  cart_or_form_state: Record<string, unknown>;
  status: BrowserTaskStatus;
  connection_state?: BrowserConnectionState;
  connection_mode?: BrowserConnectionMode;
  browser_authorized?: boolean;
  control_active?: boolean;
  controlled_tab_id?: string | null;
  controller_role?: "user" | "hey_luck" | string;
  connection_message?: string;
  cdp_endpoint?: string;
  paused_reason?: string;
  needs_reconciliation?: boolean;
  errors: string[];
  recovery_attempts: number;
  pending_confirmation?: {
    tool_name?: string;
    prompt?: string;
    summary?: string;
    arguments?: Record<string, unknown>;
  } | null;
  final_outcome?: string | null;
  last_screenshot_b64?: string | null;
  has_blocker: boolean;
  blocker_reason: string;
  updated_at: string;
}

export type WsServerEvent =
  | { type: "privacy_mode"; mode: PrivacyMode; platform?: string }
  | {
      type: "voice_state";
      state: VoiceState;
      seq?: number;
      voice_session_id?: string | null;
      owner_client_id?: string | null;
      details?: {
        message?: string;
        active?: boolean;
        paused?: boolean;
        mic_capturing?: boolean;
        wake_word_enabled?: boolean;
        awake?: boolean;
      };
    }
  | { type: "audio_level"; level: number; seq?: number; voice_session_id?: string | null }
  | { type: "transcript_user"; text: string; language?: string | null; session_id?: string }
  | {
      type: "assistant_reply";
      text: string;
      tools_used?: string[];
      session_id?: string;
      user_text?: string;
      visualization_intent?: VisualizationIntent | null;
    }
  | {
      type: "tool_call" | "tool_start" | "tool_end";
      tool_name?: string;
      status?: "started" | "running" | "completed" | "failed" | string;
      session_id?: string;
    }
  | {
      type: "permission_request" | "approval_request";
      pending?: boolean;
      session_id?: string;
    }
  | { type: "notification"; title: string; message: string }
  | {
      type: "camera_state";
      state: string;
      active: boolean;
      device?: Record<string, unknown> | null;
      source?: string;
    }
  | {
      type: "camera_capture_request";
      request_id: string;
      session_id?: string | null;
    }
  | {
      type: "browser_state";
      browser_state: BrowserTaskState | null;
      session_id?: string;
      owner_id?: string;
      closed?: boolean;
    }
  | { type: "server_pong"; timestamp: number }
  | { type: "error"; message: string; code?: string };

export type AuthoritativeUIState =
  | "Standby"
  | "Listening"
  | "Thinking"
  | "Speaking"
  | "Mic Off"
  | "Connecting"
  | "Disconnected"
  | "Error";

export function deriveAuthoritativeUIState(params: {
  connectionState: ConnectionState;
  voiceState: VoiceState;
  micCapturing: boolean;
  micExplicitlyOff: boolean;
  isStreamingText: boolean;
}): AuthoritativeUIState {
  const { connectionState, voiceState, micCapturing, micExplicitlyOff, isStreamingText } = params;

  if (connectionState === "offline") return "Disconnected";
  if (connectionState === "connecting" || connectionState === "reconnecting") return "Connecting";
  if (voiceState === "ERROR") return "Error";
  if (voiceState === "SPEAKING") return "Speaking";
  if (
    voiceState === "PROCESSING" ||
    voiceState === "ACTING" ||
    voiceState === "PERFORMING_TASK" ||
    isStreamingText
  ) {
    return "Thinking";
  }
  if (micCapturing && (voiceState === "LISTENING" || voiceState === "STARTING" || voiceState === "INTERRUPTED")) {
    return "Listening";
  }
  if (micExplicitlyOff) return "Mic Off";
  return "Standby";
}

export interface OrbStateFlags {
  permissionPending: boolean;
  isSpeaking: boolean;
  isExecuting: boolean;
  isThinking: boolean;
  isListening: boolean;
}

/** Single unified priority selector driving HeyLuckOrb state (no timers). */
export function deriveOrbState(flags: OrbStateFlags): OrbVisualState {
  if (flags.permissionPending) return "awaiting";
  if (flags.isSpeaking) return "speaking";
  if (flags.isExecuting) return "executing";
  if (flags.isThinking) return "thinking";
  if (flags.isListening) return "listening";
  return "idle";
}

export function mapUIStateToOrb(
  uiState: AuthoritativeUIState,
  options?: {
    voiceState?: VoiceState;
    browserStatus?: BrowserTaskStatus | null;
    hasPendingConfirmation?: boolean;
  }
): OrbVisualState {
  return deriveOrbState({
    permissionPending: Boolean(
      options?.hasPendingConfirmation ||
        options?.browserStatus === "waiting_confirmation" ||
        options?.browserStatus === "waiting_for_user"
    ),
    isSpeaking: uiState === "Speaking",
    isExecuting: Boolean(
      options?.voiceState === "ACTING" ||
        options?.voiceState === "PERFORMING_TASK" ||
        options?.browserStatus === "executing"
    ),
    isThinking: uiState === "Thinking",
    isListening: uiState === "Listening",
  });
}

export function mapVoiceStateToOrb(state: VoiceState, isStreamingText = false): OrbVisualState {
  if (state === "SPEAKING") return "speaking";
  if (state === "ACTING" || state === "PERFORMING_TASK") return "executing";
  if (state === "PROCESSING" || isStreamingText) return "thinking";
  if (state === "LISTENING" || state === "STARTING" || state === "INTERRUPTED") {
    return "listening";
  }
  return "idle";
}
