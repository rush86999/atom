/**
 * pages/dashboard.tsx tests
 *
 * Covers the workspace home:
 * - Workspace summary cards and recent records/results/activity
 * - Navigation from recent items and Start here actions
 * - Refresh re-runs the workspace load
 * - Failed/rejecting/malformed responses fall back safely
 *
 * Request boundaries:
 * - /api/documents, /api/canvas/, /api/agents/ use global fetch
 * - goal runs/goals use @/lib/goal-run-api (apiClient/axios), not global fetch
 *
 * Source: pages/dashboard.tsx
 */

import React from "react";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import "@testing-library/jest-dom";
import DashboardPage from "@/pages/dashboard";
import { listGoalRuns, listGoals } from "@/lib/goal-run-api";

const mockPush = jest.fn();
jest.mock("next/router", () => ({
  useRouter: () => ({ push: mockPush, query: {}, pathname: "/" }),
}));

const mockToast = jest.fn();
jest.mock("@/components/ui/use-toast", () => ({
  useToast: (): { toast: jest.Mock; dismiss: jest.Mock; toasts: unknown[] } => ({
    toast: mockToast,
    dismiss: jest.fn(),
    toasts: [],
  }),
}));

jest.mock("@/lib/goal-run-api", () => ({
  listGoalRuns: jest.fn(),
  listGoals: jest.fn(),
}));

const mockListGoalRuns = listGoalRuns as jest.Mock;
const mockListGoals = listGoals as jest.Mock;

const okJson = (body: any) => ({
  ok: true,
  headers: { get: () => "application/json" },
  json: async () => body,
});

const failing = (): { ok: boolean; headers: { get: () => null } } => ({
  ok: false,
  headers: { get: () => null },
});

const DOCUMENTS = {
  data: [
    { id: "doc-1", title: "Q4 planning notes", text_preview: "Renewal risks", created_at: "2026-12-01T00:00:00Z" },
  ],
};

const CANVASES = {
  canvases: [
    { canvas_id: "canvas-1", display_title: "Launch brief", canvas_type: "brief", last_updated: "2026-12-02T00:00:00Z" },
  ],
};

const AGENTS = { agents: [{ id: "agent-1", name: "Research analyst" }] };
const GOALS = [{ id: "goal-1", title: "Prepare launch", status: "active" }];
const RUNS = [
  { id: "run-1", goal_id: "goal-1", status: "planning", created_at: "2026-12-03T00:00:00Z" },
];

