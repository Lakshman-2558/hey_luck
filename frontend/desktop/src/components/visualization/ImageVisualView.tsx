import React from "react";

interface ImageVisualViewProps {
  src: string;
  title: string;
  zoom: number;
}

export const ImageVisualView: React.FC<ImageVisualViewProps> = ({ src, title, zoom }) => {
  return (
    <div className="flex h-full w-full items-center justify-center overflow-auto p-6">
      <img
        src={src}
        alt={title}
        className="max-h-full max-w-full rounded-xl border border-slate-700/50 object-contain shadow-2xl transition-transform duration-200"
        style={{ transform: `scale(${zoom})` }}
      />
    </div>
  );
};
