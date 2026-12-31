import React from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Camera, CameraOff, Globe, Maximize2, Mic, MicOff, Sparkles, WifiOff, X } from "lucide-react";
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
import { CameraWorkspaceView } from "../camera/CameraWorkspaceView";
import { VisualizationWorkspace } from "../visualization/VisualizationWorkspace";
import { HeyLuckOrb } from "../HeyLuckOrb";

interface LeftStageProps {
  orbState: OrbVisualState;
  authoritativeState: AuthoritativeUIState;
  micCapturing: boolean;
  wakeWordEnabled?: boolean;
  isAwake?: boolean;
  backendConnected: boolean;
  isBlackout: boolean;
  statusMessage: string;
  audioLevel: number;
  onOrbClick?: () => void;
  onToggleMic?: () => void;
  onToggleWakeWord?: () => void;
  orbDisabled?: boolean;
  cameraOpen?: boolean;
  cameraAnalyzing?: boolean;
  onToggleCamera?: () => void;
  onCloseCamera?: () => void;
  onCaptureCameraFrame?: (frameDataUrl: string, prompt?: string) => void;
  onRequestCameraRelease?: () => Promise<void> | void;
  captureRequestId?: string | null;
  onFulfillCaptureRequest?: (requestId: string, frameDataUrl: string) => void;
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

export const LeftStage: React.FC<LeftStageProps> = ({
  orbState,
  authoritativeState,
  micCapturing,
  wakeWordEnabled = false,
  isAwake = true,
  backendConnected,
  isBlackout,
  audioLevel,
  onOrbClick,
  onToggleMic,
  onToggleWakeWord,
  orbDisabled = false,
  cameraOpen = false,
  cameraAnalyzing = false,
  onToggleCamera,
  onCloseCamera,
  onCaptureCameraFrame,
  onRequestCameraRelease,
  captureRequestId = null,
  onFulfillCaptureRequest,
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
  const hasActiveBrowser = Boolean(
    browserState &&
      (browserState.status !== "idle" ||
        (browserState.connection_state && browserState.connection_state !== "disconnected") ||
        (browserState.tabs && browserState.tabs.length > 0))
  );
  const showBrowserWorkspace = !visualizationOpen && !cameraOpen && browserWorkspaceOpen;
  const activeStage = visualizationOpen
    ? "visualization"
    : cameraOpen
      ? "camera"
      : showBrowserWorkspace
        ? "browser"
        : "orb";

  const wakeStandbyLabel =
    orbState === "listening" && wakeWordEnabled && !isAwake
      ? 'Say "Hey Luck"'
      : undefined;

  const stageTitle =
    activeStage === "visualization"
      ? "Visualization Stage"
      : activeStage === "camera"
        ? "Live Vision"
        : activeStage === "browser"
          ? "Browser Workspace"
          : "Acoustic Core";

  const syncLabel = !backendConnected
    ? "Offline"
    : authoritativeState === "Connecting"
      ? "Connecting"
      : "Synced";

  return (
    <section
      aria-label="AI Presence and Visualization Workspace"
      className="glass-panel relative flex h-full w-full min-h-[360px] flex-col overflow-hidden rounded-3xl"
    >
      {/* Top-edge subtle glass readout bar */}
      <div className="relative z-20 flex shrink-0 items-center justify-between gap-2 px-5 pt-4">
        <div className="flex items-center gap-2">
          {activeStage === "camera" ? (
            <span
              data-testid="live-vision-badge"
              className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/30 bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-200"
            >
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-400" />
              Live Vision
            </span>
          ) : (
            <span className="text-[11px] font-medium uppercase tracking-[0.14em] text-slate-400">
              {stageTitle}
            </span>
          )}
          {activeStage === "orb" && !visualizationOpen && visualizationSpec && (
            <Button
              variant="secondary"
              size="sm"
              onClick={onRestoreVisualization}
              className="h-7 gap-1.5 rounded-full px-2.5 text-[11px] text-sky-100"
            >
              <Sparkles className="h-3 w-3 text-sky-300" />
              <span className="max-w-[140px] truncate">{visualizationSpec.title}</span>
              <Maximize2 className="h-2.5 w-2.5 text-slate-400" />
            </Button>
          )}
          {activeStage === "orb" && hasActiveBrowser && !browserWorkspaceOpen && onExpandBrowserWorkspace && (
            <Button
              variant="secondary"
              size="sm"
              onClick={onExpandBrowserWorkspace}
              className="h-7 gap-1.5 rounded-full px-2.5 text-[11px] text-sky-100"
            >
              <Globe className="h-3 w-3 text-sky-300" />
              <span className="max-w-[140px] truncate">
                {browserState?.current_title || "Browser"}
              </span>
              <Maximize2 className="h-2.5 w-2.5 text-slate-400" />
            </Button>
          )}
        </div>

        <div className="flex items-center gap-2">
          {activeStage === "visualization" ? (
            <button
              type="button"
              onClick={onCloseVisualization}
              data-testid="back-to-orb-btn"
              className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-white/[0.14] bg-white/[0.08] px-3 py-1 text-xs font-medium text-slate-100 backdrop-blur-md transition-all hover:border-sky-300/35 hover:bg-white/[0.14]"
            >
              <X className="h-3.5 w-3.5" />
              Back to Orb
            </button>
          ) : activeStage === "camera" && onCloseCamera ? (
            <button
              type="button"
              onClick={onCloseCamera}
              data-testid="back-to-orb-btn"
              aria-label="Stop camera and return to orb"
              className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-white/[0.14] bg-white/[0.08] px-3 py-1 text-xs font-medium text-slate-100 backdrop-blur-md transition-all hover:border-rose-300/35 hover:bg-white/[0.14]"
            >
              <X className="h-3.5 w-3.5" />
              Stop Camera
            </button>
          ) : activeStage === "browser" && onMinimizeBrowserWorkspace ? (
            <button
              type="button"
              onClick={onMinimizeBrowserWorkspace}
              data-testid="back-to-orb-btn"
              className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-white/[0.14] bg-white/[0.08] px-3 py-1 text-xs font-medium text-slate-100 backdrop-blur-md transition-all hover:border-sky-300/35 hover:bg-white/[0.14]"
            >
              <X className="h-3.5 w-3.5" />
              Back to Orb
            </button>
          ) : (
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                backendConnected
                  ? "border-emerald-400/25 bg-emerald-500/10 text-emerald-300"
                  : authoritativeState === "Connecting"
                    ? "border-amber-400/25 bg-amber-500/10 text-amber-200"
                    : "border-rose-400/25 bg-rose-500/10 text-rose-200"
              }`}
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  backendConnected
                    ? "bg-emerald-400"
                    : authoritativeState === "Connecting"
                      ? "bg-amber-300 animate-pulse"
                      : "bg-rose-400"
                }`}
              />
              {syncLabel}
            </span>
          )}
        </div>
      </div>

      {/* Non-destructive Layered Hero Stage Container */}
      <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden">
        {/* Acoustic Core radial bloom behind the orb */}
        <div
          aria-hidden="true"
          className={`orb-core-bloom pointer-events-none absolute inset-0 z-0 transition-opacity duration-700 ${
            activeStage === "orb" ? "opacity-100" : "opacity-25"
          }`}
        />

        {/* Layer 1: Precision Orb Layer (stays mounted and smoothly blurs/scales away) */}
        <div
          data-testid="orb-stage"
          aria-hidden={activeStage !== "orb"}
          className={`flex h-full w-full min-h-0 flex-col items-center overflow-y-auto px-5 pb-5 pt-3 transition-all duration-700 ease-out ${
            hasActiveBrowser ? "justify-start gap-3" : "justify-center"
          } ${
            activeStage === "orb"
              ? "relative z-10 scale-100 opacity-100 blur-0"
              : "pointer-events-none absolute inset-0 z-0 scale-90 opacity-0 blur-sm"
          }`}
        >
          {/* Dedicated non-clipping header strip keeps full orb visible when browser card is open */}
          <div className="flex shrink-0 flex-col items-center">
            <HeyLuckOrb
              state={orbState}
              audioLevel={audioLevel}
              compact={hasActiveBrowser}
              statusLabelOverride={wakeStandbyLabel}
              onClick={onOrbClick}
              disabled={orbDisabled}
            />

            {/* Single Clean Mic & Wake Word Control Bar */}
            <div className="mt-4 flex w-full max-w-[340px] flex-wrap items-center justify-center gap-2 border-t border-[rgba(125,211,252,0.12)] pt-3.5 text-center">
            <button
              type="button"
              data-testid="orb-mic-toggle"
              disabled={!backendConnected || isBlackout}
              onClick={onToggleMic}
              aria-pressed={micCapturing}
              aria-label={
                !backendConnected
                  ? "Backend offline"
                  : micCapturing
                    ? "Turn microphone off"
                    : "Turn microphone on"
              }
              className={`inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-full border px-4 py-1.5 text-xs font-medium tracking-wide transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/60 disabled:cursor-not-allowed disabled:opacity-50 ${
                authoritativeState === "Disconnected"
                  ? "border-rose-400/25 bg-rose-500/15 text-rose-200"
                  : micCapturing
                    ? "border-sky-300/45 bg-sky-400/20 text-sky-100 hover:bg-sky-400/25"
                    : "border-white/[0.14] bg-white/[0.06] text-slate-200 hover:border-sky-300/35 hover:bg-white/[0.1] hover:text-white"
              }`}
            >
              {authoritativeState === "Disconnected" ? (
                <>
                  <WifiOff className="h-3.5 w-3.5 shrink-0" />
                  <span>Backend Offline</span>
                </>
              ) : micCapturing ? (
                <>
                  <Mic className="h-3.5 w-3.5 shrink-0 text-sky-200" />
                  <span>Mic On</span>
                </>
              ) : (
                <>
                  <MicOff className="h-3.5 w-3.5 shrink-0 text-slate-300" />
                  <span>Mic Off</span>
                </>
              )}
            </button>

            {onToggleCamera && (
              <button
                type="button"
                data-testid="orb-camera-toggle"
                disabled={!backendConnected || isBlackout}
                onClick={onToggleCamera}
                aria-pressed={cameraOpen}
                aria-label={cameraOpen ? "Stop camera" : "Enable camera"}
                title={cameraOpen ? "Stop camera preview" : "Enable Live Vision camera"}
                className={`inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-full border px-3.5 py-1.5 text-xs font-medium tracking-wide transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/60 disabled:cursor-not-allowed disabled:opacity-50 ${
                  cameraOpen
                    ? "border-emerald-400/35 bg-emerald-500/15 text-emerald-200 hover:bg-emerald-500/20"
                    : "border-white/[0.14] bg-white/[0.06] text-slate-200 hover:border-sky-300/35 hover:bg-white/[0.1] hover:text-white"
                }`}
              >
                {cameraOpen ? (
                  <>
                    <Camera className="h-3.5 w-3.5 shrink-0 text-emerald-300" />
                    <span>Camera On</span>
                  </>
                ) : (
                  <>
                    <CameraOff className="h-3.5 w-3.5 shrink-0 text-slate-300" />
                    <span>Camera</span>
                  </>
                )}
              </button>
            )}

            {onToggleWakeWord && (
              <button
                type="button"
                data-testid="orb-wake-word-toggle"
                disabled={!backendConnected || isBlackout}
                onClick={onToggleWakeWord}
                aria-pressed={wakeWordEnabled}
                title={
                  wakeWordEnabled
                    ? 'Wake word "Hey Luck" active (click to disable)'
                    : 'Enable "Hey Luck" wake word'
                }
                className={`inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-full border px-3.5 py-1.5 text-xs font-medium tracking-wide transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/60 disabled:cursor-not-allowed disabled:opacity-50 ${
                  wakeWordEnabled
                    ? "border-emerald-400/30 bg-emerald-500/15 text-emerald-200 hover:bg-emerald-500/20"
                    : "border-white/[0.12] bg-white/[0.04] text-slate-400 hover:border-white/[0.2] hover:text-slate-200"
                }`}
              >
                <span
                  aria-hidden="true"
                  className={`h-1.5 w-1.5 rounded-full ${
                    wakeWordEnabled ? "bg-emerald-300" : "bg-slate-500"
                  }`}
                />
                <span>Hey Luck {wakeWordEnabled ? "On" : "Off"}</span>
              </button>
            )}
            </div>
          </div>

          {activeStage === "orb" &&
            browserState &&
            (browserState.status !== "idle" ||
              (browserState.connection_state &&
                browserState.connection_state !== "disconnected") ||
              browserState.tabs.length > 0) && (
              <div className="mt-1 w-full max-w-[540px] shrink-0 pb-2">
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

        {/* Layer 2: Visualization / Browser Workspace Layer */}
        <AnimatePresence mode="wait">
          {activeStage === "visualization" && (
            <motion.div
              key="visualization-stage"
              data-testid="visualization-stage"
              initial={{ opacity: 0, y: 18, scale: 0.96 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 18, scale: 0.96 }}
              transition={{ duration: 0.45, ease: [0.22, 1, 0.36, 1] }}
              className="relative z-10 h-full w-full min-h-0 p-3 pt-2"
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
          {activeStage === "camera" && (
            <motion.div
              key="camera-stage"
              data-testid="camera-stage"
              initial={{ opacity: 0, y: 18, scale: 0.96 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 18, scale: 0.96 }}
              transition={{ duration: 0.4, ease: [0.22, 1, 0.36, 1] }}
              className="relative z-10 h-full w-full min-h-0 p-3 pt-2"
            >
              <CameraWorkspaceView
                analyzing={cameraAnalyzing}
                isBlackout={isBlackout}
                onCapture={(frame, prompt) => onCaptureCameraFrame?.(frame, prompt)}
                onRequestHardwareRelease={onRequestCameraRelease}
                captureRequestId={captureRequestId}
                onFulfillCaptureRequest={onFulfillCaptureRequest}
              />
            </motion.div>
          )}
          {activeStage === "browser" && (
            <motion.div
              key="browser-stage"
              data-testid="browser-stage"
              initial={{ opacity: 0, y: 18, scale: 0.96 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 18, scale: 0.96 }}
              transition={{ duration: 0.4, ease: [0.22, 1, 0.36, 1] }}
              className="relative z-10 h-full w-full min-h-0 p-3 pt-2"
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
          )}
        </AnimatePresence>
      </div>

      {/* Bottom-edge horizontal specular reflection sweep */}
      <div
        aria-hidden="true"
        className="stage-bottom-sweep pointer-events-none absolute inset-x-0 bottom-0 z-20 h-px"
      />
    </section>
  );
};
