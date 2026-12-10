import React, { useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { VisualizationStep } from "@/types/assistant";

interface StepsVisualViewProps {
  steps: VisualizationStep[];
  zoom: number;
}

export const StepsVisualView: React.FC<StepsVisualViewProps> = ({ steps, zoom }) => {
  const [activeIdx, setActiveIdx] = useState(0);
  if (!steps.length) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-slate-400">
        No visual steps provided.
      </div>
    );
  }

  const safeIdx = Math.min(activeIdx, steps.length - 1);
  const activeStep = steps[safeIdx];

  return (
    <div
      data-testid="steps-visual-container"
      className="flex h-full w-full flex-col justify-between overflow-auto p-6"
    >
      <div
        className="mx-auto flex w-full max-w-2xl flex-col gap-4 transition-transform duration-200"
        style={{ transform: `scale(${zoom})`, transformOrigin: "top center" }}
      >
        {/* Interactive Step Pipeline */}
        <div className="flex flex-col gap-2.5">
          {steps.map((step, idx) => {
            const isSelected = idx === safeIdx;
            const isCompleted = idx < safeIdx;
            return (
              <button
                key={`${step.step_number}-${idx}`}
                type="button"
                onClick={() => setActiveIdx(idx)}
                className={`group flex items-start gap-3.5 rounded-2xl border p-3.5 text-left transition-all ${
                  isSelected
                    ? "border-blue-400/50 bg-blue-500/15 shadow-lg shadow-blue-950/40"
                    : "border-slate-800/80 bg-slate-900/55 hover:border-slate-700 hover:bg-slate-900/80"
                }`}
              >
                <div
                  className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-semibold transition-colors ${
                    isSelected
                      ? "bg-blue-500 text-white"
                      : isCompleted
                        ? "bg-indigo-500/30 text-indigo-200 ring-1 ring-indigo-400/40"
                        : "bg-slate-800 text-slate-300"
                  }`}
                >
                  {step.step_number || idx + 1}
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-semibold text-slate-100">
                      {step.title}
                    </span>
                    {step.tag && (
                      <Badge variant="purple" className="text-[10px]">
                        {step.tag}
                      </Badge>
                    )}
                  </div>
                  <p className="mt-1 text-xs leading-relaxed text-slate-300">
                    {step.description}
                  </p>
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* Step Navigation Footer */}
      <div className="mx-auto mt-4 flex w-full max-w-2xl items-center justify-between border-t border-slate-800/70 pt-3 text-xs text-slate-400">
        <span>
          Step {safeIdx + 1} of {steps.length}: <strong className="text-slate-200">{activeStep.title}</strong>
        </span>
        <div className="flex items-center gap-1.5">
          <Button
            variant="secondary"
            size="sm"
            disabled={safeIdx === 0}
            onClick={() => setActiveIdx((i) => Math.max(0, i - 1))}
            className="h-7 px-2.5 text-xs"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
            Prev
          </Button>
          <Button
            variant="secondary"
            size="sm"
            disabled={safeIdx >= steps.length - 1}
            onClick={() => setActiveIdx((i) => Math.min(steps.length - 1, i + 1))}
            className="h-7 px-2.5 text-xs"
          >
            Next
            <ChevronRight className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>
    </div>
  );
};
