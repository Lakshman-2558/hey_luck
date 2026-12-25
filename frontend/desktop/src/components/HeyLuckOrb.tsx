import React, { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import type { OrbVisualState } from "@/types/assistant";

export type HeyLuckOrbState = OrbVisualState;

export interface HeyLuckOrbProps {
  state: HeyLuckOrbState;
  audioLevel?: number;
  onClick?: () => void;
  disabled?: boolean;
  compact?: boolean;
  statusLabelOverride?: string;
  ariaLabel?: string;
  className?: string;
}

interface OrbStateConfig {
  label: string;
  dotColor: string;
  haloColor: string;
  haloDuration: string;
  dialDuration: string;
  ringStroke: string;
  ringDashed: boolean;
  tickStroke: string;
  coreGradient: string;
  borderGlow: string;
  barColor?: string;
  spinnerColor?: string;
  indicator: "bars-3" | "bars-5-wave" | "thinking-triad" | "spinner";
}

export const STATE_CONFIG: Record<HeyLuckOrbState, OrbStateConfig> = {
  idle: {
    label: "Ready",
    dotColor: "#d4d4d8",
    haloColor: "rgba(186,230,253,0.06)",
    haloDuration: "7s",
    dialDuration: "90s",
    ringStroke: "rgba(228,228,231,0.22)",
    ringDashed: false,
    tickStroke: "rgba(228,228,231,0.16)",
    coreGradient:
      "radial-gradient(circle at 32% 28%, rgba(255,255,255,0.28) 0%, rgba(161,161,170,0.14) 32%, rgba(24,24,27,0.88) 72%, rgba(9,9,11,0.98) 100%)",
    borderGlow: "rgba(255,255,255,0.16)",
    barColor: "rgba(228,228,231,0.82)",
    indicator: "bars-3",
  },
  listening: {
    label: "Listening...",
    dotColor: "#7dd3fc",
    haloColor: "rgba(125,211,252,0.14)",
    haloDuration: "3.2s",
    dialDuration: "90s",
    ringStroke: "rgba(186,230,253,0.45)",
    ringDashed: false,
    tickStroke: "rgba(186,230,253,0.32)",
    coreGradient:
      "radial-gradient(circle at 32% 28%, rgba(224,242,254,0.42) 0%, rgba(125,211,252,0.2) 34%, rgba(15,23,42,0.9) 74%, rgba(9,9,11,0.98) 100%)",
    borderGlow: "rgba(186,230,253,0.36)",
    barColor: "#bae6fd",
    indicator: "bars-5-wave",
  },
  thinking: {
    label: "Thinking...",
    dotColor: "#a5b4fc",
    haloColor: "rgba(129,140,248,0.14)",
    haloDuration: "3.2s",
    dialDuration: "28s",
    ringStroke: "rgba(199,210,254,0.4)",
    ringDashed: true,
    tickStroke: "rgba(165,180,252,0.28)",
    coreGradient:
      "radial-gradient(circle at 32% 28%, rgba(224,231,255,0.36) 0%, rgba(129,140,248,0.22) 36%, rgba(19,19,35,0.92) 74%, rgba(9,9,11,0.98) 100%)",
    borderGlow: "rgba(199,210,254,0.34)",
    spinnerColor: "#c7d2fe",
    indicator: "thinking-triad",
  },
  executing: {
    label: "Executing...",
    dotColor: "#6ee7b7",
    haloColor: "rgba(52,211,153,0.12)",
    haloDuration: "3.2s",
    dialDuration: "28s",
    ringStroke: "rgba(167,243,208,0.38)",
    ringDashed: false,
    tickStroke: "rgba(110,231,183,0.28)",
    coreGradient:
      "radial-gradient(circle at 32% 28%, rgba(209,250,229,0.34) 0%, rgba(52,211,153,0.18) 34%, rgba(12,24,22,0.92) 74%, rgba(9,9,11,0.98) 100%)",
    borderGlow: "rgba(167,243,208,0.32)",
    spinnerColor: "#a7f3d0",
    indicator: "spinner",
  },
  speaking: {
    label: "Speaking...",
    dotColor: "#5eead4",
    haloColor: "rgba(94,234,212,0.13)",
    haloDuration: "3.2s",
    dialDuration: "90s",
    ringStroke: "rgba(153,246,228,0.42)",
    ringDashed: false,
    tickStroke: "rgba(94,234,212,0.3)",
    coreGradient:
      "radial-gradient(circle at 32% 28%, rgba(204,251,241,0.38) 0%, rgba(45,212,191,0.2) 34%, rgba(12,24,26,0.92) 74%, rgba(9,9,11,0.98) 100%)",
    borderGlow: "rgba(153,246,228,0.35)",
    barColor: "#99f6e4",
    indicator: "bars-5-wave",
  },
  awaiting: {
    label: "Awaiting Approval",
    dotColor: "#fcd34d",
    haloColor: "rgba(251,191,36,0.12)",
    haloDuration: "2.4s",
    dialDuration: "90s",
    ringStroke: "rgba(253,230,138,0.4)",
    ringDashed: false,
    tickStroke: "rgba(251,191,36,0.28)",
    coreGradient:
      "radial-gradient(circle at 32% 28%, rgba(254,243,199,0.34) 0%, rgba(245,158,11,0.18) 36%, rgba(28,22,12,0.92) 74%, rgba(9,9,11,0.98) 100%)",
    borderGlow: "rgba(253,230,138,0.34)",
    barColor: "#fde68a",
    indicator: "bars-3",
  },
};

const DIAL_TICKS = Array.from({ length: 48 }, (_, index) => {
  const angleDeg = (index * 360) / 48;
  const angleRad = ((angleDeg - 90) * Math.PI) / 180;
  const isMajor = index % 4 === 0;
  const innerR = isMajor ? 111 : 115;
  const outerR = 122;
  const cx = 140;
  const cy = 140;
  return {
    key: index,
    isMajor,
    x1: Number((cx + innerR * Math.cos(angleRad)).toFixed(2)),
    y1: Number((cy + innerR * Math.sin(angleRad)).toFixed(2)),
    x2: Number((cx + outerR * Math.cos(angleRad)).toFixed(2)),
    y2: Number((cy + outerR * Math.sin(angleRad)).toFixed(2)),
  };
});

const WAVE_BAR_CONFIGS = [
  { base: 10, maxBoost: 14, duration: "1.15s", delay: "0s" },
  { base: 18, maxBoost: 22, duration: "0.95s", delay: "0.14s" },
  { base: 26, maxBoost: 26, duration: "0.85s", delay: "0.28s" },
  { base: 18, maxBoost: 22, duration: "1.02s", delay: "0.18s" },
  { base: 10, maxBoost: 14, duration: "1.18s", delay: "0.06s" },
];

export const HeyLuckOrb: React.FC<HeyLuckOrbProps> = ({
  state,
  audioLevel = 0,
  onClick,
  disabled = false,
  compact = false,
  statusLabelOverride,
  ariaLabel,
  className = "",
}) => {
  const config = STATE_CONFIG[state] ?? STATE_CONFIG.idle;
  const clampedAudio = Math.max(0, Math.min(1, audioLevel));
  const displayLabel = statusLabelOverride || config.label;

  // Cycle through Neural Constellation (0) -> Lissajous Wave (1) -> Orbital Gyro Rings (2)
  const [thinkingPhase, setThinkingPhase] = useState<0 | 1 | 2>(0);
  useEffect(() => {
    if (state !== "thinking") {
      setThinkingPhase(0);
      return;
    }
    const timer = window.setInterval(() => {
      setThinkingPhase((prev) => ((prev + 1) % 3) as 0 | 1 | 2);
    }, 2600);
    return () => window.clearInterval(timer);
  }, [state]);

  const stageSize = compact ? "h-44 w-44" : "h-72 w-72 sm:h-80 sm:w-80";
  const haloSize = compact ? "h-56 w-56" : "h-96 w-96";
  const bezelSize = compact ? "h-36 w-36" : "h-56 w-56 sm:h-60 sm:w-60";
  const coreSize = compact ? "h-24 w-24" : "h-36 w-36 sm:h-40 sm:w-40";
  const spinnerSize = compact ? "h-6 w-6" : "h-8 w-8";
  const barScale = compact ? 0.72 : 1;

  const computedAriaLabel =
    ariaLabel ?? `Hey Luck orb — ${displayLabel}${onClick ? ". Click to interrupt, toggle microphone, or pause/resume." : ""}`;

  return (
    <div
      data-testid="hey-luck-orb"
      data-orb-state={state}
      className={`relative flex select-none flex-col items-center justify-center bg-transparent ${className}`}
    >
      <style>{`
        @keyframes luckWave {
          0%, 100% {
            transform: scaleY(0.38);
            opacity: 0.72;
          }
          50% {
            transform: scaleY(1);
            opacity: 1;
          }
        }
        @keyframes luckBreathe {
          0%, 100% {
            transform: scale(0.94);
            opacity: 0.76;
          }
          50% {
            transform: scale(1.06);
            opacity: 1;
          }
        }
        @keyframes luckSpinSlow {
          from {
            transform: rotate(0deg);
          }
          to {
            transform: rotate(360deg);
          }
        }
        @keyframes luckGyroCW {
          from {
            transform: rotate(-28deg);
          }
          to {
            transform: rotate(332deg);
          }
        }
        @keyframes luckGyroCCW {
          from {
            transform: rotate(28deg);
          }
          to {
            transform: rotate(-332deg);
          }
        }
        @keyframes luckLissajousFlow {
          from {
            stroke-dashoffset: 0;
          }
          to {
            stroke-dashoffset: -120;
          }
        }
        @keyframes luckNodePulse {
          0%, 100% {
            opacity: 0.35;
            transform: scale(0.85);
          }
          50% {
            opacity: 1;
            transform: scale(1.3);
          }
        }
        @media (prefers-reduced-motion: reduce) {
          .luck-anim-breathe,
          .luck-anim-spin,
          .luck-anim-wave,
          .luck-anim-gyro,
          .luck-anim-lissajous,
          .luck-anim-node {
            animation: none !important;
          }
        }
      `}</style>

      {/* Orb Assembly */}
      <div className={`relative flex ${stageSize} items-center justify-center bg-transparent`}>
        {/* Soft, blurred radial ambient halo */}
        <div
          aria-hidden="true"
          className={`luck-anim-breathe pointer-events-none absolute ${haloSize} rounded-full transition-colors duration-700`}
          style={{
            background: `radial-gradient(circle, ${config.haloColor} 0%, transparent 68%)`,
            filter: "blur(36px)",
            animation: `luckBreathe ${config.haloDuration} ease-in-out infinite`,
          }}
        />

        {/* Rotating Concentric Hairline Calibration Rings & 48 Radial Tick Marks */}
        <svg
          aria-hidden="true"
          viewBox="0 0 280 280"
          className="luck-anim-spin pointer-events-none absolute inset-0 h-full w-full overflow-visible"
          style={{
            animation: `luckSpinSlow ${config.dialDuration} linear infinite`,
          }}
        >
          {/* Outer hairline calibration ring */}
          <circle
            cx="140"
            cy="140"
            r="130"
            fill="none"
            stroke={config.ringStroke}
            strokeWidth="0.9"
            strokeDasharray={config.ringDashed ? "4 6" : undefined}
            style={{ transition: "stroke 500ms ease" }}
          />
          {/* Inner precision ring */}
          <circle
            cx="140"
            cy="140"
            r="102"
            fill="none"
            stroke={config.tickStroke}
            strokeWidth="0.7"
            style={{ transition: "stroke 500ms ease" }}
          />
          {/* 48 radial dial tick marks */}
          {DIAL_TICKS.map((tick) => (
            <line
              key={tick.key}
              x1={tick.x1}
              y1={tick.y1}
              x2={tick.x2}
              y2={tick.y2}
              stroke={config.tickStroke}
              strokeWidth={tick.isMajor ? "1.15" : "0.7"}
              strokeLinecap="round"
              strokeOpacity={tick.isMajor ? 1 : 0.72}
              style={{ transition: "stroke 500ms ease" }}
            />
          ))}
        </svg>

        {/* Static hairline outer reference ring for optical depth */}
        <div
          aria-hidden="true"
          className={`pointer-events-none absolute rounded-full border border-white/[0.06] ${
            compact ? "h-[164px] w-[164px]" : "h-[268px] w-[268px] sm:h-[296px] sm:w-[296px]"
          }`}
        />

        {/* Frosted Glass Outer Bezel */}
        <div
          className={`relative flex ${bezelSize} items-center justify-center rounded-full border border-white/10 bg-white/[0.02] backdrop-blur-md transition-all duration-500`}
          style={{
            boxShadow:
              "inset 0 1px 1px rgba(255,255,255,0.12), 0 24px 60px -18px rgba(0,0,0,0.85)",
          }}
        >
          {/* Interactive Central Button Core */}
          <button
            type="button"
            onClick={onClick}
            disabled={disabled || !onClick}
            aria-label={computedAriaLabel}
            aria-pressed={state === "listening"}
            data-testid="hey-luck-orb-core"
            className={`group relative flex ${coreSize} items-center justify-center overflow-hidden rounded-full border outline-none transition-all duration-300 focus-visible:ring-2 focus-visible:ring-white/30 focus-visible:ring-offset-2 focus-visible:ring-offset-[#09090b] ${
              onClick && !disabled
                ? "cursor-pointer hover:scale-[1.03] active:scale-[0.96]"
                : "cursor-default"
            }`}
            style={{
              background: config.coreGradient,
              borderColor: config.borderGlow,
              boxShadow:
                "inset 0 2px 10px rgba(255,255,255,0.18), inset 0 -10px 22px rgba(0,0,0,0.65), 0 16px 40px -10px rgba(0,0,0,0.8)",
            }}
          >
            {/* Top specular reflection */}
            <span
              aria-hidden="true"
              className="pointer-events-none absolute inset-x-[16%] top-[4%] h-[42%] rounded-full bg-gradient-to-b from-white/25 to-transparent blur-[1px] transition-opacity duration-300 group-hover:from-white/30"
            />

            {/* Subtle lower rim bounce */}
            <span
              aria-hidden="true"
              className="pointer-events-none absolute inset-x-[24%] bottom-[7%] h-[18%] rounded-full bg-white/[0.06] blur-md"
            />

            {/* State-Driven Core Indicator */}
            <span className="relative z-10 flex items-center justify-center">
              {config.indicator === "thinking-triad" ? (
                <div
                  data-testid="thinking-triad-core"
                  data-thinking-phase={thinkingPhase}
                  aria-hidden="true"
                  className={`relative ${compact ? "h-16 w-16" : "h-24 w-24 sm:h-28 sm:w-28"}`}
                >
                  {/* Scene 0: Neural Constellation (Synapse Nodes) */}
                  <svg
                    viewBox="0 0 100 100"
                    className={`absolute inset-0 h-full w-full overflow-visible transition-all duration-700 ease-in-out ${
                      thinkingPhase === 0
                        ? "scale-100 opacity-100 blur-0"
                        : "pointer-events-none scale-90 opacity-0 blur-[1px]"
                    }`}
                  >
                    <defs>
                      <radialGradient id="luckNucleusGlow" cx="50%" cy="50%" r="50%">
                        <stop offset="0%" stopColor="#e0e7ff" stopOpacity="0.95" />
                        <stop offset="50%" stopColor="#a5b4fc" stopOpacity="0.4" />
                        <stop offset="100%" stopColor="#818cf8" stopOpacity="0" />
                      </radialGradient>
                    </defs>
                    <g stroke="#c7d2fe" strokeWidth="0.8" strokeOpacity="0.38">
                      <line x1="50" y1="22" x2="74" y2="36" />
                      <line x1="74" y1="36" x2="74" y2="64" />
                      <line x1="74" y1="64" x2="50" y2="78" />
                      <line x1="50" y1="78" x2="26" y2="64" />
                      <line x1="26" y1="64" x2="26" y2="36" />
                      <line x1="26" y1="36" x2="50" y2="22" />
                      <line x1="50" y1="50" x2="50" y2="22" />
                      <line x1="50" y1="50" x2="74" y2="64" />
                      <line x1="50" y1="50" x2="26" y2="64" />
                    </g>
                    {[
                      { cx: 50, cy: 22, delay: "0s" },
                      { cx: 74, cy: 36, delay: "0.3s" },
                      { cx: 74, cy: 64, delay: "0.6s" },
                      { cx: 50, cy: 78, delay: "0.9s" },
                      { cx: 26, cy: 64, delay: "1.2s" },
                      { cx: 26, cy: 36, delay: "1.5s" },
                    ].map((node, idx) => (
                      <circle
                        key={idx}
                        cx={node.cx}
                        cy={node.cy}
                        r="2.4"
                        fill="#e0e7ff"
                        className="luck-anim-node"
                        style={{
                          transformOrigin: `${node.cx}px ${node.cy}px`,
                          animation: `luckNodePulse 2s ease-in-out ${node.delay} infinite`,
                        }}
                      />
                    ))}
                    <circle cx="50" cy="50" r="12" fill="url(#luckNucleusGlow)" />
                    <circle
                      cx="50"
                      cy="50"
                      r="3.2"
                      fill="#eef2ff"
                      className="luck-anim-node"
                      style={{
                        transformOrigin: "50px 50px",
                        animation: "luckNodePulse 1.8s ease-in-out infinite",
                        filter: "drop-shadow(0 0 6px #c7d2fe)",
                      }}
                    />
                  </svg>

                  {/* Scene 1: Phase-Shifting Acoustic Lissajous Wave */}
                  <svg
                    viewBox="0 0 100 100"
                    className={`absolute inset-0 h-full w-full overflow-visible transition-all duration-700 ease-in-out ${
                      thinkingPhase === 1
                        ? "scale-100 opacity-100 blur-0"
                        : "pointer-events-none scale-90 opacity-0 blur-[1px]"
                    }`}
                  >
                    <path
                      d="M 16 50 C 16 24, 50 24, 50 50 C 50 76, 84 76, 84 50 C 84 24, 50 24, 50 50 C 50 76, 16 76, 16 50"
                      fill="none"
                      stroke="#a5b4fc"
                      strokeWidth="1"
                      strokeOpacity="0.24"
                    />
                    <path
                      className="luck-anim-lissajous"
                      d="M 16 50 C 16 24, 50 24, 50 50 C 50 76, 84 76, 84 50 C 84 24, 50 24, 50 50 C 50 76, 16 76, 16 50"
                      fill="none"
                      stroke="#e0e7ff"
                      strokeWidth="1.9"
                      strokeLinecap="round"
                      strokeDasharray="34 46"
                      strokeOpacity="0.92"
                      style={{
                        animation: "luckLissajousFlow 2.8s linear infinite",
                        filter: "drop-shadow(0 0 5px #a5b4fc)",
                      }}
                    />
                    <path
                      className="luck-anim-lissajous"
                      d="M 16 50 C 16 24, 50 24, 50 50 C 50 76, 84 76, 84 50 C 84 24, 50 24, 50 50 C 50 76, 16 76, 16 50"
                      fill="none"
                      stroke="#a5b4fc"
                      strokeWidth="1.2"
                      strokeLinecap="round"
                      strokeDasharray="22 58"
                      strokeDashoffset="-40"
                      strokeOpacity="0.7"
                      style={{
                        animation: "luckLissajousFlow 2.8s linear infinite",
                      }}
                    />
                  </svg>

                  {/* Scene 2: Orbital Gyro Rings (Precision Astrolabe) */}
                  <svg
                    viewBox="0 0 100 100"
                    className={`absolute inset-0 h-full w-full overflow-visible transition-all duration-700 ease-in-out ${
                      thinkingPhase === 2
                        ? "scale-100 opacity-100 blur-0"
                        : "pointer-events-none scale-90 opacity-0 blur-[1px]"
                    }`}
                  >
                    <g
                      className="luck-anim-gyro"
                      style={{
                        transformOrigin: "50px 50px",
                        animation: "luckGyroCW 6s linear infinite",
                      }}
                    >
                      <ellipse
                        cx="50"
                        cy="50"
                        rx="40"
                        ry="16"
                        fill="none"
                        stroke="#c7d2fe"
                        strokeWidth="1.15"
                        strokeOpacity="0.58"
                      />
                      <circle
                        cx="90"
                        cy="50"
                        r="3"
                        fill="#e0e7ff"
                        style={{ filter: "drop-shadow(0 0 5px #a5b4fc)" }}
                      />
                    </g>
                    <g
                      className="luck-anim-gyro"
                      style={{
                        transformOrigin: "50px 50px",
                        animation: "luckGyroCCW 8.5s linear infinite",
                      }}
                    >
                      <ellipse
                        cx="50"
                        cy="50"
                        rx="34"
                        ry="13"
                        fill="none"
                        stroke="#a5b4fc"
                        strokeWidth="1"
                        strokeOpacity="0.46"
                      />
                      <circle
                        cx="16"
                        cy="50"
                        r="2.4"
                        fill="#c7d2fe"
                        style={{ filter: "drop-shadow(0 0 5px #818cf8)" }}
                      />
                    </g>
                    <circle
                      cx="50"
                      cy="50"
                      r="3"
                      fill="#eef2ff"
                      className="luck-anim-node"
                      style={{
                        transformOrigin: "50px 50px",
                        animation: "luckNodePulse 1.8s ease-in-out infinite",
                        filter: "drop-shadow(0 0 6px #c7d2fe)",
                      }}
                    />
                  </svg>
                </div>
              ) : config.indicator === "spinner" ? (
                <Loader2
                  className={`${spinnerSize} animate-spin`}
                  strokeWidth={1.75}
                  style={{ color: config.spinnerColor }}
                  aria-hidden="true"
                />
              ) : config.indicator === "bars-5-wave" ? (
                <span
                  aria-hidden="true"
                  className="flex items-center justify-center gap-1.5"
                >
                  {WAVE_BAR_CONFIGS.map((bar, idx) => {
                    const heightPx = Math.round(
                      (bar.base + clampedAudio * bar.maxBoost) * barScale
                    );
                    return (
                      <span
                        key={idx}
                        className="luck-anim-wave inline-block w-[3px] rounded-full transition-[height,background-color] duration-100"
                        style={{
                          height: `${heightPx}px`,
                          backgroundColor: config.barColor,
                          boxShadow: `0 0 10px ${config.barColor}66`,
                          animation: `luckWave ${bar.duration} ease-in-out ${bar.delay} infinite`,
                        }}
                      />
                    );
                  })}
                </span>
              ) : (
                <span
                  aria-hidden="true"
                  className="flex items-center justify-center gap-1.5"
                >
                  {[10, 18, 10].map((h, idx) => (
                    <span
                      key={idx}
                      className="inline-block w-[3px] rounded-full transition-colors duration-500"
                      style={{
                        height: `${Math.round(h * barScale)}px`,
                        backgroundColor: config.barColor,
                      }}
                    />
                  ))}
                </span>
              )}
            </span>
          </button>
        </div>
      </div>

      {/* Centered "Hey Luck" Brand & Live State Label */}
      <div
        data-testid="hey-luck-orb-label"
        className={`flex items-center justify-center gap-2 text-xs tracking-wide ${
          compact ? "mt-1" : "mt-3"
        }`}
      >
        <span className="font-medium" style={{ color: "#f4f4f5" }}>
          Hey Luck
        </span>
        <span aria-hidden="true" style={{ color: "#52525b" }}>
          •
        </span>
        <span className="inline-flex items-center gap-1.5" style={{ color: "#a1a1aa" }}>
          <span
            aria-hidden="true"
            className="inline-block h-1.5 w-1.5 rounded-full transition-colors duration-500"
            style={{
              backgroundColor: config.dotColor,
              boxShadow: `0 0 8px ${config.dotColor}80`,
            }}
          />
          <span>{displayLabel}</span>
        </span>
      </div>
    </div>
  );
};

export default HeyLuckOrb;
