import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import {
  BrowserWorkspacePanel,
  resolveScreenshotDataUrl,
} from "../components/browser/BrowserWorkspacePanel";
import type { DesktopAPIClient } from "../services/apiClient";
import type { BrowserTaskState, WsServerEvent } from "../types/assistant";

const { wsInstances } = vi.hoisted(() => ({
  wsInstances: [] as Array<{
    emitEvent: (evt: WsServerEvent) => void;
    emitConnection: (state: string) => void;
    sendSessionBind: ReturnType<typeof vi.fn>;
  }>,
}));

vi.mock("@/services/wsClient", () => {
  class MockDesktopWsClient {
    private eventHandlers = new Set<(evt: WsServerEvent) => void>();
    private connHandlers = new Set<(st: string) => void>();
    sendSessionBind = vi.fn().mockReturnValue(true);
    sendVoiceHeartbeat = vi.fn().mockReturnValue(true);
    dispose = vi.fn();

    constructor() {
      wsInstances.push({
        emitEvent: (evt) => {
          for (const h of this.eventHandlers) h(evt);
        },
        emitConnection: (st) => {
          for (const h of this.connHandlers) h(st);
        },
        sendSessionBind: this.sendSessionBind,
      });
    }

    onEvent(handler: (evt: WsServerEvent) => void) {
      this.eventHandlers.add(handler);
      return () => this.eventHandlers.delete(handler);
    }

    onConnectionChange(handler: (st: string) => void) {
      this.connHandlers.add(handler);
      return () => this.connHandlers.delete(handler);
    }

    async connect() {
      for (const h of this.connHandlers) h("connected");
    }
  }
  return { DesktopWsClient: MockDesktopWsClient };
});

function makeBrowserState(overrides: Partial<BrowserTaskState> = {}): BrowserTaskState {
  return {
    task_id: "btask_1",
    session_id: "sess-1",
    owner_id: "local",
    original_goal: "Order Pav Bhaji from Bombay Corner",
    latest_instruction: "Open Bombay Corner and add Pav Bhaji",
    requested_items: ["Pav Bhaji"],
    baseline_cart_items: ["Paneer Fried Rice"],
    newly_added_items: ["Pav Bhaji"],
    restaurant_context: "Bombay Corner",
    cart_baseline_captured: true,
    plan_steps: ["Search Pav Bhaji", "Select Bombay Corner", "Add Pav Bhaji"],
    current_step_index: 2,
    completed_steps: ["Searched for Pav Bhaji", "Opened Bombay Corner"],
    pending_steps: ["Confirm final checkout"],
    current_url: "https://swiggy.example/restaurant/bombay-corner",
    current_title: "Bombay Corner — Menu",
    active_tab_id: "tab_1",
    tabs: [
      {
        tab_id: "tab_1",
        url: "https://swiggy.example/restaurant/bombay-corner",
        title: "Bombay Corner — Menu",
        is_active: true,
        created_at: new Date().toISOString(),
      },
      {
        tab_id: "tab_2",
        url: "https://swiggy.example/cart",
        title: "Cart",
        is_active: false,
        created_at: new Date().toISOString(),
      },
    ],
    last_search_query: "pav bhaji",
    search_results: [
      {
        index: 1,
        title: "Bombay Corner",
        subtitle: "North Indian",
        url: "https://swiggy.example/restaurant/bombay-corner",
        element_ref: "e1",
        price: "₹180",
        rating: "4.5",
      },
    ],
    selected_options: { Size: "Regular" },
    cart_or_form_state: { items: ["Paneer Fried Rice", "Pav Bhaji"] },
    status: "executing",
    errors: [],
    recovery_attempts: 1,
    pending_confirmation: null,
    final_outcome: null,
    last_screenshot_b64: "/9j/4AAQSkZJRgABAQAAAQABAAD/",
    has_blocker: false,
    blocker_reason: "",
    updated_at: new Date().toISOString(),
    ...overrides,
  };
}

