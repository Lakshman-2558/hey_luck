import React from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Globe, Maximize2, Mic, MicOff, Sparkles, WifiOff } from "lucide-react";
import { Button } from "@/components/ui/button";
import type {
  AuthoritativeUIState,
  BrowserConnectionMode,
  BrowserTaskState,
  EdgeDetectionStatus,
  OrbVisualState,
  VisualizationSpec,
} from "@/types/assistant";
import { BrowserWorkspacePanel } from "../browser/BrowserWorkspacePanel";
import { VisualizationWorkspace } from "../visualization/VisualizationWorkspace";
import { AIOrbCanvas } from "./AIOrbCanvas";

interface LeftStageProps {
  orbState: OrbVisualState;
  authoritativeState: AuthoritativeUIState;
  micCapturing: boolean;
  statusMessage: string;
  audioLevel: number;
  visualizationOpen: boolean;
  visualizationSpec: VisualizationSpec | null;
  visualizationLoading: boolean;
  visualizationError: string | null;
  onCloseVisualization: () => void;
  onMinimizeVisualization: () => void;
  onRestoreVisualization: () => void;
  onRetryVisualization?: () => void;
  browserState?: BrowserTaskState | null;
  edgeStatus?: EdgeDetectionStatus | null;
  browserWorkspaceOpen?: boolean;
  browserActionBusy?: boolean;
  onExpandBrowserWorkspace?: () => void;
  onMinimizeBrowserWorkspace?: () => void;
  onSwitchBrowserTab?: (tabId: string) => void;
  onCloseBrowserTab?: (tabId: string) => void;
  onNavigateBrowser?: (action: "back" | "refresh") => void;
  onSelectBrowserResult?: (reference: string) => void;
  onDetectEdge?: () => void;
  onConnectEdge?: (mode?: BrowserConnectionMode, tabId?: string) => void;
  onDisconnectBrowser?: () => void;
  onStartBrowserControl?: () => void;
  onStopBrowserControl?: () => void;
  onSelectControlledTab?: (tabId: string) => void;
  onPauseBrowser?: () => void;
  onResumeBrowser?: () => void;
  onApproveBrowserConfirmation?: () => void;
  onCancelBrowserConfirmation?: () => void;
  onCloseBrowserSession?: () => void;
}

const AUTH_STATE_META: Record<
  AuthoritativeUIState,
  { label: string; dotClass: string; glowColor: string }
> = {
  Standby: {
    label: "Standby",
    dotClass: "bg-blue-400",
    glowColor: "rgba(59, 130, 246, 0.20)",
  },
  Listening: {
    label: "Listening",
    dotClass: "bg-sky-400 animate-pulse",
    glowColor: "rgba(56, 189, 248, 0.30)",
  },
  Thinking: {
    label: "Thinking",
    dotClass: "bg-violet-400 animate-ping",
    glowColor: "rgba(139, 92, 246, 0.30)",
  },
  Speaking: {
    label: "Speaking",
    dotClass: "bg-indigo-400 animate-pulse",
    glowColor: "rgba(99, 102, 241, 0.34)",
  },
  "Mic Off": {
    label: "Mic Off",
    dotClass: "bg-slate-400",
    glowColor: "rgba(59, 130, 246, 0.14)",
  },
  Connecting: {
    label: "Connecting",
    dotClass: "bg-amber-400 animate-pulse",
    glowColor: "rgba(245, 158, 11, 0.14)",
  },
  Disconnected: {
    label: "Disconnected",
    dotClass: "bg-rose-500",
    glowColor: "rgba(244, 63, 94, 0.14)",
  },
  Error: {
    label: "Error",
    dotClass: "bg-rose-400",
    glowColor: "rgba(244, 63, 94, 0.18)",
  },
};

