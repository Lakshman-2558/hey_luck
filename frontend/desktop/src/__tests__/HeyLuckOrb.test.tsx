import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { HeyLuckOrb, STATE_CONFIG } from "@/components/HeyLuckOrb";
import { deriveOrbState, mapUIStateToOrb, mapVoiceStateToOrb } from "@/types/assistant";

describe("HeyLuckOrb", () => {
  it("renders zero WebGL/Three.js canvas elements and 48 radial dial ticks", () => {
    const { container } = render(<HeyLuckOrb state="idle" />);
    expect(container.querySelector("canvas")).toBeNull();
    expect(container.querySelectorAll("svg line")).toHaveLength(48);
  });

  it("matches the exact brand labels, status dots, and key palette values for all 6 states", () => {
    const cases = [
      { state: "idle" as const, label: "Ready", dot: "#d4d4d8", dial: "90s", halo: "7s" },
      { state: "listening" as const, label: "Listening...", dot: "#7dd3fc", dial: "90s", halo: "3.2s" },
      { state: "thinking" as const, label: "Thinking...", dot: "#a5b4fc", dial: "28s", halo: "3.2s" },
      { state: "executing" as const, label: "Executing...", dot: "#6ee7b7", dial: "28s", halo: "3.2s" },
      { state: "speaking" as const, label: "Speaking...", dot: "#5eead4", dial: "90s", halo: "3.2s" },
      { state: "awaiting" as const, label: "Awaiting Approval", dot: "#fcd34d", dial: "90s", halo: "2.4s" },
    ];

    const { rerender, container } = render(<HeyLuckOrb state="idle" />);
    for (const c of cases) {
      rerender(<HeyLuckOrb state={c.state} />);
      expect(screen.getByTestId("hey-luck-orb")).toHaveAttribute("data-orb-state", c.state);
      const labelEl = screen.getByTestId("hey-luck-orb-label");
      expect(labelEl).toHaveTextContent("Hey Luck");
      expect(labelEl).toHaveTextContent(c.label);
      expect(STATE_CONFIG[c.state].dotColor).toBe(c.dot);
      expect(STATE_CONFIG[c.state].dialDuration).toBe(c.dial);
      expect(STATE_CONFIG[c.state].haloDuration).toBe(c.halo);

      const outerCircle = container.querySelector("svg circle");
      if (c.state === "thinking") {
        expect(outerCircle).toHaveAttribute("stroke-dasharray", "4 6");
      } else {
        expect(outerCircle).not.toHaveAttribute("stroke-dasharray");
      }
    }
  });

  it("renders state-appropriate core indicators (3 bars, 5 wave bars, or spinner)", () => {
    const { rerender } = render(<HeyLuckOrb state="idle" />);
    expect(screen.getByTestId("hey-luck-orb-core").querySelectorAll(".luck-anim-wave")).toHaveLength(0);
    expect(screen.getByTestId("hey-luck-orb-core").querySelector("svg.animate-spin")).toBeNull();

    rerender(<HeyLuckOrb state="listening" audioLevel={0.6} />);
    expect(screen.getByTestId("hey-luck-orb-core").querySelectorAll(".luck-anim-wave")).toHaveLength(5);

    rerender(<HeyLuckOrb state="speaking" audioLevel={0.4} />);
    expect(screen.getByTestId("hey-luck-orb-core").querySelectorAll(".luck-anim-wave")).toHaveLength(5);

    rerender(<HeyLuckOrb state="thinking" />);
    expect(screen.getByTestId("thinking-triad-core")).toBeInTheDocument();
    expect(screen.getByTestId("hey-luck-orb-core").querySelector("svg.animate-spin")).toBeNull();

    rerender(<HeyLuckOrb state="executing" />);
    expect(screen.getByTestId("hey-luck-orb-core").querySelector("svg.animate-spin")).toBeInTheDocument();

    rerender(<HeyLuckOrb state="awaiting" />);
    expect(screen.getByTestId("hey-luck-orb-core").querySelectorAll(".luck-anim-wave")).toHaveLength(0);
    expect(screen.getByTestId("hey-luck-orb-core").querySelector("svg.animate-spin")).toBeNull();
  });

  it("fires onClick when interactive and ignores clicks when disabled", () => {
    const onClick = vi.fn();
    const { rerender } = render(<HeyLuckOrb state="idle" onClick={onClick} />);
    fireEvent.click(screen.getByTestId("hey-luck-orb-core"));
    expect(onClick).toHaveBeenCalledTimes(1);

    rerender(<HeyLuckOrb state="idle" onClick={onClick} disabled />);
    fireEvent.click(screen.getByTestId("hey-luck-orb-core"));
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("maps authoritative UI, voice, and browser states to all 6 orb states", () => {
    expect(mapUIStateToOrb("Standby")).toBe("idle");
    expect(mapUIStateToOrb("Listening")).toBe("listening");
    expect(mapUIStateToOrb("Thinking")).toBe("thinking");
    expect(mapUIStateToOrb("Speaking")).toBe("speaking");
    expect(mapUIStateToOrb("Thinking", { voiceState: "ACTING" })).toBe("executing");
    expect(mapUIStateToOrb("Standby", { browserStatus: "executing" })).toBe("executing");
    expect(mapUIStateToOrb("Standby", { browserStatus: "waiting_confirmation" })).toBe("awaiting");
    expect(mapUIStateToOrb("Thinking", { hasPendingConfirmation: true })).toBe("awaiting");

    expect(mapVoiceStateToOrb("ACTING")).toBe("executing");
    expect(mapVoiceStateToOrb("PERFORMING_TASK")).toBe("executing");
    expect(mapVoiceStateToOrb("PROCESSING")).toBe("thinking");
    expect(mapVoiceStateToOrb("INTERRUPTED")).toBe("listening");
  });

  it("enforces strict orbState priority order via deriveOrbState", () => {
    const allTrue = {
      permissionPending: true,
      isSpeaking: true,
      isExecuting: true,
      isThinking: true,
      isListening: true,
    };
    expect(deriveOrbState(allTrue)).toBe("awaiting");
    expect(deriveOrbState({ ...allTrue, permissionPending: false })).toBe("speaking");
    expect(deriveOrbState({ ...allTrue, permissionPending: false, isSpeaking: false })).toBe(
      "executing"
    );
    expect(
      deriveOrbState({
        ...allTrue,
        permissionPending: false,
        isSpeaking: false,
        isExecuting: false,
      })
    ).toBe("thinking");
    expect(
      deriveOrbState({
        permissionPending: false,
        isSpeaking: false,
        isExecuting: false,
        isThinking: false,
        isListening: true,
      })
    ).toBe("listening");
    expect(
      deriveOrbState({
        permissionPending: false,
        isSpeaking: false,
        isExecuting: false,
        isThinking: false,
        isListening: false,
      })
    ).toBe("idle");
  });

  it("supports statusLabelOverride for wake-word standby", () => {
    render(<HeyLuckOrb state="listening" statusLabelOverride='Say "Hey Luck"' />);
    expect(screen.getByTestId("hey-luck-orb-label")).toHaveTextContent('Say "Hey Luck"');
  });

  it("cycles through all 3 thinking animations sequentially (0 -> 1 -> 2 -> 0)", () => {
    vi.useFakeTimers();
    try {
      render(<HeyLuckOrb state="thinking" />);
      const core = screen.getByTestId("thinking-triad-core");
      expect(core).toHaveAttribute("data-thinking-phase", "0");

      act(() => {
        vi.advanceTimersByTime(2600);
      });
      expect(core).toHaveAttribute("data-thinking-phase", "1");

      act(() => {
        vi.advanceTimersByTime(2600);
      });
      expect(core).toHaveAttribute("data-thinking-phase", "2");

      act(() => {
        vi.advanceTimersByTime(2600);
      });
      expect(core).toHaveAttribute("data-thinking-phase", "0");
    } finally {
      vi.useRealTimers();
    }
  });
});
