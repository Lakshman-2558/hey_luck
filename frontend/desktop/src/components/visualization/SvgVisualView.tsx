import React, { useMemo } from "react";

interface SvgVisualViewProps {
  svgMarkup: string;
  zoom: number;
}

function sanitizeClientSvg(raw: string): string {
  if (typeof DOMParser === "undefined") return "";
  try {
    const parser = new DOMParser();
    const doc = parser.parseFromString(raw, "image/svg+xml");
    const svg = doc.querySelector("svg");
    if (!svg) return "";
    svg.querySelectorAll("script, foreignObject, iframe, object, embed").forEach((el) => el.remove());
    const all = svg.querySelectorAll("*");
    all.forEach((el) => {
      for (const attr of Array.from(el.attributes)) {
        const name = attr.name.toLowerCase();
        const val = attr.value.trim().toLowerCase();
        if (name.startsWith("on") || val.startsWith("javascript:")) {
          el.removeAttribute(attr.name);
        }
      }
    });
    return svg.outerHTML;
  } catch {
    return "";
  }
}

export const SvgVisualView: React.FC<SvgVisualViewProps> = ({ svgMarkup, zoom }) => {
  const safeSvg = useMemo(() => sanitizeClientSvg(svgMarkup), [svgMarkup]);

  if (!safeSvg) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-slate-400">
        Unable to display vector visual safely.
      </div>
    );
  }

  return (
    <div className="flex h-full w-full items-center justify-center overflow-auto p-6">
      <div
        data-testid="svg-visual-container"
        className="flex w-full max-w-[820px] items-center justify-center origin-center transition-transform duration-200 [&_svg]:h-auto [&_svg]:w-full [&_svg]:max-h-[520px]"
        style={{ transform: `scale(${zoom})` }}
        dangerouslySetInnerHTML={{ __html: safeSvg }}
      />
    </div>
  );
};
