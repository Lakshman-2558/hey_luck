import React, { useCallback, useState } from "react";
import {
  Check,
  Copy,
  Download,
  Minimize2,
  RefreshCw,
  RotateCcw,
  Sparkles,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { VisualizationSpec } from "@/types/assistant";
import { ImageVisualView } from "./ImageVisualView";
import { InteractiveChartView } from "./InteractiveChartView";
import { MermaidDiagramView } from "./MermaidDiagramView";
import { StepsVisualView } from "./StepsVisualView";
import { SvgVisualView } from "./SvgVisualView";

interface VisualizationWorkspaceProps {
  spec: VisualizationSpec | null;
  loading: boolean;
  error: string | null;
  onClose: () => void;
  onMinimize: () => void;
  onRetry?: () => void;
}

export const VisualizationWorkspace: React.FC<VisualizationWorkspaceProps> = ({
  spec,
  loading,
  error,
  onClose,
  onMinimize,
  onRetry,
}) => {
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [dragging, setDragging] = useState(false);
  const [copied, setCopied] = useState(false);
  const [renderedSvg, setRenderedSvg] = useState<string>("");
  const dragStartRef = React.useRef<{ x: number; y: number; panX: number; panY: number } | null>(null);

  const handleCopy = useCallback(async () => {
    if (!spec) return;
    const text =
      spec.mermaid_code ||
      spec.svg_markup ||
      (spec.chart_data ? JSON.stringify(spec.chart_data, null, 2) : spec.summary || spec.title);
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard unavailable
    }
  }, [spec]);

  const handleDownloadVisual = useCallback(() => {
    if (spec?.type === "image" && spec.image_url) {
      const mimeMatch = /^data:image\/([a-zA-Z0-9+.-]+);/i.exec(spec.image_url);
      const rawExt = mimeMatch ? mimeMatch[1].toLowerCase() : "png";
      const ext = rawExt === "jpeg" ? "jpg" : rawExt.replace(/\+xml$/, "");
      const link = document.createElement("a");
      link.href = spec.image_url;
      link.download = `${(spec.title || "hey-luck-image").toLowerCase().replace(/[^a-z0-9]+/g, "-")}.${ext}`;
      link.click();
      return;
    }
    const svg = renderedSvg || spec?.svg_markup;
    if (!svg) return;
    const blob = new Blob([svg], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${(spec?.title || "hey-luck-visual").toLowerCase().replace(/[^a-z0-9]+/g, "-")}.svg`;
    link.click();
    URL.revokeObjectURL(url);
  }, [renderedSvg, spec]);

  const kindLabel = spec?.kind
    ? spec.kind.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())
    : "Visual Workspace";

  return (
    <div
      data-testid="visualization-workspace"
      className="glass-panel flex h-full w-full flex-col overflow-hidden rounded-2xl"
    >
      {/* Top Toolbar */}
      <div className="flex items-center justify-between gap-3 border-b border-slate-800/80 px-4 py-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-blue-500/20 to-violet-500/20 text-blue-300 ring-1 ring-blue-400/25">
            <Sparkles className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h2 className="truncate text-sm font-semibold text-slate-100">
                {loading ? "Generating Visualization…" : spec?.title || "Visualization Workspace"}
              </h2>
              <Badge variant="purple" className="shrink-0">
                {kindLabel}
              </Badge>
            </div>
            {spec?.subtitle && !loading && (
              <p className="truncate text-[11px] text-slate-400">{spec.subtitle}</p>
            )}
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <Button
            variant="ghost"
            size="icon-sm"
            title="Zoom out"
            aria-label="Zoom out"
            onClick={() => setZoom((z) => Math.max(0.5, Number((z - 0.15).toFixed(2))))}
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </Button>
          <span className="w-10 text-center font-mono text-[11px] text-slate-400">
            {Math.round(zoom * 100)}%
          </span>
          <Button
            variant="ghost"
            size="icon-sm"
            title="Zoom in"
            aria-label="Zoom in"
            onClick={() => setZoom((z) => Math.min(2.2, Number((z + 0.15).toFixed(2))))}
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            title="Reset zoom and pan"
            aria-label="Reset zoom"
            onClick={() => {
              setZoom(1);
              setPan({ x: 0, y: 0 });
            }}
          >
            <RotateCcw className="h-3.5 w-3.5" />
          </Button>

          {spec && (
            <>
              <div className="mx-1 h-4 w-px bg-slate-800" />
              <Button
                variant="ghost"
                size="icon-sm"
                title="Copy definition"
                aria-label="Copy definition"
                onClick={() => void handleCopy()}
              >
                {copied ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
              </Button>
              {(renderedSvg || spec.svg_markup || (spec.type === "image" && spec.image_url)) && (
                <Button
                  variant="ghost"
                  size="icon-sm"
                  title={spec.type === "image" ? "Download Image" : "Export SVG"}
                  aria-label={spec.type === "image" ? "Download Image" : "Export SVG"}
                  onClick={handleDownloadVisual}
                >
                  <Download className="h-3.5 w-3.5" />
                </Button>
              )}
            </>
          )}

          <div className="mx-1 h-4 w-px bg-slate-800" />
          <Button
            variant="ghost"
            size="icon-sm"
            title="Minimize to Orb"
            aria-label="Minimize visualization"
            onClick={onMinimize}
          >
            <Minimize2 className="h-3.5 w-3.5" />
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            title="Close visualization"
            aria-label="Close visualization"
            onClick={onClose}
            className="hover:bg-rose-500/15 hover:text-rose-300"
          >
            <X className="h-4 w-4" />
          </Button>
        </div>
      </div>

      {/* Main Canvas Area (supports drag-to-pan for zoomed visuals) */}
      <div
        className={`relative flex-1 overflow-hidden bg-[#060a18]/75 ${dragging ? "cursor-grabbing" : zoom > 1 ? "cursor-grab" : ""}`}
        onMouseDown={(e) => {
          if (zoom <= 1 || e.button !== 0) return;
          setDragging(true);
          dragStartRef.current = { x: e.clientX, y: e.clientY, panX: pan.x, panY: pan.y };
        }}
        onMouseMove={(e) => {
          if (!dragging || !dragStartRef.current) return;
          setPan({
            x: dragStartRef.current.panX + (e.clientX - dragStartRef.current.x),
            y: dragStartRef.current.panY + (e.clientY - dragStartRef.current.y),
          });
        }}
        onMouseUp={() => {
          setDragging(false);
          dragStartRef.current = null;
        }}
        onMouseLeave={() => {
          setDragging(false);
          dragStartRef.current = null;
        }}
      >
        {loading && (
          <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
            <div className="h-10 w-10 animate-spin rounded-full border-2 border-blue-500/20 border-t-blue-400" />
            <p className="text-sm font-medium text-slate-200">
              Synthesizing visual layout…
            </p>
            <p className="max-w-xs text-xs text-slate-400">
              Your conversation and background tasks continue uninterrupted.
            </p>
          </div>
        )}

        {!loading && error && (
          <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
            <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-200">
              {error}
            </div>
            {onRetry && (
              <Button variant="secondary" size="sm" onClick={onRetry}>
                <RefreshCw className="h-3.5 w-3.5" />
                Retry Visualization
              </Button>
            )}
          </div>
        )}

        {!loading && !error && spec && (
          <div
            className="h-full w-full"
            style={{ transform: `translate3d(${pan.x}px, ${pan.y}px, 0)` }}
          >
            {spec.type === "mermaid" && spec.mermaid_code && (
              <MermaidDiagramView
                code={spec.mermaid_code}
                zoom={zoom}
                onSvgReady={setRenderedSvg}
              />
            )}
            {spec.type === "chart" && spec.chart_data && (
              <InteractiveChartView
                chartType={spec.chart_type || "bar"}
                data={spec.chart_data}
                xKey={spec.chart_x_key || "label"}
                series={spec.chart_series || []}
                unit={spec.chart_unit}
                zoom={zoom}
              />
            )}
            {spec.type === "steps" && spec.steps && (
              <StepsVisualView steps={spec.steps} zoom={zoom} />
            )}
            {spec.type === "svg" && spec.svg_markup && (
              <SvgVisualView svgMarkup={spec.svg_markup} zoom={zoom} />
            )}
            {spec.type === "image" && spec.image_url && (
              <ImageVisualView src={spec.image_url} title={spec.title} zoom={zoom} />
            )}
          </div>
        )}
      </div>

      {/* Footer Summary */}
      {spec?.summary && !loading && !error && (
        <div className="border-t border-slate-800/70 bg-slate-950/40 px-4 py-2.5 text-xs leading-relaxed text-slate-300">
          {spec.summary}
        </div>
      )}
    </div>
  );
};
