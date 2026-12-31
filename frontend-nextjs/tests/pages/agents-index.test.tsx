/**
 * AgentsDashboard page tests (pages/agents/index.tsx, was 0% coverage)
 *
 * Covers: loading/error/empty states, agent list rendering + normalization,
 * search filtering, run/edit/stop/reasoning dialogs, feedback submission,
 * WebSocket live-log streaming, auth redirects, and toast reporting.
 */

import React from "react";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { wsMock as wsBridge } from '../../tests/helpers/wsMock';
import AgentsDashboard, { deadlineInputToUtc, formatLocalTimeZone } from "@/pages/agents/index";
import { handleSessionExpired } from "@/lib/auth-headers";
import { ProductProfileProvider } from "@/lib/product-profile";

const originalFetch = global.fetch;

const mockToast = jest.fn();
const mockRouterPush = jest.fn();
const mockSubscribe = jest.fn();

const mockCreateTeachingCanvas = jest.fn();
const mockAttachTeachingAgent = jest.fn();
const mockRecoverTeachingAttachment = jest.fn();

jest.mock("@/lib/canvas-attachment-intent", () => ({
  ...jest.requireActual("@/lib/canvas-attachment-intent"),
  recoverCanvasAttachment: (...args: unknown[]) => mockRecoverTeachingAttachment(...args),
}));

jest.mock("next-auth/react", () => ({
  ...jest.requireActual("next-auth/react"),
  useSession: () => ({ data: { user: { id: "teacher" }, backendToken: "session-token" } }),
}));

jest.mock("@/lib/canvas-api", () => ({
  createBlankCanvas: (...args: unknown[]) => mockCreateTeachingCanvas(...args),
  attachCanvasAgent: (...args: unknown[]) => mockAttachTeachingAgent(...args),
}));

jest.mock("next/router", () => ({
  useRouter: () => ({
    push: mockRouterPush,
    replace: jest.fn(),
    prefetch: jest.fn(),
    back: jest.fn(),
    reload: jest.fn(),
    pathname: "/agents",
    query: {},
    asPath: "/agents",
    events: { on: jest.fn(), off: jest.fn(), emit: jest.fn() },
  }),
}));

jest.mock("@/components/ui/use-toast", () => ({
  useToast: () => ({ toast: mockToast }),
}));

// A frame staged before mount, delivered to the first listener that registers.
let mockSeedFrame: any = null;

/** `render`, then deliver any frame staged before the mount. */
function renderAgents(ui: React.ReactElement) {
  const utils = render(ui);
  if (mockSeedFrame) {
    const frame = mockSeedFrame;
;
    wsBridge().emit(frame);
  }
  return utils;
}

let wsState: any = {
  isConnected: false,
  lastMessage: null,
  subscribe: mockSubscribe,
};

// The page reads frames through the socket's `onMessage` listener — the
// `lastMessage` state slot coalesces a burst, and a run's `agent_step_update`
// frames arrive as a burst, so the live log rendered with whole steps missing.
// `seed` replays a frame staged in `wsState` before mount, mirroring a frame
// that arrived just before the page subscribed.
jest.mock("@/hooks/useWebSocket", () => {
  const mock = require('../../tests/helpers/wsMock').createWebSocketMock({
    isConnectedOf: () => wsState.isConnected,
    // The component's own subscribe spy, so the existing channel assertions
    // keep testing the same thing.
    subscribe: (channel: string) => mockSubscribe(channel),
    seed: () => wsState.lastMessage,
  });
  return { useWebSocket: mock };
});

// handleSessionExpired redirects via window.location.href, which jsdom
// cannot navigate — mock it (implementation is set per-test because the
// jest config resets mocks between tests).
jest.mock("@/lib/auth-headers", () => ({
  handleSessionExpired: jest.fn(() => true),
}));

jest.mock("@/components/Agents/AgentCard", () => {
  const MockAgentCard = ({ agent, onRun, onStop, onChat, onEdit, onViewReasoning, onTeach }: any) => (
    <div data-testid={`agent-card-${agent.id}`}>
      <span className="agent-name">{agent.name}</span>
      <button onClick={() => onRun(agent.id)}>Run</button>
      <button onClick={() => onStop(agent.id)}>Stop</button>
      <button onClick={() => onChat(agent.id)}>Chat</button>
      <button onClick={() => onTeach(agent.id)}>Teach {agent.id}</button>
      <button onClick={() => onEdit(agent.id)}>Edit</button>
      <button onClick={() => onViewReasoning(agent.id)}>Reasoning</button>
    </div>
  );
  return { __esModule: true, default: MockAgentCard };
});

