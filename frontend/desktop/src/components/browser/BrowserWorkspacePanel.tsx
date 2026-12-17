import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Globe,
  Layers,
  Loader2,
  Maximize2,
  Minimize2,
  Monitor,
  Pause,
  Play,
  Plug,
  Power,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  ShoppingCart,
  Square,
  Store,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type {
  BrowserConnectionMode,
  BrowserTaskState,
  EdgeDetectionStatus,
} from "@/types/assistant";

interface BrowserWorkspacePanelProps {
  browserState: BrowserTaskState | null;
  edgeStatus?: EdgeDetectionStatus | null;
  mode?: "compact" | "workspace";
  actionBusy?: boolean;
  onApproveConfirmation: () => void;
  onCancelConfirmation: () => void;
  onCloseBrowser: () => void;
  onExpandWorkspace?: () => void;
  onMinimizeWorkspace?: () => void;
  onSwitchTab?: (tabId: string) => void;
  onCloseTab?: (tabId: string) => void;
  onNavigate?: (action: "back" | "refresh") => void;
  onSelectResult?: (reference: string) => void;
  onDetectEdge?: () => void;
  onConnectEdge?: (mode?: BrowserConnectionMode, tabId?: string) => void;
  onDisconnectBrowser?: () => void;
  onStartControl?: () => void;
  onStopControl?: () => void;
  onSelectControlledTab?: (tabId: string) => void;
  onPauseBrowser?: () => void;
  onResumeBrowser?: () => void;
}

const STATUS_BADGE_MAP: Record<string, { label: string; className: string }> = {
  executing: {
    label: "Executing",
    className: "border-sky-500/40 bg-sky-500/15 text-sky-200",
  },
  planning: {
    label: "Planning",
    className: "border-violet-500/40 bg-violet-500/15 text-violet-200",
  },
  waiting_confirmation: {
    label: "Confirm Required",
    className: "border-amber-400/50 bg-amber-500/20 text-amber-200",
  },
  waiting_for_user: {
    label: "Waiting Input",
    className: "border-amber-400/40 bg-amber-500/15 text-amber-200",
  },
  paused: {
    label: "Paused",
    className: "border-amber-500/35 bg-amber-500/10 text-amber-200",
  },
  blocked: {
    label: "Blocked",
    className: "border-rose-500/50 bg-rose-500/20 text-rose-200",
  },
  completed: {
    label: "Completed",
    className: "border-emerald-500/40 bg-emerald-500/15 text-emerald-200",
  },
  failed: {
    label: "Failed",
    className: "border-rose-500/40 bg-rose-500/15 text-rose-200",
  },
  cancelled: {
    label: "Cancelled",
    className: "border-slate-500/40 bg-slate-600/20 text-slate-300",
  },
  idle: {
    label: "Idle",
    className: "border-slate-600/40 bg-slate-800/40 text-slate-300",
  },
};

const CONNECTION_BADGE_MAP: Record<string, { label: string; className: string }> = {
  disconnected: {
    label: "Edge Disconnected",
    className: "border-slate-600/40 bg-slate-800/50 text-slate-300",
  },
  detecting_browser: {
    label: "Detecting Edge",
    className: "border-amber-400/40 bg-amber-500/15 text-amber-200",
  },
  awaiting_authorization: {
    label: "Awaiting Authorization",
    className: "border-amber-400/50 bg-amber-500/20 text-amber-200",
  },
  connected: {
    label: "Edge Connected",
    className: "border-emerald-500/40 bg-emerald-500/15 text-emerald-200",
  },
  tab_selected: {
    label: "Tab Selected",
    className: "border-sky-500/40 bg-sky-500/15 text-sky-200",
  },
  controlling: {
    label: "Hey Luck Controlling",
    className: "border-violet-500/50 bg-violet-500/20 text-violet-200",
  },
  paused: {
    label: "Paused",
    className: "border-amber-500/40 bg-amber-500/15 text-amber-200",
  },
  reconnecting: {
    label: "Reconnecting",
    className: "border-amber-400/40 bg-amber-500/15 text-amber-200",
  },
  disconnected_after_failure: {
    label: "Connection Lost",
    className: "border-rose-500/50 bg-rose-500/20 text-rose-200",
  },
};