describe("pages/dashboard", () => {
  const mockFetch = jest.fn();
  let errorSpy: jest.SpyInstance;

  const setupDefault = () => {
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/api/documents")) return Promise.resolve(okJson(DOCUMENTS));
      if (url.includes("/api/canvas/")) return Promise.resolve(okJson(CANVASES));
      if (url.includes("/api/agents/")) return Promise.resolve(okJson(AGENTS));
      return Promise.resolve(failing());
    });
    mockListGoalRuns.mockResolvedValue(RUNS);
    mockListGoals.mockResolvedValue(GOALS);
  };

  const statValue = (label: string) =>
    within(screen.getByText(label).closest("a") as HTMLElement);

  beforeEach(() => {
    jest.clearAllMocks();
    global.fetch = mockFetch as any;
    setupDefault();
    errorSpy = jest.spyOn(console, "error").mockImplementation(() => {});
  });

  test("renders workspace summary cards and recent items", async () => {
    render(<DashboardPage />);

    expect(await screen.findByText("Q4 planning notes")).toBeInTheDocument();
    expect(statValue("Records").getByText("1")).toBeInTheDocument();
    expect(statValue("Workspace").getByText("1")).toBeInTheDocument();
    expect(statValue("Agents").getByText("1")).toBeInTheDocument();
    expect(statValue("Unfinished work").getByText("1")).toBeInTheDocument();
    expect(screen.getByText("Launch brief")).toBeInTheDocument();
    expect(screen.getByText("Prepare launch")).toBeInTheDocument();
    expect(screen.getByText("planning")).toBeInTheDocument();
  });

  test("navigates from recent records, results, and activity", async () => {
    render(<DashboardPage />);

    await screen.findByText("Q4 planning notes");
    fireEvent.click(screen.getByText("Q4 planning notes"));
    expect(mockPush).toHaveBeenCalledWith("/documents/doc-1");

    fireEvent.click(screen.getByText("Launch brief"));
    expect(mockPush).toHaveBeenCalledWith("/canvas/canvas-1");

    fireEvent.click(screen.getByText("Prepare launch"));
    expect(mockPush).toHaveBeenCalledWith("/goal-runs/run-1");
  });

  test("quick action buttons navigate", async () => {
    render(<DashboardPage />);
    await screen.findByText("Q4 planning notes");

    fireEvent.click(screen.getByRole("button", { name: /add data/i }));
    expect(mockPush).toHaveBeenCalledWith("/documents");

    fireEvent.click(screen.getByRole("button", { name: /ask an agent/i }));
    expect(mockPush).toHaveBeenCalledWith("/chat");

    fireEvent.click(screen.getByRole("button", { name: /teach an agent/i }));
    expect(mockPush).toHaveBeenCalledWith("/agents");

    fireEvent.click(screen.getByRole("button", { name: /settings/i }));
    expect(mockPush).toHaveBeenCalledWith("/settings");
  });

  test("Refresh re-runs the workspace refresh", async () => {
    render(<DashboardPage />);
    await screen.findByText("Q4 planning notes");

    const docCallsBefore = mockFetch.mock.calls.filter(([u]: [string]) =>
      String(u).includes("/api/documents"),
    ).length;
    const runCallsBefore = mockListGoalRuns.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await waitFor(() => {
      const docCallsAfter = mockFetch.mock.calls.filter(([u]: [string]) =>
        String(u).includes("/api/documents"),
      ).length;
      expect(docCallsAfter).toBeGreaterThan(docCallsBefore);
      expect(mockListGoalRuns.mock.calls.length).toBeGreaterThan(runCallsBefore);
    });
  });

  test("shows an error and unavailable records when data endpoints are not ok", async () => {
    mockFetch.mockImplementation(() => Promise.resolve(failing()));
    mockListGoalRuns.mockResolvedValue([]);
    mockListGoals.mockResolvedValue([]);

    render(<DashboardPage />);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Could not load the workspace: Some workspace data could not be loaded.",
      );
    });
    expect(statValue("Records").getByText("Unavailable")).toBeInTheDocument();
    expect(screen.queryByText(/No records yet/)).not.toBeInTheDocument();
    expect(screen.queryByText(/No results yet/)).not.toBeInTheDocument();
    expect(screen.getByText(/No runs recorded yet/)).toBeInTheDocument();
  });

  test("tolerates rejecting endpoint and goal fetches", async () => {
    mockFetch.mockImplementation(() => Promise.reject(new Error("network down")));
    mockListGoalRuns.mockRejectedValue(new Error("runs down"));
    mockListGoals.mockRejectedValue(new Error("goals down"));

    render(<DashboardPage />);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Could not load the workspace: Some workspace data could not be loaded.",
      );
    });
    expect(statValue("Records").getByText("Unavailable")).toBeInTheDocument();
    expect(errorSpy).not.toHaveBeenCalled();
    expect(mockToast).not.toHaveBeenCalled();
  });

  test("shows an inline error when fetch throws synchronously", async () => {
    mockFetch.mockImplementation(() => {
      throw new Error("fetch is broken");
    });

    render(<DashboardPage />);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Could not load the workspace: fetch is broken",
      );
    });
    expect(errorSpy).not.toHaveBeenCalled();
    expect(mockToast).not.toHaveBeenCalled();
  });

  test("shows unavailable data when a successful response has invalid JSON", async () => {
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/api/documents") || url.includes("/api/canvas/") || url.includes("/api/agents/")) {
        return Promise.resolve({
          ok: true,
          headers: { get: () => "application/json" },
          json: async () => {
            throw new Error("bad json");
          },
        });
      }
      return Promise.resolve(failing());
    });
    mockListGoalRuns.mockResolvedValue([]);
    mockListGoals.mockResolvedValue([]);

    render(<DashboardPage />);

    expect(await screen.findByRole("alert")).toHaveTextContent(/Some workspace data could not be loaded/);
    expect(screen.queryByText(/No records yet/)).not.toBeInTheDocument();
    expect(statValue("Records").getByText("Unavailable")).toBeInTheDocument();
    expect(mockToast).not.toHaveBeenCalled();
  });

  test("retains available records without claiming goal activity is empty after a request failure", async () => {
    mockListGoalRuns.mockRejectedValue(new Error("Synthetic goal activity outage"));
    render(<DashboardPage />);
    expect(await screen.findByText("Q4 planning notes")).toBeInTheDocument();
    expect(screen.queryByText(/No runs recorded yet/)).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toBeInTheDocument();
  });

  test("shows the ordinary empty message when all requests succeed with empty lists", async () => {
    mockFetch.mockResolvedValue(okJson([]));
    mockListGoalRuns.mockResolvedValue([]);
    mockListGoals.mockResolvedValue([]);
    render(<DashboardPage />);
    expect(await screen.findByText(/No runs recorded yet/)).toBeInTheDocument();
    expect(screen.getByText(/No records yet/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  test("does not interpret a malformed records payload as a successful empty list", async () => {
    mockFetch.mockImplementation((url: string) =>
      Promise.resolve(okJson(url === "/api/documents" ? { unknown: 1 } : []))
    );
    render(<DashboardPage />);
    expect(await screen.findByText("Prepare launch")).toBeInTheDocument();
    expect(screen.queryByText(/No records yet/)).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toBeInTheDocument();
  });

  test("retries the load and clears unavailability once goal activity returns", async () => {
    mockListGoalRuns.mockRejectedValueOnce(new Error("Synthetic run outage"));
    render(<DashboardPage />);
    expect(await screen.findByText("Q4 planning notes")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Prepare launch")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(mockListGoalRuns).toHaveBeenCalledTimes(2);
  });
});
