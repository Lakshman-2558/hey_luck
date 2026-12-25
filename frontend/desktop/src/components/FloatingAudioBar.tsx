import React from "react";
import { Maximize2, Mic, MicOff } from "lucide-react";
import { STATE_CONFIG, type HeyLuckOrbState } from "@/components/HeyLuckOrb";

interface FloatingAudioBarProps {
  orbState: HeyLuckOrbState;
  audioLevel: number;
  micCapturing: boolean;
  wakeWordEnabled: boolean;
  isAwake: boolean;
  backendConnected: boolean;
  isBlackout: boolean;
  standaloneWindow?: boolean;
  onToggleMic: () => void;
  onExpand: () => void;
}

const BAR_HEIGHTS = [7, 13, 17, 12, 8];
const BAR_DELAYS = ["0s", "0.14s", "0.26s", "0.16s", "0.06s"];

export const FloatingAudioBar: React.FC<FloatingAudioBarProps> = ({
  orbState,
  audioLevel,
  micCapturing,
  wakeWordEnabled,
  isAwake,
  backendConnected,
  isBlackout,
  standaloneWindow = false,
  onToggleMic,
  onExpand,
}) => {
  const config = STATE_CONFIG[orbState] ?? STATE_CONFIG.idle;
  const waveActive = orbState === "listening" || orbState === "speaking";
  const clampedAudio = Math.max(0, Math.min(1, audioLevel));

  const stateText =
    orbState === "listening" && wakeWordEnabled && !isAwake
      ? 'Say "Hey Luck"'
      : config.label;

  return (
    <div
      data-testid="floating-audio-bar"
      data-orb-state={orbState}
      data-tauri-drag-region
      className={`${
        standaloneWindow
          ? "flex h-full w-full items-center justify-center bg-transparent"
          : "fixed bottom-6 left-1/2 z-50 -translate-x-1/2"
      }`}
    >
      <div
        data-tauri-drag-region
        className="flex cursor-grab items-center gap-3 rounded-full border border-white/[0.18] bg-[#0d1424]/90 px-4 py-2.5 shadow-2xl shadow-black/70 backdrop-blur-2xl active:cursor-grabbing"
      >
        <style>{`
          @keyframes audioBarWave {
            0%, 100% { transform: scaleY(0.38); opacity: 0.72; }
            50% { transform: scaleY(1); opacity: 1; }
          }
          @media (prefers-reduced-motion: reduce) {
            .audio-bar-anim { animation: none !important; }
          }
        `}</style>

        {/* Live state dot */}
        <span
          aria-hidden="true"
          data-tauri-drag-region
          className="h-2 w-2 shrink-0 rounded-full transition-colors duration-300"
          style={{
            backgroundColor: config.dotColor,
            boxShadow: `0 0 10px ${config.dotColor}aa`,
          }}
        />

        {/* Brand label */}
        <span
          data-tauri-drag-region
          className="whitespace-nowrap text-xs font-semibold text-slate-50"
        >
          Hey Luck
        </span>

        {/* 5 Animated Audio Wave Bars with hairline vertical dividers */}
        <div
          aria-hidden="true"
          data-tauri-drag-region
          className="flex h-5 items-center gap-1 border-x border-white/[0.12] px-3"
        >
          {BAR_HEIGHTS.map((baseH, idx) => {
            const boost = waveActive ? Math.round(clampedAudio * 6) : 0;
            const h = Math.min(18, baseH + boost);
            return (
              <span
                key={idx}
                className="audio-bar-anim pointer-events-none inline-block w-[2.5px] rounded-full transition-[height,opacity,background-color] duration-150"
                style={{
                  height: `${waveActive ? h : Math.max(5, Math.round(baseH * 0.6))}px`,
                  backgroundColor: waveActive
                    ? config.barColor ?? config.dotColor
                    : "rgba(226,232,240,0.38)",
                  opacity: waveActive ? 1 : 0.55,
                  animation: waveActive
                    ? `audioBarWave 0.95s ease-in-out ${BAR_DELAYS[idx]} infinite`
                    : "none",
                }}
              />
            );
          })}
        </div>

        {/* Live state text */}
        <span
          data-testid="floating-audio-bar-state"
          data-tauri-drag-region
          className="whitespace-nowrap text-xs font-medium text-slate-200"
        >
          {stateText}
        </span>

        {/* Mic Toggle */}
        <button
          type="button"
          onClick={onToggleMic}
          disabled={!backendConnected || isBlackout}
          aria-label={micCapturing ? "Mute microphone" : "Start microphone"}
          title={micCapturing ? "Mute microphone" : "Unmute microphone"}
          className={`flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-full border transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/60 disabled:cursor-not-allowed disabled:opacity-45 ${
            micCapturing
              ? "border-sky-300/45 bg-sky-400/20 text-sky-200 hover:bg-sky-400/30"
              : "border-white/[0.14] bg-white/[0.06] text-slate-300 hover:bg-white/[0.12] hover:text-white"
          }`}
        >
          {micCapturing ? <Mic className="h-3.5 w-3.5" /> : <MicOff className="h-3.5 w-3.5" />}
        </button>

        {/* Expand Back to Bento Command Deck */}
        <button
          type="button"
          onClick={onExpand}
          aria-label="Expand Bento Command Deck"
          title="Expand Bento Command Deck"
          data-testid="expand-dashboard-btn"
          className="flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-full border border-white/[0.14] bg-white/[0.06] text-slate-200 transition-all duration-200 hover:border-sky-300/35 hover:bg-white/[0.12] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/60"
        >
          <Maximize2 className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
};

export default FloatingAudioBar;