function createMockClient(overrides: Partial<DesktopAPIClient> = {}): DesktopAPIClient {
  return {
    getBaseUrl: vi.fn().mockReturnValue("http://127.0.0.1:8000"),
    getClientId: vi.fn().mockReturnValue("win_test_1"),
    resolveRuntimeUrl: vi.fn().mockResolvedValue("http://127.0.0.1:8000"),
    getHealth: vi.fn().mockResolvedValue({ status: "ok", privacy_mode: "NORMAL" }),
    ensureToken: vi.fn().mockResolvedValue("hlk.mock.token"),
    listSessions: vi.fn().mockResolvedValue([
      {
        session_id: "sess-1",
        owner_id: "local",
        title: "Food Order",
        status: "active",
        started_at: new Date().toISOString(),
        last_activity_at: new Date().toISOString(),
        has_pending_confirmation: false,
        updated_at: new Date().toISOString(),
      },
    ]),
    listArchivedSessions: vi.fn().mockResolvedValue([]),
    resumeSession: vi.fn().mockResolvedValue({
      session_id: "sess-1",
      owner_id: "local",
      title: "Food Order",
      status: "active",
      turns: [],
      needs_reconciliation: false,
    }),
    createSession: vi.fn().mockResolvedValue({
      session_id: "sess-2",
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
    heartbeatVoice: vi.fn(),
    chatStream: vi.fn(),
    detectVisualization: vi.fn().mockResolvedValue({ requested: false }),
    generateVisualization: vi.fn(),
    startVoice: vi.fn(),
    stopVoice: vi.fn(),
    stopVoiceKeepalive: vi.fn(),
    setPrivacyMode: vi.fn().mockResolvedValue({ privacy_mode: "NORMAL" }),
    listDevices: vi.fn().mockResolvedValue([]),
    getBrowserState: vi.fn().mockResolvedValue({ active: false, browser_state: null }),
    closeBrowserSession: vi.fn().mockResolvedValue({ closed: true, session_id: "sess-1" }),
    switchBrowserTab: vi.fn().mockResolvedValue({
      active: true,
      success: true,
      message: "Switched tab",
      browser_state: makeBrowserState({ active_tab_id: "tab_2", current_title: "Cart" }),
    }),
    closeBrowserTab: vi.fn().mockResolvedValue({
      active: true,
      success: true,
      message: "Closed tab",
      browser_state: makeBrowserState(),
    }),
    navigateBrowser: vi.fn().mockResolvedValue({
      active: true,
      success: true,
      message: "Refreshed",
      browser_state: makeBrowserState(),
    }),
    selectBrowserResult: vi.fn().mockResolvedValue({
      active: true,
      success: true,
      message: "Selected result",
      browser_state: makeBrowserState(),
    }),
    ...overrides,
  } as unknown as DesktopAPIClient;
}

describe("Phase C Browser Workspace UI & Synchronization", () => {
  beforeEach(() => {
    wsInstances.length = 0;
  });

  it("detects JPEG vs PNG screenshot MIME correctly and renders uncropped object-contain viewport", () => {
    expect(resolveScreenshotDataUrl("/9j/4AAQ")).toBe("data:image/jpeg;base64,/9j/4AAQ");
    expect(resolveScreenshotDataUrl("iVBORw0KGgo")).toBe("data:image/png;base64,iVBORw0KGgo");
    expect(resolveScreenshotDataUrl("")).toBeNull();

    const onSwitchTab = vi.fn();
    const onCloseTab = vi.fn();
    const onNavigate = vi.fn();
    const onSelectResult = vi.fn();

    render(
      <BrowserWorkspacePanel
        browserState={makeBrowserState()}
        mode="workspace"
        onApproveConfirmation={vi.fn()}
        onCancelConfirmation={vi.fn()}
        onCloseBrowser={vi.fn()}
        onMinimizeWorkspace={vi.fn()}
        onSwitchTab={onSwitchTab}
        onCloseTab={onCloseTab}
        onNavigate={onNavigate}
        onSelectResult={onSelectResult}
      />
    );

    const img = screen.getByAltText("Browser page preview") as HTMLImageElement;
    expect(img.src).toContain("data:image/jpeg;base64,/9j/4AAQ");
    expect(img.className).toContain("object-contain");
    expect(img.className).not.toContain("object-cover");
    expect(img.className).not.toContain("max-h-36");

    // Ownership clarity pills render baseline vs newly added vs requested
    expect(screen.getByText("Requested: Pav Bhaji")).toBeInTheDocument();
    expect(screen.getByText("Pre-existing: Paneer Fried Rice")).toBeInTheDocument();
    expect(screen.getByText("Added: Pav Bhaji")).toBeInTheDocument();

    // Interactive controls work cleanly
    fireEvent.click(screen.getByRole("tab", { name: /Cart/i }));
    expect(onSwitchTab).toHaveBeenCalledWith("tab_2");

    fireEvent.click(screen.getByLabelText("Close tab Cart"));
    expect(onCloseTab).toHaveBeenCalledWith("tab_2");

    fireEvent.click(screen.getByLabelText("Refresh browser preview"));
    expect(onNavigate).toHaveBeenCalledWith("refresh");

    fireEvent.click(screen.getByRole("button", { name: /North Indian/i }));
    expect(onSelectResult).toHaveBeenCalledWith("1");
  });

  it("toggles between docked compact card and full-stage browser workspace without losing panels", async () => {
    const state = makeBrowserState();
    const client = createMockClient({
      getBrowserState: vi.fn().mockResolvedValue({ active: true, browser_state: state }),
    });

    render(<App client={client} disableWebSocket />);

    expect(await screen.findByTestId("browser-task-panel")).toHaveAttribute("data-mode", "compact");
    expect(screen.getByTestId("orb-stage")).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("Open full browser workspace"));

    expect(await screen.findByTestId("browser-stage")).toBeInTheDocument();
    expect(screen.getByTestId("browser-task-panel")).toHaveAttribute("data-mode", "workspace");
    expect(screen.getByTestId("conversation-panel")).toBeInTheDocument();

    // Minimize restores orb-stage and keeps floating workspace chip
    fireEvent.click(screen.getByLabelText("Minimize browser workspace"));
    expect(await screen.findByTestId("orb-stage")).toBeInTheDocument();
  });

  it("filters cross-session browser_state WebSocket events, clears on New Session, and resyncs on reconnect", async () => {
    const getBrowserState = vi.fn().mockResolvedValue({ active: false, browser_state: null });
    const client = createMockClient({ getBrowserState });

    render(<App client={client} />);

    await waitFor(() => expect(wsInstances.length).toBe(1));
    await waitFor(() => expect(wsInstances[0].sendSessionBind).toHaveBeenCalledWith("sess-1"));

    // Event belonging to another session must be ignored
    act(() => {
      wsInstances[0].emitEvent({
        type: "browser_state",
        session_id: "sess-other",
        browser_state: makeBrowserState({ session_id: "sess-other", original_goal: "Wrong session" }),
      });
    });
    expect(screen.queryByTestId("browser-task-panel")).not.toBeInTheDocument();

    // Event belonging to active session updates workspace immediately
    act(() => {
      wsInstances[0].emitEvent({
        type: "browser_state",
        session_id: "sess-1",
        browser_state: makeBrowserState({ session_id: "sess-1", original_goal: "Order Pav Bhaji" }),
      });
    });
    expect(await screen.findByTestId("browser-task-panel")).toBeInTheDocument();

    // WS reconnect triggers fresh getBrowserState sync
    getBrowserState.mockClear();
    act(() => {
      wsInstances[0].emitConnection("connected");
    });
    await waitFor(() => expect(getBrowserState).toHaveBeenCalledWith("sess-1"));

    // Creating a new session clears old session's browser workspace panel
    fireEvent.click(screen.getByTitle("New conversation"));
    await waitFor(() => expect(screen.queryByTestId("browser-task-panel")).not.toBeInTheDocument());
  });
});

describe("Single Persistent Browser Workspace Connection & Control Lifecycle UI", () => {
  it("renders unified persistent browser card without Existing vs Isolated prompts", () => {
    const onConnectEdge = vi.fn();

    render(
      <BrowserWorkspacePanel
        browserState={null}
        mode="workspace"
        onConnectEdge={onConnectEdge}
        onApproveConfirmation={vi.fn()}
        onCancelConfirmation={vi.fn()}
        onCloseBrowser={vi.fn()}
      />
    );

    expect(screen.getByTestId("browser-connection-card")).toBeInTheDocument();
    expect(screen.getByText(/Hey Luck Persistent Edge/i)).toBeInTheDocument();
    expect(screen.queryByText(/--remote-debugging-port=9222/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Connect Existing Edge/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Use Isolated Browser/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Open Browser/i }));
    expect(onConnectEdge).toHaveBeenCalledWith("managed_profile");
  });

  it("shows controller badge, controlled tab marker, Stop Control, Pause/Resume, and Disconnect", () => {
    const onStopControl = vi.fn();
    const onPauseBrowser = vi.fn();
    const onResumeBrowser = vi.fn();
    const onDisconnectBrowser = vi.fn();

    const activeState = makeBrowserState({
      status: "executing",
      connection_state: "controlling",
      connection_mode: "user_edge_cdp",
      browser_authorized: true,
      control_active: true,
      controller_role: "hey_luck",
      controlled_tab_id: "tab_1",
    });

    const { rerender } = render(
      <BrowserWorkspacePanel
        browserState={activeState}
        mode="workspace"
        onStopControl={onStopControl}
        onPauseBrowser={onPauseBrowser}
        onResumeBrowser={onResumeBrowser}
        onDisconnectBrowser={onDisconnectBrowser}
        onApproveConfirmation={vi.fn()}
        onCancelConfirmation={vi.fn()}
        onCloseBrowser={vi.fn()}
      />
    );

    expect(screen.getByTestId("browser-controller-badge")).toHaveTextContent("Hey Luck Controlling");
    expect(screen.getByText("Controlled")).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("Stop browser control"));
    expect(onStopControl).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByLabelText("Pause browser session"));
    expect(onPauseBrowser).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByLabelText("Disconnect Edge browser"));
    expect(onDisconnectBrowser).toHaveBeenCalledTimes(1);

    // Paused user-controlled state shows Resume button and User-Controlled badge
    rerender(
      <BrowserWorkspacePanel
        browserState={makeBrowserState({
          status: "paused",
          connection_state: "paused",
          browser_authorized: true,
          control_active: false,
          controller_role: "user",
          controlled_tab_id: "tab_1",
        })}
        mode="workspace"
        onStopControl={onStopControl}
        onPauseBrowser={onPauseBrowser}
        onResumeBrowser={onResumeBrowser}
        onDisconnectBrowser={onDisconnectBrowser}
        onApproveConfirmation={vi.fn()}
        onCancelConfirmation={vi.fn()}
        onCloseBrowser={vi.fn()}
      />
    );

    expect(screen.getByTestId("browser-controller-badge")).toHaveTextContent("User-Controlled");
    fireEvent.click(screen.getByLabelText("Resume browser session"));
    expect(onResumeBrowser).toHaveBeenCalledTimes(1);
  });

  it("opens Browser Workspace from header button and connects unified Persistent Edge", async () => {
    const getEdgeStatus = vi.fn().mockResolvedValue({
      cdp_reachable: false,
      edge_running: false,
      cdp_url: "",
      discovered_tabs: [],
      message: "Using Hey Luck persistent Microsoft Edge browser.",
      setup_instructions: "",
    });
    const connectBrowser = vi.fn().mockResolvedValue({
      active: true,
      connected: true,
      message: "Connected",
      browser_state: makeBrowserState({
        status: "idle",
        connection_mode: "managed_profile",
        connection_state: "connected",
        browser_authorized: true,
        control_active: false,
        controller_role: "user",
        controlled_tab_id: "edge_tab_1",
        active_tab_id: "edge_tab_1",
        current_title: "Swiggy",
        current_url: "https://www.swiggy.com",
        tabs: [
          {
            tab_id: "edge_tab_1",
            url: "https://www.swiggy.com",
            title: "Swiggy",
            is_active: true,
            created_at: new Date().toISOString(),
          },
        ],
      }),
    });

    const client = createMockClient({ getEdgeStatus, connectBrowser } as Partial<DesktopAPIClient>);
    render(<App client={client} disableWebSocket />);

    const browserBtn = await screen.findByTestId("header-browser-btn");
    fireEvent.click(browserBtn);

    expect(await screen.findByTestId("browser-stage")).toBeInTheDocument();
    await waitFor(() => expect(getEdgeStatus).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole("button", { name: /Open Browser/i }));
    await waitFor(() =>
      expect(connectBrowser).toHaveBeenCalledWith(
        expect.objectContaining({ mode: "managed_profile", authorized: true, sessionId: "sess-1" })
      )
    );
    expect(await screen.findByTestId("browser-controller-badge")).toHaveTextContent("User-Controlled");
  });

  it("renders Persistent Edge badge, Authorize tab button, and Start Control action", () => {
    const onConnectEdge = vi.fn();
    const onStartControl = vi.fn();
    const onSelectControlledTab = vi.fn();

    const { rerender } = render(
      <BrowserWorkspacePanel
        browserState={null}
        onConnectEdge={onConnectEdge}
        onApproveConfirmation={vi.fn()}
        onCancelConfirmation={vi.fn()}
        onCloseBrowser={vi.fn()}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: /Open Browser/i }));
    expect(onConnectEdge).toHaveBeenCalledWith("managed_profile");

    rerender(
      <BrowserWorkspacePanel
        browserState={makeBrowserState({
          status: "idle",
          connection_mode: "managed_profile",
          connection_state: "tab_selected",
          browser_authorized: true,
          control_active: false,
          controller_role: "user",
          controlled_tab_id: "101",
          active_tab_id: "101",
          tabs: [
            {
              tab_id: "101",
              url: "https://www.swiggy.com",
              title: "Swiggy",
              is_active: true,
              created_at: new Date().toISOString(),
            },
            {
              tab_id: "102",
              url: "https://www.amazon.in",
              title: "Amazon",
              is_active: false,
              created_at: new Date().toISOString(),
            },
          ],
        })}
        onStartControl={onStartControl}
        onSelectControlledTab={onSelectControlledTab}
        onApproveConfirmation={vi.fn()}
        onCancelConfirmation={vi.fn()}
        onCloseBrowser={vi.fn()}
      />
    );

    expect(screen.getByTestId("browser-connection-mode-badge")).toHaveTextContent("Persistent Edge");
    fireEvent.click(screen.getByRole("button", { name: /Start browser control/i }));
    expect(onStartControl).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: /Authorize tab Amazon/i }));
    expect(onSelectControlledTab).toHaveBeenCalledWith("102");
  });
});
