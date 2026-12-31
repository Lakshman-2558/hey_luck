import React, { useEffect, useRef } from "react";
import {
  Camera,
  CameraOff,
  CheckCircle2,
  History,
  Mic,
  MicOff,
  Plus,
  Send,
  Sparkles,
  Square,
  Volume2,
  VolumeX,
  Wrench,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type {
  AuthoritativeUIState,
  ChatMessage,
  VisualizationSpec,
} from "@/types/assistant";

interface ConversationPanelProps {
  messages: ChatMessage[];
  inputValue: string;
  onInputChange: (val: string) => void;
  onSend: () => void;
  onStopStream: () => void;
  isStreaming: boolean;
  micActive: boolean;
  onToggleMic: () => void;
  ttsEnabled: boolean;
  onToggleTts: () => void;
  onInterruptTts: () => void;
  authoritativeState: AuthoritativeUIState;
  backendConnected: boolean;
  liveTranscript: string;
  sessionTitle: string;
  onNewSession: () => void;
  onOpenSessions: () => void;
  visualizationsById: Record<string, VisualizationSpec>;
  onOpenVisualization: (vizId: string) => void;
  isBlackout: boolean;
  cameraOpen?: boolean;
  onToggleCamera?: () => void;
  composerRef?: React.RefObject<HTMLTextAreaElement | null>;
}

const VISUAL_CODE_FENCE_RE =
  /```(?:svg|mermaid)\b[^\n]*\n[\s\S]*?```|```xml\b[^\n]*\n\s*(?:<\?xml[^>]*>\s*)?<svg\b[\s\S]*?```/gi;

function stripVisualCodeBlocks(content: string): string {
  const cleaned = content.replace(VISUAL_CODE_FENCE_RE, "").replace(/\n{3,}/g, "\n\n").trim();
  return cleaned;
}

function renderFormattedContent(content: string): React.ReactNode {
  const parts = content.split(/(```[\s\S]*?```)/g);
  return parts.map((segment, idx) => {
    if (segment.startsWith("```") && segment.endsWith("```")) {
      const inner = segment.slice(3, -3);
      const firstNewline = inner.indexOf("\n");
      const lang = firstNewline > -1 ? inner.slice(0, firstNewline).trim() : "";
      const code = firstNewline > -1 ? inner.slice(firstNewline + 1) : inner;
      return (
        <pre
          key={idx}
          className="my-2 overflow-x-auto rounded-xl border border-white/[0.14] bg-slate-950/60 p-3 font-mono text-xs leading-relaxed text-sky-100"
        >
          {lang && (
            <div className="mb-1.5 text-[10px] uppercase tracking-wider text-slate-400">
              {lang}
            </div>
          )}
          <code>{code}</code>
        </pre>
      );
    }

    const lines = segment.split("\n");
    return (
      <span key={idx} className="whitespace-pre-wrap break-words">
        {lines.map((line, lIdx) => {
          const inlineParts = line.split(/(`[^`]+`|\*\*[^*]+\*\*)/g);
          return (
            <React.Fragment key={lIdx}>
              {inlineParts.map((tok, tIdx) => {
                if (tok.startsWith("`") && tok.endsWith("`") && tok.length > 2) {
                  return (
                    <code
                      key={tIdx}
                      className="rounded bg-white/[0.1] px-1.5 py-0.5 font-mono text-[12px] text-sky-100"
                    >
                      {tok.slice(1, -1)}
                    </code>
                  );
                }
                if (tok.startsWith("**") && tok.endsWith("**") && tok.length > 4) {
                  return (
                    <strong key={tIdx} className="font-semibold text-white">
                      {tok.slice(2, -2)}
                    </strong>
                  );
                }
                return <React.Fragment key={tIdx}>{tok}</React.Fragment>;
              })}
              {lIdx < lines.length - 1 ? "\n" : null}
            </React.Fragment>
          );
        })}
      </span>
    );
  });
}

export const ConversationPanel: React.FC<ConversationPanelProps> = ({
  messages,
  inputValue,
  onInputChange,
  onSend,
  onStopStream,
  isStreaming,
  micActive,
  onToggleMic,
  ttsEnabled,
  onToggleTts,
  onInterruptTts,
  authoritativeState,
  backendConnected,
  liveTranscript,
  sessionTitle,
  onNewSession,
  onOpenSessions,
  visualizationsById,
  onOpenVisualization,
  isBlackout,
  cameraOpen = false,
  onToggleCamera,
  composerRef,
}) => {
  const scrollEndRef = useRef<HTMLDivElement | null>(null);
  const internalTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const textareaRef = composerRef ?? internalTextareaRef;

  useEffect(() => {
    scrollEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, liveTranscript]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(132, Math.max(40, el.scrollHeight))}px`;
  }, [inputValue, textareaRef]);

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (inputValue.trim() && !isStreaming && !isBlackout && backendConnected) {
        onSend();
      }
    }
  };

  const showConnectionNotice =
    authoritativeState === "Disconnected" || authoritativeState === "Connecting";
  const connectionNoticeText =
    authoritativeState === "Disconnected"
      ? "Backend disconnected"
      : "Connecting to Hey Luck backend…";

  return (
    <aside
      aria-label="Conversation Panel"
      data-testid="conversation-panel"
      className="glass-panel flex h-full w-full min-h-[460px] flex-col overflow-hidden rounded-3xl"
    >
      {/* Session Chat Header */}
      <div className="flex items-center justify-between gap-2 border-b border-[rgba(125,211,252,0.12)] px-4 py-3">
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-[#f0f9ff]">
            {sessionTitle && sessionTitle !== "Today" ? sessionTitle : "Session Chat"}
          </p>
          <p
            data-testid="conversation-subtitle"
            className={`text-[11px] ${
              showConnectionNotice ? "text-rose-300" : "text-slate-400"
            }`}
          >
            {showConnectionNotice ? connectionNoticeText : "Live transcript & tool steps"}
          </p>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <Button
            variant="ghost"
            size="icon-sm"
            title={ttsEnabled ? "Mute voice output" : "Enable voice output"}
            aria-label={ttsEnabled ? "Mute voice output" : "Enable voice output"}
            onClick={onToggleTts}
            className={ttsEnabled ? "text-sky-300" : "text-slate-400"}
          >
            {ttsEnabled ? <Volume2 className="h-4 w-4" /> : <VolumeX className="h-4 w-4" />}
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            title="Conversation history"
            aria-label="Conversation history"
            onClick={onOpenSessions}
          >
            <History className="h-4 w-4" />
          </Button>
          <Button
            variant="secondary"
            size="sm"
            title="New conversation"
            onClick={onNewSession}
            className="h-8 gap-1 rounded-xl px-2.5 text-xs"
          >
            <Plus className="h-3.5 w-3.5" />
            New
          </Button>
        </div>
      </div>

      {/* Scrollable Message Thread */}
      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        {messages.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-2.5 px-4 text-center">
            <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-white/[0.14] bg-white/[0.08] text-sky-200">
              <Sparkles className="h-5 w-5" />
            </div>
            <p className="text-sm font-medium text-slate-50">
              Start a conversation with Hey Luck
            </p>
            <p className="max-w-xs text-xs leading-relaxed text-slate-300">
              Ask a question, say &ldquo;Hey Luck&rdquo; hands-free, or request a diagram, chart, or visual explanation.
            </p>
          </div>
        ) : (
          messages.map((msg) => {
            const isUser = msg.role === "user";
            const isSystem = msg.role === "system";
            const attachedViz = msg.visualizationId
              ? visualizationsById[msg.visualizationId]
              : undefined;

            if (isSystem) {
              return (
                <div key={msg.id} className="flex justify-center">
                  <span className="rounded-full border border-white/[0.12] bg-white/[0.06] px-3 py-1 text-[11px] text-slate-300">
                    {msg.content}
                  </span>
                </div>
              );
            }

            return (
              <div
                key={msg.id}
                data-testid={`message-${msg.role}`}
                className={`flex flex-col ${isUser ? "items-end" : "items-start"}`}
              >
                <div className="mb-1 flex items-center gap-2 px-1 text-[11px] text-slate-400">
                  <span className="font-medium text-slate-200">
                    {isUser ? "You" : "Hey Luck"}
                  </span>
                  <span>{msg.timestamp}</span>
                </div>

                <div
                  className={
                    isUser
                      ? "max-w-[88%] rounded-2xl rounded-tr-sm border border-[rgba(125,211,252,0.24)] bg-[rgba(15,41,58,0.62)] px-3.5 py-2.5 text-[13px] leading-relaxed text-[#f0f9ff] backdrop-blur-md"
                      : "max-w-[92%] rounded-2xl rounded-tl-sm border border-[rgba(125,211,252,0.12)] bg-[rgba(10,26,38,0.58)] px-3.5 py-2.5 text-[13px] leading-relaxed text-[#f0f9ff] backdrop-blur-md"
                  }
                >
                  {msg.imageDataUrl && (
                    <img
                      src={msg.imageDataUrl}
                      alt="Captured camera frame"
                      data-testid="chat-captured-thumbnail"
                      className="mb-2 max-h-40 w-full rounded-xl border border-white/[0.14] object-cover"
                    />
                  )}
                  {(() => {
                    const displayContent =
                      !isUser && attachedViz
                        ? stripVisualCodeBlocks(msg.content) ||
                          (msg.content.trim() ? "Visual displayed in the Visualization Stage." : "")
                        : msg.content;
                    return displayContent ? (
                      renderFormattedContent(displayContent)
                    ) : (
                      <span className="inline-flex items-center gap-1.5 text-xs text-slate-300">
                        <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-sky-300" />
                        <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-indigo-300 [animation-delay:120ms]" />
                        <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-teal-300 [animation-delay:240ms]" />
                      </span>
                    );
                  })()}
                  {msg.streaming && msg.content && (
                    <span className="ml-1 inline-block h-3.5 w-1.5 animate-pulse rounded-sm bg-sky-300 align-middle" />
                  )}
                </div>

                {/* Inline Agent Step Cards (real recorded steps & durations) */}
                {!isUser && Boolean(msg.agentSteps?.length) && (
                  <div className="mt-1.5 flex w-full max-w-[92%] flex-col gap-1">
                    {msg.agentSteps!.map((step, sIdx) => (
                      <div
                        key={`${msg.id}_step_${sIdx}`}
                        className="flex items-center justify-between gap-2 rounded-xl border border-white/[0.1] bg-white/[0.04] px-2.5 py-1.5 text-[11px] text-slate-300"
                      >
                        <span className="flex min-w-0 items-center gap-1.5">
                          <CheckCircle2
                            className={`h-3 w-3 shrink-0 ${
                              step.status === "error" ? "text-rose-400" : "text-emerald-300"
                            }`}
                          />
                          <span className="truncate">{step.label}</span>
                        </span>
                        {typeof step.durationMs === "number" && (
                          <span className="shrink-0 font-mono text-[10px] text-slate-400">
                            {step.durationMs}ms
                          </span>
                        )}
                      </div>
                    ))}
                  </div>
                )}

                {/* Metadata chips: tools used & attached visualization */}
                {!isUser && (Boolean(msg.toolsUsed?.length) || attachedViz) && (
                  <div className="mt-1.5 flex flex-wrap items-center gap-1.5 px-1">
                    {msg.toolsUsed?.map((tool) => (
                      <Badge key={tool} variant="muted" className="text-[10px]">
                        <Wrench className="h-2.5 w-2.5 text-sky-300" />
                        {tool}
                      </Badge>
                    ))}
                    {attachedViz && (
                      <button
                        type="button"
                        onClick={() => onOpenVisualization(attachedViz.id)}
                        className="inline-flex items-center gap-1 rounded-full border border-sky-300/35 bg-sky-400/15 px-2.5 py-0.5 text-[10px] font-medium text-sky-100 transition-colors hover:bg-sky-400/25"
                      >
                        <Sparkles className="h-2.5 w-2.5" />
                        View {attachedViz.title}
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })
        )}

        {/* Real-time live transcription banner */}
        {liveTranscript && (
          <div
            data-testid="live-transcript-banner"
            className="flex flex-col items-end"
          >
            <div className="mb-1 flex items-center gap-1.5 px-1 text-[11px] text-sky-300">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-sky-300" />
              Transcribing…
            </div>
            <div className="max-w-[88%] rounded-2xl rounded-tr-sm border border-sky-300/30 bg-sky-400/10 px-3.5 py-2 text-[13px] italic text-sky-100">
              {liveTranscript}
            </div>
          </div>
        )}

        <div ref={scrollEndRef} />
      </div>

      {/* Bottom Chat Input Dock */}
      <div className="border-t border-[rgba(125,211,252,0.12)] bg-[rgba(7,19,29,0.5)] p-3">
        {isBlackout && (
          <div className="mb-2 rounded-xl border border-rose-400/25 bg-rose-500/10 px-3 py-1.5 text-[11px] text-rose-200">
            BLACKOUT privacy mode is active — microphone, camera, and cloud AI are disabled.
          </div>
        )}

        <div className="flex items-end gap-2 rounded-2xl border border-[rgba(125,211,252,0.14)] bg-[rgba(10,26,38,0.72)] p-2 backdrop-blur-xl transition-colors focus-within:border-[rgba(125,211,252,0.32)] focus-within:ring-1 focus-within:ring-sky-400/20">
          <Button
            type="button"
            variant="secondary"
            size="icon"
            disabled={isBlackout || !backendConnected}
            onClick={onToggleMic}
            title={micActive ? "Put microphone to sleep" : "Start voice listening"}
            aria-label={micActive ? "Mute microphone" : "Start microphone"}
            className={
              micActive
                ? "shrink-0 border-sky-300/45 bg-sky-400/20 text-sky-100 hover:bg-sky-400/30"
                : "shrink-0 border-white/[0.12] bg-white/[0.05] text-slate-300 hover:bg-white/[0.1] hover:text-white"
            }
          >
            {micActive ? <Mic className="h-4 w-4" /> : <MicOff className="h-4 w-4" />}
          </Button>

          {onToggleCamera && (
            <Button
              type="button"
              variant="secondary"
              size="icon"
              disabled={isBlackout || !backendConnected}
              onClick={onToggleCamera}
              title={cameraOpen ? "Stop camera" : "Enable camera"}
              aria-label={cameraOpen ? "Stop camera" : "Enable camera"}
              className={
                cameraOpen
                  ? "shrink-0 border-emerald-400/35 bg-emerald-500/15 text-emerald-200 hover:bg-emerald-500/25"
                  : "shrink-0 border-white/[0.12] bg-white/[0.05] text-slate-300 hover:bg-white/[0.1] hover:text-white"
              }
            >
              {cameraOpen ? <Camera className="h-4 w-4" /> : <CameraOff className="h-4 w-4" />}
            </Button>
          )}

          <textarea
            ref={textareaRef}
            rows={1}
            value={inputValue}
            disabled={isBlackout || !backendConnected}
            onChange={(e) => onInputChange(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={
              !backendConnected
                ? "Waiting for Hey Luck Python backend…"
                : isBlackout
                  ? "Switch out of BLACKOUT mode to chat…"
                  : "Ask Hey Luck anything or request a visual..."
            }
            aria-label="Message Hey Luck"
            className="max-h-[132px] min-h-[38px] flex-1 resize-none bg-transparent py-2 text-sm text-slate-50 placeholder:text-slate-400 focus:outline-none disabled:cursor-not-allowed"
          />

          {authoritativeState === "Speaking" && (
            <Button
              type="button"
              variant="secondary"
              size="icon"
              onClick={onInterruptTts}
              title="Stop speaking"
              aria-label="Stop speaking"
              className="shrink-0 border-amber-400/30 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25"
            >
              <Square className="h-3.5 w-3.5 fill-current" />
            </Button>
          )}

          {isStreaming ? (
            <Button
              type="button"
              variant="destructive"
              size="icon"
              onClick={onStopStream}
              title="Stop response"
              aria-label="Stop response"
              className="shrink-0"
            >
              <Square className="h-3.5 w-3.5 fill-current" />
            </Button>
          ) : (
            <Button
              type="button"
              variant="default"
              size="icon"
              disabled={!inputValue.trim() || isBlackout || !backendConnected}
              onClick={onSend}
              title="Send message"
              aria-label="Send message"
              className="shrink-0 border border-[rgba(125,211,252,0.32)] bg-[#0f293a]/90 text-[#e0f7ff] shadow-[0_4px_14px_rgba(2,132,199,0.2)] hover:border-sky-300/60 hover:bg-[#14374e]"
            >
              <Send className="h-4 w-4" />
            </Button>
          )}
        </div>
      </div>
    </aside>
  );
};
