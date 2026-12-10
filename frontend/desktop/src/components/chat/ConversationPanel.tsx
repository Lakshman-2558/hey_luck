import React, { useEffect, useRef } from "react";
import {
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
          className="my-2 overflow-x-auto rounded-xl border border-slate-700/60 bg-slate-950/80 p-3 font-mono text-xs leading-relaxed text-blue-100"
        >
          {lang && (
            <div className="mb-1.5 text-[10px] uppercase tracking-wider text-slate-500">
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
                      className="rounded bg-slate-800/90 px-1.5 py-0.5 font-mono text-[12px] text-blue-200"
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
}) => {
  const scrollEndRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    scrollEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, liveTranscript]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(132, Math.max(40, el.scrollHeight))}px`;
  }, [inputValue]);

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (inputValue.trim() && !isStreaming && !isBlackout && backendConnected) {
        onSend();
      }
    }
  };

  const subtitleText =
    authoritativeState === "Disconnected"
      ? "Backend disconnected"
      : authoritativeState === "Connecting"
        ? "Connecting to Hey Luck backend…"
        : authoritativeState === "Speaking"
          ? "Speaking response…"
          : authoritativeState === "Thinking"
            ? "Hey Luck is thinking…"
            : authoritativeState === "Listening"
              ? "Listening • Real-time voice active"
              : authoritativeState === "Error"
                ? "Attention required"
                : "Standby • Text & Voice ready";

  return (
    <aside
      aria-label="Conversation Panel"
      data-testid="conversation-panel"
      className="glass-panel flex h-full w-full flex-col overflow-hidden rounded-2xl"
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 px-4 py-3">
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-slate-100">
            {sessionTitle || "Today"}
          </p>
          <p data-testid="conversation-subtitle" className="text-[11px] text-slate-400">
            {subtitleText}
          </p>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <Button
            variant="ghost"
            size="icon-sm"
            title={ttsEnabled ? "Mute voice output" : "Enable voice output"}
            aria-label={ttsEnabled ? "Mute voice output" : "Enable voice output"}
            onClick={onToggleTts}
            className={ttsEnabled ? "text-blue-300" : "text-slate-500"}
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
            className="h-8 gap-1 px-2.5 text-xs"
          >
            <Plus className="h-3.5 w-3.5" />
            New
          </Button>
        </div>
      </div>

      {/* Scrollable Message Thread */}
      <div className="flex-1 space-y-3.5 overflow-y-auto px-4 py-4">
        {messages.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-2 px-4 text-center">
            <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-blue-500/10 text-blue-300 ring-1 ring-blue-500/25">
              <Sparkles className="h-5 w-5" />
            </div>
            <p className="text-sm font-medium text-slate-200">
              Start a conversation with Hey Luck
            </p>
            <p className="max-w-xs text-xs leading-relaxed text-slate-400">
              Ask a question, speak hands-free, or request a diagram, chart, architecture, or visual explanation.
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
                  <span className="rounded-full border border-slate-800 bg-slate-900/70 px-3 py-1 text-[11px] text-slate-400">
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
                  <span className="font-medium text-slate-300">
                    {isUser ? "You" : "Hey Luck"}
                  </span>
                  <span>{msg.timestamp}</span>
                </div>

                <div
                  className={
                    isUser
                      ? "max-w-[88%] rounded-2xl rounded-tr-sm border border-blue-400/25 bg-gradient-to-br from-blue-600/35 to-indigo-600/30 px-3.5 py-2.5 text-[13px] leading-relaxed text-slate-50 shadow-sm"
                      : "max-w-[92%] rounded-2xl rounded-tl-sm border border-slate-700/50 bg-slate-900/70 px-3.5 py-2.5 text-[13px] leading-relaxed text-slate-100 shadow-sm"
                  }
                >
                  {msg.content ? (
                    renderFormattedContent(msg.content)
                  ) : (
                    <span className="inline-flex items-center gap-1.5 text-xs text-slate-400">
                      <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-blue-400" />
                      <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-indigo-400 [animation-delay:120ms]" />
                      <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-violet-400 [animation-delay:240ms]" />
                    </span>
                  )}
                  {msg.streaming && msg.content && (
                    <span className="ml-1 inline-block h-3.5 w-1.5 animate-pulse rounded-sm bg-blue-400 align-middle" />
                  )}
                </div>

                {/* Metadata chips: tools used & attached visualization */}
                {!isUser && (Boolean(msg.toolsUsed?.length) || attachedViz) && (
                  <div className="mt-1.5 flex flex-wrap items-center gap-1.5 px-1">
                    {msg.toolsUsed?.map((tool) => (
                      <Badge key={tool} variant="muted" className="text-[10px]">
                        <Wrench className="h-2.5 w-2.5 text-blue-300" />
                        {tool}
                      </Badge>
                    ))}
                    {attachedViz && (
                      <button
                        type="button"
                        onClick={() => onOpenVisualization(attachedViz.id)}
                        className="inline-flex items-center gap-1 rounded-full border border-violet-500/35 bg-violet-500/15 px-2.5 py-0.5 text-[10px] font-medium text-violet-200 transition-colors hover:bg-violet-500/25"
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
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-sky-400" />
              Transcribing…
            </div>
            <div className="max-w-[88%] rounded-2xl rounded-tr-sm border border-sky-400/30 bg-sky-500/10 px-3.5 py-2 text-[13px] italic text-sky-100">
              {liveTranscript}
            </div>
          </div>
        )}

        <div ref={scrollEndRef} />
      </div>

      {/* Bottom Composer */}
      <div className="border-t border-slate-800/80 bg-[#070b1b]/80 p-3">
        {isBlackout && (
          <div className="mb-2 rounded-xl border border-rose-500/35 bg-rose-500/10 px-3 py-1.5 text-[11px] text-rose-200">
            BLACKOUT privacy mode is active — microphone, camera, and cloud AI are disabled.
          </div>
        )}

        <div className="flex items-end gap-2 rounded-2xl border border-slate-700/70 bg-slate-900/75 p-2 transition-colors focus-within:border-blue-500/60 focus-within:ring-1 focus-within:ring-blue-500/30">
          <Button
            type="button"
            variant={micActive ? "default" : "secondary"}
            size="icon"
            disabled={isBlackout || !backendConnected}
            onClick={onToggleMic}
            title={micActive ? "Put microphone to sleep" : "Start voice listening"}
            aria-label={micActive ? "Mute microphone" : "Start microphone"}
            className={
              micActive
                ? "shrink-0 bg-gradient-to-br from-sky-500 to-blue-600 text-white shadow-md shadow-sky-500/25"
                : "shrink-0 text-slate-300"
            }
          >
            {micActive ? <Mic className="h-4 w-4" /> : <MicOff className="h-4 w-4" />}
          </Button>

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
                  : "Ask Hey Luck anything, or request a diagram / chart…"
            }
            aria-label="Message Hey Luck"
            className="max-h-[132px] min-h-[38px] flex-1 resize-none bg-transparent py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none disabled:cursor-not-allowed"
          />

          {authoritativeState === "Speaking" && (
            <Button
              type="button"
              variant="secondary"
              size="icon"
              onClick={onInterruptTts}
              title="Stop speaking"
              aria-label="Stop speaking"
              className="shrink-0 border-amber-500/30 text-amber-300 hover:bg-amber-500/15"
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
              className="shrink-0"
            >
              <Send className="h-4 w-4" />
            </Button>
          )}
        </div>
      </div>
    </aside>
  );
};
