/**
 * CanvasDetailPage tests (pages/canvas/[id].tsx, was 0% coverage)
 *
 * Covers: loading/not-found states, canvas render with version derivation,
 * email metadata derivation, version history panel, delete flow, the agent
 * side-chat (user/assistant/system messages, no-provider + network errors),
 * and live WebSocket canvas:update handling (including mini_app_state guard).
 */

import React from "react";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import CanvasDetailPage from "@/pages/canvas/[id]";

/** jsdom lacks PointerEvent; a plain Event carrying clientX is enough. */
function pointerEvent(type: string, props: Record<string, any> = {}): Event {
  const event = new Event(type, { bubbles: true, cancelable: true });
  Object.assign(event, props);
  return event;
}

const mockRouterPush = jest.fn();

// Mutable router mock (wsState pattern) so tests can vary the query —
// e.g. ?agent_id= for the chat-feedback training-loop tests.
let mockRouterState: any;

jest.mock("next/router", () => ({
  useRouter: () => mockRouterState,
}));

// The page reads the authenticated grading identity from useSession. Tests
// render the page directly (no SessionProvider/_app), so mock this boundary
// explicitly instead of letting NextAuth attempt to discover a provider or
// make an auth request. Individual tests may replace the state before render.
let mockSessionState: any;
jest.mock("@/lib/user-role", () => ({ useUserRole: () => ({ userId: mockSessionState?.data?.user?.id ?? null }) }));
jest.mock("next-auth/react", () => ({
  useSession: () => mockSessionState,
  signIn: jest.fn(),
  signOut: jest.fn(),
}));

let wsState: any = { lastMessage: null, isConnected: true };
// Registered page handlers + the last frame delivered, so the mock hook
// behaves like the real one: handlers fire when a NEW lastMessage arrives.
const mockWsHandlers = new Set<(msg: any) => void>();
let mockWsLastDelivered: any = null;

jest.mock("@/hooks/useWebSocket", () => ({
  // The page destructures { lastMessage, isConnected, onMessage } and
  // registers handleWsMessage through onMessage — a bare data object broke
  // every test with "onMessage is not a function" (49 failures, 2026-09-08).
  // This mini-implementation registers handlers, delivers each NEW
  // lastMessage frame to them (like the real hook), and still lets tests
  // drive frames by reassigning wsState + rerendering.
  useWebSocket: () => {
    const ReactRuntime = jest.requireActual("react") as typeof import("react");
    const { useEffect, useRef } = ReactRuntime;
    // STABLE identity (like the real hook's useCallback): a fresh fn per
    // render would re-run the page's registration effect each render, and
    // its cleanup would unsubscribe before this delivery effect ran.
    const onMessageRef = useRef<(handler: (msg: any) => void) => () => void>();
    if (!onMessageRef.current) {
      onMessageRef.current = (handler: (msg: any) => void) => {
        mockWsHandlers.add(handler);
        return () => {
          mockWsHandlers.delete(handler);
        };
      };
    }
    const onMessage = onMessageRef.current!;
    useEffect(() => {
      console.log("MOCK-WS render; handlers=", mockWsHandlers.size, "last=", !!wsState.lastMessage, "delivered=", wsState.lastMessage === mockWsLastDelivered);
      if (wsState.lastMessage && wsState.lastMessage !== mockWsLastDelivered) {
        mockWsLastDelivered = wsState.lastMessage;
        mockWsHandlers.forEach((handler) => handler(wsState.lastMessage));
      }
    });
    return { onMessage, subscribe: jest.fn(), unsubscribe: jest.fn(), ...wsState };
  },
}));

jest.mock("@/hooks/useCanvasStateRegistration", () => ({
  useCanvasStateRegistration: jest.fn(),
}));

const mockPanelFlush = jest.fn();
let mockInitialStarterSaved: any;
jest.mock("@/components/canvas/CanvasPanel", () => ({
  CanvasPanel: ({ lastMessage, registerFlushBeforeSend, emptyTextStarter, onEmptyStarterSaved }: any) => {
    const ReactRuntime = jest.requireActual("react") as typeof import("react");
    if (onEmptyStarterSaved && !mockInitialStarterSaved) mockInitialStarterSaved = onEmptyStarterSaved;
    ReactRuntime.useEffect(() => {
      registerFlushBeforeSend?.(() => mockPanelFlush());
    }, [registerFlushBeforeSend]);
    return (
      <div
        data-testid="canvas-panel"
        data-last-type={(lastMessage?.data as any)?.component}
        data-last-content={JSON.stringify((lastMessage?.data as any)?.data)}
        data-revision={(lastMessage?.data as any)?.revision_audit_id}
        data-empty-starter={emptyTextStarter ? "true" : "false"}
      >
        Panel
        <button
          data-testid="emit-empty-starter-saved"
          aria-label="emit starter save"
          onClick={() => (onEmptyStarterSaved ?? mockInitialStarterSaved)?.({ canvasId: "cv1", content: "saved body", revision: "rev-saved" })}
        />
        <button
          data-testid="emit-empty-starter-saved-other"
          aria-label="emit other canvas starter save"
          onClick={() => (onEmptyStarterSaved ?? mockInitialStarterSaved)?.({ canvasId: "other", content: "other body", revision: "rev-other" })}
        />
      </div>
    );
  },
}));

jest.mock("@/components/canvas/MiniAppHarness", () => ({
  MiniAppHarness: (props: any) => (
    <div
      data-testid="mini-app-harness"
      data-canvas-id={props.canvasId}
      data-principal={props.principal ? "present" : "absent"}
      data-principal-tenant={props.principal?.tenantId}
      data-principal-workspace={props.principal?.workspaceId}
      data-principal-user={props.principal?.userId}
    >
      Harness
    </div>
  ),
}));

jest.mock("@/components/canvas/TrainingPanel", () => ({
  TrainingPanel: (props: any) => (
    <div
      data-testid="training-panel-mock"
      data-canvas-id={props.canvasId}
      data-hint={props.agentIdHint ?? ""}
    >
      TrainingPanel
    </div>
  ),
}));

jest.mock("@/components/layout/Layout", () => ({
  __esModule: true,
  default: ({ children }: any) => <div data-testid="layout">{children}</div>,
  Layout: ({ children }: any) => <div data-testid="layout">{children}</div>,
}));

const mockGet = jest.fn();
const mockPost = jest.fn();
const mockDelete = jest.fn();
const mockFetch = jest.fn();
let mockSubmitStepFeedback = jest.fn().mockResolvedValue(undefined);
let mockFetchSessionTrace = jest.fn().mockResolvedValue({ runs: [] });
jest.mock("@/lib/agent-trace-api", () => ({
  ...jest.requireActual("@/lib/agent-trace-api"),
  fetchSessionTrace: (...args: any[]) => mockFetchSessionTrace(...args),
  submitVerifiedStepFeedback: (payload: any, operationId: string, viewerId?: string) => {
    mockSubmitStepFeedback(payload);
    return jest.requireActual("@/lib/agent-trace-api").submitVerifiedStepFeedback(payload, operationId, viewerId);
  },
  submitStepFeedback: async (payload: any) => {
    mockSubmitStepFeedback(payload);
    // Mirror the real helper's write-through so the existing mockPost-based
    // assertions keep seeing the reasoning-feedback POST.
    const { apiClient } = require("../../lib/api-client");
    await apiClient.post("/api/reasoning/feedback", {
      agent_id: payload.agentId,
      run_id: payload.runId,
      step_index: payload.stepIndex,
      step_content: payload.stepContent,
      feedback_type: payload.feedbackType,
      comment: payload.comment,
      execution_id: payload.executionId,
      step_number: payload.stepNumber,
    }, { retry: false });
  },
}));

jest.mock("../../lib/api-client", () => ({
  apiClient: {
    get: (...args: any[]) => mockGet(...args),
    post: (...args: any[]) => mockPost(...args),
    delete: (...args: any[]) => mockDelete(...args),
    // maturity-api's fetchJson routes through apiClient.fetch
    fetch: (...args: any[]) => mockFetch(...args),
  },
}));

const CANVAS = {
  canvas_id: "cv1",
  title: "Q3 Sales Chart",
  canvas_type: "sheets",
  content: { rows: 10 },
};

function authenticatedSession() {
  return {
    data: {
      user: {
        id: "user-auth-1",
        name: "Ada Lovelace",
        email: "ada@example.com",
        tenant_id: "tenant-auth-1",
        workspace_id: "workspace-auth-1",
      },
      expires: "2099-01-01T00:00:00.000Z",
    },
    status: "authenticated",
  };
}

