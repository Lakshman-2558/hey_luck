import React, { useEffect, useId, useState } from "react";
import { Code2, Eye } from "lucide-react";
import { Button } from "@/components/ui/button";

interface MermaidDiagramViewProps {
  code: string;
  zoom: number;
  onSvgReady?: (svg: string) => void;
}

let mermaidInitialized = false;

export const MermaidDiagramView: React.FC<MermaidDiagramViewProps> = ({
  code,
  zoom,
  onSvgReady,
}) => {
  const rawId = useId();
  const renderId = `hlk-mermaid-${rawId.replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const [svgContent, setSvgContent] = useState<string>("");
  const [renderError, setRenderError] = useState<string | null>(null);
  const [showSource, setShowSource] = useState(false);

  useEffect(() => {
    let cancelled = false;

    async function renderDiagram() {
      setRenderError(null);
      try {
        const mermaidModule = await import("mermaid");
        const mermaid = mermaidModule.default;
        if (!mermaidInitialized) {
          mermaid.initialize({
            startOnLoad: false,
            theme: "dark",
            securityLevel: "strict",
            fontFamily: "Inter, Segoe UI, system-ui, sans-serif",
            themeVariables: {
              darkMode: true,
              background: "#070b1a",
              primaryColor: "#1d3566",
              primaryTextColor: "#eef2ff",
              primaryBorderColor: "#60a5fa",
              lineColor: "#818cf8",
              secondaryColor: "#2e1f5e",
              tertiaryColor: "#0f172a",
              edgeLabelBackground: "#0d142b",
              clusterBkg: "#0b1228",
              clusterBorder: "#334155",
            },
          });
          mermaidInitialized = true;
        }
        const { svg } = await mermaid.render(renderId, code);
        if (!cancelled) {
          setSvgContent(svg);
          onSvgReady?.(svg);
        }
      } catch (err) {
        if (!cancelled) {
          setRenderError(err instanceof Error ? err.message : "Failed to render Mermaid diagram.");
        }
      }
    }

    void renderDiagram();
    return () => {
      cancelled = true;
    };
  }, [code, renderId, onSvgReady]);

  if (renderError) {
    return (
      <div className="flex h-full flex-col gap-3 p-4">
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-200">
          Diagram syntax could not be rendered visually ({renderError}). Showing source definition:
        </div>
        <pre className="flex-1 overflow-auto rounded-xl border border-slate-800 bg-slate-950/70 p-4 font-mono text-xs text-slate-200">
          {code}
        </pre>
      </div>
    );
  }

  return (
    <div className="relative flex h-full w-full flex-col">
      <div className="absolute right-3 top-3 z-10">
        <Button
          variant="secondary"
          size="sm"
          onClick={() => setShowSource((v) => !v)}
          className="h-7 gap-1.5 border-slate-700/60 bg-slate-900/80 text-[11px] backdrop-blur"
        >
          {showSource ? <Eye className="h-3.5 w-3.5" /> : <Code2 className="h-3.5 w-3.5" />}
          {showSource ? "Visual" : "Source"}
        </Button>
      </div>

      {showSource ? (
        <pre className="m-4 flex-1 overflow-auto rounded-xl border border-slate-800/80 bg-slate-950/75 p-4 font-mono text-xs leading-relaxed text-blue-100">
          {code}
        </pre>
      ) : (
        <div className="flex flex-1 items-center justify-center overflow-auto p-6">
          {svgContent ? (
            <div
              data-testid="mermaid-svg-container"
              className="origin-center transition-transform duration-200 [&_svg]:max-h-full [&_svg]:max-w-full"
              style={{ transform: `scale(${zoom})` }}
              dangerouslySetInnerHTML={{ __html: svgContent }}
            />
          ) : (
            <div className="text-xs text-slate-400">Rendering diagram…</div>
          )}
        </div>
      )}
    </div>
  );
};
