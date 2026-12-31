import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import App from "../App";
import type { DesktopAPIClient } from "../services/apiClient";
import type { VisualizationSpec } from "../types/assistant";

function createMockClient(overrides: Partial<DesktopAPIClient> = {}): DesktopAPIClient {
  return {
    getBaseUrl: vi.fn().mockReturnValue("http://127.0.0.1:8000"),
    getClientId: vi.fn().mockReturnValue("win_test_1"),
    resolveRuntimeUrl: vi.fn().mockResolvedValue("http://127.0.0.1:8000"),
    getHealth: vi.fn().mockResolvedValue({ status: "ok", privacy_mode: "NORMAL" }),
    ensureToken: vi.fn().mockResolvedValue("hlk.mock.token"),
    listSessions: vi.fn().mockResolvedValue([]),
    listArchivedSessions: vi.fn().mockResolvedValue([]),
    createSession: vi.fn().mockResolvedValue({
      session_id: "sess-1",
      owner_id: "local",
      title: "Desktop Session",
      status: "active",
      started_at: new Date().toISOString(),
      last_activity_at: new Date().toISOString(),
      has_pending_confirmation: false,
      updated_at: new Date().toISOString(),
    }),
    getVoiceStatus: vi.fn().mockResolvedValue({
      active: false,
      paused: false,
      mic_capturing: false,
      state: "IDLE",
      message: "Standby",
      audio_level: 0,
      seq: 1,
    }),
    sendHeartbeat: vi.fn().mockResolvedValue(undefined),
    heartbeatVoice: vi.fn().mockResolvedValue({
      active: true,
      paused: false,
      mic_capturing: true,
      state: "LISTENING",
      message: "Listening...",
      audio_level: 0.1,
    }),
    chatStream: vi.fn().mockImplementation(async (_params, onChunk) => {
      onChunk("Here is ", "Here is ");
      onChunk("your answer.", "Here is your answer.");
      return { fullText: "Here is your answer.", sessionId: "sess-1" };
    }),
    detectVisualization: vi.fn().mockResolvedValue({
      requested: false,
      kind: "none",
      reason: "Standard reply",
      confidence: 0,
    }),
    generateVisualization: vi.fn(),
    startVoice: vi.fn().mockResolvedValue({
      active: true,
      paused: false,
      mic_capturing: true,
      state: "LISTENING",
      message: "Listening...",
      voice_session_id: "vs_1",
      seq: 2,
      audio_level: 0.2,
    }),
    stopVoice: vi.fn().mockResolvedValue({
      active: false,
      paused: false,
      mic_capturing: false,
      state: "IDLE",
      message: "Standby",
      seq: 3,
      audio_level: 0,
    }),
    stopVoiceKeepalive: vi.fn(),
    setPrivacyMode: vi.fn().mockResolvedValue({ privacy_mode: "PRIVATE" }),
    listDevices: vi.fn().mockResolvedValue([]),
    getBrowserState: vi.fn().mockResolvedValue({ active: false, browser_state: null }),
    closeBrowserSession: vi.fn().mockResolvedValue({ closed: true, session_id: "sess-1" }),
    ...overrides,
  } as unknown as DesktopAPIClient;
}