jest.mock("@/components/Agents/AgentTerminal", () => ({
  __esModule: true,
  default: ({ logs }: any) => (
    <div data-testid="agent-terminal">
      {Array.isArray(logs) && logs.map((l: any, i: number) => <div key={i}>{l.text}</div>)}
    </div>
  ),
}));

jest.mock("@/components/Agents/MaturityProgression", () => ({
  __esModule: true,
  MaturityProgression: () => <div data-testid="maturity-progression">Maturity</div>,
}));

jest.mock("@/components/Agents/AgentReasoningAudit", () => ({
  __esModule: true,
  default: ({ agentId }: any) => <div data-testid="reasoning-viewer">Original audit for {agentId}</div>,
}));

const AGENTS = [
  {
    id: "a1",
    name: "Sales Agent",
    description: "Handles sales ops",
    category: "sales",
    status: "supervised",
  },
  {
    id: "a2",
    name: "Support Agent",
    description: "Handles support",
    category: "support",
    status: "running",
  },
];

const okJson = (body: any) => ({ ok: true, status: 200, statusText: "OK", json: async () => body });

describe("AgentsDashboard", () => {
  let mockFetch: jest.Mock;

  it("retains and verifies an attachment before opening the teaching Canvas", async () => {
    mockCreateTeachingCanvas.mockResolvedValue({ canvas_id: "teach-canvas" });
    mockAttachTeachingAgent.mockImplementation(async (canvasId, agentId, role, intent, token) => {
      expect(intent).toMatchObject({ actorId: "teacher", canvasId, agentId, role });
      expect(token).toBe("session-token");
      const key = "atom.canvas.attachment.teacher.teach-canvas";
      expect(JSON.parse(sessionStorage.getItem(key)!)).toEqual(intent);
      return {
        success: true, requested_role: role, actor_id: "teacher",
        canvas_id: canvasId, agent_id: agentId, operation_id: intent.operationId,
        audit_id: intent.operationId, join_status: "joined",
        agents: [{ canvas_id: canvasId, agent_id: agentId }],
        verification: { status: "verified", effect: "committed", audit_id: intent.operationId },
      };
    });
    renderAgents(<AgentsDashboard />);
    fireEvent.click(await screen.findByRole("button", { name: "Teach a1" }));
    await waitFor(() => expect(mockRouterPush).toHaveBeenCalledWith("/canvas/teach-canvas?agent_id=a1&side=training"));
    expect(mockCreateTeachingCanvas).toHaveBeenCalledTimes(1);
    expect(mockAttachTeachingAgent).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem("atom.canvas.attachment.teacher.teach-canvas")).toBeNull();
  });

  it("checks the original attachment after reload without creating another Canvas", async () => {
    mockCreateTeachingCanvas.mockResolvedValue({ canvas_id: "teach-canvas" });
    mockAttachTeachingAgent.mockRejectedValue(new Error("confirmation lost"));
    mockRecoverTeachingAttachment.mockImplementation(async (intent) => ({
      success: true, requested_role: intent.role, actor_id: intent.actorId,
      canvas_id: intent.canvasId, agent_id: intent.agentId, operation_id: intent.operationId,
      audit_id: intent.operationId, join_status: "already_present",
      agents: [{ canvas_id: intent.canvasId, agent_id: intent.agentId }],
      verification: { status: "already_applied", effect: "committed", audit_id: intent.operationId },
    }));

    const first = renderAgents(<AgentsDashboard />);
    fireEvent.click(await screen.findByRole("button", { name: "Teach a1" }));
    await waitFor(() => expect(mockToast).toHaveBeenCalledWith(
      expect.objectContaining({ description: "confirmation lost" }),
    ));
    expect(mockRouterPush).not.toHaveBeenCalled();
    const retained = JSON.parse(sessionStorage.getItem("atom.canvas.attachment.teacher.teach-canvas")!);
    first.unmount();

    renderAgents(<AgentsDashboard />);
    fireEvent.click(await screen.findByRole("button", { name: "Teach a1" }));
    await waitFor(() => expect(mockRouterPush).toHaveBeenCalledWith("/canvas/teach-canvas?agent_id=a1&side=training"));
    expect(mockRecoverTeachingAttachment).toHaveBeenCalledWith(retained, "session-token");
    expect(mockCreateTeachingCanvas).toHaveBeenCalledTimes(1);
    expect(mockAttachTeachingAgent).toHaveBeenCalledTimes(1);
  });

  beforeEach(() => {
    jest.clearAllMocks();
    sessionStorage.clear();
    localStorage.clear();
    localStorage.setItem("auth_token", "tok");
    wsState = { isConnected: false, lastMessage: null, subscribe: mockSubscribe };
    const okProgress = (id: string) =>
      okJson({ success: true, data: {
        agent_id: id, current_tier: "student", next_tier: "intern",
        next_threshold_episodes: 10, episodes_to_next: 10, episode_count: 0,
        criteria: {},
      }});
    mockFetch = jest.fn((url: any) => {
      const u = typeof url === 'string' ? url : String(url);
      if (u.includes('/graduation-progress')) {
        const id = u.split('/')[u.split('/').length - 2];
        return Promise.resolve(okProgress(id));
      }
      return Promise.resolve(okJson({ success: true, data: AGENTS }));
    });
    global.fetch = mockFetch;
  });

  afterEach(async () => {
    // Drain page-owned effects while the controlled fetch is still installed.
    // Restoring it first lets a delayed graduation request escape into MSW.
    await act(async () => { await Promise.resolve(); });
    global.fetch = originalFetch;
  });

  test("shows loading state before agents resolve", () => {
    renderAgents(<AgentsDashboard />);
    expect(screen.getByText("Loading agents...")).toBeInTheDocument();
    expect(screen.getByText("Agent Control Center")).toBeInTheDocument();
  });

  test("renders agent list with normalized maturity derived from status", async () => {
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());
    expect(screen.getByTestId("agent-card-a2")).toBeInTheDocument();
    expect(screen.getByText("Sales Agent")).toBeInTheDocument();
    expect(screen.getByText("Support Agent")).toBeInTheDocument();
    expect(screen.queryByText("Loading agents...")).not.toBeInTheDocument();
  });

  test("accepts a bare array response shape", async () => {
    mockFetch.mockResolvedValue(okJson(AGENTS));
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());
  });

  test("core profile empty state omits deferred marketplace/automation links", async () => {
    mockFetch.mockResolvedValue(okJson({ success: true, data: [] }));
    renderAgents(<AgentsDashboard />);
    await waitFor(() =>
      expect(screen.getByText(/No agents found/)).toBeInTheDocument()
    );
    expect(screen.getByText("Chat with an agent")).toBeInTheDocument();
    expect(screen.queryByText("Browse templates")).not.toBeInTheDocument();
    expect(screen.queryByText("Describe a workflow")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "template" })).not.toBeInTheDocument();
  });

  test("full profile empty state keeps marketplace/automation affordances", async () => {
    mockFetch.mockResolvedValue(okJson({ success: true, data: [] }));
    const baseFetch = mockFetch;
    global.fetch = jest.fn((url: any, ...args: any[]) => {
      if (String(url).includes("/api/product/profile")) {
        return Promise.resolve(okJson({
          profile: "full",
          version: "test",
          statement: "Full test profile",
          capabilities: {
            agents: { label: "Agents", enabled: true },
            marketplace: { label: "Marketplace", enabled: true },
            automations: { label: "Automations", enabled: true },
          },
          enabled_capabilities: ["agents", "marketplace", "automations"],
          deferred_capabilities: [],
          routes: {
            "/agents": "agents",
            "/marketplace": "marketplace",
            "/automations": "automations",
          },
        }));
      }
      return baseFetch(url, ...args);
    }) as any;

    render(
      <ProductProfileProvider>
        <AgentsDashboard />
      </ProductProfileProvider>
    );
    await waitFor(() =>
      expect(screen.getByText("Browse templates")).toBeInTheDocument()
    );
    expect(screen.getByText("Describe a workflow")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "template" })).toBeInTheDocument();
  });

  test("absence of a legacy token delegates session resolution to the shared transport", async () => {
    localStorage.clear();
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId('agent-card-a1')).toBeInTheDocument());
    expect(mockRouterPush).not.toHaveBeenCalledWith('/login');
    const list = mockFetch.mock.calls.find((call: any[]) => String(call[0]).endsWith('/api/agents/'));
    expect(list).toBeDefined();
    expect(list![1]).toEqual(expect.objectContaining({ retry: false }));
    expect(list![1].headers.Authorization).toBeUndefined();
  });

  test("permission refusal does not discard a valid session", async () => {
    mockFetch.mockResolvedValue({ ok: false, status: 403, statusText: 'Forbidden', json: async () => ({ detail: 'Not allowed' }) });
    renderAgents(<AgentsDashboard />);
    await screen.findByText(/Failed to load agents/);
    expect(handleSessionExpired).not.toHaveBeenCalled();
    expect(localStorage.getItem('auth_token')).toBe('tok');
  });

  // The page fires several fetches on mount (useProviderStatus's onboarding
  // probe, graduation-progress, ...). A bare mockRejectedValueOnce can be
  // consumed by one of those, never reaching fetchAgents — scope the
  // rejection to the agents list URL instead.
  const rejectAgentsList = () => {
    mockFetch.mockImplementation((url: any) => {
      const u = typeof url === "string" ? url : String(url);
      if (u.includes("/api/agents/") && !u.includes("graduation-progress")) {
        return Promise.reject(new Error("network down"));
      }
      if (u.includes("/graduation-progress")) {
        const id = u.split("/")[u.split("/").length - 2];
        return Promise.resolve(okJson({ success: true, data: {
          agent_id: id, current_tier: "student", next_tier: "intern",
          next_threshold_episodes: 10, episodes_to_next: 10, episode_count: 0,
          criteria: {},
        }}));
      }
      return Promise.resolve(okJson({ success: true, data: AGENTS }));
    });
  };

  test("shows error when fetch fails", async () => {
    rejectAgentsList();
    const { unmount } = renderAgents(<AgentsDashboard />);
    await waitFor(() =>
      expect(screen.getByText(/Failed to load agents: network down/)).toBeInTheDocument()
    );
    unmount();
  });

  test("poll refresh clears a previously shown error", async () => {
    jest.useFakeTimers();
    try {
      let failOnce = true;
      mockFetch.mockImplementation((url: any) => {
        const u = typeof url === "string" ? url : String(url);
        if (u.includes("/api/agents/") && !u.includes("graduation-progress")) {
          if (failOnce) {
            failOnce = false;
            return Promise.reject(new Error("network down"));
          }
          return Promise.resolve(okJson({ success: true, data: AGENTS }));
        }
        if (u.includes("/graduation-progress")) {
          const id = u.split("/")[u.split("/").length - 2];
          return Promise.resolve(okJson({ success: true, data: {
            agent_id: id, current_tier: "student", next_tier: "intern",
            next_threshold_episodes: 10, episodes_to_next: 10, episode_count: 0,
            criteria: {},
          }}));
        }
        return Promise.resolve(okJson({ success: true, data: AGENTS }));
      });
      renderAgents(<AgentsDashboard />);
      await waitFor(() =>
        expect(screen.getByText(/Failed to load agents: network down/)).toBeInTheDocument()
      );
      await act(async () => {
        jest.advanceTimersByTime(5000);
      });
      await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());
      expect(screen.queryByText(/Failed to load agents/)).not.toBeInTheDocument();
    } finally {
      jest.useRealTimers();
    }
  });

  test("surfaces structured backend error on non-ok response", async () => {
    mockFetch.mockResolvedValue({
      ok: false,
      status: 500,
      statusText: "Internal Server Error",
      json: async () => ({ error: { message: "DB schema drift" } }),
    });
    renderAgents(<AgentsDashboard />);
    await waitFor(() =>
      expect(screen.getByText("Failed to load agents: DB schema drift")).toBeInTheDocument()
    );
  });

  test("non-ok non-JSON body keeps statusText as fallback", async () => {
    mockFetch.mockResolvedValue({
      ok: false,
      status: 500,
      statusText: "Internal Server Error",
      json: async () => {
        throw new Error("not json");
      },
    });
    renderAgents(<AgentsDashboard />);
    await waitFor(() =>
      expect(screen.getByText("Failed to load agents: Internal Server Error")).toBeInTheDocument()
    );
  });

  test("401 clears token and delegates to the shared session-expired handler", async () => {
    localStorage.setItem("auth_token", "stale-token");
    (handleSessionExpired as jest.Mock).mockImplementation(() => {
      localStorage.removeItem("auth_token");
      localStorage.removeItem("token");
      return true;
    });
    mockFetch.mockResolvedValue({
      ok: false,
      status: 401,
      statusText: "Unauthorized",
      json: async () => ({}),
    });
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(handleSessionExpired).toHaveBeenCalled());
    expect(localStorage.getItem("auth_token")).toBeNull();
  });

  test("filters agents by search query on name or category", async () => {
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    const search = screen.getByTestId("agent-search-input");
    fireEvent.change(search, { target: { value: "support" } });
    expect(screen.getByTestId("agent-card-a2")).toBeInTheDocument();
    expect(screen.queryByTestId("agent-card-a1")).not.toBeInTheDocument();

    fireEvent.change(search, { target: { value: "sales" } });
    expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument();
    expect(screen.queryByTestId("agent-card-a2")).not.toBeInTheDocument();

    fireEvent.change(search, { target: { value: "" } });
    expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument();
    expect(screen.getByTestId("agent-card-a2")).toBeInTheDocument();
  });

  test("run dialog executes agent run successfully and closes", async () => {
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    fireEvent.click(screen.getAllByText("Run")[0]);
    expect(screen.getByRole("heading", { name: "Run Agent" })).toBeInTheDocument();

    fireEvent.change(screen.getByRole("textbox", { name: "Run instructions" }), {
      target: { value: "Close the books" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Run Agent" }));

    // The step arrives while the run is in flight — the realistic order.
    mockSeedFrame = null;
    wsBridge().emit(null);
    await waitFor(() => expect(mockToast).toHaveBeenCalledWith(
      expect.objectContaining({ title: "Agent Started Successfully" })
    ));
    expect(mockToast).toHaveBeenCalledWith(
      expect.objectContaining({
        title: "Agent Started Successfully",
        description: "Agent a1 is now running with your instructions.",
      })
    );
  });

  test("run dialog shows error toast and appends error log on failure", async () => {
    mockFetch.mockImplementation((url: any) => {
      const u = String(url);
      if (u.includes('/run')) {
        return Promise.resolve({ ok: false, status: 400, statusText: "Bad Request", json: async () => ({ detail: "Agent busy" }) });
      }
      return Promise.resolve(okJson({ success: true, data: AGENTS }));
    });
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    fireEvent.click(screen.getAllByText("Run")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Run Agent" }));

    await waitFor(() =>
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Failed to start", description: "Agent busy" })
      )
    );
  });

  test("run dialog handles network errors", async () => {
    mockFetch.mockImplementation((url: any) => {
      const u = String(url);
      if (u.includes('/run')) return Promise.reject(new Error("offline"));
      return Promise.resolve(okJson({ success: true, data: AGENTS }));
    });
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    fireEvent.click(screen.getAllByText("Run")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Run Agent" }));

    await waitFor(() =>
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Error", description: "Network error" })
      )
    );
  });

  // --- Optional absolute deadline -------------------------------------
  const findRunPost = () =>
    mockFetch.mock.calls.find(([url, init]: any[]) =>
      String(url).includes("/api/agents/a1/run") &&
      String(init?.method || "GET").toUpperCase() === "POST"
    ) as any[] | undefined;

  test("run request omits the deadline field entirely when left blank", async () => {
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    fireEvent.click(screen.getAllByText("Run")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Run Agent" }));

    await waitFor(() => expect(findRunPost()).toBeDefined());
    const body = JSON.parse(findRunPost()![1].body);
    expect(body).toEqual({ parameters: { task_input: "" } });
    expect("deadline" in body).toBe(false);
  });

  test("run request sends a local deadline as a top-level UTC instant", async () => {
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    fireEvent.click(screen.getAllByText("Run")[0]);
    const deadlineInput = screen.getByLabelText("Deadline (optional)");
    expect(deadlineInput).toHaveAttribute("type", "datetime-local");
    fireEvent.change(deadlineInput, { target: { value: "2099-01-15T09:30" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Run instructions" }), {
      target: { value: "Close the books" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Run Agent" }));

    await waitFor(() => expect(findRunPost()).toBeDefined());
    const body = JSON.parse(findRunPost()![1].body);
    expect(body.parameters.task_input).toBe("Close the books");
    expect(body.deadline).toBe(
      new Date(2099, 0, 15, 9, 30, 0, 0).toISOString()
    );
    expect(body.deadline.endsWith("Z")).toBe(true);
  });

  test("past deadline blocks the run and explains why", async () => {
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    fireEvent.click(screen.getAllByText("Run")[0]);
    fireEvent.change(screen.getByLabelText("Deadline (optional)"), {
      target: { value: "2020-01-01T09:00" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Run Agent" }));

    expect(await screen.findByTestId("run-deadline-error")).toHaveTextContent(
      /future/i
    );
    expect(screen.getByLabelText("Deadline (optional)")).toHaveAttribute(
      "aria-invalid",
      "true"
    );
    expect(
      mockFetch.mock.calls.some(([url]: any[]) => String(url).includes("/run"))
    ).toBe(false);
    // The dialog stays open so the deadline can be corrected.
    expect(screen.getByRole("heading", { name: "Run Agent" })).toBeInTheDocument();
  });

  test("deadline helper text names the local timezone and UTC conversion", async () => {
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    fireEvent.click(screen.getAllByText("Run")[0]);
    expect(screen.getByTestId("run-deadline-help")).toHaveTextContent(
      /local timezone/i
    );
    expect(screen.getByTestId("run-deadline-help")).toHaveTextContent(/UTC/);
    expect(
      screen.getByTestId("run-deadline-timezone").textContent?.trim().length
    ).toBeGreaterThan(0);
  });

  test("an invalid deadline is rejected before it can reach the API", () => {
    const now = new Date(2099, 0, 1, 12, 0, 0, 0).getTime();

    expect(deadlineInputToUtc("", now)).toEqual({});
    expect(deadlineInputToUtc("   ", now)).toEqual({});
    expect(deadlineInputToUtc("not-a-date", now)).toEqual({
      error: "Enter a valid date and time.",
    });
    // Out-of-range components are normalized by Date, not silently accepted.
    expect(deadlineInputToUtc("2099-13-01T10:00", now)).toEqual({
      error: "Enter a valid date and time.",
    });
    expect(deadlineInputToUtc("2099-02-31T10:00", now)).toEqual({
      error: "Enter a valid date and time.",
    });
    expect(deadlineInputToUtc("2099-01-15 09:30", now)).toEqual({
      error: "Enter a valid date and time.",
    });
  });

  test("deadline conversion treats input as local wall clock and rejects the past", () => {
    const now = new Date(2099, 0, 1, 12, 0, 0, 0).getTime();

    expect(deadlineInputToUtc("2099-01-15T09:30", now)).toEqual({
      deadline: new Date(2099, 0, 15, 9, 30, 0, 0).toISOString(),
    });
    // Seconds are accepted when the browser provides them.
    expect(deadlineInputToUtc("2099-01-15T09:30:45", now)).toEqual({
      deadline: new Date(2099, 0, 15, 9, 30, 45, 0).toISOString(),
    });
    expect(deadlineInputToUtc("2098-12-31T23:59", now)).toEqual({
      error: "Choose a deadline in the future.",
    });
    expect(deadlineInputToUtc("2099-01-01T12:00", now)).toEqual({
      error: "Choose a deadline in the future.",
    });
  });

  test("timezone label names the zone or carries a UTC offset", () => {
    const label = formatLocalTimeZone(new Date(2099, 0, 15));
    expect(label.trim().length).toBeGreaterThan(0);
    expect(label).toMatch(/UTC/);
    if (label !== "UTC") {
      expect(label).toMatch(/UTC[+-]\d{2}:\d{2}/);
    }
  });

  test("stop agent success path", async () => {
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    fireEvent.click(screen.getAllByText("Stop")[0]);
    await waitFor(() =>
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Agent Stopped" })
      )
    );
    expect(mockFetch).toHaveBeenCalledWith(
      expect.stringContaining("/api/agents/a1/stop"),
      expect.objectContaining({ method: "POST" })
    );
  });

  test("stop agent failure path", async () => {
    mockFetch.mockImplementation((url: any) => {
      const u = String(url);
      if (u.includes('/stop')) {
        return Promise.resolve({ ok: false, status: 500, statusText: "Error", json: async () => ({ message: "stop failed" }) });
      }
      return Promise.resolve(okJson({ success: true, data: AGENTS }));
    });
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    fireEvent.click(screen.getAllByText("Stop")[0]);
    await waitFor(() =>
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Failed to stop", description: "stop failed" })
      )
    );
  });

  test("stop agent network error path", async () => {
    mockFetch.mockImplementation((url: any) => {
      const u = String(url);
      if (u.includes('/stop')) return Promise.reject(new Error("offline"));
      return Promise.resolve(okJson({ success: true, data: AGENTS }));
    });
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    fireEvent.click(screen.getAllByText("Stop")[0]);
    await waitFor(() =>
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Error", description: "Network error" })
      )
    );
  });

  test("edit dialog saves changes successfully", async () => {
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    fireEvent.click(screen.getAllByText("Edit")[0]);
    expect(screen.getByText("Edit Agent")).toBeInTheDocument();
    expect(screen.getByLabelText("Name")).toHaveValue("Sales Agent");

    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Sales Pro" } });
    fireEvent.click(screen.getByText("Save Changes"));

    await waitFor(() =>
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Agent Updated" })
      )
    );
  });

  test("edit dialog surfaces backend error", async () => {
    mockFetch.mockImplementation((url: any, opts?: any) => {
      const u = String(url);
      if (u.includes('/api/agents/') && opts?.method && String(opts.method).toUpperCase() !== "GET") {
        return Promise.resolve({ ok: false, status: 400, statusText: "Bad Request", json: async () => ({ error: { message: "name too short" } }) });
      }
      return Promise.resolve(okJson({ success: true, data: AGENTS }));
    });
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    fireEvent.click(screen.getAllByText("Edit")[0]);
    fireEvent.click(screen.getByText("Save Changes"));

    await waitFor(() =>
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Failed to update", description: "name too short" })
      )
    );
  });

  test("reasoning modal delegates the selected agent to the original-source audit", async () => {
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());
    fireEvent.click(screen.getAllByText("Reasoning")[0]);
    expect(screen.getByTestId("reasoning-viewer")).toHaveTextContent('Original audit for a1');
    expect(screen.getByText(/Agent Reasoning Audit: Sales Agent/)).toBeInTheDocument();
    fireEvent.click(screen.getByText("Close"));
    expect(screen.queryByTestId("reasoning-viewer")).not.toBeInTheDocument();
  });

  test("reasoning modal never treats an agent id as an execution or submits fabricated feedback", async () => {
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());
    fireEvent.click(screen.getAllByText("Reasoning")[0]);
    expect(mockFetch.mock.calls.filter((call: any[]) => String(call[0]).includes('/api/reasoning/'))).toHaveLength(0);
  });

  test("subscribes to workspace channel when websocket connects", async () => {
    wsState = { isConnected: true, lastMessage: null, subscribe: mockSubscribe };
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(mockSubscribe).toHaveBeenCalledWith("workspace:default"));
    expect(screen.getByText("Live Connection")).toBeInTheDocument();
  });

  test("shows offline badge when websocket disconnected", async () => {
    renderAgents(<AgentsDashboard />);
    expect(screen.getByText("Offline")).toBeInTheDocument();
  });

  test("streams agent step updates for the active agent into live logs", async () => {
    wsState = { isConnected: true, lastMessage: null, subscribe: mockSubscribe };
;;
    const { unmount } = renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());
    fireEvent.click(screen.getAllByText("Run")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Run Agent" }));

    // The step arrives while the run is in flight — the realistic order.
    mockSeedFrame = null;
    wsBridge().emit({
        type: "agent_step_update",
        data: { agent_id: "a1", step: { thought: "checking inventory" } },
      });    await waitFor(() =>
      expect(screen.getAllByText(/Thought: checking inventory/).length).toBeGreaterThan(0)
    );
    unmount();
  });

  test("appends Action prefix log when step has no thought", async () => {
    wsState = { isConnected: true, lastMessage: null, subscribe: mockSubscribe };
;;
    const { unmount } = renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());
    fireEvent.click(screen.getAllByText("Run")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Run Agent" }));

    // The step arrives while the run is in flight — the realistic order.
    mockSeedFrame = null;
    wsBridge().emit({
        type: "agent_step_update",
        data: { agent_id: "a1", step: { action: { name: "search" } } },
      });    await waitFor(() =>
      expect(screen.getAllByText(/Action: \{/).length).toBeGreaterThan(0)
    );
    unmount();
  });

  test("appends Observation prefix log when step only has output", async () => {
    wsState = { isConnected: true, lastMessage: null, subscribe: mockSubscribe };
;;
    const { unmount } = renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());
    fireEvent.click(screen.getAllByText("Run")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Run Agent" }));

    // The step arrives while the run is in flight — the realistic order.
    mockSeedFrame = null;
    wsBridge().emit({
        type: "agent_step_update",
        data: { agent_id: "a1", step: { output: "found 3" } },
      });    await waitFor(() =>
      expect(screen.getAllByText(/Observation: found 3/).length).toBeGreaterThan(0)
    );
    unmount();
  });

  test("appends final answer log when step has final_answer", async () => {
    wsState = { isConnected: true, lastMessage: null, subscribe: mockSubscribe };
;;
    const { unmount } = renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());
    fireEvent.click(screen.getAllByText("Run")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Run Agent" }));

    // The step arrives while the run is in flight — the realistic order.
    mockSeedFrame = null;
    wsBridge().emit({
        type: "agent_step_update",
        data: { agent_id: "a1", step: { thought: "done", final_answer: "42" } },
      });    await waitFor(() =>
      expect(screen.getAllByText(/Final Answer: 42/).length).toBeGreaterThan(0)
    );
    unmount();
  });

  test("agent_status_change appends status log and refreshes agents", async () => {
    wsState = { isConnected: true, lastMessage: null, subscribe: mockSubscribe };
;;
    const { unmount } = renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());
    const callsBeforeRun = mockFetch.mock.calls.length;
    fireEvent.click(screen.getAllByText("Run")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Run Agent" }));

    // The step arrives while the run is in flight — the realistic order.
    mockSeedFrame = null;
    wsBridge().emit({
        type: "agent_status_change",
        data: { agent_id: "a1", status: "failed", error: "boom" },
      });    await waitFor(() =>
      expect(screen.getAllByText(/Status Changed: failed - Error: boom/).length).toBeGreaterThan(0)
    );
    expect(mockFetch.mock.calls.length).toBeGreaterThan(callsBeforeRun);
    unmount();
  });

  test("agent_status_change appends status log without error suffix", async () => {
    wsState = { isConnected: true, lastMessage: null, subscribe: mockSubscribe };
;;
    const { unmount } = renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());
    fireEvent.click(screen.getAllByText("Run")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Run Agent" }));

    // The step arrives while the run is in flight — the realistic order.
    mockSeedFrame = null;
    wsBridge().emit({
        type: "agent_status_change",
        data: { agent_id: "a1", status: "success" },
      });    await waitFor(() =>
      expect(screen.getAllByText(/Status Changed: success/).length).toBeGreaterThan(0)
    );
    unmount();
  });

  test("ignores agent_step_update for a different agent", async () => {
    wsState = { isConnected: true, lastMessage: null, subscribe: mockSubscribe };
;;
    const { unmount } = renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());
    fireEvent.click(screen.getAllByText("Run")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Run Agent" }));

    // The step arrives while the run is in flight — the realistic order.
    mockSeedFrame = null;
    wsBridge().emit({
        type: "agent_step_update",
        data: { agent_id: "other", step: { thought: "irrelevant" } },
      });    await waitFor(() =>
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Agent Started Successfully" })
      )
    );
    expect(screen.queryByText(/Thought: irrelevant/)).not.toBeInTheDocument();
    unmount();
  });

  test("chat button navigates to /chat with agent id", async () => {
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());
    fireEvent.click(screen.getAllByText("Chat")[0]);
    expect(mockRouterPush).toHaveBeenCalledWith("/chat?agent_id=a1");
  });

  test("cancel buttons close run and edit dialogs", async () => {
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    fireEvent.click(screen.getAllByText("Run")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("heading", { name: "Run Agent" })).not.toBeInTheDocument();

    fireEvent.click(screen.getAllByText("Edit")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Edit Agent")).not.toBeInTheDocument();
  });

  test("closing the reasoning surface does not issue a feedback write", async () => {
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());
    fireEvent.click(screen.getAllByText("Reasoning")[0]);
    fireEvent.click(screen.getByText("Close"));
    expect(mockFetch.mock.calls.filter((call: any[]) => String(call[0]).includes('/feedback'))).toHaveLength(0);
  });

  test("save changes network error shows error toast", async () => {
    mockFetch.mockImplementation((url: any, opts?: any) => {
      const u = String(url);
      if (u.includes('/api/agents/') && opts?.method && String(opts.method).toUpperCase() !== "GET") {
        return Promise.reject(new Error("offline"));
      }
      return Promise.resolve(okJson({ success: true, data: AGENTS }));
    });
    renderAgents(<AgentsDashboard />);
    await waitFor(() => expect(screen.getByTestId("agent-card-a1")).toBeInTheDocument());

    fireEvent.click(screen.getAllByText("Edit")[0]);
    fireEvent.click(screen.getByText("Save Changes"));
    await waitFor(() =>
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Error", description: "Network error" })
      )
    );
  });
});