export const LeftStage: React.FC<LeftStageProps> = ({
  orbState,
  authoritativeState,
  micCapturing,
  statusMessage,
  audioLevel,
  visualizationOpen,
  visualizationSpec,
  visualizationLoading,
  visualizationError,
  onCloseVisualization,
  onMinimizeVisualization,
  onRestoreVisualization,
  onRetryVisualization,
  browserState = null,
  edgeStatus = null,
  browserWorkspaceOpen = false,
  browserActionBusy = false,
  onExpandBrowserWorkspace,
  onMinimizeBrowserWorkspace,
  onSwitchBrowserTab,
  onCloseBrowserTab,
  onNavigateBrowser,
  onSelectBrowserResult,
  onDetectEdge,
  onConnectEdge,
  onDisconnectBrowser,
  onStartBrowserControl,
  onStopBrowserControl,
  onSelectControlledTab,
  onPauseBrowser,
  onResumeBrowser,
  onApproveBrowserConfirmation,
  onCancelBrowserConfirmation,
  onCloseBrowserSession,
}) => {
  const meta = AUTH_STATE_META[authoritativeState];
  const hasActiveBrowser = Boolean(
    browserState &&
      (browserState.status !== "idle" ||
        (browserState.connection_state && browserState.connection_state !== "disconnected") ||
        (browserState.tabs && browserState.tabs.length > 0))
  );
  const showBrowserWorkspace = !visualizationOpen && browserWorkspaceOpen;
  const activeStage = visualizationOpen
    ? "visualization"
    : showBrowserWorkspace
      ? "browser"
      : "orb";

  return (
    <section
      aria-label="AI Presence and Visualization Workspace"
      className="relative flex h-full w-full min-h-0 flex-col overflow-hidden rounded-2xl border border-slate-800/70 bg-[#060918]/80"
    >
      {/* Subtle Futuristic Ambient Radial Lighting */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 transition-all duration-700"
        style={{
          background:
            activeStage !== "orb"
              ? "radial-gradient(circle at 20% 15%, rgba(59,130,246,0.08), transparent 55%), radial-gradient(circle at 85% 85%, rgba(139,92,246,0.07), transparent 50%)"
              : `radial-gradient(circle at 50% 47%, ${meta.glowColor}, transparent 60%), radial-gradient(circle at 30% 24%, rgba(124,58,237,0.11), transparent 52%)`,
        }}
      />

      {/* Restorable Minimized Chips */}
      {activeStage === "orb" &&
        ((!visualizationOpen && visualizationSpec) || (hasActiveBrowser && !browserWorkspaceOpen)) && (
          <div className="absolute left-4 top-4 z-20 flex flex-wrap items-center gap-2">
            {!visualizationOpen && visualizationSpec && (
              <Button
                variant="secondary"
                size="sm"
                onClick={onRestoreVisualization}
                className="glass-subtle h-8 gap-2 rounded-full border-blue-500/30 px-3 text-xs text-blue-100 hover:border-blue-400/50"
              >
                <Sparkles className="h-3.5 w-3.5 text-blue-400" />
                <span className="max-w-[180px] truncate">{visualizationSpec.title}</span>
                <Maximize2 className="h-3 w-3 text-slate-400" />
              </Button>
            )}
            {hasActiveBrowser && !browserWorkspaceOpen && onExpandBrowserWorkspace && (
              <Button
                variant="secondary"
                size="sm"
                onClick={onExpandBrowserWorkspace}
                className="glass-subtle h-8 gap-2 rounded-full border-sky-500/30 px-3 text-xs text-sky-100 hover:border-sky-400/50"
              >
                <Globe className="h-3.5 w-3.5 text-sky-400" />
                <span className="max-w-[180px] truncate">
                  {browserState?.current_title || "Browser Workspace"}
                </span>
                <Maximize2 className="h-3 w-3 text-slate-400" />
              </Button>
            )}
          </div>
        )}

      <AnimatePresence mode="wait">
        {activeStage === "orb" ? (
          <motion.div
            key="orb-stage"
            data-testid="orb-stage"
            initial={{ opacity: 0, y: -90, scale: 0.78 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -140, scale: 0.72 }}
            transition={{ duration: 0.42, ease: [0.22, 1, 0.36, 1] }}
            className={`relative z-10 flex h-full w-full min-h-0 flex-col items-center overflow-y-auto p-5 ${
              hasActiveBrowser ? "justify-between gap-2 pt-14" : "justify-center"
            }`}
          >
            {/* Main Interactive Holographic Three.js AI Orb */}
            <div
              className={`relative flex w-full max-w-[460px] shrink-0 items-center justify-center ${
                hasActiveBrowser
                  ? "h-[190px] sm:h-[240px]"
                  : "h-[320px] flex-1 sm:h-[380px] lg:h-[440px]"
              }`}
            >
              <AIOrbCanvas
                state={orbState}
                audioLevel={audioLevel}
                paused={activeStage !== "orb"}
              />
            </div>

            {/* Authoritative Assistant & Microphone Status Readouts */}
            <div className="mt-2 flex w-full flex-col items-center gap-2 text-center">
              <div className="flex flex-wrap items-center justify-center gap-2">
                <div
                  data-testid="assistant-status-pill"
                  className="glass-subtle inline-flex items-center gap-2 rounded-full px-3.5 py-1.5"
                >
                  <span className="relative flex h-2 w-2">
                    <span className={`inline-flex h-2 w-2 rounded-full ${meta.dotClass}`} />
                  </span>
                  <span className="text-xs font-medium tracking-wide text-slate-100">
                    {meta.label}
                  </span>
                  {statusMessage && statusMessage !== meta.label && (
                    <span className="max-w-[220px] truncate text-[11px] text-slate-400">
                      • {statusMessage}
                    </span>
                  )}
                </div>

                <div
                  data-testid="mic-status-pill"
                  className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-[11px] font-medium ${
                    authoritativeState === "Disconnected"
                      ? "border-rose-500/30 bg-rose-500/10 text-rose-200"
                      : micCapturing
                        ? "border-sky-500/35 bg-sky-500/15 text-sky-200"
                        : "border-slate-700/60 bg-slate-900/65 text-slate-400"
                  }`}
                >
                  {authoritativeState === "Disconnected" ? (
                    <>
                      <WifiOff className="h-3 w-3" />
                      <span>Backend Offline</span>
                    </>
                  ) : micCapturing ? (
                    <>
                      <Mic className="h-3 w-3 text-sky-300" />
                      <span>Mic Capturing</span>
                    </>
                  ) : (
                    <>
                      <MicOff className="h-3 w-3" />
                      <span>Mic Off</span>
                    </>
                  )}
                </div>
              </div>

              {/* Real Audio Activity Meter (only reacts to real mic/TTS audio) */}
              <div
                aria-hidden="true"
                className="flex h-3 items-center gap-1 opacity-75"
              >
                {[0.25, 0.55, 0.85, 1, 0.85, 0.55, 0.25].map((weight, i) => {
                  const active = orbState === "listening" || orbState === "speaking";
                  const h = !active ? 3 : Math.max(3, Math.round(3 + audioLevel * weight * 11));
                  return (
                    <span
                      key={i}
                      className="w-1 rounded-full bg-gradient-to-t from-blue-500 to-violet-400 transition-all duration-75"
                      style={{ height: `${h}px` }}
                    />
                  );
                })}
              </div>

              {browserState &&
                (browserState.status !== "idle" ||
                  (browserState.connection_state &&
                    browserState.connection_state !== "disconnected") ||
                  browserState.tabs.length > 0) && (
                <div className="mt-2 w-full max-w-[540px]">
                  <BrowserWorkspacePanel
                    browserState={browserState}
                    edgeStatus={edgeStatus}
                    mode="compact"
                    actionBusy={browserActionBusy}
                    onExpandWorkspace={onExpandBrowserWorkspace}
                    onSwitchTab={onSwitchBrowserTab}
                    onCloseTab={onCloseBrowserTab}
                    onNavigate={onNavigateBrowser}
                    onSelectResult={onSelectBrowserResult}
                    onDetectEdge={onDetectEdge}
                    onConnectEdge={onConnectEdge}
                    onDisconnectBrowser={onDisconnectBrowser}
                    onStartControl={onStartBrowserControl}
                    onStopControl={onStopBrowserControl}
                    onSelectControlledTab={onSelectControlledTab}
                    onPauseBrowser={onPauseBrowser}
                    onResumeBrowser={onResumeBrowser}
                    onApproveConfirmation={() => onApproveBrowserConfirmation?.()}
                    onCancelConfirmation={() => onCancelBrowserConfirmation?.()}
                    onCloseBrowser={() => onCloseBrowserSession?.()}
                  />
                </div>
              )}
            </div>
          </motion.div>
        ) : activeStage === "browser" ? (
          <motion.div
            key="browser-stage"
            data-testid="browser-stage"
            initial={{ opacity: 0, y: 24, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 20, scale: 0.97 }}
            transition={{ duration: 0.35, ease: [0.22, 1, 0.36, 1] }}
            className="relative z-10 h-full w-full min-h-0 p-3"
          >
            <BrowserWorkspacePanel
              browserState={browserState}
              edgeStatus={edgeStatus}
              mode="workspace"
              actionBusy={browserActionBusy}
              onMinimizeWorkspace={onMinimizeBrowserWorkspace}
              onSwitchTab={onSwitchBrowserTab}
              onCloseTab={onCloseBrowserTab}
              onNavigate={onNavigateBrowser}
              onSelectResult={onSelectBrowserResult}
              onDetectEdge={onDetectEdge}
              onConnectEdge={onConnectEdge}
              onDisconnectBrowser={onDisconnectBrowser}
              onStartControl={onStartBrowserControl}
              onStopControl={onStopBrowserControl}
              onSelectControlledTab={onSelectControlledTab}
              onPauseBrowser={onPauseBrowser}
              onResumeBrowser={onResumeBrowser}
              onApproveConfirmation={() => onApproveBrowserConfirmation?.()}
              onCancelConfirmation={() => onCancelBrowserConfirmation?.()}
              onCloseBrowser={() => onCloseBrowserSession?.()}
            />
          </motion.div>
        ) : (
          <motion.div
            key="visualization-stage"
            data-testid="visualization-stage"
            initial={{ opacity: 0, y: 28, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 24, scale: 0.97 }}
            transition={{ duration: 0.38, ease: [0.22, 1, 0.36, 1] }}
            className="relative z-10 h-full w-full p-3"
          >
            <VisualizationWorkspace
              spec={visualizationSpec}
              loading={visualizationLoading}
              error={visualizationError}
              onClose={onCloseVisualization}
              onMinimize={onMinimizeVisualization}
              onRetry={onRetryVisualization}
            />
          </motion.div>
        )}
      </AnimatePresence>
    </section>
  );
};