describe("CanvasDetailPage", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    sessionStorage.clear();
    Object.defineProperty(globalThis.crypto, 'randomUUID', { configurable: true, value: () => 'synthetic-canvas-clear' });
    mockPanelFlush.mockResolvedValue(undefined);
    mockInitialStarterSaved = undefined;
    mockSessionState = authenticatedSession();
    wsState = { lastMessage: null, isConnected: true };
    mockRouterState = {
      push: mockRouterPush,
      replace: jest.fn(),
      prefetch: jest.fn(),
      back: jest.fn(),
      reload: jest.fn(),
      pathname: "/canvas/cv1",
      query: { id: "cv1" },
      asPath: "/canvas/cv1",
      events: { on: jest.fn(), off: jest.fn(), emit: jest.fn() },
    };
    mockGet.mockResolvedValue({ data: CANVAS });
    mockPost.mockResolvedValue({
      data: { success: true, message: "I added a row." },
    });
    mockDelete.mockResolvedValue({});
  });

  test("carries the exact read revision into the real panel frame", async () => {
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) return {data:{count:3}};
      return {data:{...CANVAS,revision_audit_id:"opaque-latest-revision"}};
    });
    render(<CanvasDetailPage />);
    await waitFor(()=>expect(screen.getByTestId("canvas-panel")).toHaveAttribute("data-revision","opaque-latest-revision"));
  });

  test("harness receives the exact authenticated grading principal, and none when session scope is unavailable", async () => {
    const { rerender } = render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("mini-app-harness")).toBeInTheDocument());

    expect(screen.getByTestId("mini-app-harness")).toHaveAttribute("data-principal", "present");
    expect(screen.getByTestId("mini-app-harness")).toHaveAttribute(
      "data-principal-tenant",
      "tenant-auth-1"
    );
    expect(screen.getByTestId("mini-app-harness")).toHaveAttribute(
      "data-principal-workspace",
      "workspace-auth-1"
    );
    expect(screen.getByTestId("mini-app-harness")).toHaveAttribute(
      "data-principal-user",
      "user-auth-1"
    );

    // The projected session may legitimately carry no tenant/workspace
    // scope. Durable grading must withhold the principal rather than
    // fabricate a page-local default.
    mockSessionState = {
      ...mockSessionState,
      data: {
        ...mockSessionState.data,
        user: { ...mockSessionState.data.user, tenant_id: null },
      },
    };
    rerender(<CanvasDetailPage />);

    expect(screen.getByTestId("mini-app-harness")).toHaveAttribute("data-principal", "absent");
    expect(screen.getByTestId("mini-app-harness")).not.toHaveAttribute(
      "data-principal-tenant"
    );
    expect(screen.getByTestId("mini-app-harness")).not.toHaveAttribute(
      "data-principal-workspace"
    );
    expect(screen.getByTestId("mini-app-harness")).not.toHaveAttribute(
      "data-principal-user"
    );
  });

  test("shows loading state then renders canvas", async () => {
    render(<CanvasDetailPage />);
    expect(screen.getByText("Loading canvas…")).toBeInTheDocument();

    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());
    expect(screen.getByText("Q3 Sales Chart")).toBeInTheDocument();
    expect(screen.getByText("sheets")).toBeInTheDocument();
    expect(screen.getByTestId("mini-app-harness")).toBeInTheDocument();
  });

  test("derives version from history count", async () => {
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) return { data: { count: 3 } };
      return { data: CANVAS };
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());
    expect(mockGet).toHaveBeenCalledWith("/api/canvas/cv1/history");
  });

  test("version derivation failure does not block rendering", async () => {
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) throw new Error("boom");
      return { data: CANVAS };
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());
    expect(screen.getByText("Q3 Sales Chart")).toBeInTheDocument();
  });

  test("renders long unbroken canvas title and matching header action names", async () => {
    const title = "Q3SalesChartWithAnExtremelyLongUnbrokenTitleThatMustNotOverflowTheHeader";
    mockGet.mockImplementation(async () => ({ data: { ...CANVAS, title } }));
    render(<CanvasDetailPage />);

    const heading = await screen.findByRole("heading", { name: title, level: 1 });
    expect(heading).toHaveTextContent(title);
    expect(heading).toHaveAttribute("title", title);

    expect(screen.getByTestId("canvas-training-button")).toHaveAccessibleName("Agent training — teach, score, graduate");
    expect(screen.getByTitle("Version history")).toHaveAccessibleName("Version history");
    expect(screen.getByTitle("Refresh")).toHaveAccessibleName("Refresh");
    expect(screen.getByTitle("Delete")).toHaveAccessibleName("Delete");
  });

  test("shows not-found state when canvas load fails", async () => {
    mockGet.mockRejectedValue(new Error("404"));
    render(<CanvasDetailPage />);
    await waitFor(() =>
      expect(screen.getByText("Canvas not found or deleted.")).toBeInTheDocument()
    );
    expect(screen.getByText("Browse Canvases")).toBeInTheDocument();
  });

  test("shows fallback title when canvas has no title", async () => {
    mockGet.mockResolvedValue({ data: { canvas_id: "cv1", canvas_type: "generic", content: {} } });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());
    expect(screen.getByText(/Canvas cv1/)).toBeInTheDocument();
  });

  test.each(["markdown", "document"])(
    "marker-only goal %s opens as a blank editable starter with the directive still visible",
    async (canvasType) => {
      const brief = "Draft the launch brief";
      mockGet.mockImplementation(async (url: string) => {
        if (url.endsWith("/history")) return {data:{count:1}};
        return {data:{
          canvas_id: "cv1",
          title: brief,
          canvas_type: canvasType,
          content: { goal_run_directive: brief },
        }};
      });

      render(<CanvasDetailPage />);
      const panel = await screen.findByTestId("canvas-panel");

      expect(panel).toHaveAttribute("data-empty-starter", "true");
      // The editor receives an empty text envelope, never the marker JSON.
      expect(panel).toHaveAttribute("data-last-content", JSON.stringify({content:""}));
      expect(panel.getAttribute("data-last-content")).not.toContain("goal_run_directive");
      // Task directive stays visible as the title and reviewer status.
      expect(screen.getByText(brief)).toBeInTheDocument();
      expect(screen.getByTestId("canvas-goal-starter-status")).toBeInTheDocument();
      expect(screen.getByText("No draft saved yet")).toBeInTheDocument();
    },
  );

  test("a confirmed starter save for this binding replaces the marker and carries the revision", async () => {
    const brief = "Draft the launch brief";
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) return {data:{count:1}};
      return {data:{
        canvas_id: "cv1",
        title: brief,
        canvas_type: "markdown",
        content: { goal_run_directive: brief },
      }};
    });
    render(<CanvasDetailPage />);
    await screen.findByTestId("canvas-panel");

    fireEvent.click(screen.getByTestId("emit-empty-starter-saved"));

    await waitFor(() => {
      const panel = screen.getByTestId("canvas-panel");
      expect(panel).toHaveAttribute("data-empty-starter", "false");
      expect(panel).toHaveAttribute("data-last-content", JSON.stringify({content:"saved body"}));
      expect(panel).toHaveAttribute("data-revision", "rev-saved");
    });
    expect(screen.queryByTestId("canvas-goal-starter-status")).not.toBeInTheDocument();
    // The directive remains the title.
    expect(screen.getByText(brief)).toBeInTheDocument();
  });

  test("stale starter results cannot replace another canvas or a newer update", async () => {
    const brief = "Draft the launch brief";
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) return {data:{count:1}};
      return {data:{
        canvas_id: "cv1",
        title: brief,
        canvas_type: "markdown",
        content: { goal_run_directive: brief },
      }};
    });
    const { rerender } = render(<CanvasDetailPage />);
    await screen.findByTestId("canvas-panel");

    // A save result for a different canvas is ignored.
    fireEvent.click(screen.getByTestId("emit-empty-starter-saved-other"));
    expect(screen.getByTestId("canvas-panel")).toHaveAttribute("data-empty-starter", "true");
    expect(screen.getByTestId("canvas-panel")).toHaveAttribute("data-last-content", JSON.stringify({content:""}));

    // A newer real canvas payload supersedes the marker before the old save
    // result arrives; the stale result must not replace that newer content.
    wsState = {
      lastMessage: {
        type: "canvas:update",
        data: {
          canvas_id: "cv1",
          action: "present",
          component: "markdown",
          data: "newer agent draft",
          title: brief,
        },
      },
      isConnected: true,
    };
    rerender(<CanvasDetailPage />);
    await waitFor(() =>
      expect(screen.getByTestId("canvas-panel")).toHaveAttribute(
        "data-last-content",
        JSON.stringify("newer agent draft"),
      ),
    );

    fireEvent.click(screen.getByTestId("emit-empty-starter-saved"));
    expect(screen.getByTestId("canvas-panel")).toHaveAttribute(
      "data-last-content",
      JSON.stringify("newer agent draft"),
    );
    expect(screen.getByTestId("canvas-panel")).toHaveAttribute("data-empty-starter", "false");
  });

  test("derives email metadata for email canvases", async () => {
    mockGet.mockResolvedValue({
      data: { canvas_id: "cv1", title: "Email", canvas_type: "email", content: { to: "a@b.com", subject: "Hi" } },
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());
    expect(screen.getByTestId("canvas-panel").getAttribute("data-last-type")).toBe("email");
  });

  test("refresh button reloads the canvas", async () => {
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());
    const before = mockGet.mock.calls.length;
    fireEvent.click(screen.getByTitle("Refresh"));
    await waitFor(() => expect(mockGet.mock.calls.length).toBeGreaterThan(before));
  });

  test("loads and shows version history panel", async () => {
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) {
        return {
          data: {
            history: [
              { action_type: "update", canvas_type: "sheets", created_at: "2026-08-01T10:00:00Z" },
            ],
          },
        };
      }
      return { data: CANVAS };
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    fireEvent.click(screen.getByTitle("Version history"));
    await waitFor(() => expect(screen.getByText("Version History")).toBeInTheDocument());
    expect(screen.getByTestId("canvas-history-panel")).toHaveClass("z-40");
    expect(screen.getByRole("button", { name: "Close version history" })).toBeInTheDocument();
    // The shared panel fetches entries after mount — allow the async load.
    await waitFor(() => expect(screen.getByText("update")).toBeInTheDocument(), { timeout: 3000 });
  });

  test("restore button posts the audit id and refetches the canvas", async () => {
    const histEntry = {
      audit_id: "audit-9",
      action_type: "update",
      canvas_type: "sheets",
      created_at: "2026-08-01T10:00:00Z",
    };
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) {
        return { data: { history: [histEntry] } };
      }
      return { data: CANVAS };
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    fireEvent.click(screen.getByTitle("Version history"));
    await waitFor(() => expect(screen.getByText("Version History")).toBeInTheDocument());
    await waitFor(() => expect(screen.getByTestId("canvas-restore-audit-9")).toBeInTheDocument(), { timeout: 3000 });

    jest.spyOn(window, "confirm").mockReturnValue(true);
    mockPost.mockResolvedValueOnce({
      data: {
        success: true,
        status: "verified",
        canvas_id: "cv1",
        restored_from: "audit-9",
        audit_id: "audit-10",
        verification: { status: "verified", effect: "committed", no_change: false },
      },
    });
    const refetchesBeforeClick = mockGet.mock.calls.filter(([u]) => u === "/api/canvas/cv1").length;
    fireEvent.click(screen.getByTestId("canvas-restore-audit-9"));
    await waitFor(() =>
      expect(mockPost).toHaveBeenCalledWith(
        "/api/canvas/cv1/restore",
        { audit_id: "audit-9" },
        { retry: false },
      ),
    );
    // The canvas is re-fetched so content and version badge converge.
    await waitFor(() =>
      expect(mockGet.mock.calls.filter(([u]) => u === "/api/canvas/cv1").length).toBeGreaterThan(refetchesBeforeClick),
    );
  });

  test("delete entries offer no restore button", async () => {
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) {
        return {
          data: {
            history: [{ audit_id: "audit-d", action_type: "delete", canvas_type: "sheets", created_at: "2026-08-01T10:00:00Z" }],
          },
        };
      }
      return { data: CANVAS };
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());
    fireEvent.click(screen.getByTitle("Version history"));
    await waitFor(() => expect(screen.getByText("Version History")).toBeInTheDocument());
    expect(screen.queryByTestId("canvas-restore-audit-d")).not.toBeInTheDocument();
  });

  test("shows empty history message when no entries", async () => {
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) return { data: { history: [] } };
      return { data: CANVAS };
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    fireEvent.click(screen.getByTitle("Version history"));
    await waitFor(() => expect(screen.getByText("No history available.")).toBeInTheDocument());
  });

  test("history toggle closes the panel on second click", async () => {
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) return { data: { history: [] } };
      return { data: CANVAS };
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    fireEvent.click(screen.getByTitle("Version history"));
    await waitFor(() => expect(screen.getByText("No history available.")).toBeInTheDocument());
    fireEvent.click(screen.getByTitle("Version history"));
    await waitFor(() =>
      expect(screen.queryByText("No history available.")).not.toBeInTheDocument()
    );
  });

  test("delete cancels when confirm is declined", async () => {
    jest.spyOn(window, "confirm").mockReturnValue(false);
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    fireEvent.click(screen.getByTitle("Delete"));
    expect(mockDelete).not.toHaveBeenCalled();
    expect(mockRouterPush).not.toHaveBeenCalled();
  });

  test("delete confirms and navigates back to canvas list", async () => {
    jest.spyOn(window, "confirm").mockReturnValue(true);
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    fireEvent.click(screen.getByTitle("Delete"));
    await waitFor(() => expect(mockDelete).toHaveBeenCalledWith("/api/canvas/cv1"));
    expect(mockRouterPush).toHaveBeenCalledWith("/canvas");
  });

  test("chat: empty input does not send", async () => {
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());
    const sendButton = screen.getByRole("button", { name: /send/i });
    expect(sendButton).toBeDisabled();
    fireEvent.click(sendButton);
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("chat: sends message and appends user + assistant messages", async () => {
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "Add a row" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));

    await waitFor(() => expect(screen.getByText("Add a row")).toBeInTheDocument());
    await waitFor(() => expect(screen.getByText("I added a row.")).toBeInTheDocument());

    expect(mockPost).toHaveBeenCalledWith("/api/chat/message", expect.objectContaining({
      message: "Add a row",
      context: expect.objectContaining({ canvas_id: "cv1" }),
    }), expect.objectContaining({ retry: false, timeout: 300000 }));
  });

  test("chat: sends on Enter key", async () => {
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "via enter" } });
    fireEvent.keyDown(input, { key: "Enter", shiftKey: false });

    await waitFor(() => expect(mockPost).toHaveBeenCalled());
    expect(screen.getByText("via enter")).toBeInTheDocument();
  });

  test("side panel: all four tabs render and Journey panel opens", async () => {
    // Regression: the four-tab flex row overflowed the w-80 panel and the
    // Journey/Autonomy tabs were clipped out of view entirely.
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    for (const tid of ["canvas-side-tab-chat", "canvas-side-tab-training",
                       "canvas-side-tab-journey", "canvas-side-tab-autonomy"]) {
      expect(screen.getByTestId(tid)).toBeVisible();
    }

    fireEvent.click(screen.getByTestId("canvas-side-tab-journey"));
    await waitFor(() => expect(screen.getByTestId("journey-panel")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("canvas-side-tab-autonomy"));
    await waitFor(() => expect(screen.getByTestId("autonomy-panel")).toBeInTheDocument());
  });

  test("autonomy tab: topics grouped by canvas type with live gate chips", async () => {
    // The Autonomy tab is canvas-aware: topics primary for the canvas's
    // type lead under "On this canvas", the rest sit under "General", and
    // each topic shows the hire's live gate outcome (what a turn would
    // actually enforce today).
    mockGet.mockImplementation((url: string) => {
      if (String(url) === "/api/autonomy/never-rules") {
        return Promise.resolve({
          data: {
            rules: [],
            count: 0,
            dimensions: {
              difficulty: ["simple", "moderate", "complex", "advanced"],
              category: ["code", "math", "qa", "extraction", "planning", "prose"],
              domain: ["finance", "hr", "marketing", "operations", "sales", "support"],
            },
            scope: { user_id: "user-1", workspace_id: null, tenant_id: null },
          },
        });
      }
      if (String(url).startsWith("/api/autonomy/topics")) {
        return Promise.resolve({
          data: {
            canvas_type: "email",
            topics: [
              {
                topic: "send_email", label: "Send email", description: "Sending emails",
                default_mode: "human_always", mode: "auto_if_mature",
                canvas_relevant: true,
                gate: {
                  outcome: "execute", reason: "Policy allows autonomy and the hire clears the supervised bar — executes directly.",
                  maturity: { known: true, maturity_level: "supervised", required: "supervised", ok: true },
                  trust: { enabled: false, trust: null, threshold: 0.6, cold_start: null, ok: true },
                },
              },
              {
                topic: "crm_write", label: "CRM writes", description: "CRM updates",
                default_mode: "human_always", mode: "human_always",
                canvas_relevant: true,
                gate: {
                  outcome: "propose", reason: "You asked to approve every CRM writes — the hire proposes only.",
                  maturity: { known: true, maturity_level: "autonomous", required: "supervised", ok: true },
                  trust: { enabled: false, trust: null, threshold: 0.6, cold_start: null, ok: true },
                  never_autonomous: {
                    applicable: true, matched: true, potential: false, outcome: "review",
                    rule_ids: ["nar_1"], rule_names: ["CRM reconciliation"],
                    reason: "Never-autonomous rule “CRM reconciliation” matched this task.",
                    profile: { difficulty: "advanced", category: "extraction", domain: "finance" },
                  },
                },
              },
              {
                topic: "task_create", label: "Create tasks", description: "Tasks",
                default_mode: "auto_if_mature", mode: "auto_if_mature",
                canvas_relevant: false,
              },
              {
                topic: "canvas_edit", label: "Canvas edits", description: "Edits",
                default_mode: "auto_if_mature", mode: "auto_if_mature",
                canvas_relevant: false,
              },
            ],
          },
        });
      }
      return Promise.resolve({ data: CANVAS });
    });

    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("canvas-side-tab-autonomy"));

    await waitFor(() =>
      expect(screen.getByTestId("autonomy-canvas-section")).toBeInTheDocument()
    );
    expect(screen.getByTestId("autonomy-general-section")).toBeInTheDocument();
    // Owner-global task baskets live in the same tab and start opt-in/empty.
    expect(screen.getByTestId("autonomy-never-section")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId("autonomy-never-empty")).toBeInTheDocument());
    // Canvas-primary topics first, general ones still present
    expect(screen.getByTestId("autonomy-send_email")).toBeInTheDocument();
    expect(screen.getByTestId("autonomy-canvas_edit")).toBeInTheDocument();
    // Live gate outcome per topic
    expect(screen.getAllByTestId("autonomy-gate-execute").length).toBeGreaterThan(0);
    expect(screen.getAllByTestId("autonomy-gate-propose").length).toBeGreaterThan(0);
    // The additive never-autonomous verdict renders without breaking topic gates.
    expect(screen.getByTestId("autonomy-gate-never")).toHaveTextContent("CRM reconciliation");
    // The topics request carried the canvas + hire identity.
    await waitFor(() => {
      const autonomyCall = mockGet.mock.calls.find((c: any[]) =>
        String(c[0]).startsWith("/api/autonomy/topics")
      );
      expect(String(autonomyCall[0])).toContain("canvas_id=cv1");
    });
    // Rule reads are owner-scoped by the bearer token only — no client scope.
    const rulesCall = mockGet.mock.calls.find(
      (c: any[]) => String(c[0]) === "/api/autonomy/never-rules"
    );
    expect(rulesCall).toBeTruthy();
    for (const forbidden of ["user_id", "owner_id", "tenant_id", "workspace_id", "agent_id", "canvas_id"]) {
      expect(String(rulesCall![0])).not.toContain(forbidden);
    }
  });

  test("chat: canvas agent resolved on load is sent with the turn", async () => {
    // The canvas's hire must be known on the CHAT tab (not only when the
    // training panel opens) so co-editor turns run as the agent.
    mockFetch.mockResolvedValue({
      ok: true,
      json: async () => ({
        canvas_id: "cv1",
        agent: { id: "hire-cv1", name: "SDR Hire", tier: "student" },
        linked_session: null,
        pending_proposal: null,
        viewer_is_supervisor: true,
      }),
    });

    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());
    await waitFor(() =>
      expect(mockFetch).toHaveBeenCalledWith(
        expect.stringContaining("/api/maturity/training/context"),
        undefined
      )
    );

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "tighten the draft" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));

    await waitFor(() => expect(mockPost).toHaveBeenCalled());
    expect(mockPost).toHaveBeenCalledWith("/api/chat/message", expect.objectContaining({
      agent_id: "hire-cv1",
      context: expect.objectContaining({ agent_id: "hire-cv1" }),
    }), expect.objectContaining({ retry: false, timeout: 300000 }));
  });

  test("chat: server-bound session hydrates panel history after refresh", async () => {
    mockGet.mockImplementation(async (url: string) => {
      if (url.startsWith("/api/chat/history/sess-h1")) {
        return {
          data: {
            session_id: "sess-h1",
            messages: [
              { message: "clean up the draft", response: { message: "Cleaned it up." }, timestamp: "2026-08-30T15:00:00" },
            ],
          },
        };
      }
      if (url.endsWith("/context")) {
        return { data: { data: { current_state: { chat_session_id: "sess-h1" } } } };
      }
      if (url.endsWith("/history")) return { data: { count: 1 } };
      return { data: CANVAS };
    });

    render(<CanvasDetailPage />);
    // Prior conversation reappears without sending anything (binding came
    // from the server, so this also works on a fresh browser/device).
    await waitFor(() => expect(screen.getByText("clean up the draft")).toBeInTheDocument());
    await waitFor(() => expect(screen.getByText("Cleaned it up.")).toBeInTheDocument());

    // And the next send continues the SAME session instead of "new".
    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "make it shorter" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));
    await waitFor(() => expect(mockPost).toHaveBeenCalled());
    expect(mockPost).toHaveBeenCalledWith("/api/chat/message", expect.objectContaining({
      session_id: "sess-h1",
    }), expect.objectContaining({ retry: false, timeout: 300000 }));
  });

  test("chat: failed hydration drops the stale session and starts fresh", async () => {
    mockGet.mockImplementation(async (url: string) => {
      // Must be axios-shaped: the page classifies on err.response.status, and
      // a bare Error("403") carries no status — it fell through to the
      // transient branch and the dead id was reused (red suite 2026-09-10).
      if (url.startsWith("/api/chat/history/sess-dead")) {
        throw Object.assign(new Error("Forbidden"), { response: { status: 403 } });
      }
      if (url.endsWith("/context")) {
        return { data: { data: { current_state: { chat_session_id: "sess-dead" } } } };
      }
      if (url.endsWith("/history")) return { data: { count: 1 } };
      return { data: CANVAS };
    });

    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));
    await waitFor(() => expect(mockPost).toHaveBeenCalled());
    // Stale id must not be reused — the turn starts a new session.
    expect(mockPost).toHaveBeenCalledWith("/api/chat/message", expect.objectContaining({
      session_id: "new",
    }), expect.objectContaining({ retry: false, timeout: 300000 }));
  });

  test("chat: transient hydration failure keeps the session and offers a retry", async () => {
    // A backend restart fails the history fetch TRANSIENTLY (502 here).
    // The panel must say so rather than masquerade as a fresh conversation,
    // and must KEEP the server binding so the next turn continues the same
    // session instead of forking a new one.
    let historyGets = 0;
    mockGet.mockImplementation(async (url: string) => {
      if (url.startsWith("/api/chat/history/sess-flaky")) {
        historyGets += 1;
        throw Object.assign(new Error("Bad Gateway"), { response: { status: 502 } });
      }
      if (url.endsWith("/context")) {
        return { data: { data: { current_state: { chat_session_id: "sess-flaky" } } } };
      }
      if (url.endsWith("/history")) return { data: { count: 1 } };
      return { data: CANVAS };
    });

    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    expect(await screen.findByText(/Couldn't load chat history/)).toBeInTheDocument();
    // …and NOT the fresh-conversation placeholder.
    expect(screen.queryByText(/Ask the agent to modify this canvas/)).not.toBeInTheDocument();

    // Retry actually re-attempts the pull.
    expect(historyGets).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    await waitFor(() => expect(historyGets).toBe(2));

    // The binding survived the failure — the send continues "sess-flaky".
    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));
    await waitFor(() => expect(mockPost).toHaveBeenCalled());
    expect(mockPost).toHaveBeenCalledWith("/api/chat/message", expect.objectContaining({
      session_id: "sess-flaky",
    }), expect.objectContaining({ retry: false, timeout: 300000 }));
  });

  test("chat: no_llm_provider error renders system message", async () => {
    mockPost.mockResolvedValue({ data: { error_code: "no_llm_provider" } });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "hi" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));

    await waitFor(() =>
      expect(screen.getByText(/No AI provider configured/)).toBeInTheDocument()
    );
  });

  test("chat: credit-exhaustion envelope renders the truthful message and the next message still dispatches", async () => {
    // The backend's terminal provider failure (credit exhaustion) carries
    // its own truthful message + remedy route; the static "not configured"
    // text lied for that case (wrong cause, wrong remedy). And the failed
    // turn must not disable the composer — the follow-up dispatches.
    const creditEnvelope = {
      success: false,
      error_code: "no_llm_provider",
      failure_reason: "provider_credits_exhausted",
      recovery_url: "/settings/billing",
      session_id: "sess-credit",
      message: "The AI provider could not respond: account credits are exhausted. Add credits at the billing page.",
    };
    mockPost.mockResolvedValueOnce({ data: creditEnvelope });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    const send = screen.getByRole("button", { name: /send/i });
    fireEvent.change(input, { target: { value: "estimate the job" } });
    fireEvent.click(send);

    await waitFor(() =>
      expect(screen.getByText(/credits are exhausted/)).toBeInTheDocument()
    );
    // The static unconfigured text must NOT override the truthful cause.
    expect(screen.queryByText(/No AI provider configured/)).not.toBeInTheDocument();

    // Recovery: the failed turn released the composer — with fresh text
    // the Send button is enabled again (a stuck isAgentResponding would
    // keep it disabled) and the new message dispatches.
    fireEvent.change(input, { target: { value: "try again now" } });
    await waitFor(() => expect(send).not.toBeDisabled());
    fireEvent.click(send);
    await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(2));
    expect(mockPost).toHaveBeenLastCalledWith("/api/chat/message", expect.objectContaining({
      message: "try again now",
      session_id: "sess-credit",
    }), expect.anything());
  });

  test("chat: after a credit failure the Enter path also dispatches with no blocking overlay", async () => {
    // Case-5 gap (2026-10-06): the failed turn must release submission
    // state for BOTH input paths (Send recorded separately from Enter),
    // and no modal may intercept the composer after the failure — the
    // page's only dialog (AgentAttachModal) opens solely from explicit
    // clicks, so after a failed turn the ordinary visible action is:
    // type + Enter, and the POST dispatches.
    const creditEnvelope = {
      success: false,
      error_code: "no_llm_provider",
      failure_reason: "provider_credits_exhausted",
      recovery_url: "/settings/billing",
      session_id: "sess-enter",
      message: "The AI provider could not respond: account credits are exhausted. Add credits at the billing page.",
    };
    mockPost.mockResolvedValueOnce({ data: creditEnvelope });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "estimate the job" } });
    fireEvent.keyDown(input, { key: "Enter", shiftKey: false });
    await waitFor(() =>
      expect(screen.getByText(/credits are exhausted/)).toBeInTheDocument()
    );

    // No blocking overlay owns the composer now.
    expect(input).not.toBeDisabled();
    expect(
      document.querySelector("div.fixed.inset-0.z-50")
    ).toBeNull();

    // The follow-up goes through the Enter path and keeps the session.
    fireEvent.change(input, { target: { value: "retry after top-up" } });
    fireEvent.keyDown(input, { key: "Enter", shiftKey: false });
    await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(2));
    expect(mockPost).toHaveBeenLastCalledWith("/api/chat/message", expect.objectContaining({
      message: "retry after top-up",
      session_id: "sess-enter",
    }), expect.anything());
  });

  test("chat: network error renders system message", async () => {
    mockPost.mockRejectedValue(new Error("offline"));
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "hi" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));

    await waitFor(() =>
      expect(screen.getByText(/Could not reach the agent/)).toBeInTheDocument()
    );
  });

  test("chat: http error names the failure stage, never claims a poll", async () => {
    // A real 4xx/5xx is a failed turn — no recovery poll ran, so the
    // message must surface the status instead of the timeout path's
    // "poll window" text (2026-09-25 review item 4).
    mockPost.mockRejectedValue({ response: { status: 500 } });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "hi" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));

    await waitFor(() =>
      expect(screen.getByText(/agent error 500/)).toBeInTheDocument()
    );
    expect(screen.queryByText(/poll window/)).not.toBeInTheDocument();
  });

  test("chat: request-security rejection surfaces its category", async () => {
    // A middleware 400 carries {"error": "Invalid request content",
    // "rejected_rule": ...} — the banner must name the rejection, not
    // imply the agent was unreachable (live 2026-09-25: the canvas's own
    // provenance line tripped the XSS scanner and bricked the panel).
    mockPost.mockRejectedValue({
      response: {
        status: 400,
        data: { error: "Invalid request content", rejected_rule: "xss_event_handler" },
      },
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "hi" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));

    await waitFor(() =>
      expect(screen.getByText(/Invalid request content/)).toBeInTheDocument()
    );
    expect(screen.getByText(/rule: xss_event_handler/)).toBeInTheDocument();
    expect(screen.queryByText(/poll window/)).not.toBeInTheDocument();
  });

  test("shows agent responding indicator while awaiting reply", async () => {
    let resolvePost: (v: any) => void;
    mockPost.mockReturnValue(
      new Promise((resolve) => {
        resolvePost = resolve;
      })
    );
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "pending" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));

    expect(screen.getByText(/Agent is working/)).toBeInTheDocument();
    resolvePost!({ data: { success: true, message: "done" } });
    await waitFor(() => expect(screen.queryByText(/Agent is working/)).not.toBeInTheDocument());
  });

  test("chat: chat_token_done releases the composer before the POST resolves", async () => {
    // The backend keeps working long after the reply has streamed (verify
    // panel + feature routing + outcome/episode writes) — the POST can stay
    // pending for 10–40s more. The composer must not wait for that tail, or
    // the panel reads as "still responding" with the answer already on screen.
    let resolvePost: (v: any) => void;
    mockPost.mockReturnValue(
      new Promise((resolve) => {
        resolvePost = resolve;
      })
    );
    const { rerender } = render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "pending" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));
    expect(input).toBeDisabled();

    // The reply streamed to completion while the POST is still in flight.
    wsState = {
      lastMessage: {
        type: "chat_token_done",
        data: { session_id: "s-1", execution_id: "exec-1", content: "the reply" },
      },
      isConnected: true,
    };
    rerender(<CanvasDetailPage />);

    await waitFor(() => expect(input).not.toBeDisabled());
    expect(screen.queryByText(/Agent is working/)).not.toBeInTheDocument();

    resolvePost!({
      data: { success: true, message: "the reply", session_id: "s-1", execution_id: "exec-1" },
    });
  });

  test("websocket canvas:update refreshes canvas content", async () => {
    const { rerender } = render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    wsState = {
      lastMessage: {
        type: "canvas:update",
        data: { canvas_id: "cv1", action: "present", component: "markdown", data: { text: "new" }, title: "New Title" },
      },
      isConnected: true,
    };
    rerender(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByText("New Title")).toBeInTheDocument());
  });

  test("websocket ignores mini_app_state broadcasts", async () => {
    const { rerender } = render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    wsState = {
      lastMessage: {
        type: "canvas:update",
        data: { canvas_id: "cv1", action: "mini_app_state", data: { secret: true } },
      },
      isConnected: true,
    };
    rerender(<CanvasDetailPage />);
    expect(screen.queryByText("New Title")).not.toBeInTheDocument();
  });

  test("websocket close action clears canvas", async () => {
    const { rerender } = render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    wsState = {
      lastMessage: {
        type: "canvas:present",
        data: { canvas_id: "cv1", action: "close" },
      },
      isConnected: true,
    };
    rerender(<CanvasDetailPage />);
    await waitFor(() =>
      expect(screen.getByText("Canvas not found or deleted.")).toBeInTheDocument()
    );
    expect(screen.queryByTestId("mini-app-harness")).not.toBeInTheDocument();
  });

  test("websocket accepts string-encoded messages", async () => {
    const { rerender } = render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    wsState = {
      lastMessage: JSON.stringify({
        type: "canvas:update",
        data: { canvas_id: "cv1", action: "present", component: "docs", data: { text: "str" }, title: "String Title" },
      }),
      isConnected: true,
    };
    rerender(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByText("String Title")).toBeInTheDocument());
  });

  test("websocket ignores updates for a different canvas", async () => {
    const { rerender } = render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    wsState = {
      lastMessage: {
        type: "canvas:update",
        data: { canvas_id: "other", action: "present", data: { x: 1 }, title: "Other Title" },
      },
      isConnected: true,
    };
    rerender(<CanvasDetailPage />);
    expect(screen.queryByText("Other Title")).not.toBeInTheDocument();
  });

  test("canvas load with success:false shows not-found", async () => {
    mockGet.mockResolvedValue({ data: { success: false, error: "gone" } });
    render(<CanvasDetailPage />);
    await waitFor(() =>
      expect(screen.getByText("Canvas not found or deleted.")).toBeInTheDocument()
    );
  });

  test("history without count or list does not set a version", async () => {
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) return { data: { history: [] } };
      return { data: CANVAS };
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());
    expect(screen.getByTestId("canvas-panel").dataset.lastType).toBe("sheets");
  });

  test("history entry without created_at renders empty date", async () => {
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) {
        return { data: { history: [{ action_type: "present", canvas_type: "docs" }] } };
      }
      return { data: CANVAS };
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    fireEvent.click(screen.getByTitle("Version history"));
    await waitFor(() => expect(screen.getByText("present")).toBeInTheDocument());
    expect(screen.getByText("docs")).toBeInTheDocument();
  });

  test("canvas without canvas_type falls back to generic", async () => {
    mockGet.mockResolvedValue({ data: { canvas_id: "cv1", title: "Plain", content: { x: 1 } } });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());
    expect(screen.getByText("Plain")).toBeInTheDocument();
  });

  test("history load failure is logged without crash", async () => {
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) throw new Error("boom");
      return { data: CANVAS };
    });
    const consoleSpy = jest.spyOn(console, "error").mockImplementation(() => {});
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    fireEvent.click(screen.getByTitle("Version history"));
    // The panel still opens; the failed fetch is logged and the empty state shows.
    await waitFor(() => expect(consoleSpy).toHaveBeenCalled());
    await waitFor(() => expect(screen.getByText("No history available.")).toBeInTheDocument(), { timeout: 3000 });
    consoleSpy.mockRestore();
  });

  test("delete failure is logged without crash", async () => {
    jest.spyOn(window, "confirm").mockReturnValue(true);
    mockDelete.mockRejectedValue(new Error("denied"));
    const consoleSpy = jest.spyOn(console, "error").mockImplementation(() => {});
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    fireEvent.click(screen.getByTitle("Delete"));
    await waitFor(() => expect(consoleSpy).toHaveBeenCalled());
    expect(mockRouterPush).not.toHaveBeenCalled();
    consoleSpy.mockRestore();
  });

  test("chat: second message includes assistant history", async () => {
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "first" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));
    await waitFor(() => expect(screen.getByText("I added a row.")).toBeInTheDocument());

    fireEvent.change(input, { target: { value: "second" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));

    await waitFor(() => {
      const postCalls = mockPost.mock.calls.filter((c: any[]) => c[0] === "/api/chat/message");
      const secondBody = postCalls[1][1];
      expect(secondBody.context.conversation_history).toEqual([
        { role: "user", content: "first" },
        { role: "assistant", content: "I added a row." },
      ]);
    });
  });

  test("history panel close button collapses it", async () => {
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) return { data: { history: [] } };
      return { data: CANVAS };
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    fireEvent.click(screen.getByTitle("Version history"));
    await waitFor(() => expect(screen.getByText("Version History")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Close version history" }));
    await waitFor(() =>
      expect(screen.queryByText("Version History")).not.toBeInTheDocument()
    );
  });

  // ── Training side panel (co-editor ↔ training tabs) ──────────────────────

  test("training: co-editor tab is the default side panel", async () => {
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    expect(screen.getByPlaceholderText("Ask the agent to edit…")).toBeInTheDocument();
    expect(screen.queryByTestId("training-panel-mock")).not.toBeInTheDocument();
    expect(screen.getByTestId("canvas-side-tab-training")).toHaveAttribute(
      "aria-selected",
      "false"
    );
  });

  test("training: header graduation button switches to the training panel", async () => {
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("canvas-training-button"));

    await waitFor(() =>
      expect(screen.getByTestId("training-panel-mock")).toBeInTheDocument()
    );
    expect(screen.getByTestId("training-panel-mock").dataset.canvasId).toBe("cv1");
    expect(screen.queryByPlaceholderText("Ask the agent to edit…")).not.toBeInTheDocument();
  });

  test("training: side tabs toggle between co-editor and training", async () => {
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("canvas-side-tab-training"));
    await waitFor(() =>
      expect(screen.getByTestId("training-panel-mock")).toBeInTheDocument()
    );

    fireEvent.click(screen.getByTestId("canvas-side-tab-chat"));
    await waitFor(() =>
      expect(screen.getByPlaceholderText("Ask the agent to edit…")).toBeInTheDocument()
    );
    expect(screen.queryByTestId("training-panel-mock")).not.toBeInTheDocument();
  });

  test("training: passes the agent query hint to the panel", async () => {
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("canvas-side-tab-training"));
    await waitFor(() =>
      expect(screen.getByTestId("training-panel-mock").dataset.hint).toBe("")
    );
  });

  test("training: training-session canvases open on the training tab", async () => {
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) return { data: { count: 1 } };
      return {
        data: {
          canvas_id: "cv1",
          title: "Training: Hire One",
          canvas_type: "document",
          content: { type: "training_session", objective: "Triage inbox" },
        },
      };
    });
    render(<CanvasDetailPage />);
    await waitFor(() =>
      expect(screen.getByTestId("training-panel-mock")).toBeInTheDocument()
    );
  });

  // ── Co-editor chat feedback (thumbs + notes → training loop) ────────────

  async function sendChatMessage(text: string) {
    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: text } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));
    await waitFor(() => expect(screen.getByText(text)).toBeInTheDocument());
  }

  test("chat: returning from another side tab re-pins the transcript to the latest message", async () => {
    // The chat DOM unmounts while Training/Journey/Autonomy is shown; on
    // return it remounts scrolled to the TOP. The page must re-run its
    // scroll-to-bottom on the tab change (instant jump, not smooth).
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    await sendChatMessage("add a row");
    await waitFor(() => expect(screen.getByText("I added a row.")).toBeInTheDocument());

    (Element.prototype.scrollIntoView as jest.Mock).mockClear();
    fireEvent.click(screen.getByTestId("canvas-side-tab-training"));
    await waitFor(() => expect(screen.getByTestId("training-panel-mock")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("canvas-side-tab-chat"));
    await waitFor(() =>
      expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({ behavior: "auto" })
    );
    // The transcript itself survives the tab round-trip.
    expect(screen.getByText("I added a row.")).toBeInTheDocument();
  });

  test("feedback: assistant replies carry thumbs; thumbs up feeds chat feedback with attribution", async () => {
    mockPost.mockResolvedValue({
      data: { success: true, message: "I added a row.", model: "gpt-x", provider: "openai" },
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    await sendChatMessage("add a row");
    await waitFor(() => expect(screen.getByText("I added a row.")).toBeInTheDocument());

    fireEvent.click(screen.getByLabelText("Thumbs up"));

    await waitFor(() =>
      expect(mockPost).toHaveBeenCalledWith(
        "/api/chat/feedback",
        expect.objectContaining({
          feedback: "thumbs_up",
          model: "gpt-x",
          provider: "openai",
        }), { retry: false }
      )
    );
    // No agent resolved (no ?agent_id=, no training context) — the training
    // loop call is skipped rather than misattributed.
    expect(mockPost).not.toHaveBeenCalledWith("/api/reasoning/feedback", expect.anything());
    await waitFor(() =>
      expect(screen.getByTestId("canvas-feedback-notice")).toBeInTheDocument()
    );
  });

  test.each([
    ["learning router disabled", { success: true, recorded: false, reason: "learning_router_disabled" }, false, /turned off/i],
    ["legacy success without recorded flag", { success: true }, false, null],
    ["success false with recorded true", { success: false, recorded: true }, false, null],
    ["recorded success", { success: true, recorded: true }, true, "Model-routing feedback recorded."],
  ])("feedback: standalone thumbs up %s", async (_case, response, highlighted, expectedNotice) => {
    const fallback = mockPost.getMockImplementation();
    mockPost.mockImplementation((url: string, body: any, config: any) => {
      if (url === "/api/chat/feedback") return Promise.resolve({ data: response });
      return fallback!(url, body, config);
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    await sendChatMessage("add a row");
    await waitFor(() => expect(screen.getByText("I added a row.")).toBeInTheDocument());

    fireEvent.click(screen.getByLabelText("Thumbs up"));

    await waitFor(() =>
      expect(mockPost).toHaveBeenCalledWith(
        "/api/chat/feedback",
        expect.objectContaining({ feedback: "thumbs_up" }),
        { retry: false }
      )
    );
    await waitFor(() => expect(screen.getByTestId("canvas-feedback-notice")).toBeInTheDocument());
    const notice = screen.getByTestId("canvas-feedback-notice");
    const thumbSvg = screen.getByLabelText("Thumbs up").querySelector("svg");
    if (highlighted) {
      expect(thumbSvg).toHaveClass("text-green-500");
    } else {
      expect(thumbSvg).not.toHaveClass("text-green-500");
      expect(notice).not.toHaveTextContent(/feedback (?:is |was |has been )?recorded/i);
    }
    if (expectedNotice) expect(notice).toHaveTextContent(expectedNotice);
  });

  function provideVerifiedAgentFeedback() {
    const fallback = mockPost.getMockImplementation();
    mockPost.mockImplementation((url: string, body: any, config: any) => {
      if (url === '/api/reasoning/feedback') return Promise.resolve({ data: { data: {
        feedback_id: 'feedback-one', id: 'feedback-one',
        operation_id: config.params.operation_id, audit_id: config.params.operation_id,
        verification: { status: 'verified', effect: 'committed' },
      } } });
      return fallback!(url, body, config);
    });
  }

  test("feedback: with an agent present, thumbs also feed the training loop", async () => {
    mockRouterState.query = { id: "cv1", agent_id: "agent-9" };
    mockPost.mockResolvedValue({ data: { success: true, message: "Done." } });
    provideVerifiedAgentFeedback();
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    await sendChatMessage("hi");
    await waitFor(() => expect(screen.getByText("Done.")).toBeInTheDocument());

    fireEvent.click(screen.getByLabelText("Thumbs down"));

    await waitFor(() =>
      expect(mockPost).toHaveBeenCalledWith(
        "/api/reasoning/feedback",
        expect.objectContaining({
          agent_id: "agent-9",
          feedback_type: "thumbs_down",
          step_index: -1,
          step_content: expect.objectContaining({
            source: "canvas_chat",
            canvas_id: "cv1",
            thought: "Done.",
          }),
        }),
        expect.objectContaining({ retry: false })
      )
    );
    expect(mockPost).toHaveBeenCalledWith(
      "/api/chat/feedback",
      expect.objectContaining({ feedback: "thumbs_down" }), { retry: false }
    );
  });

  test("feedback: the complete visible reply survives the short context-key limit", async () => {
    mockRouterState.query = { id: 'cv1', agent_id: 'agent-9' };
    const answer = 'Visible reply: ' + 'relevant detail '.repeat(40);
    mockPost.mockResolvedValue({ data: { success: true, message: answer } });
    provideVerifiedAgentFeedback();
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId('canvas-panel')).toBeInTheDocument());
    await sendChatMessage('hi');
    fireEvent.click(await screen.findByLabelText('Thumbs up'));
    await waitFor(() => expect(mockPost).toHaveBeenCalledWith('/api/reasoning/feedback',
      expect.objectContaining({ step_content: expect.objectContaining({ thought: answer, input_summary: answer.slice(0, 200) }) }),
      expect.objectContaining({ retry: false })));
  });

  test("feedback: note submits corrective feedback carrying the comment", async () => {
    mockRouterState.query = { id: "cv1", agent_id: "agent-9" };
    provideVerifiedAgentFeedback();
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    await sendChatMessage("draft a summary");
    await waitFor(() => expect(screen.getByText("I added a row.")).toBeInTheDocument());

    fireEvent.click(screen.getByLabelText("Add note"));
    fireEvent.change(screen.getByLabelText("Feedback note"), {
      target: { value: "Use bullets, not prose" },
    });
    fireEvent.click(screen.getByLabelText("Send feedback note"));

    await waitFor(() =>
      expect(mockPost).toHaveBeenCalledWith(
        "/api/reasoning/feedback",
        expect.objectContaining({ feedback_type: "thumbs_down", comment: "Use bullets, not prose" }),
        expect.objectContaining({ retry: false })
      )
    );
    await waitFor(() =>
      expect(mockPost).toHaveBeenCalledWith(
        "/api/chat/feedback",
        expect.objectContaining({ feedback: "thumbs_down", comment: "Use bullets, not prose" }), { retry: false }
      )
    );
  });

  test("feedback: uncertain new thumb preserves the old choice and recovers without another write", async () => {
    mockRouterState.query = { id: 'cv1', agent_id: 'agent-9' };
    const fallback = mockPost.getMockImplementation();
    mockPost.mockImplementation((url: string, body: any, config: any) => url === '/api/reasoning/feedback'
      ? Promise.reject({ response: { status: 503, data: { detail: { verification: { effect: 'unknown' } } } } })
      : fallback!(url, body, config));
    const previousGet = mockGet.getMockImplementation();
    mockGet.mockImplementation((url: string, config: any) => {
      if (url.includes('/feedback/operations/')) return Promise.resolve({ data: { data: {
        operation_id: 'agent:feedback:synthetic-canvas-clear', audit_id: 'agent:feedback:synthetic-canvas-clear',
        feedback_id: 'feedback-one', verification: { status: 'already_applied', effect: 'committed' },
      } } });
      if (url.endsWith('/context')) return Promise.resolve({ data: { current_state: { chat_feedback: {
        'I added a row.': { feedback_type: 'thumbs_down' },
      } } } });
      return previousGet!(url, config);
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId('canvas-panel')).toBeInTheDocument());
    await sendChatMessage('hi');
    await screen.findByText('I added a row.');
    fireEvent.click(screen.getByLabelText('Thumbs down'));
    const check = await screen.findByRole('button', { name: 'Check original agent feedback' });
    expect(screen.getByLabelText('Thumbs up')).toBeDisabled();
    expect(screen.getByLabelText('Thumbs down').querySelector('svg')).not.toHaveClass('text-red-500');
    fireEvent.click(check);
    await waitFor(() => expect(screen.getByLabelText('Thumbs down').querySelector('svg')).toHaveClass('text-red-500'));
    expect(mockPost.mock.calls.filter(([url]: any[]) => url === '/api/reasoning/feedback')).toHaveLength(1);
    expect(mockPost.mock.calls.filter(([url]: any[]) => url === '/api/chat/feedback')).toHaveLength(0);
    expect(mockGet).toHaveBeenCalledWith('/api/agents/agent-9/feedback/operations/agent%3Afeedback%3Asynthetic-canvas-clear', { retry: false, baseURL: '' });
  });

  test("feedback: verified thumb can clear while optional router confirmation remains pending", async () => {
    mockRouterState.query = { id: 'cv1', agent_id: 'agent-9' };
    provideVerifiedAgentFeedback();
    const fallback = mockPost.getMockImplementation();
    mockPost.mockImplementation((url: string, body: any, config: any) => {
      if (url === '/api/chat/feedback') return new Promise(() => {});
      if (url.endsWith('/chat-feedback/clear')) return Promise.resolve({ data: {
        success: true, changed: true, cleared: true,
        operation_id: config.params.operation_id, audit_id: config.params.operation_id,
        verification: { status: 'verified', effect: 'committed' },
      } });
      return fallback!(url, body, config);
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId('canvas-panel')).toBeInTheDocument());
    await sendChatMessage('hi'); await screen.findByText('I added a row.');
    fireEvent.click(screen.getByLabelText('Thumbs up'));
    await waitFor(() => expect(screen.getByLabelText('Thumbs up').querySelector('svg')).toHaveClass('text-green-500'));
    fireEvent.click(screen.getByLabelText('Thumbs up'));
    await waitFor(() => expect(mockPost.mock.calls.filter(([url]: any[]) => url.endsWith('/chat-feedback/clear'))).toHaveLength(1));
    await waitFor(() => expect(screen.getByLabelText('Thumbs up').querySelector('svg')).not.toHaveClass('text-green-500'));
  });

  test("feedback: clicking the chosen thumb again clears it without re-sending", async () => {
    const fallback = mockPost.getMockImplementation();
    mockPost.mockImplementation((url: string, body: any, config: any) => {
      if (url === '/api/chat/feedback') return Promise.resolve({ data: { success: true, recorded: true } });
      if (url.endsWith('/chat-feedback/clear')) return Promise.resolve({ data: {
        success: true, changed: true, cleared: true,
        operation_id: config.params.operation_id, audit_id: config.params.operation_id,
        verification: { status: 'verified', effect: 'committed' },
      } });
      return fallback!(url, body, config);
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    await sendChatMessage("hi");
    await waitFor(() => expect(screen.getByText("I added a row.")).toBeInTheDocument());

    fireEvent.click(screen.getByLabelText("Thumbs up"));
    await waitFor(() =>
      expect(mockPost).toHaveBeenCalledWith("/api/chat/feedback", expect.anything(), { retry: false })
    );
    expect(screen.getByLabelText("Thumbs up").querySelector("svg")).toHaveClass("text-green-500");

    const feedbackCalls = mockPost.mock.calls.filter((c: any[]) => c[0] === "/api/chat/feedback");
    fireEvent.click(screen.getByLabelText("Thumbs up"));
    // Toggle-off is durably receipted: no second training/router feedback.
    await new Promise((r) => setTimeout(r, 50));
    expect(mockPost.mock.calls.filter((c: any[]) => c[0] === "/api/chat/feedback")).toHaveLength(feedbackCalls.length);
    expect(screen.getByLabelText("Thumbs up").querySelector("svg")).not.toHaveClass("text-green-500");
    expect(mockPost).toHaveBeenCalledWith('/api/canvas/cv1/chat-feedback/clear',
      { input_summary: 'I added a row.' },
      { params: { operation_id: 'agent:canvas-feedback:synthetic-canvas-clear', expected_actor_id: 'user-auth-1' }, retry: false, baseURL: '' });
  });

  test("feedback: uncertain clear keeps the choice and uses original GET recovery", async () => {
    const fallback = mockPost.getMockImplementation();
    mockPost.mockImplementation((url: string, body: any, config: any) => {
      if (url === '/api/chat/feedback') return Promise.resolve({ data: { success: true, recorded: true } });
      if (url.endsWith('/chat-feedback/clear')) return Promise.reject({ response: { status: 503,
        data: { detail: { verification: { effect: 'unknown' } } } } });
      return fallback!(url, body, config);
    });
    const originalGet = mockGet.getMockImplementation();
    mockGet.mockImplementation((url: string, config: any) => {
      if (url.includes('/chat-feedback/operations/')) return Promise.resolve({ data: {
        operation_id: 'agent:canvas-feedback:synthetic-canvas-clear',
        audit_id: 'agent:canvas-feedback:synthetic-canvas-clear', changed: true, cleared: true,
        verification: { status: 'already_applied', effect: 'committed' },
      } });
      if (url.endsWith('/context')) return Promise.resolve({ data: { current_state: { chat_feedback: { 'I added a row.': null } } } });
      return originalGet!(url, config);
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId('canvas-panel')).toBeInTheDocument());
    await sendChatMessage('hi');
    await screen.findByText('I added a row.');
    fireEvent.click(screen.getByLabelText('Thumbs up'));
    await waitFor(() => expect(mockPost).toHaveBeenCalledWith('/api/chat/feedback', expect.anything(), { retry: false }));
    fireEvent.click(screen.getByLabelText('Thumbs up'));
    const check = await screen.findByRole('button', { name: 'Check original feedback clear' });
    expect(screen.getByLabelText('Thumbs up')).toBeDisabled();
    expect(screen.getByLabelText('Thumbs up').querySelector('svg')).toHaveClass('text-green-500');
    fireEvent.click(check);
    await waitFor(() => expect(screen.getByLabelText('Thumbs up').querySelector('svg')).not.toHaveClass('text-green-500'));
    expect(mockPost.mock.calls.filter(([url]: any[]) => url.endsWith('/chat-feedback/clear'))).toHaveLength(1);
    expect(mockGet).toHaveBeenCalledWith('/api/canvas/cv1/chat-feedback/operations/agent%3Acanvas-feedback%3Asynthetic-canvas-clear', { retry: false, baseURL: '' });
  });
});

describe("canvas chat reasoning steps (training parity)", () => {
  beforeEach(() => {
    mockSessionState = authenticatedSession();
    wsState = { lastMessage: null, isConnected: true };
  });

  beforeEach(() => {
    mockRouterState = {
      push: jest.fn(), replace: jest.fn(), prefetch: jest.fn(), back: jest.fn(), reload: jest.fn(),
      pathname: "/canvas/cv1", query: { id: "cv1" }, asPath: "/canvas/cv1",
      events: { on: jest.fn(), off: jest.fn(), emit: jest.fn() },
    };
    mockGet.mockImplementation((url: string) => Promise.resolve({ data: CANVAS }));
    mockPost.mockResolvedValue({ data: { success: true, message: "Done." } });
  });

  test("agent_step_update is captured and rateable in the co-editor chat", async () => {
    mockSubmitStepFeedback.mockClear();
    mockPost.mockImplementation((url: string, _body: any, config: any) => Promise.resolve({ data: { data: {
      operation_id: config?.params?.operation_id, audit_id: config?.params?.operation_id,
      feedback_id: 'step-feedback', verification: { status: 'verified', effect: 'committed' },
    } } }));
    // Live session: bound chat session + a persisted assistant reply.
    mockGet.mockImplementation((url: string) => {
      if (String(url).includes("/context")) {
        return Promise.resolve({
          data: { current_state: { chat_session_id: "sess-9" } },
        });
      }
      if (String(url).includes("/chat/history")) {
        return Promise.resolve({
          data: {
            messages: [
              { role: "user", message: "tighten the draft", response: { message: "Draft updated on the canvas." }, timestamp: new Date().toISOString() },
            ],
          },
        });
      }
      return Promise.resolve({ data: CANVAS });
    });

    const { rerender } = render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());
    // The persisted assistant reply must be on screen before the step
    // arrives — steps attach to the last assistant message.
    await screen.findByText("Draft updated on the canvas.");

    // A canvas turn's reasoning step arrives over WS (rerender = new frame).
    wsState = {
      isConnected: true,
      lastMessage: {
        type: "agent_step_update",
        agent_id: "hire-1",
        execution_id: "exec-9",
        session_id: "sess-9",
        step: {
          step_number: 1,
          type: "thought",
          thought: "Planning the edit",
          observation: "gate: PROPOSAL (policy=human_always)",
        },
      },
    };
    rerender(<CanvasDetailPage />);
    if (process.env.DEBUG_DOM) {
    }

    // The reasoning chain appears on the co-editor chat (collapsed)…
    await waitFor(() =>
      expect(screen.getAllByText(/Reasoning Process/i).length).toBeGreaterThan(0)
    );
    // …expands to the steps for training.
    fireEvent.click(screen.getAllByText(/Reasoning Process/i)[0]);
    expect(screen.getByText(/gate: PROPOSAL/)).toBeInTheDocument();

    // Rate the step — the thumbs buttons carry no accessible label and a
    // document-wide query grabs the MESSAGE-level feedback thumbs (which
    // never calls submitStepFeedback), so scope to the step item that
    // carries this step's observation.
    const stepItem = screen.getByText(/gate: PROPOSAL/).closest("div.group");
    expect(stepItem).not.toBeNull();
    const thumbsDownSvg = stepItem!.querySelector("svg.lucide-thumbs-down");
    expect(thumbsDownSvg).not.toBeNull();
    fireEvent.click(thumbsDownSvg!.closest("button")!);
    await waitFor(() => expect(mockSubmitStepFeedback).toHaveBeenCalled());
    const payload = mockSubmitStepFeedback.mock.calls[0][0];
    expect(payload.executionId).toBe("exec-9");
    expect(payload.stepNumber).toBe(1);
  });

  // ── Resizable canvas view ↔ chat split ─────────────────────────────────
  // The vertical border between the canvas and its side chat must be
  // draggable so the chat can be made small or large.

  test("renders a draggable border between the canvas view and the chat panel", async () => {
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const handle = screen.getByTestId("canvas-panel-resizer");
    expect(handle).toHaveAttribute("role", "separator");
    expect(handle).toHaveAttribute("aria-orientation", "vertical");

    // The panel width tracks the separator's aria-valuenow.
    const panel = screen.getByTestId("canvas-side-panel");
    expect(panel.style.width).toBe("320px");
    expect(handle).toHaveAttribute("aria-valuenow", "320");
  });

  test("dragging the border left widens the chat and right shrinks it", async () => {
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const handle = screen.getByTestId("canvas-panel-resizer");
    const panel = screen.getByTestId("canvas-side-panel");

    act(() => {
      handle.dispatchEvent(
        pointerEvent("pointerdown", { pointerType: "mouse", button: 0, clientX: 800 })
      );
    });
    act(() => {
      window.dispatchEvent(pointerEvent("pointermove", { clientX: 700 }));
    });
    expect(panel.style.width).toBe("420px");

    act(() => {
      window.dispatchEvent(pointerEvent("pointermove", { clientX: 820 }));
    });
    expect(panel.style.width).toBe("300px");

    act(() => {
      window.dispatchEvent(pointerEvent("pointerup"));
    });
  });

  test("keyboard resizing clamps the chat to small/large and double-click resets", async () => {
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const handle = screen.getByTestId("canvas-panel-resizer");
    const panel = screen.getByTestId("canvas-side-panel");

    fireEvent.keyDown(handle, { key: "Home" });
    expect(panel.style.width).toBe("260px"); // small

    const large = handle.getAttribute("aria-valuemax");
    fireEvent.keyDown(handle, { key: "End" });
    expect(panel.style.width).toBe(`${large}px`); // large (viewport cap)

    fireEvent.doubleClick(handle);
    expect(panel.style.width).toBe("320px"); // back to the default
  });

  // ── Responsive narrow layout ───────────────────────────────────────────
  // At phone widths the canvas and chat stack vertically and the page
  // scrolls; the desktop split (and its resizer) stays intact from md up.
  test("narrow layout stacks canvas and chat, hides the divider, and keeps history onscreen", async () => {
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) return { data: { history: [] } };
      return { data: CANVAS };
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    expect(screen.getByTestId("canvas-main-content")).toHaveClass(
      "flex-col",
      "md:flex-row",
      "overflow-y-auto",
      "md:overflow-hidden",
    );
    expect(screen.getByTestId("canvas-workspace")).toHaveClass(
      "w-full",
      "flex-none",
      "md:flex-1",
      "md:overflow-y-auto",
      "md:[&>*]:shrink-0",
    );
    expect(screen.getByTestId("canvas-workspace")).not.toHaveClass("md:overflow-hidden");
    expect(screen.getByTestId("canvas-editor")).toHaveClass(
      "min-h-[420px]",
      "shrink-0",
    );
    expect(screen.getByTestId("canvas-editor")).not.toHaveClass("md:min-h-0");
    expect(screen.getByTestId("canvas-side-panel")).toHaveClass(
      "max-md:!w-full",
      "min-h-[420px]",
      "md:min-h-0",
    );
    // Desktop width remains the controlled inline value.
    expect(screen.getByTestId("canvas-side-panel").style.width).toBe("320px");

    // The divider wrapper is hidden below md; the separator stays in the DOM
    // so keyboard resizing and the desktop drag tests keep working.
    expect(screen.getByTestId("canvas-resizer-container")).toHaveClass(
      "hidden",
      "md:flex",
    );
    expect(screen.getByTestId("canvas-panel-resizer")).toHaveAttribute(
      "role",
      "separator",
    );

    fireEvent.click(screen.getByTitle("Version history"));
    await waitFor(() =>
      expect(screen.getByTestId("canvas-history-panel")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("canvas-history-panel")).toHaveClass(
      "w-64",
      "max-md:!w-full",
      "max-md:!right-0",
    );
    expect(screen.getByTestId("canvas-history-panel").style.right).toBe("320px");
  });

  test("md+ layout scrolls the workspace and never collapses the 420px editor", async () => {
    // Regression: at 768x840 the upper controls, empty-agent banner and
    // harness squeezed the editor to zero height because the md workspace
    // clipped overflow and md:min-h-0 let the editor shrink away.
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const main = screen.getByTestId("canvas-main-content");
    const workspace = screen.getByTestId("canvas-workspace");
    const editor = screen.getByTestId("canvas-editor");

    // Mobile keeps parent scrolling; md+ moves scrolling into the workspace.
    expect(main).toHaveClass("overflow-y-auto", "md:overflow-hidden");
    expect(workspace).toHaveClass("md:overflow-y-auto", "md:[&>*]:shrink-0");
    expect(workspace).not.toHaveClass("md:overflow-hidden");
    expect(workspace).toContainElement(editor);
    expect(workspace).toContainElement(screen.getByTestId("mini-app-harness"));

    // The editor keeps its 420px minimum at every breakpoint.
    expect(editor).toHaveClass("min-h-[420px]", "shrink-0");
    expect(editor).not.toHaveClass("md:min-h-0");
  });

  // ── Train-from-chat (the canvas co-editor panel) ────────────────────────
  // The panel had no way to teach: /teach was reachable only from the
  // Training tab's form. A teaching turn now renders its outcome inline.
  test("chat: a /teach confirmation renders the learned card in the panel", async () => {
    mockPost.mockResolvedValue({
      data: {
        success: true,
        message: "✓ Learned — Learner will apply this from now on.",
        metadata: {
          teaching: {
            status: "saved",
            lesson: "Always CC the lead on quotes",
            message: "✓ Learned.",
            agent: { id: "hire-cv1", name: "Learner", status: "student" },
          },
        },
      },
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "/teach Always CC the lead on quotes" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));

    await waitFor(() => expect(screen.getByTestId("teaching-saved")).toBeInTheDocument());
    expect(screen.getByTestId("teaching-saved")).toHaveTextContent(
      "Always CC the lead on quotes",
    );
  });

  test("chat: a detected directive renders the confirm-first card, not a save", async () => {
    mockPost.mockResolvedValue({
      data: {
        success: true,
        message: "Sure — here's the draft.",
        metadata: {
          teaching: {
            status: "suggested",
            lesson: "Always CC the lead on quotes",
            message: "Save this as a permanent lesson for Learner?",
            agent: { id: "hire-cv1", name: "Learner", status: "student" },
          },
        },
      },
    });
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());

    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: { value: "Always CC the lead on quotes" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));

    await waitFor(() => expect(screen.getByTestId("teaching-suggestion")).toBeInTheDocument());
    expect(screen.queryByTestId("teaching-saved")).not.toBeInTheDocument();
  });
  test("chat: refuses dependent dispatch when the document flush is not confirmed", async () => {
    mockPanelFlush.mockRejectedValue(new Error("Unconfirmed save"));
    render(<CanvasDetailPage />);
    await waitFor(() => expect(screen.getByTestId("canvas-panel")).toBeInTheDocument());
    const input = screen.getByPlaceholderText("Ask the agent to edit…");
    fireEvent.change(input, { target: {value: "Use my latest reviewed quantity"} });
    fireEvent.click(screen.getByRole("button", {name: /send/i}));
    await waitFor(() => expect(mockPanelFlush).toHaveBeenCalledTimes(1));
    expect(mockPost.mock.calls.filter((c:any[])=>c[0]==='/api/chat/message')).toHaveLength(0);
    expect(input).toHaveValue("Use my latest reviewed quantity");
    expect(screen.getByText(/document save is not confirmed/i)).toBeInTheDocument();
    expect(screen.getByRole("button", {name: /send/i})).not.toBeDisabled();
  });

});