// These child flows have their own controls; page wiring tests must not call
// a developer backend for onboarding, OAuth or maturity proposals.
jest.mock("@/components/Agents/MaturityApprovalPanel", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/Agents/GuidedAgentCreator", () => ({ GuidedAgentCreator: () => null }));
jest.mock("@/components/Agents/AutomationSuggestionsPanel", () => ({ AutomationSuggestionsPanel: () => null }));
jest.mock("@/components/Agents/AgentMaturityGuide", () => ({ AgentMaturityGuideDialog: () => null }));
let unhandledRequestWarnings: jest.SpyInstance;
beforeEach(() => { unhandledRequestWarnings = jest.spyOn(console, "warn"); });
afterEach(() => {
  const unhandled = unhandledRequestWarnings.mock.calls.filter(
    (args) => args.some((arg) => typeof arg === "string" && arg.includes("captured a request without a matching request handler")));
  unhandledRequestWarnings.mockRestore();
  expect(unhandled).toEqual([]);
});

// Keep the real launch/onboarding UI while isolating its unrelated transports.
jest.mock("@/lib/api", () => ({ apiClient: {
  fetch: (path: string, options: any) => global.fetch(path, options),
  get: async (path: string) => {
    if (path === "/api/v1/auth/oauth/tokens") return { data: { integrations: [] } };
    if (path === "/api/v1/auth/oauth/config-status") return { data: {} };
    if (path === "/api/data-ingestion/available-integrations") return { data: { data: [] } };
    throw new Error(`Unexpected launch-guide request: ${path}`);
  },
} }));
jest.mock("@/lib/maturity-api", () => ({ listTrainingProposals: async () => [] }));