describe("Hey Luck Desktop UI & Lifecycle", () => {
  it("renders two-panel layout with single orb label, single mic toggle, and no redundant subtitles", async () => {
    const client = createMockClient();
    render(<App client={client} disableWebSocket autoStartMic={false} />);

    expect(await screen.findByTestId("orb-stage")).toBeInTheDocument();
    expect(screen.getByTestId("conversation-panel")).toBeInTheDocument();
    expect(await screen.findByTestId("hey-luck-orb-label")).toHaveTextContent("Hey Luck");
    expect(screen.getByTestId("hey-luck-orb-label")).toHaveTextContent("Ready");
    expect(screen.queryByTestId("assistant-status-pill")).not.toBeInTheDocument();
    expect(screen.queryByTestId("mic-status-pill")).not.toBeInTheDocument();
    expect(screen.getByTestId("conversation-subtitle")).toHaveTextContent(
      "Live transcript & tool steps"
    );
    expect(screen.getByTestId("orb-mic-toggle")).toHaveTextContent("Mic Off");
  });

  it("minimizes to Floating Audio Bar and expands back to Bento Command Deck", async () => {
    const client = createMockClient();
    render(<App client={client} disableWebSocket autoStartMic={false} />);

    const minBtn = await screen.findByTestId("minimize-dashboard-btn");
    fireEvent.click(minBtn);

    expect(await screen.findByTestId("floating-audio-bar")).toBeInTheDocument();
    expect(screen.getByTestId("floating-audio-bar-state")).toHaveTextContent("Ready");
    expect(screen.queryByTestId("conversation-panel")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("expand-dashboard-btn"));
    expect(await screen.findByTestId("conversation-panel")).toBeInTheDocument();
    expect(screen.queryByTestId("floating-audio-bar")).not.toBeInTheDocument();
  });

  it("opens Live Vision camera stage, captures & analyzes via backend, shows chat thumbnail, and stops tracks on close", async () => {
    const stopTrack = vi.fn();
    const fakeStream = { getTracks: () => [{ stop: stopTrack }] } as unknown as MediaStream;
    const origMediaDevices = navigator.mediaDevices;
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: vi.fn().mockResolvedValue(fakeStream) },
    });

    const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
    const origGetContext = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.toDataURL = vi.fn().mockReturnValue("data:image/jpeg;base64,/9j/fake");
    HTMLCanvasElement.prototype.getContext = vi.fn().mockReturnValue({ drawImage: vi.fn() }) as unknown as typeof origGetContext;

    const analyzeCameraFrame = vi.fn().mockResolvedValue({
      status: "ok",
      description: "You are holding a blue coffee mug.",
      ocr_text: "",
    });
    const client = createMockClient({ analyzeCameraFrame } as Partial<DesktopAPIClient>);

    try {
      render(<App client={client} disableWebSocket />);
      const camBtn = await screen.findByTestId("orb-camera-toggle");
      fireEvent.click(camBtn);

      expect(await screen.findByTestId("camera-workspace")).toBeInTheDocument();
      expect(screen.getByTestId("live-vision-badge")).toHaveTextContent("Live Vision");

      const captureBtn = await screen.findByTestId("camera-quick-prompt-btn");
      await waitFor(() => expect(captureBtn).not.toBeDisabled());
      fireEvent.click(captureBtn);

      await waitFor(() => {
        expect(analyzeCameraFrame).toHaveBeenCalledWith(
          "data:image/jpeg;base64,/9j/fake",
          "What am I holding?"
        );
      });
      expect(await screen.findByText("You are holding a blue coffee mug.")).toBeInTheDocument();
      expect(screen.getByTestId("chat-captured-thumbnail")).toHaveAttribute(
        "src",
        "data:image/jpeg;base64,/9j/fake"
      );

      fireEvent.click(screen.getByLabelText("Stop camera and return to orb"));
      await waitFor(() => {
        expect(screen.queryByTestId("camera-workspace")).not.toBeInTheDocument();
      });
      expect(stopTrack).toHaveBeenCalledTimes(1);
    } finally {
      Object.defineProperty(navigator, "mediaDevices", {
        configurable: true,
        value: origMediaDevices,
      });
      HTMLCanvasElement.prototype.toDataURL = origToDataURL;
      HTMLCanvasElement.prototype.getContext = origGetContext;
    }
  });

  it("runs live System Check card and displays measured RTT step cards", async () => {
    const client = createMockClient();
    render(<App client={client} disableWebSocket />);

    const checkCard = await screen.findByTestId("system-check-card");
    fireEvent.click(checkCard);

    expect(await screen.findByText(/System check complete/i)).toBeInTheDocument();
    expect(screen.getByText(/Backend HTTP \/ Health RTT/i)).toBeInTheDocument();
    expect(screen.getByText(/Wake word "Hey Luck"/i)).toBeInTheDocument();
  });

  it("streams assistant response progressively and stays in Ready without faking Listening", async () => {
    const client = createMockClient();
    render(<App client={client} disableWebSocket autoStartMic={false} />);

    const input = await screen.findByLabelText("Message Hey Luck");
    fireEvent.change(input, { target: { value: "Hello Hey Luck" } });
    fireEvent.click(screen.getByLabelText("Send message"));

    expect(await screen.findByText("Hello Hey Luck")).toBeInTheDocument();
    expect(await screen.findByText("Here is your answer.")).toBeInTheDocument();

    // Must return to Ready (not falsely Listening) when mic is off
    expect(screen.getByTestId("hey-luck-orb")).toHaveAttribute("data-orb-state", "idle");
    expect(screen.getByTestId("orb-mic-toggle")).toHaveTextContent("Mic Off");
  });

  it("shows Disconnected state when backend is unreachable instead of falsely showing Listening", async () => {
    const client = createMockClient({
      getHealth: vi.fn().mockRejectedValue(new Error("ECONNREFUSED")),
    });
    render(<App client={client} disableWebSocket />);

    expect(await screen.findByTestId("connection-badge")).toHaveTextContent("Disconnected");
    expect(screen.getByTestId("orb-mic-toggle")).toHaveTextContent("Backend Offline");
    expect(screen.getByTestId("orb-mic-toggle")).toBeDisabled();
    expect(screen.getByTestId("hey-luck-orb")).toHaveAttribute("data-orb-state", "idle");
    expect(screen.getByTestId("conversation-subtitle")).toHaveTextContent("Backend disconnected");
  });

  it("transitions Orb to Visualization Workspace (including steps view) and restores Orb on close", async () => {
    const stepsSpec: VisualizationSpec = {
      id: "viz_steps_1",
      title: "How DNS Works",
      subtitle: "Step-by-step lookup",
      type: "steps",
      kind: "visual_explanation",
      steps: [
        { step_number: 1, title: "Local Cache", description: "Checks browser cache.", tag: "Local" },
        { step_number: 2, title: "Resolver", description: "Queries recursive resolver.", tag: "DNS" },
      ],
      summary: "DNS translates domain names to IP addresses.",
    };

    const client = createMockClient({
      detectVisualization: vi.fn().mockResolvedValue({
        requested: true,
        kind: "visual_explanation",
        reason: "Matched visual explanation",
        confidence: 0.95,
      }),
      generateVisualization: vi.fn().mockResolvedValue(stepsSpec),
    });

    render(<App client={client} disableWebSocket />);

    const input = await screen.findByLabelText("Message Hey Luck");
    fireEvent.change(input, { target: { value: "Explain how DNS works visually" } });
    fireEvent.click(screen.getByLabelText("Send message"));

    expect(await screen.findByTestId("visualization-workspace")).toBeInTheDocument();
    expect(await screen.findByTestId("steps-visual-container")).toBeInTheDocument();
    expect(screen.getByTestId("conversation-panel")).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("Close visualization"));
    await waitFor(() => {
      expect(screen.queryByTestId("visualization-workspace")).not.toBeInTheDocument();
      expect(screen.getByTestId("orb-stage")).toBeInTheDocument();
    });
  });

  it("renders generated raster images in Visualization Workspace and supports image download", async () => {
    const imageSpec: VisualizationSpec = {
      id: "viz_img_1",
      title: "Cybernetic Owl",
      subtitle: "Generated illustration",
      type: "image",
      kind: "image",
      image_url: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
      summary: "A cybernetic owl illustration.",
    };

    const client = createMockClient({
      detectVisualization: vi.fn().mockResolvedValue({
        requested: true,
        kind: "image",
        reason: "Explicit image request",
        confidence: 0.96,
      }),
      generateVisualization: vi.fn().mockResolvedValue(imageSpec),
    });

    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    try {
      render(<App client={client} disableWebSocket />);

      const input = await screen.findByLabelText("Message Hey Luck");
      fireEvent.change(input, { target: { value: "Generate an image of a cybernetic owl" } });
      fireEvent.click(screen.getByLabelText("Send message"));

      expect(await screen.findByTestId("visualization-workspace")).toBeInTheDocument();
      const img = await screen.findByAltText("Cybernetic Owl");
      expect(img).toHaveAttribute("src", imageSpec.image_url);

      const downloadBtn = screen.getByLabelText("Download Image");
      fireEvent.click(downloadBtn);
      expect(clickSpy).toHaveBeenCalledTimes(1);
    } finally {
      clickSpy.mockRestore();
    }
  });

  it("starts and stops real backend mic session and triggers keepalive stop on window close", async () => {
    const client = createMockClient();
    render(<App client={client} disableWebSocket autoStartMic={false} />);

    const micBtn = await screen.findByLabelText("Start microphone");
    fireEvent.click(micBtn);

    await waitFor(() => {
      expect(client.startVoice).toHaveBeenCalledTimes(1);
      expect(screen.getByTestId("hey-luck-orb")).toHaveAttribute("data-orb-state", "listening");
      expect(screen.getByTestId("orb-mic-toggle")).toHaveTextContent("Mic On");
    });

    // Simulate frontend window close (pagehide) while mic is active
    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    expect(client.stopVoiceKeepalive).toHaveBeenCalledTimes(1);

    // Explicit mic off stops voice cleanly
    fireEvent.click(screen.getByLabelText("Mute microphone"));
    await waitFor(() => {
      expect(client.stopVoice).toHaveBeenCalledTimes(1);
      expect(screen.getByTestId("hey-luck-orb")).toHaveAttribute("data-orb-state", "idle");
      expect(screen.getByTestId("orb-mic-toggle")).toHaveTextContent("Mic Off");
    });
  });

  it("renders persistent browser task state, confirmation controls, and closes cleanly", async () => {
    const client = createMockClient({
      getBrowserState: vi.fn().mockResolvedValue({
        active: true,
        browser_state: {
          task_id: "btask_1",
          session_id: "sess-1",
          owner_id: "local",
          original_goal: "Order chicken fried rice",
          plan_steps: ["Search", "Select", "Checkout"],
          current_step_index: 2,
          completed_steps: ["Opened Golden Dragon", "Added Chicken Fried Rice"],
          pending_steps: ["Confirm"],
          current_url: "http://127.0.0.1:9000/checkout",
          current_title: "Checkout — Golden Dragon",
          active_tab_id: "tab_1",
          tabs: [
            {
              tab_id: "tab_1",
              url: "http://127.0.0.1:9000/checkout",
              title: "Checkout — Golden Dragon",
              is_active: true,
              created_at: new Date().toISOString(),
            },
          ],
          last_search_query: "fried rice",
          search_results: [],
          selected_options: { restaurant: "Golden Dragon", item: "Chicken Fried Rice" },
          cart_or_form_state: { items: ["Chicken Fried Rice x1"], total: "$14.50" },
          status: "waiting_confirmation",
          errors: [],
          recovery_attempts: 0,
          pending_confirmation: {
            tool_name: "browser_confirm_submit",
            prompt: "Confirm placing your $14.50 order at Golden Dragon?",
            summary: "Chicken Fried Rice x1 — $14.50",
          },
          final_outcome: null,
          last_screenshot_b64: null,
          has_blocker: false,
          blocker_reason: "",
          updated_at: new Date().toISOString(),
        },
      }),
    });

    render(<App client={client} disableWebSocket />);

    expect(await screen.findByTestId("browser-task-panel")).toBeInTheDocument();
    expect(screen.getByText(/Order chicken fried rice/i)).toBeInTheDocument();
    expect(screen.getByTestId("browser-confirmation-banner")).toBeInTheDocument();

    fireEvent.click(screen.getByText("Approve & Execute"));
    await waitFor(() => {
      expect(client.chatStream).toHaveBeenCalledWith(
        expect.objectContaining({ message: "Yes, confirm and proceed" }),
        expect.any(Function)
      );
    });

    fireEvent.click(screen.getByLabelText("Close browser session"));
    await waitFor(() => {
      expect(client.closeBrowserSession).toHaveBeenCalledWith("sess-1");
      expect(screen.queryByTestId("browser-task-panel")).not.toBeInTheDocument();
    });
  });

  it("suspends WebSocket cleanly on BFCache pagehide without reconnect storm and refreshes token on 1008", async () => {
    vi.useFakeTimers();
    const instances: Array<{
      close: ReturnType<typeof vi.fn>;
      onopen?: () => void;
      onclose?: (e: CloseEvent) => void;
      readyState: number;
    }> = [];
    class FakeWebSocket {
      static CONNECTING = 0;
      static OPEN = 1;
      static CLOSING = 2;
      static CLOSED = 3;
      readyState = 1;
      close = vi.fn(() => {
        this.readyState = 3;
      });
      send = vi.fn();
      onopen: (() => void) | null = null;
      onclose: ((e: CloseEvent) => void) | null = null;
      onerror: (() => void) | null = null;
      onmessage: ((e: MessageEvent) => void) | null = null;
      constructor() {
        instances.push(this as unknown as (typeof instances)[number]);
      }
    }
    vi.stubGlobal("WebSocket", FakeWebSocket as unknown as typeof WebSocket);

    try {
      const { DesktopWsClient } = await import("@/services/wsClient");
      const mockClient = createMockClient();
      const ws = new DesktopWsClient(mockClient);

      await ws.connect();
      expect(instances).toHaveLength(1);
      instances[0].onopen?.();

      // Simulate pagehide (BFCache): closes with 1000 and stops any reconnect timer storm
      ws.suspend();
      expect(instances[0].close).toHaveBeenCalledWith(1000, "pagehide");
      vi.advanceTimersByTime(30000);
      expect(instances).toHaveLength(1);

      // Simulate pageshow restore: cleanly resumes one WebSocket
      ws.resume();
      await Promise.resolve();
      expect(instances).toHaveLength(2);

      // Simulate 1008 Unauthorized close: forces token refresh on retry and caps repeated auth failures
      for (let i = 1; i <= 3; i += 1) {
        instances[i].onclose?.({ code: 1008 } as CloseEvent);
        await vi.advanceTimersByTimeAsync(10000);
      }
      expect(mockClient.ensureToken).toHaveBeenCalledWith(true);
      // Bounded after 3 auth failures (does not loop infinitely)
      const countAfterStop = instances.length;
      await vi.advanceTimersByTimeAsync(60000);
      expect(instances).toHaveLength(countAfterStop);
      ws.dispose();
    } finally {
      vi.unstubAllGlobals();
      vi.useRealTimers();
    }
  });

  it("strips raw fenced svg and mermaid blocks from chat bubble once displayed on Visualization Stage", async () => {
    const sampleReply =
      "Here is the visual:\n\n```mermaid\nflowchart TD\nA --> B\n```\n\n```svg\n<svg><circle r='10'/></svg>\n```\n\nDone!";
    const client = createMockClient({
      chatStream: vi.fn().mockImplementation(async (_req, onChunk) => {
        onChunk(sampleReply, sampleReply);
        return { fullText: sampleReply, sessionId: "sess-1" };
      }),
      detectVisualization: vi.fn().mockResolvedValue({
        requested: true,
        kind: "diagram",
        reason: "Contains diagram",
        confidence: 0.95,
      }),
      generateVisualization: vi.fn().mockResolvedValue({
        id: "viz_clean_1",
        title: "Clean Visual",
        subtitle: "Generated via Pollinations.ai",
        type: "image",
        kind: "image",
        image_url: "data:image/jpeg;base64,/9j/4AAQ",
        source: "pollinations",
      }),
    });

    render(<App client={client} disableWebSocket />);
    const input = await screen.findByLabelText("Message Hey Luck");
    fireEvent.change(input, { target: { value: "Generate an image of a sunset" } });
    fireEvent.click(screen.getByLabelText("Send message"));

    await waitFor(() => {
      expect(screen.getByTestId("visualization-workspace")).toBeInTheDocument();
      const assistantBubbles = screen.getAllByTestId("message-assistant");
      const lastText = assistantBubbles[assistantBubbles.length - 1].textContent || "";
      expect(lastText).toContain("Here is the visual:");
      expect(lastText).toContain("Done!");
      expect(lastText).not.toContain("flowchart TD");
      expect(lastText).not.toContain("<svg>");
    });
  });

  it("auto-starts mic on desktop launch for wake word, and skips auto-start in BLACKOUT", async () => {
    const startVoice = vi.fn().mockResolvedValue({
      active: true,
      paused: false,
      mic_capturing: true,
      wake_word_enabled: true,
      awake: false,
      state: "IDLE",
      message: 'Offline wake-word standby ("Hey Luck")',
      voice_session_id: "vs_auto",
      seq: 2,
      audio_level: 0,
    });
    const clientNormal = createMockClient({ startVoice });
    const { unmount } = render(<App client={clientNormal} disableWebSocket />);

    await waitFor(() => {
      expect(startVoice).toHaveBeenCalledTimes(1);
      expect(screen.getByTestId("orb-mic-toggle")).toHaveTextContent("Mic On");
    });
    unmount();

    const startVoiceBlackout = vi.fn();
    const clientBlackout = createMockClient({
      getHealth: vi.fn().mockResolvedValue({ status: "ok", privacy_mode: "BLACKOUT" }),
      startVoice: startVoiceBlackout,
    });
    render(<App client={clientBlackout} disableWebSocket />);
    expect(await screen.findByTestId("connection-badge")).toHaveTextContent("Connected");
    expect(startVoiceBlackout).not.toHaveBeenCalled();
  });

  it("opens and closes Live Vision camera stage on backend camera_state WebSocket events", async () => {
    const stopTrack = vi.fn();
    const fakeStream = { getTracks: () => [{ stop: stopTrack }] } as unknown as MediaStream;
    const origMediaDevices = navigator.mediaDevices;
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: vi.fn().mockResolvedValue(fakeStream) },
    });

    let capturedOnMessage: ((evt: MessageEvent) => void) | null = null;
    class FakeWebSocket {
      static CONNECTING = 0;
      static OPEN = 1;
      static CLOSING = 2;
      static CLOSED = 3;
      readyState = 1;
      onopen: (() => void) | null = null;
      onclose: ((e: CloseEvent) => void) | null = null;
      onerror: (() => void) | null = null;
      onmessage: ((e: MessageEvent) => void) | null = null;
      close = vi.fn();
      send = vi.fn();
      constructor() {
        setTimeout(() => {
          capturedOnMessage = this.onmessage;
          this.onopen?.();
        }, 0);
      }
    }
    vi.stubGlobal("WebSocket", FakeWebSocket as unknown as typeof WebSocket);

    try {
      const client = createMockClient();
      render(<App client={client} autoStartMic={false} />);
      await waitFor(() => expect(capturedOnMessage).not.toBeNull());

      act(() => {
        capturedOnMessage?.({
          data: JSON.stringify({
            type: "camera_state",
            state: "ACTIVE",
            active: true,
            source: "tool",
          }),
        } as MessageEvent);
      });
      expect(await screen.findByTestId("camera-workspace")).toBeInTheDocument();

      act(() => {
        capturedOnMessage?.({
          data: JSON.stringify({
            type: "camera_state",
            state: "STOPPED",
            active: false,
            source: "tool",
          }),
        } as MessageEvent);
      });
      await waitFor(() => {
        expect(screen.queryByTestId("camera-workspace")).not.toBeInTheDocument();
        expect(stopTrack).toHaveBeenCalledTimes(1);
      });
    } finally {
      vi.unstubAllGlobals();
      Object.defineProperty(navigator, "mediaDevices", {
        configurable: true,
        value: origMediaDevices,
      });
    }
  });

  it("fulfills backend camera_capture_request WebSocket events directly from Live Vision", async () => {
    const stopTrack = vi.fn();
    const fakeStream = { getTracks: () => [{ stop: stopTrack }] } as unknown as MediaStream;
    const origMediaDevices = navigator.mediaDevices;
    const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
    const origGetContext = HTMLCanvasElement.prototype.getContext;
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: vi.fn().mockResolvedValue(fakeStream) },
    });
    HTMLCanvasElement.prototype.toDataURL = vi
      .fn()
      .mockReturnValue("data:image/jpeg;base64,/9j/liveframe");
    HTMLCanvasElement.prototype.getContext = vi
      .fn()
      .mockReturnValue({ drawImage: vi.fn() }) as unknown as typeof origGetContext;

    const submitLiveCameraFrame = vi.fn().mockResolvedValue(undefined);
    let capturedOnMessage: ((evt: MessageEvent) => void) | null = null;
    class FakeWebSocket {
      static CONNECTING = 0;
      static OPEN = 1;
      static CLOSING = 2;
      static CLOSED = 3;
      readyState = 1;
      onopen: (() => void) | null = null;
      onclose: ((e: CloseEvent) => void) | null = null;
      onerror: (() => void) | null = null;
      onmessage: ((e: MessageEvent) => void) | null = null;
      close = vi.fn();
      send = vi.fn();
      constructor() {
        setTimeout(() => {
          capturedOnMessage = this.onmessage;
          this.onopen?.();
        }, 0);
      }
    }
    vi.stubGlobal("WebSocket", FakeWebSocket as unknown as typeof WebSocket);

    try {
      const client = createMockClient({
        submitLiveCameraFrame,
      } as Partial<DesktopAPIClient>);
      render(<App client={client} autoStartMic={false} />);
      await waitFor(() => expect(capturedOnMessage).not.toBeNull());

      act(() => {
        capturedOnMessage?.({
          data: JSON.stringify({
            type: "camera_capture_request",
            request_id: "camreq_test_1",
          }),
        } as MessageEvent);
      });

      expect(await screen.findByTestId("camera-workspace")).toBeInTheDocument();
      await waitFor(() => {
        expect(submitLiveCameraFrame).toHaveBeenCalledWith(
          "camreq_test_1",
          "data:image/jpeg;base64,/9j/liveframe"
        );
      });
    } finally {
      vi.unstubAllGlobals();
      Object.defineProperty(navigator, "mediaDevices", {
        configurable: true,
        value: origMediaDevices,
      });
      HTMLCanvasElement.prototype.toDataURL = origToDataURL;
      HTMLCanvasElement.prototype.getContext = origGetContext;
    }
  });
});