describe("canvas goal starter reviewer status", () => {
  const GOAL_BRIEF = "Prepare the Q3 board update.\nCover revenue, churn, and the two largest risks.";

  function loadCanvas(content: any, title = "Q3 Goal", canvasType = "document") {
    mockGet.mockImplementation(async (url: string) => {
      if (url.endsWith("/history")) return { data: { history: [] } };
      if (url.endsWith("/context")) return { data: { current_state: {} } };
      return { data: { canvas_id: "cv1", title, canvas_type: canvasType, content } };
    });
  }

  beforeEach(() => {
    jest.clearAllMocks();
    sessionStorage.clear();
    Object.defineProperty(globalThis.crypto, "randomUUID", {
      configurable: true,
      value: () => "synthetic-goal-starter",
    });
    mockSessionState = authenticatedSession();
    wsState = { lastMessage: null, isConnected: true };
    mockRouterState = {
      push: mockRouterPush,
      replace: jest.fn(),
      prefetch: jest.fn(),
      back: jest.fn(),
      reload: jest.fn(),
      pathname: "/canvas/cv1",
      query: { id: "cv1" },
      asPath: "/canvas/cv1",
      events: { on: jest.fn(), off: jest.fn(), emit: jest.fn() },
    };
    mockGet.mockReset();
    mockPost.mockReset();
    mockDelete.mockReset();
    mockPost.mockResolvedValue({ data: { success: true, message: "OK" } });
    mockDelete.mockResolvedValue({});
    mockPanelFlush.mockResolvedValue(undefined);
  });

  test("shows the compact status, plain-text brief, and opens Journey activity", async () => {
    loadCanvas({ goal_run_directive: GOAL_BRIEF }, "Q3 Goal Tracker");
    render(<CanvasDetailPage />);

    const status = await screen.findByTestId("canvas-goal-starter-status");
    expect(screen.getByText("Q3 Goal Tracker")).toBeInTheDocument();
    expect(status).toHaveTextContent("No draft saved yet");
    expect(status).toHaveTextContent(
      "This is the task brief. Check the activity before retrying."
    );
    // The brief is rendered as readable text, not just raw marker JSON.
    expect(screen.getByTestId("canvas-goal-starter-brief")).toHaveTextContent(
      /Prepare the Q3 board update/
    );

    // The status is informational only — editing and chat stay available.
    expect(screen.getByPlaceholderText("Ask the agent to edit…")).not.toBeDisabled();
    expect(screen.getByTestId("canvas-panel")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "View activity" }));
    await waitFor(() =>
      expect(screen.getByTestId("journey-panel")).toBeInTheDocument()
    );
    expect(screen.getByTestId("canvas-side-tab-journey")).toHaveAttribute(
      "aria-selected",
      "true"
    );
  });

  test("does not show when authored content accompanies a surviving marker", async () => {
    loadCanvas({
      goal_run_directive: GOAL_BRIEF,
      body: "My authored draft is here.",
    });
    render(<CanvasDetailPage />);
    await waitFor(() =>
      expect(screen.getByTestId("canvas-panel")).toBeInTheDocument()
    );

    expect(screen.queryByTestId("canvas-goal-starter-status")).not.toBeInTheDocument();
    expect(screen.queryByText("No draft saved yet")).not.toBeInTheDocument();
    expect(screen.queryByTestId("canvas-goal-starter-brief")).not.toBeInTheDocument();
  });

  test("does not show for a blank goal directive", async () => {
    loadCanvas({ goal_run_directive: "   \n  " });
    render(<CanvasDetailPage />);
    await waitFor(() =>
      expect(screen.getByTestId("canvas-panel")).toBeInTheDocument()
    );

    expect(screen.queryByTestId("canvas-goal-starter-status")).not.toBeInTheDocument();
  });

  test("keeps the no-draft status for metadata-only frames, then clears on authored replacement", async () => {
    loadCanvas({ goal_run_directive: GOAL_BRIEF }, "Q3 Goal Tracker");
    const { rerender } = render(<CanvasDetailPage />);
    await screen.findByTestId("canvas-goal-starter-status");

    // An event/metadata frame carries no authored content — it is not
    // evidence of a draft, so the no-draft status stays.
    wsState = {
      lastMessage: {
        type: "canvas:update",
        data: {
          canvas_id: "cv1",
          action: "email_send_status",
          metadata: { status: "sent" },
        },
      },
      isConnected: true,
    };
    rerender(<CanvasDetailPage />);

    await waitFor(() =>
      expect(screen.getByTestId("canvas-goal-starter-status")).toBeInTheDocument()
    );
    expect(screen.getByTestId("canvas-goal-starter-brief")).toHaveTextContent(
      /Prepare the Q3 board update/
    );

    // A real content replacement is authored evidence — the status clears.
    wsState = {
      lastMessage: {
        type: "canvas:update",
        data: {
          canvas_id: "cv1",
          action: "present",
          component: "document",
          data: { body: "The authored draft now exists." },
          title: "Q3 Goal — Drafted",
        },
      },
      isConnected: true,
    };
    rerender(<CanvasDetailPage />);

    await waitFor(() =>
      expect(screen.queryByTestId("canvas-goal-starter-status")).not.toBeInTheDocument()
    );
    expect(screen.getByText("Q3 Goal — Drafted")).toBeInTheDocument();
  });

  test("clears when a reload replaces the marker with authored content", async () => {
    loadCanvas({ goal_run_directive: GOAL_BRIEF });
    render(<CanvasDetailPage />);
    await screen.findByTestId("canvas-goal-starter-status");

    loadCanvas({ goal_run_directive: GOAL_BRIEF, body: "Authored after reload." });
    fireEvent.click(screen.getByTitle("Refresh"));

    await waitFor(() =>
      expect(screen.queryByTestId("canvas-goal-starter-status")).not.toBeInTheDocument()
    );
  });
});