export function resolveScreenshotDataUrl(raw?: string | null): string | null {
  const cleaned = (raw || "").trim();
  if (!cleaned) return null;
  if (cleaned.startsWith("data:image/")) {
    return cleaned;
  }
  if (cleaned.startsWith("iVBOR")) {
    return `data:image/png;base64,${cleaned}`;
  }
  if (cleaned.startsWith("UklGR")) {
    return `data:image/webp;base64,${cleaned}`;
  }
  return `data:image/jpeg;base64,${cleaned}`;
}

function formatTabLabel(title?: string, url?: string, index = 0): string {
  const t = (title || "").trim();
  if (t) return t;
  const u = (url || "").trim();
  if (u && u !== "about:blank") {
    try {
      return new URL(u).hostname;
    } catch {
      return u;
    }
  }
  return `Tab ${index + 1}`;
}

export const BrowserWorkspacePanel: React.FC<BrowserWorkspacePanelProps> = ({
  browserState,
  edgeStatus = null,
  mode = "compact",
  actionBusy = false,
  onApproveConfirmation,
  onCancelConfirmation,
  onCloseBrowser,
  onExpandWorkspace,
  onMinimizeWorkspace,
  onSwitchTab,
  onCloseTab,
  onNavigate,
  onSelectResult,
  onDetectEdge: _onDetectEdge,
  onConnectEdge,
  onDisconnectBrowser,
  onStartControl,
  onStopControl,
  onSelectControlledTab,
  onPauseBrowser,
  onResumeBrowser,
}) => {
  const [expandedDetails, setExpandedDetails] = useState<boolean>(false);
  const [zoom, setZoom] = useState<number>(1);
  const [imgError, setImgError] = useState<boolean>(false);

  const isWorkspace = mode === "workspace";
  const effectiveStatus = browserState?.status || "idle";
  const badgeMeta = STATUS_BADGE_MAP[effectiveStatus] || STATUS_BADGE_MAP.idle;
  const connState = browserState?.connection_state;
  const connBadgeMeta = connState ? CONNECTION_BADGE_MAP[connState] || null : null;
  const isAuthorized = Boolean(browserState?.browser_authorized);
  const isHeyLuckControlling = Boolean(
    browserState?.control_active ||
      browserState?.controller_role === "hey_luck" ||
      connState === "controlling"
  );
  const isPaused = effectiveStatus === "paused" || connState === "paused";
  const isConfirming = effectiveStatus === "waiting_confirmation";
  const isBusy = effectiveStatus === "executing" || effectiveStatus === "planning";
  const showConnectionPrompt = Boolean(
    !browserState ||
      connState === "awaiting_authorization" ||
      connState === "disconnected_after_failure" ||
      connState === "reconnecting" ||
      (connState === "disconnected" && onConnectEdge)
  );

  const screenshotSrc = resolveScreenshotDataUrl(browserState?.last_screenshot_b64);

  useEffect(() => {
    setImgError(false);
  }, [browserState?.last_screenshot_b64]);

  const cartEntries = Object.entries(browserState?.cart_or_form_state || {}).filter(
    ([, val]) => val !== null && val !== undefined && String(val).trim() !== ""
  );
  const selectedEntries = Object.entries(browserState?.selected_options || {});
  const requestedItems = browserState?.requested_items || [];
  const baselineCartItems = browserState?.baseline_cart_items || [];
  const newlyAddedItems = browserState?.newly_added_items || [];
  const pendingSteps = browserState?.pending_steps || [];
  const recoveryAttempts = browserState?.recovery_attempts || 0;
  const lastError =
    browserState && browserState.errors.length > 0
      ? browserState.errors[browserState.errors.length - 1]
      : null;

  const renderViewportPreview = (compactView: boolean) => {
    if (!screenshotSrc || imgError) {
      return (
        <div
          data-testid="browser-preview-placeholder"
          className={`flex w-full flex-col items-center justify-center rounded-xl border border-dashed border-slate-700/80 bg-[#030712]/80 px-4 text-center ${
            compactView ? "min-h-[120px] py-4" : "min-h-[260px] flex-1 py-8"
          }`}
        >
          {isBusy || actionBusy ? (
            <>
              <Loader2 className="mb-2 h-5 w-5 animate-spin text-sky-400" />
              <p className="text-xs font-medium text-slate-200">Capturing live browser page…</p>
              <p className="mt-0.5 text-[11px] text-slate-400">
                Waiting for page render to settle.
              </p>
            </>
          ) : (
            <>
              <Monitor className="mb-2 h-5 w-5 text-slate-500" />
              <p className="text-xs font-medium text-slate-300">
                {imgError ? "Preview image could not be decoded" : "Live preview unavailable yet"}
              </p>
              {onNavigate && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={actionBusy}
                  onClick={() => onNavigate("refresh")}
                  className="mt-2 h-7 border-slate-700 bg-slate-900/80 px-2.5 text-[11px] text-slate-200 hover:bg-slate-800"
                >
                  <RefreshCw className="mr-1.5 h-3 w-3" />
                  Refresh Preview
                </Button>
              )}
            </>
          )}
        </div>
      );
    }

    if (compactView) {
      return (
        <div
          data-testid="browser-preview-viewport"
          className="flex w-full items-center justify-center overflow-hidden rounded-xl border border-slate-700/75 bg-[#030712] p-1.5"
        >
          <img
            src={screenshotSrc}
            alt="Browser page preview"
            onError={() => setImgError(true)}
            className="max-h-56 w-full rounded-lg object-contain"
          />
        </div>
      );
    }

    return (
      <div
        data-testid="browser-preview-viewport"
        className="relative flex min-h-[240px] flex-1 items-center justify-center overflow-auto rounded-xl border border-slate-800/90 bg-[#030712] p-2"
      >
        {actionBusy && (
          <div className="pointer-events-none absolute right-3 top-3 z-10 inline-flex items-center gap-1.5 rounded-full border border-sky-500/40 bg-slate-950/90 px-2.5 py-1 text-[11px] text-sky-200 shadow-lg">
            <Loader2 className="h-3 w-3 animate-spin" />
            Syncing…
          </div>
        )}
        <img
          src={screenshotSrc}
          alt="Browser page preview"
          onError={() => setImgError(true)}
          style={
            zoom === 1
              ? undefined
              : {
                  transform: `scale(${zoom})`,
                  transformOrigin: "center center",
                }
          }
          className="max-h-full max-w-full rounded-lg object-contain shadow-md transition-transform duration-150"
        />
      </div>
    );
  };

  const renderTabStrip = () => {
    const tabs =
      browserState && browserState.tabs.length > 0
        ? browserState.tabs
        : edgeStatus?.discovered_tabs || [];
    if (!tabs.length) return null;
    return (
      <div
        role="tablist"
        aria-label="Open browser tabs"
        className="flex items-center gap-1.5 overflow-x-auto pb-0.5"
      >
        {tabs.map((tab, idx) => {
          const isControlled = Boolean(
            browserState?.controlled_tab_id && tab.tab_id === browserState.controlled_tab_id
          );
          const isActive =
            isControlled ||
            tab.is_active ||
            (Boolean(browserState?.active_tab_id) && tab.tab_id === browserState?.active_tab_id);
          const label = formatTabLabel(tab.title, tab.url, idx);
          return (
            <div
              key={tab.tab_id}
              className={`group flex max-w-[230px] shrink-0 items-center gap-1 rounded-lg border px-2 py-1 text-[11px] transition-colors ${
                isActive
                  ? "border-sky-500/50 bg-sky-500/15 text-sky-100 shadow-sm"
                  : "border-slate-800 bg-slate-900/75 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              }`}
            >
              <button
                type="button"
                role="tab"
                aria-selected={isActive}
                disabled={actionBusy || !onSwitchTab || !browserState}
                onClick={() => onSwitchTab?.(tab.tab_id)}
                title={tab.url || label}
                className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
              >
                <span
                  className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                    isControlled
                      ? "bg-emerald-400"
                      : isActive
                        ? "bg-sky-400"
                        : "bg-slate-600"
                  }`}
                />
                <span className="truncate font-medium">{label}</span>
                {isControlled && (
                  <span className="shrink-0 rounded bg-emerald-500/20 px-1 py-0.5 text-[9px] font-medium text-emerald-200">
                    Controlled
                  </span>
                )}
              </button>
              {!isControlled && browserState && isAuthorized && onSelectControlledTab && (
                <button
                  type="button"
                  disabled={actionBusy}
                  onClick={() => onSelectControlledTab(tab.tab_id)}
                  aria-label={`Authorize tab ${label}`}
                  title={`Authorize Hey Luck to control ${label}`}
                  className="shrink-0 rounded bg-sky-500/20 px-1.5 py-0.5 text-[9px] font-medium text-sky-200 hover:bg-sky-500/35"
                >
                  Authorize
                </button>
              )}
              {onCloseTab && browserState && tabs.length > 1 && (
                <button
                  type="button"
                  disabled={actionBusy}
                  onClick={() => onCloseTab(tab.tab_id)}
                  aria-label={`Close tab ${label}`}
                  title={`Close tab ${label}`}
                  className="rounded p-0.5 text-slate-400 hover:bg-rose-500/20 hover:text-rose-300"
                >
                  <X className="h-2.5 w-2.5" />
                </button>
              )}
            </div>
          );
        })}
      </div>
    );
  };

  const renderConnectionCard = () => {
    if (!showConnectionPrompt) return null;
    const isFailure = connState === "disconnected_after_failure";
    const statusMsg =
      browserState?.connection_message ||
      "Uses Hey Luck's single persistent Microsoft Edge profile so your logins stay saved across all conversations.";
    return (
      <div
        data-testid="browser-connection-card"
        className={`rounded-xl border p-3 text-[11px] ${
          isFailure
            ? "border-rose-500/40 bg-rose-500/10 text-rose-100"
            : "border-sky-500/35 bg-sky-500/10 text-slate-200"
        }`}
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0 flex-1 space-y-1">
            <p className="font-semibold text-slate-100">
              {isFailure ? "Browser Connection Lost" : "Hey Luck Persistent Edge"}
            </p>
            <p className="text-slate-300">{statusMsg}</p>
          </div>
          {onConnectEdge && (
            <Button
              type="button"
              size="sm"
              disabled={actionBusy}
              onClick={() => onConnectEdge("managed_profile")}
              className="h-7 shrink-0 bg-sky-600 px-2.5 text-[11px] text-white hover:bg-sky-500"
            >
              <Plug className="mr-1.5 h-3 w-3" />
              {isFailure ? "Reconnect Browser" : "Open Browser"}
            </Button>
          )}
        </div>
      </div>
    );
  };

  const renderControlButtons = () => {
    if (!browserState) return null;
    const hasLifecycleActions = Boolean(
      onStartControl || onStopControl || onPauseBrowser || onResumeBrowser || onDisconnectBrowser
    );
    if (!hasLifecycleActions) return null;
    const connModeLabel =
      browserState.connection_mode === "user_edge_extension"
        ? "Edge Extension"
        : browserState.connection_mode === "user_edge_cdp"
          ? "Edge CDP"
          : "Persistent Edge";
    return (
      <div className="flex flex-wrap items-center gap-1.5">
        <span
          data-testid="browser-connection-mode-badge"
          className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900/80 px-2 py-0.5 text-[10px] font-medium text-slate-300"
        >
          {connModeLabel}
        </span>
        {isAuthorized && (
          <span
            data-testid="browser-controller-badge"
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-medium ${
              isHeyLuckControlling
                ? "border-violet-500/45 bg-violet-500/15 text-violet-200"
                : "border-emerald-500/35 bg-emerald-500/10 text-emerald-200"
            }`}
          >
            <ShieldCheck className="h-2.5 w-2.5" />
            {isHeyLuckControlling ? "Hey Luck Controlling" : "User-Controlled"}
          </span>
        )}
        {onStartControl &&
          isAuthorized &&
          !isHeyLuckControlling &&
          !isPaused &&
          Boolean(browserState.controlled_tab_id || browserState.active_tab_id) && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={actionBusy}
              onClick={onStartControl}
              aria-label="Start browser control"
              className="h-6 border-emerald-500/45 bg-emerald-500/15 px-2 text-[10px] text-emerald-200 hover:bg-emerald-500/25"
            >
              <Play className="mr-1 h-2.5 w-2.5" />
              Start Control
            </Button>
          )}
        {onStopControl && (isBusy || isHeyLuckControlling) && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={actionBusy}
            onClick={onStopControl}
            aria-label="Stop browser control"
            className="h-6 border-rose-500/45 bg-rose-500/15 px-2 text-[10px] text-rose-200 hover:bg-rose-500/25"
          >
            <Square className="mr-1 h-2.5 w-2.5" />
            Stop Control
          </Button>
        )}
        {isPaused && onResumeBrowser ? (
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={actionBusy}
            onClick={onResumeBrowser}
            aria-label="Resume browser session"
            className="h-6 border-emerald-500/45 bg-emerald-500/15 px-2 text-[10px] text-emerald-200 hover:bg-emerald-500/25"
          >
            <Play className="mr-1 h-2.5 w-2.5" />
            Resume
          </Button>
        ) : (
          onPauseBrowser &&
          isAuthorized && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={actionBusy}
              onClick={onPauseBrowser}
              aria-label="Pause browser session"
              className="h-6 border-amber-500/40 bg-amber-500/10 px-2 text-[10px] text-amber-200 hover:bg-amber-500/20"
            >
              <Pause className="mr-1 h-2.5 w-2.5" />
              Pause
            </Button>
          )
        )}
        {onDisconnectBrowser && isAuthorized && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={actionBusy}
            onClick={onDisconnectBrowser}
            aria-label="Disconnect Edge browser"
            title="Detach Hey Luck without closing your Edge window or logins"
            className="h-6 border-slate-600 bg-slate-900/70 px-2 text-[10px] text-slate-200 hover:bg-slate-800"
          >
            <Power className="mr-1 h-2.5 w-2.5" />
            Disconnect
          </Button>
        )}
      </div>
    );
  };

  const renderDiagnosticsAndActions = (showAllDetails: boolean) => {
    if (!browserState) {
      return <div className="space-y-2.5 text-[11px]">{renderConnectionCard()}</div>;
    }
    return (
      <div className="space-y-2.5 text-[11px]">
        {renderConnectionCard()}
        {renderControlButtons()}
        {/* Goal & Progress Summary */}
      {(browserState.original_goal || browserState.latest_instruction) && (
        <div className="rounded-xl border border-slate-800/80 bg-slate-950/60 px-3 py-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="min-w-0 flex-1 truncate text-slate-200" title={browserState.original_goal}>
              <strong className="text-sky-300">Goal:</strong>{" "}
              {browserState.original_goal || browserState.latest_instruction}
            </span>
            <div className="flex shrink-0 items-center gap-2 text-slate-400">
              <span>
                {browserState.completed_steps.length} step
                {browserState.completed_steps.length === 1 ? "" : "s"} done
              </span>
              {recoveryAttempts > 0 && (
                <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">
                  {recoveryAttempts} recover{recoveryAttempts === 1 ? "y" : "ies"}
                </span>
              )}
            </div>
          </div>
          {browserState.latest_instruction &&
            browserState.latest_instruction !== browserState.original_goal && (
              <p className="mt-1 truncate text-slate-400" title={browserState.latest_instruction}>
                <strong className="text-slate-300">Latest:</strong> {browserState.latest_instruction}
              </p>
            )}
        </div>
      )}

      {/* Restaurant Context, Requested Items, Baseline vs Newly Added Cart & Selected Options */}
      {(browserState.restaurant_context ||
        requestedItems.length > 0 ||
        baselineCartItems.length > 0 ||
        newlyAddedItems.length > 0 ||
        selectedEntries.length > 0 ||
        cartEntries.length > 0) && (
        <div className="flex flex-wrap items-center gap-1.5">
          {browserState.restaurant_context && (
            <span className="inline-flex items-center gap-1 rounded-md border border-sky-500/35 bg-sky-500/10 px-2 py-0.5 text-sky-200">
              <Store className="h-2.5 w-2.5" />
              {browserState.restaurant_context}
            </span>
          )}
          {requestedItems.map((item, idx) => (
            <span
              key={`req-${idx}`}
              className="rounded-md border border-violet-500/35 bg-violet-500/10 px-2 py-0.5 text-violet-200"
            >
              Requested: {item}
            </span>
          ))}
          {newlyAddedItems.map((item, idx) => (
            <span
              key={`added-${idx}`}
              className="inline-flex items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-emerald-200"
            >
              <ShoppingCart className="h-2.5 w-2.5" />
              Added: {item}
            </span>
          ))}
          {baselineCartItems.map((item, idx) => (
            <span
              key={`base-${idx}`}
              className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900/80 px-2 py-0.5 text-slate-300"
            >
              Pre-existing: {item}
            </span>
          ))}
          {selectedEntries.map(([key, val]) => (
            <span
              key={key}
              className="rounded-md border border-indigo-500/30 bg-indigo-500/10 px-2 py-0.5 text-indigo-200"
            >
              {key}: {String(val)}
            </span>
          ))}
          {newlyAddedItems.length === 0 &&
            baselineCartItems.length === 0 &&
            cartEntries.map(([key, val]) => (
              <span
                key={`cart-${key}`}
                className="inline-flex items-center gap-1 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-emerald-200"
              >
                <ShoppingCart className="h-2.5 w-2.5" />
                {key}: {String(val)}
              </span>
            ))}
        </div>
      )}

      {/* Blocker / Error Banner */}
      {browserState.has_blocker && (
        <div className="flex items-start gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 p-2.5 text-rose-200">
          <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-300" />
          <span>{browserState.blocker_reason || "Manual action required on page (login/CAPTCHA)."}</span>
        </div>
      )}
      {!browserState.has_blocker && lastError && (
        <div className="flex items-start gap-2 rounded-xl border border-amber-500/35 bg-amber-500/10 p-2.5 text-amber-200">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-300" />
          <span className="line-clamp-2">{lastError}</span>
        </div>
      )}

      {/* Explicit Confirmation Controls */}
      {isConfirming && browserState.pending_confirmation && (
        <div
          data-testid="browser-confirmation-banner"
          className="rounded-xl border border-amber-400/50 bg-amber-500/15 p-3"
        >
          <p className="text-xs font-medium text-amber-100">
            {browserState.pending_confirmation.prompt ||
              "Confirm final submission in the active browser session?"}
          </p>
          {browserState.pending_confirmation.summary && (
            <p className="mt-1 text-[11px] text-amber-200/80">
              {browserState.pending_confirmation.summary}
            </p>
          )}
          <div className="mt-2.5 flex items-center gap-2">
            <Button
              type="button"
              size="sm"
              onClick={onApproveConfirmation}
              className="h-7 bg-emerald-600 px-3 text-xs text-white hover:bg-emerald-500"
            >
              Approve & Execute
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={onCancelConfirmation}
              className="h-7 border-slate-600 bg-slate-900/70 px-3 text-xs text-slate-200 hover:bg-slate-800"
            >
              Cancel
            </Button>
          </div>
        </div>
      )}

      {/* Verified Completion Outcome */}
      {browserState.status === "completed" && browserState.final_outcome && (
        <div className="flex items-start gap-2 rounded-xl border border-emerald-500/35 bg-emerald-500/10 p-2.5 text-emerald-200">
          <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-300" />
          <span className="line-clamp-2">{browserState.final_outcome}</span>
        </div>
      )}

      {/* Interactive Search Results, Steps & Details */}
      {showAllDetails && (
        <div className="space-y-2.5">
          {browserState.search_results.length > 0 && (
            <div className="rounded-xl border border-slate-800/80 bg-slate-950/45 p-2.5">
              <div className="mb-1.5 flex items-center justify-between">
                <p className="font-medium text-slate-200">
                  Search Results ({browserState.search_results.length})
                </p>
                {onSelectResult && (
                  <span className="text-[10px] text-slate-400">Click to open</span>
                )}
              </div>
              <div className="space-y-1">
                {browserState.search_results.slice(0, isWorkspace ? 8 : 5).map((r) => (
                  <button
                    key={r.index}
                    type="button"
                    disabled={actionBusy || !onSelectResult}
                    onClick={() => onSelectResult?.(String(r.index))}
                    className="flex w-full items-center justify-between gap-2 rounded-lg border border-slate-800/70 bg-slate-900/60 px-2.5 py-1.5 text-left transition hover:border-sky-500/40 hover:bg-slate-900 disabled:cursor-default disabled:opacity-80"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="truncate font-medium text-slate-100">
                        <span className="mr-1.5 text-sky-400">{r.index}.</span>
                        {r.title}
                      </p>
                      {(r.subtitle || r.rating) && (
                        <p className="truncate text-[10px] text-slate-400">
                          {[r.rating, r.subtitle].filter(Boolean).join(" • ")}
                        </p>
                      )}
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {r.price && (
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
                          {r.price}
                        </span>
                      )}
                      {onSelectResult && (
                        <ExternalLink className="h-3 w-3 text-slate-500" />
                      )}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          )}

          {(browserState.completed_steps.length > 0 || pendingSteps.length > 0) && (
            <div className="rounded-xl border border-slate-800/80 bg-slate-950/45 p-2.5">
              <p className="mb-1.5 font-medium text-slate-200">Execution Trace</p>
              <ul className="space-y-1 text-slate-400">
                {browserState.completed_steps.slice(isWorkspace ? -8 : -4).map((step, idx) => (
                  <li key={`done-${idx}`} className="flex items-start gap-1.5">
                    <span className="text-emerald-400">✓</span>
                    <span className="min-w-0 flex-1 break-words">{step}</span>
                  </li>
                ))}
                {pendingSteps.slice(0, 3).map((step, idx) => (
                  <li key={`pend-${idx}`} className="flex items-start gap-1.5 text-slate-500">
                    <span>○</span>
                    <span className="min-w-0 flex-1 break-words">{step}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
    );
  };

  if (isWorkspace) {
    return (
      <div
        data-testid="browser-task-panel"
        data-mode="workspace"
        className="glass-panel flex h-full w-full min-h-0 flex-col overflow-hidden rounded-2xl"
      >
        {/* Top Browser Workspace Header */}
        <div className="flex shrink-0 flex-col gap-2 border-b border-slate-800/80 px-4 py-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-2.5">
              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-sky-500/20 to-indigo-500/20 text-sky-300 ring-1 ring-sky-400/25">
                {isBusy || actionBusy ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Globe className="h-4 w-4" />
                )}
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-1.5">
                  <h2 className="truncate text-sm font-semibold text-slate-100">
                    {browserState?.current_title || "Browser Workspace"}
                  </h2>
                  <Badge
                    variant="default"
                    className={`h-5 shrink-0 px-1.5 text-[10px] font-medium ${badgeMeta.className}`}
                  >
                    {badgeMeta.label}
                  </Badge>
                  {connBadgeMeta && (
                    <Badge
                      data-testid="browser-connection-badge"
                      variant="default"
                      className={`h-5 shrink-0 px-1.5 text-[10px] font-medium ${connBadgeMeta.className}`}
                    >
                      {connBadgeMeta.label}
                    </Badge>
                  )}
                </div>
                <p
                  data-testid="browser-current-url"
                  className="truncate text-[11px] text-slate-400 select-all"
                  title={browserState?.current_url || ""}
                >
                  {browserState?.current_url || "about:blank"}
                </p>
              </div>
            </div>

            <div className="flex shrink-0 items-center gap-1">
              <Button
                type="button"
                variant="ghost"
                size="icon"
                disabled={actionBusy || !onNavigate}
                onClick={() => onNavigate?.("back")}
                aria-label="Go back"
                title="Go back"
                className="h-7 w-7 text-slate-300 hover:bg-slate-800"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                disabled={actionBusy || !onNavigate}
                onClick={() => onNavigate?.("refresh")}
                aria-label="Refresh browser preview"
                title="Refresh browser preview"
                className="h-7 w-7 text-slate-300 hover:bg-slate-800"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${actionBusy ? "animate-spin" : ""}`} />
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                onClick={() => setZoom((z) => Math.max(0.75, +(z - 0.15).toFixed(2)))}
                aria-label="Zoom out browser preview"
                title="Zoom out"
                className="h-7 w-7 text-slate-300 hover:bg-slate-800"
              >
                <ZoomOut className="h-3.5 w-3.5" />
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                onClick={() => setZoom(1)}
                aria-label="Fit browser preview"
                title="Reset zoom to fit"
                className="h-7 w-7 text-slate-300 hover:bg-slate-800"
              >
                <RotateCcw className="h-3.5 w-3.5" />
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                onClick={() => setZoom((z) => Math.min(1.75, +(z + 0.15).toFixed(2)))}
                aria-label="Zoom in browser preview"
                title="Zoom in"
                className="h-7 w-7 text-slate-300 hover:bg-slate-800"
              >
                <ZoomIn className="h-3.5 w-3.5" />
              </Button>
              {onMinimizeWorkspace && (
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={onMinimizeWorkspace}
                  aria-label="Minimize browser workspace"
                  title="Minimize to Orb view"
                  className="h-7 w-7 text-slate-300 hover:bg-slate-800"
                >
                  <Minimize2 className="h-3.5 w-3.5" />
                </Button>
              )}
              <Button
                type="button"
                variant="ghost"
                size="icon"
                onClick={onCloseBrowser}
                aria-label="Close browser session"
                title="Close browser session"
                className="h-7 w-7 text-slate-400 hover:bg-rose-500/15 hover:text-rose-300"
              >
                <X className="h-3.5 w-3.5" />
              </Button>
            </div>
          </div>

          {/* Interactive Browser Tab Strip */}
          {renderTabStrip()}
        </div>

        {/* Full-Stage Viewport + Inspector Body (Never Clipped) */}
        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-3">
          {renderViewportPreview(false)}
          {renderDiagnosticsAndActions(true)}
        </div>
      </div>
    );
  }

  return (
    <div
      data-testid="browser-task-panel"
      data-mode="compact"
      className="glass-subtle w-full rounded-xl border border-slate-700/70 bg-[#091126]/90 p-3 text-left shadow-lg backdrop-blur-md"
    >
      {/* Compact Header Row */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-sky-500/30 bg-sky-500/10 text-sky-300">
            {isBusy || actionBusy ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Globe className="h-3.5 w-3.5" />
            )}
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="truncate text-xs font-semibold text-slate-100">
                {browserState?.current_title || "Browser Session"}
              </span>
              <Badge
                variant="default"
                className={`h-5 shrink-0 px-1.5 text-[10px] font-medium ${badgeMeta.className}`}
              >
                {badgeMeta.label}
              </Badge>
              {connBadgeMeta && (
                <Badge
                  data-testid="browser-connection-badge"
                  variant="default"
                  className={`h-5 shrink-0 px-1.5 text-[10px] font-medium ${connBadgeMeta.className}`}
                >
                  {connBadgeMeta.label}
                </Badge>
              )}
              {(browserState?.tabs.length || 0) > 0 && (
                <span className="inline-flex shrink-0 items-center gap-1 rounded bg-slate-800/80 px-1.5 py-0.5 text-[10px] text-slate-300">
                  <Layers className="h-2.5 w-2.5" />
                  {browserState?.tabs.length} tab{browserState?.tabs.length === 1 ? "" : "s"}
                </span>
              )}
            </div>
            <p
              data-testid="browser-current-url"
              className="truncate text-[11px] text-slate-400"
              title={browserState?.current_url || ""}
            >
              {browserState?.current_url || "Disconnected"}
            </p>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {onNavigate && (
            <>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                disabled={actionBusy}
                onClick={() => onNavigate("back")}
                aria-label="Go back"
                title="Go back"
                className="h-7 w-7 text-slate-300 hover:bg-slate-800"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                disabled={actionBusy}
                onClick={() => onNavigate("refresh")}
                aria-label="Refresh browser preview"
                title="Refresh preview"
                className="h-7 w-7 text-slate-300 hover:bg-slate-800"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${actionBusy ? "animate-spin" : ""}`} />
              </Button>
            </>
          )}
          {onExpandWorkspace && (
            <Button
              type="button"
              variant="ghost"
              size="icon"
              onClick={onExpandWorkspace}
              aria-label="Open full browser workspace"
              title="Open full browser workspace"
              className="h-7 w-7 text-sky-300 hover:bg-sky-500/15"
            >
              <Maximize2 className="h-3.5 w-3.5" />
            </Button>
          )}
          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={() => setExpandedDetails((v) => !v)}
            aria-label={expandedDetails ? "Collapse browser details" : "Expand browser details"}
            className="h-7 w-7 text-slate-300 hover:bg-slate-800"
          >
            {expandedDetails ? (
              <ChevronDown className="h-3.5 w-3.5" />
            ) : (
              <ChevronUp className="h-3.5 w-3.5" />
            )}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={onCloseBrowser}
            aria-label="Close browser session"
            title="Close browser session"
            className="h-7 w-7 text-slate-400 hover:bg-rose-500/15 hover:text-rose-300"
          >
            <X className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>

      {((browserState?.tabs.length || 0) > 0 || (edgeStatus?.discovered_tabs?.length || 0) > 0) && (
        <div className="mt-2">{renderTabStrip()}</div>
      )}

      <div className="mt-2">{renderDiagnosticsAndActions(expandedDetails)}</div>

      {expandedDetails && (
        <div className="mt-2.5 max-h-[38vh] space-y-2 overflow-y-auto border-t border-slate-800/80 pt-2">
          <div>
            <p className="mb-1 text-[11px] font-medium text-slate-300">Live Page Preview</p>
            {renderViewportPreview(true)}
          </div>
        </div>
      )}
    </div>
  );
};
