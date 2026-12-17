/**
 * GoalRun detail page — role gating (2026-09-09 role-journey batch 4) plus the
 * 2026-09-10 finish-line fixes: the goal's TITLE leads the page (a UUID is not
 * a goal), terminal runs stop offering loop actions that no-op, and a
 * long-running run shows where it currently is.
 *
 * Every mutating action on this page is team_lead+ on the backend
 * (_require_supervisor in api/goal_run_routes.py). Members previously saw
 * Approve/Advance/Cancel/Distill buttons that 403'd on click — the exact
 * post-click-403 pattern the role-journey passes eliminate. Known
 * non-supervisors now get a read-only timeline with a banner; the role
 * fetch failing (unknown role) stays fail-open — the backend enforces.
 */
import React from "react";
import { render, screen, waitFor, fireEvent, within } from "@testing-library/react";
import "@testing-library/jest-dom";
import { toast } from "sonner";

const mockUseUserRole = jest.fn();
jest.mock("@/lib/user-role", () => ({
    useUserRole: () => mockUseUserRole(),
}));

jest.mock("next/router", () => ({
    useRouter: () => ({ query: { id: "run-1" }, push: jest.fn() }),
}));

jest.mock("next/head", () => ({
  __esModule: true,
  default: ({ children }: { children?: React.ReactNode }) => <>{children}</>,
}));

jest.mock("sonner", () => ({
  toast: { success: jest.fn(), error: jest.fn() },
}));

jest.mock("@/lib/goal-run-api", () => ({
  __esModule: true,
  isAssignmentOwnedRun: jest.requireActual("@/lib/goal-run-api").isAssignmentOwnedRun,
  getGoalRun: jest.fn(),
  getGoalRunCanvases: jest.fn().mockResolvedValue([]),
  getGoal: jest.fn(),
  getGoalUtility: jest.fn(),
  setGoalUtility: jest.fn(),
  clearGoalUtility: jest.fn(),
  resumeGoalRun: jest.fn(),
  resolveCheckpoint: jest.fn(),
  advanceGoalRun: jest.fn(),
  cancelGoalRun: jest.fn(),
  distillGoalRun: jest.fn(),
  setSupervisionMode: jest.fn(),
  getPromotionEvidence: jest.fn(),
  listAgentLessons: jest.fn(),
  teachAgentFromRun: jest.fn(),
}));

import GoalRunDetailPage, { guidanceFor } from "@/pages/goal-runs/[id]";
import * as api from "@/lib/goal-run-api";
import type { GoalRun } from "@/lib/goal-run-api";

const getGoalRun = api.getGoalRun as jest.Mock;
const getGoalRunCanvases = api.getGoalRunCanvases as jest.Mock;
const getGoal = api.getGoal as jest.Mock;
const getGoalUtility = api.getGoalUtility as jest.Mock;
const setGoalUtility = api.setGoalUtility as jest.Mock;
const clearGoalUtility = api.clearGoalUtility as jest.Mock;
const getPromotionEvidence = api.getPromotionEvidence as jest.Mock;
const listAgentLessons = api.listAgentLessons as jest.Mock;
const teachAgentFromRun = api.teachAgentFromRun as jest.Mock;
const resumeGoalRun = api.resumeGoalRun as jest.Mock;
const resolveCheckpoint = api.resolveCheckpoint as jest.Mock;

const run = (overrides: Partial<GoalRun> = {}): GoalRun => ({
  id: "run-1",
  goal_id: "goal-abcdef12-0000",
  agent_id: "agent-1",
  role: "sales",
  status: "active",
  supervision_mode: "shadow",
  plan: [],
  cursor: null,
  parameters: {},
  waiting_on: null,
  pending_decision: null,
  decision_log: [],
  replan_count: 0,
  steps_executed: 1,
  human_interventions: 0,
  created_by: "owner-1",
  created_at: null,
  ...overrides,
});

const supervisorRole = {
  role: "team_lead", level: 4, isSupervisor: true, isAdmin: false, loading: false,
};

beforeEach(() => {
  getGoalRun.mockReset();
  getGoalRunCanvases.mockReset().mockResolvedValue([]);
  getGoal.mockReset().mockResolvedValue({
    id: "goal-abcdef12-0000",
    title: "Prepare a quote for the Acme lead",
    description: "multi-touch sales process",
    status: "active",
    progress: 0,
    criteria: [],
    key_results: [],
  });
  getGoalUtility.mockReset().mockResolvedValue({
    goal_id: "goal-abcdef12-0000",
    target: null,
    ranking: [],
    winner: null,
    eligible_count: 0,
  });
  setGoalUtility.mockReset().mockResolvedValue({
    utility_target: {
      metric: "human_interventions",
      direction: "minimize",
      source: "goal_run",
    },
  });
  clearGoalUtility.mockReset().mockResolvedValue({ utility_target: null });
  getPromotionEvidence.mockReset();
  getGoalRun.mockResolvedValue(run());
  listAgentLessons.mockReset().mockResolvedValue([]);
  teachAgentFromRun.mockReset().mockResolvedValue({ status: "ok" });
  resumeGoalRun.mockReset().mockResolvedValue(undefined);
  getPromotionEvidence.mockResolvedValue({
    agent_id: "agent-1",
    recommendation: "shadow",
    evidence: {
      training: { runs: 4, achieved: 3, achieved_ratio: 0.75, interventions_per_run: 0.5 },
      shadow: { runs: 1, achieved: 0, achieved_ratio: 0, interventions_per_run: 0 },
    },
    note: "advisory",
  });
});

describe("GoalRunDetailPage role gating", () => {
  it("member: read-only banner, no coaching actions, no mode switcher", async () => {
    mockUseUserRole.mockReturnValue({
      role: "member", level: 3, isSupervisor: false, isAdmin: false, loading: false,
    });
    render(<GoalRunDetailPage />);
    await waitFor(() =>
      expect(screen.getByTestId("goal-run-detail")).toBeInTheDocument());
    expect(screen.getByTestId("read-only-banner")).toBeInTheDocument();
    expect(screen.queryByTestId("mode-switcher")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /advance/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /cancel/i })).not.toBeInTheDocument();
    expect(screen.queryByTestId("promotion-evidence")).not.toBeInTheDocument();
    // The timeline itself stays readable — the record is the point.
    expect(screen.getByTestId("decision-log")).toBeInTheDocument();
  });

  it("supervisor: mode switcher, coaching actions and promotion evidence", async () => {
    mockUseUserRole.mockReturnValue(supervisorRole);
    render(<GoalRunDetailPage />);
    await waitFor(() =>
      expect(screen.getByTestId("mode-switcher")).toBeInTheDocument());
    expect(screen.queryByTestId("read-only-banner")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /advance/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /cancel/i })).toBeInTheDocument();
    const evidence = await waitFor(() =>
      screen.getByTestId("promotion-evidence"));
    expect(evidence.textContent).toContain("shadow");
  });

  it("unknown role stays fail-open (backend enforces)", async () => {
    mockUseUserRole.mockReturnValue({
      role: null, level: 0, isSupervisor: false, isAdmin: false, loading: true,
    });
    render(<GoalRunDetailPage />);
    await waitFor(() =>
      expect(screen.getByTestId("mode-switcher")).toBeInTheDocument());
    expect(screen.queryByTestId("read-only-banner")).not.toBeInTheDocument();
  });

  it("member still sees a held decision's rationale (record, not action)", async () => {
    mockUseUserRole.mockReturnValue({
      role: "member", level: 3, isSupervisor: false, isAdmin: false, loading: false,
    });
    getGoalRun.mockResolvedValue(run({
      status: "paused_hitl",
      pending_decision: {
        ts: "", kind: "decision", decision: "SEND_QUOTE",
        rationale: "Quote ready for the lead",
      },
    }));
    render(<GoalRunDetailPage />);
    const card = await waitFor(() => screen.getByTestId("pending-decision"));
    expect(card.textContent).toContain("Quote ready for the lead");
    // But no way to act on it.
    expect(screen.queryByTestId("guidance-input")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^approve/i })).not.toBeInTheDocument();
  });
});

describe("GoalRunDetailPage journey finish-line (2026-09-10)", () => {
  it("leads with the goal's title instead of a bare UUID", async () => {
    mockUseUserRole.mockReturnValue(supervisorRole);
    render(<GoalRunDetailPage />);
    const heading = await waitFor(() => screen.getByTestId("run-goal-heading"));
    expect(heading.textContent).toContain("Prepare a quote for the Acme lead");
    expect(heading.textContent).not.toContain("Goal goal-abc");
  });

  it("active run names its current step in the guidance banner", async () => {
    mockUseUserRole.mockReturnValue(supervisorRole);
    getGoalRun.mockResolvedValue(run({
      status: "active",
      plan: [{ id: "s2", kind: "canvas_work", title: "Draft the quote" }],
      cursor: "s2",
    }));
    render(<GoalRunDetailPage />);
    const guidance = await waitFor(() => screen.getByTestId("run-guidance"));
    expect(guidance.textContent).toContain("Draft the quote");
  });

  it("achieved run: no Advance/Cancel/mode — Distill is the next act", async () => {
    mockUseUserRole.mockReturnValue(supervisorRole);
    getGoalRun.mockResolvedValue(run({ status: "achieved" }));
    render(<GoalRunDetailPage />);
    await waitFor(() => screen.getByTestId("goal-run-detail"));
    expect(screen.queryByRole("button", { name: /advance/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /cancel/i })).toBeNull();
    expect(screen.queryByTestId("mode-switcher")).toBeNull();
    expect(screen.getByTestId("distill-button")).toBeInTheDocument();
  });

  it("failed/cancelled runs can still be distilled (learn from the path taken)", async () => {
    mockUseUserRole.mockReturnValue(supervisorRole);
    getGoalRun.mockResolvedValue(run({ status: "failed" }));
    render(<GoalRunDetailPage />);
    await waitFor(() =>
      expect(screen.getByTestId("distill-button")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: /advance/i })).toBeNull();
  });
});

describe("GoalRunDetailPage override copy", () => {
  it("guidance says overrides are logged and lessons are best effort", () => {
    const pending = guidanceFor(run({
      status: "paused_hitl",
      pending_decision: {
        ts: "", kind: "decision", decision: "ADVANCE", rationale: "review",
      },
    }));
    expect(pending.text).toContain("recorded in the decision log");
    expect(pending.text).toContain("whether the guidance was saved");
    expect(pending.text).toContain("lessons on this page");
    expect(pending.text).not.toMatch(/instant|very next decision/i);

    const stopped = guidanceFor(run({ status: "failed" }));
    expect(stopped.text).toContain("decision log");
    expect(stopped.text).not.toMatch(/already taught/i);

    const achieved = guidanceFor(run({ status: "achieved" }));
    expect(achieved.text).toContain("queues for review");
    expect(achieved.text).not.toMatch(/whole role learns/i);
  });

  it("confirms only that the override was recorded", async () => {
    mockUseUserRole.mockReturnValue(supervisorRole);
    getGoalRun.mockResolvedValue(run({
      status: "paused_hitl",
      pending_decision: {
        decision: "ASK_HUMAN",
        rationale: "unclear pricing",
        decision_id: "dec-1",
        decision_generation: 1,
        decision_binding: "bind-1",
      } as any,
    }));
    (toast.success as jest.Mock).mockClear();
    render(<GoalRunDetailPage />);

    const input = await waitFor(() => screen.getByTestId("guidance-input"));
    const placeholder = input.getAttribute("placeholder") || "";
    expect(placeholder).toContain("What should the agent do differently?");
    expect(placeholder).not.toMatch(/instant/i);
    fireEvent.change(input, {
      target: { value: "check the FX rate first" },
    });
    fireEvent.click(screen.getByTestId("override-with-guidance"));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(
      "Override recorded."));
    expect(toast.success).not.toHaveBeenCalledWith(
      expect.stringContaining("instant lesson"));
  });
});

describe("GoalRunDetailPage role-based access (any business)", () => {
  const member = (userId: string) => ({
    role: "member", userId, level: 3, isSupervisor: false, isAdmin: false, loading: false,
  });

  it("the run's OWNER works and approves it, but gets no supervisor powers", async () => {
    mockUseUserRole.mockReturnValue(member("owner-1"));
    getGoalRun.mockResolvedValue(run({
      status: "paused_hitl",
      pending_decision: {
        ts: "", kind: "decision", decision: "ADVANCE", rationale: "next step",
      },
    }));
    render(<GoalRunDetailPage />);
    await waitFor(() => screen.getByTestId("pending-decision"));
    // Owner can act on their own run…
    expect(screen.getByRole("button", { name: /^approve/i })).toBeInTheDocument();
    expect(screen.queryByTestId("read-only-banner")).toBeNull();
    // …but mode changes and promotion evidence are supervisor acts.
    expect(screen.queryByTestId("mode-switcher")).toBeNull();
    expect(screen.queryByTestId("promotion-evidence")).toBeNull();
  });

  it("a DIFFERENT member is read-only on someone else's run", async () => {
    mockUseUserRole.mockReturnValue(member("not-the-owner"));
    getGoalRun.mockResolvedValue(run({ status: "active" }));
    render(<GoalRunDetailPage />);
    await waitFor(() => screen.getByTestId("goal-run-detail"));
    expect(screen.getByTestId("read-only-banner")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /advance/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /cancel/i })).toBeNull();
  });

  it("a supervisor can act on ANY run they do not own", async () => {
    mockUseUserRole.mockReturnValue({
      role: "team_lead", userId: "not-the-owner", level: 4,
      isSupervisor: true, isAdmin: false, loading: false,
    });
    getGoalRun.mockResolvedValue(run({ status: "active" }));
    render(<GoalRunDetailPage />);
    await waitFor(() => screen.getByTestId("mode-switcher"));
    expect(screen.getByRole("button", { name: /advance/i })).toBeInTheDocument();
    expect(screen.queryByTestId("read-only-banner")).toBeNull();
  });
});

/**
 * Coaching a long-running run (2026-09-11). A goal run is where a supervisor
 * most needs to teach AND to see that the teaching stuck — and "some teaching
 * points are goal specific and others can be generalized", so scope is an
 * explicit, per-lesson choice rather than a global default.
 */
describe("GoalRun detail — coaching", () => {
  beforeEach(() => {
    mockUseUserRole.mockReturnValue({
      role: "team_lead", userId: "owner-1", level: 4,
      isSupervisor: true, isAdmin: false, loading: false,
    });
    getGoalRun.mockResolvedValue(run({ status: "active" }));
    listAgentLessons.mockReset().mockResolvedValue([]);
    teachAgentFromRun.mockReset().mockResolvedValue({ status: "ok" });
    resumeGoalRun.mockReset().mockResolvedValue(undefined);
  });

  it("links to the run agent's chat", async () => {
    render(<GoalRunDetailPage />);
    await waitFor(() => screen.getByTestId("run-coaching"));

    const link = screen.getByTestId("chat-with-run-agent");
    // The run id rides along so a /teach in that chat scopes to this run's
    // goal deterministically (no inference needed).
    expect(link).toHaveAttribute(
      "href", "/chat?agent_id=agent-1&goal_run_id=run-1");
  });

  it("teaches THIS goal by default and confirms where it landed", async () => {
    render(<GoalRunDetailPage />);
    await waitFor(() => screen.getByTestId("run-teach-input"));

    fireEvent.change(screen.getByTestId("run-teach-input"), {
      target: { value: "Always confirm the price with the lead" },
    });
    fireEvent.click(screen.getByTestId("run-teach-submit"));

    await waitFor(() => expect(teachAgentFromRun).toHaveBeenCalledWith(
      "agent-1",
      "Always confirm the price with the lead",
      { scope: "goal", goalId: "goal-abcdef12-0000" },
    ));
    expect(await screen.findByTestId("run-teach-notice")).toHaveTextContent(
      "this goal",
    );
  });

  it("teaches all of the agent's work when the scope is switched", async () => {
    render(<GoalRunDetailPage />);
    await waitFor(() => screen.getByTestId("run-teach-scope"));

    fireEvent.change(screen.getByTestId("run-teach-scope"), {
      target: { value: "global" },
    });
    fireEvent.change(screen.getByTestId("run-teach-input"), {
      target: { value: "Always CC the lead on quotes" },
    });
    fireEvent.click(screen.getByTestId("run-teach-submit"));

    await waitFor(() => expect(teachAgentFromRun).toHaveBeenCalledWith(
      "agent-1",
      "Always CC the lead on quotes",
      { scope: "global", goalId: "goal-abcdef12-0000" },
    ));
    expect(await screen.findByTestId("run-teach-notice")).toHaveTextContent(
      "all of this agent's work",
    );
  });

  it("surfaces a failed teach instead of claiming success", async () => {
    teachAgentFromRun.mockRejectedValue(new Error("Not permitted"));
    render(<GoalRunDetailPage />);
    await waitFor(() => screen.getByTestId("run-teach-input"));

    fireEvent.change(screen.getByTestId("run-teach-input"), {
      target: { value: "Some rule" },
    });
    fireEvent.click(screen.getByTestId("run-teach-submit"));

    expect(await screen.findByTestId("run-teach-notice")).toHaveTextContent(
      "Not permitted",
    );
  });

  it("shows what the agent learned, badged by scope", async () => {
    listAgentLessons.mockResolvedValue([
      { id: "l1", text: "Always log the discount reason", scope: "global" },
      { id: "l2", text: "Use the Q3 price book", scope: "goal", goal_id: "goal-abcdef12-0000" },
    ]);
    render(<GoalRunDetailPage />);
    await waitFor(() => screen.getByTestId("run-lessons"));

    await waitFor(() => expect(screen.getAllByTestId("run-lesson")).toHaveLength(2));
    expect(screen.getByText("Always log the discount reason")).toBeInTheDocument();
    expect(screen.getByText("Use the Q3 price book")).toBeInTheDocument();
    expect(screen.getByTestId("run-lesson-scope-global")).toHaveTextContent("all work");
    expect(screen.getByTestId("run-lesson-scope-goal")).toHaveTextContent("this goal");
  });

  it("refreshes to the newer decision after a stale approval conflict", async () => {
    const pendingA = {
      decision: "ADVANCE", rationale: "reviewed A",
      decision_id: "dec-a", decision_generation: 1,
      decision_binding: "bind-a",
      policy_review: { rule_names: ["Finance review v1"], reason: "Finance rule matched" },
    } as any;
    const pendingB = {
      decision: "REPLAN", rationale: "newer B",
      decision_id: "dec-b", decision_generation: 2,
      decision_binding: "bind-b",
      policy_review: { rule_names: ["Finance review v2"], reason: "Updated Finance rule matched" },
    } as any;
    getGoalRun
      .mockResolvedValueOnce(run({ status: "active", pending_decision: pendingA }))
      .mockResolvedValueOnce(run({ status: "active", pending_decision: pendingB }));
    resumeGoalRun.mockRejectedValue(
      Object.assign(new Error("The pending decision changed after it was reviewed."),
                    { status: 409, code: "stale_decision_review" }));
    render(<GoalRunDetailPage />);
    await waitFor(() => screen.getByTestId("guidance-input"));
    expect(screen.getByTestId("pending-decision").textContent).toContain("reviewed A");

    expect(within(screen.getByTestId("pending-decision")).getByText("Finance review v1")).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: /^approve/i }));

    await waitFor(() => expect(resumeGoalRun).toHaveBeenCalledWith(
      "run-1", true, undefined, undefined,
      { decision_id: "dec-a", decision_generation: 1, decision_binding: "bind-a" },
    ));
    await waitFor(() => expect(screen.getByTestId("pending-decision").textContent)
      .toContain("newer B"));
    expect(within(screen.getByTestId("pending-decision")).getByText("Finance review v2")).toBeVisible();
    expect(screen.queryByText("Finance review v1")).not.toBeInTheDocument();
    expect(screen.getByText(/pending decision changed after it was reviewed/i))
      .toBeInTheDocument();
  });

  it("sends the override's lesson scope with the resume call", async () => {
    getGoalRun.mockResolvedValue(run({
      status: "active",
      pending_decision: {
        decision: "ASK_HUMAN",
        rationale: "unclear pricing",
        decision_id: "dec-1",
        decision_generation: 1,
        decision_binding: "bind-1",
      } as any,
    }));
    render(<GoalRunDetailPage />);
    await waitFor(() => screen.getByTestId("guidance-input"));

    fireEvent.change(screen.getByTestId("guidance-input"), {
      target: { value: "check the FX rate first" },
    });
    fireEvent.change(screen.getByTestId("guidance-scope"), {
      target: { value: "goal" },
    });
    fireEvent.click(screen.getByTestId("override-with-guidance"));

    await waitFor(() => expect(resumeGoalRun).toHaveBeenCalledWith(
      "run-1", false, "check the FX rate first", "goal",
      {
        decision_id: "dec-1",
        decision_generation: 1,
        decision_binding: "bind-1",
      },
    ));
  });
});

describe("GoalRun checkpoint outcome", () => {
  beforeEach(() => {
    mockUseUserRole.mockReturnValue(supervisorRole);
    resolveCheckpoint.mockReset();
    getGoalRun.mockResolvedValue(run({
      status: "waiting",
      plan: [{ id: "checkpoint-1", kind: "human_checkpoint", title: "Quote approval" }],
      cursor: "checkpoint-1",
      waiting_on: {
        event: "human_checkpoint",
        match: { hitl_id: "hitl-1" },
      },
    }));
  });

  it("does not announce success when the checkpoint is stale; it refreshes", async () => {
    resolveCheckpoint.mockRejectedValue(
      Object.assign(new Error("This checkpoint is no longer the run's current wait."),
                    { status: 409 }),
    );
    render(<GoalRunDetailPage />);

    await waitFor(() => screen.getByTestId("pending-checkpoint"));
    fireEvent.click(screen.getByRole("button", { name: /^approve/i }));

    await waitFor(() => expect(resolveCheckpoint).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(toast.success).not.toHaveBeenCalledWith(
      "Checkpoint approved — refreshing the run");
    await waitFor(() => expect(getGoalRun).toHaveBeenCalledTimes(2));
  });

  it("announces a genuine resumed outcome and refreshes", async () => {
    resolveCheckpoint.mockResolvedValue({ success: true, resumed: true });
    render(<GoalRunDetailPage />);

    await waitFor(() => screen.getByTestId("pending-checkpoint"));
    fireEvent.click(screen.getByRole("button", { name: /^approve/i }));

    await waitFor(() => expect(resolveCheckpoint).toHaveBeenCalledWith(
      "run-1", "hitl-1", true, ""));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(
      "Checkpoint approved — refreshing the run"));
    expect(toast.error).not.toHaveBeenCalled();
    await waitFor(() => expect(getGoalRun).toHaveBeenCalledTimes(2));
  });
});

describe("GoalRunDetailPage assignment projection ownership", () => {
  const assignmentRun = () => run({
    status: "paused_hitl",
    parameters: {
      task_lifecycle: {
        task_version: 2,
        task_revision: { revision: 2 },
        operations: [],
        conversation_id: "conv-1",
      },
    },
    decision_log: [{ ts: "2026-11-02T00:00:00Z", kind: "task_created" }],
    plan: [{
      id: "read-1", kind: "operation", title: "Read the approved source",
      operation_type: "retrieve", status: "pending",
    }],
    cursor: "read-1",
    pending_decision: {
      ts: "", kind: "decision", decision: "ADVANCE",
      rationale: "native projection step",
      decision_id: "dec-a", decision_generation: 1,
      decision_binding: "bind-a",
    } as any,
  });

  it("shows the assignment plan read-only and sends no native advance", async () => {
    mockUseUserRole.mockReturnValue(supervisorRole);
    getGoalRun.mockResolvedValue(assignmentRun());
    render(<GoalRunDetailPage />);

    const banner = await waitFor(() =>
      screen.getByTestId("assignment-continuation"));
    expect(banner.textContent).toContain("read-only projection");
    expect(screen.getByText("Read the approved source")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /advance/i })).toBeNull();
    expect(screen.getByRole("button", { name: /cancel/i })).toBeInTheDocument();
    expect(screen.getByTestId("assignment-pending-note").textContent)
      .toContain("assignment panel");
    expect(screen.queryByRole("button", { name: /^approve/i })).toBeNull();
    expect(screen.queryByTestId("guidance-input")).toBeNull();
  });

  it("a caller-shaped marker without the trusted creation log stays native", async () => {
    mockUseUserRole.mockReturnValue(supervisorRole);
    getGoalRun.mockResolvedValue(run({
      status: "active",
      parameters: { task_lifecycle: {} },
      plan: [{ id: "s1", kind: "canvas_work", title: "Draft the quote" }],
      cursor: "s1",
    }));
    render(<GoalRunDetailPage />);

    await waitFor(() => screen.getByTestId("goal-run-detail"));
    expect(screen.queryByTestId("assignment-continuation")).toBeNull();
    expect(screen.getByRole("button", { name: /advance/i })).toBeInTheDocument();
  });
});

describe("GoalRun native external wait conditions", () => {
  const externalWait = (
    event: string,
    matchExact: Record<string, unknown>,
    waitingOn: Record<string, unknown> = {},
  ) => run({
    status: "waiting",
    waiting_on: {
      event,
      match_exact: matchExact,
      ...waitingOn,
    },
  });

  beforeEach(() => {
    mockUseUserRole.mockReturnValue(supervisorRole);
  });

  it.each([
    {
      domain: "sales",
      event: "quote.approved",
      exact: { quote_id: "Q-00123", revision: 0, approved: false },
    },
    {
      domain: "claims",
      event: "claim.updated",
      exact: { claim_id: "CLM-00042", attempt: 0, duplicate: false },
    },
  ])("renders the saved $domain event and exact identifiers", async ({ event, exact }) => {
    getGoalRun.mockResolvedValue(externalWait(event, exact));
    render(<GoalRunDetailPage />);

    const conditions = await screen.findByTestId("waiting-conditions");
    expect(conditions.textContent).toContain(event);
    for (const [key, value] of Object.entries(exact)) {
      expect(conditions.textContent).toContain(key);
      expect(conditions.textContent).toContain(String(value));
    }
    // The waiting guidance names the same event the conditions show.
    expect(screen.getByTestId("run-guidance").textContent).toContain(event);
  });

  it("says when no exact identifiers are configured", async () => {
    getGoalRun.mockResolvedValue(externalWait("document.ready", {}));
    render(<GoalRunDetailPage />);

    const conditions = await screen.findByTestId("waiting-conditions");
    expect(conditions.textContent).toContain("document.ready");
    expect(conditions.textContent).toContain("No exact identifiers configured.");
  });

  it("keeps the wait section to known identifiers, not nested or full payloads", async () => {
    getGoalRun.mockResolvedValue(run({
      status: "waiting",
      waiting_on: {
        event: "quote.updated",
        match_exact: {
          quote_id: "Q-001",
          nested: { secret: "nested-secret" },
          tags: ["tag-secret"],
          missing: null,
        },
        match: { secret: "match-secret" },
        payload: { secret: "payload-secret" },
      },
    }));
    render(<GoalRunDetailPage />);

    const conditions = await screen.findByTestId("waiting-conditions");
    expect(conditions.textContent).toContain("quote_id = Q-001");
    expect(conditions.textContent).not.toContain("nested-secret");
    expect(conditions.textContent).not.toContain("tag-secret");
    expect(conditions.textContent).not.toContain("match-secret");
    expect(conditions.textContent).not.toContain("payload-secret");
    expect(conditions.textContent).not.toContain("[object Object]");
  });

  it("excludes assignment-owned, checkpoint and timer waits but shows external checkpoint.passed events", async () => {
    getGoalRun.mockResolvedValue(run({
      status: "waiting",
      parameters: {
        task_lifecycle: {
          task_version: 2,
          task_revision: { revision: 2 },
          operations: [],
        },
      },
      decision_log: [{ ts: "2026-11-02T00:00:00Z", kind: "task_created" }],
      waiting_on: {
        event: "quote.approved",
        match_exact: { quote_id: "Q-001" },
      },
    }));
    const assignment = render(<GoalRunDetailPage />);

    await waitFor(() =>
      expect(screen.getByTestId("assignment-continuation")).toBeInTheDocument());
    expect(screen.queryByTestId("waiting-conditions")).toBeNull();
    expect(screen.queryByTestId("external-wait")).toBeNull();
    assignment.unmount();

    getGoalRun.mockResolvedValue(externalWait("human_checkpoint", {
      hitl_id: "hitl-1",
    }));
    const checkpoint = render(<GoalRunDetailPage />);
    await waitFor(() =>
      expect(screen.getByTestId("goal-run-detail")).toBeInTheDocument());
    expect(screen.queryByTestId("external-wait")).toBeNull();
    checkpoint.unmount();

    getGoalRun.mockResolvedValue(externalWait("timer", {
      due_at: "2026-12-12T10:00:00Z",
    }));
    const timer = render(<GoalRunDetailPage />);
    await waitFor(() =>
      expect(screen.getByTestId("goal-run-detail")).toBeInTheDocument());
    expect(screen.queryByTestId("external-wait")).toBeNull();
    timer.unmount();

    // checkpoint.passed is an external event, not the reserved
    // human_checkpoint wait, so it stays visible as configured conditions.
    getGoalRun.mockResolvedValue(externalWait("checkpoint.passed", {
      checkpoint_id: "chk-1",
    }));
    render(<GoalRunDetailPage />);
    const externalCheckpoint = await screen.findByTestId("waiting-conditions");
    expect(externalCheckpoint.textContent).toContain("checkpoint.passed");
    expect(externalCheckpoint.textContent).toContain("checkpoint_id");
    expect(externalCheckpoint.textContent).toContain("chk-1");
  });

  it("shows configured conditions on an explicit wait_for plan step", async () => {
    getGoalRun.mockResolvedValue(run({
      status: "active",
      plan: [{
        id: "wait-1",
        kind: "wait_for",
        title: "Wait for payment",
        wait_spec: {
          event: "invoice.paid",
          match_exact: {
            invoice_id: "INV-0007",
            attempt: 0,
            settled: false,
          },
        },
      }] as any,
      cursor: "wait-1",
    }));
    render(<GoalRunDetailPage />);

    const conditions = await screen.findByTestId("plan-wait-conditions-wait-1");
    expect(conditions.textContent).toContain("invoice.paid");
    expect(conditions.textContent).toContain("invoice_id");
    expect(conditions.textContent).toContain("INV-0007");
    expect(conditions.textContent).toContain("attempt");
    expect(conditions.textContent).toContain("0");
    expect(conditions.textContent).toContain("settled");
    expect(conditions.textContent).toContain("false");
  });
});

describe("GoalRun rejected WAIT proposal", () => {
  beforeEach(() => {
    mockUseUserRole.mockReturnValue(supervisorRole);
  });

  it("separates the rejected proposal from the configured wait", async () => {
    getGoalRun.mockResolvedValue(run({
      status: "paused_hitl",
      pending_decision: {
        decision: "ASK_HUMAN",
        rationale: "The agent needs a matching event before it can wait",
        invalid_decision: {
          decision: "WAIT",
          reason: "missing exact identifiers",
          wait_spec: {
            event: "order.paid",
            match_exact: { order_id: "ORD-0001" },
          },
        },
        decision_id: "dec-wait",
        decision_generation: 3,
        decision_binding: "bind-wait",
      } as any,
      plan: [{
        id: "wait-1",
        kind: "wait_for",
        title: "Wait for the configured order event",
        wait_spec: {
          event: "order.paid",
          match_exact: { order_id: "ORD-0001", round: "02" },
        },
      }] as any,
      cursor: "wait-1",
    }));
    render(<GoalRunDetailPage />);

    const rejected = await screen.findByTestId("rejected-wait");
    expect(rejected.textContent).toContain("Rejected proposal");
    expect(rejected.textContent).toContain("WAIT");
    expect(rejected.textContent).toContain("not a configured condition");
    expect(rejected.textContent).toContain("Approving alone does not install");
    expect(rejected.textContent).toContain("Override with guidance");

    const proposed = screen.getByTestId("rejected-wait-proposed");
    expect(proposed.textContent).toContain("order.paid");
    expect(proposed.textContent).toContain("order_id");
    expect(proposed.textContent).toContain("ORD-0001");
    // Only the configured wait carries the round; the rejected proposal must
    // not look like it already includes the server's configured condition.
    expect(proposed.textContent).not.toContain("round");
    expect(proposed.textContent).not.toContain("02");

    const configured = screen.getByTestId("rejected-wait-configured");
    expect(configured.textContent).toContain("order.paid");
    expect(configured.textContent).toContain("order_id");
    expect(configured.textContent).toContain("ORD-0001");
    expect(configured.textContent).toContain("round");
    expect(configured.textContent).toContain("02");

    const planConditions = screen.getByTestId("plan-wait-conditions-wait-1");
    expect(planConditions.textContent).toContain("order.paid");
    expect(planConditions.textContent).toContain("ORD-0001");
    expect(planConditions.textContent).toContain("round");

    const guidance = screen.getByTestId("run-guidance");
    expect(guidance.textContent).toContain("rejected");
    expect(guidance.textContent).toContain("Override with guidance");
  });

  it("carries the current decision binding when the supervisor corrects it", async () => {
    getGoalRun.mockResolvedValue(run({
      status: "paused_hitl",
      pending_decision: {
        decision: "ASK_HUMAN",
        rationale: "Rejected wait proposal",
        invalid_decision: { decision: "WAIT" },
        decision_id: "dec-wait",
        decision_generation: 7,
        decision_binding: "bind-wait",
      } as any,
    }));
    render(<GoalRunDetailPage />);

    await waitFor(() => screen.getByTestId("guidance-input"));
    expect(screen.queryByTestId("waiting-conditions")).toBeNull();

    fireEvent.change(screen.getByTestId("guidance-input"), {
      target: { value: "wait for quote Q-00123 before approving" },
    });
    fireEvent.click(screen.getByTestId("override-with-guidance"));

    await waitFor(() => expect(resumeGoalRun).toHaveBeenCalledWith(
      "run-1", false, "wait for quote Q-00123 before approving", "global",
      {
        decision_id: "dec-wait",
        decision_generation: 7,
        decision_binding: "bind-wait",
      },
    ));
  });
});

describe("Goal utility target (GOAL-02)", () => {
  const target = {
    metric: "human_interventions" as const,
    direction: "minimize" as const,
    source: "goal_run" as const,
    description: "prefer less supervision",
  };
  const ranked = {
    goal_id: "goal-abcdef12-0000",
    target,
    ranking: [
      {
        id: "run-fast", utility: -1, rank: 1, eligible: true,
        reason: "ranked",
      },
      {
        id: "run-slow", utility: -4, rank: 2, eligible: true,
        reason: "ranked",
      },
      {
        id: "run-failed", utility: null, rank: null, eligible: false,
        reason: "not_completed",
      },
    ],
    winner: "run-fast",
    eligible_count: 2,
  };

  it("member sees the target and truthful ranking but cannot mutate it", async () => {
    mockUseUserRole.mockReturnValue({
      role: "member", level: 3, isSupervisor: false, isAdmin: false, loading: false,
    });
    getGoalUtility.mockResolvedValue(ranked);
    render(<GoalRunDetailPage />);

    await waitFor(() => screen.getByTestId("goal-utility-ranking"));
    expect(screen.getByTestId("goal-utility-target").textContent)
      .toContain("Human interventions");
    expect(screen.getByTestId("goal-utility-target").textContent)
      .toContain("lower is better");
    expect(screen.getAllByTestId("goal-utility-entry")).toHaveLength(2);
    expect(screen.getByTestId("goal-utility-winner").textContent).toBe("best");
    expect(screen.getByTestId("goal-utility-withheld").textContent)
      .toContain("not completed");
    expect(screen.queryByTestId("goal-utility-save")).toBeNull();
    expect(screen.queryByTestId("goal-utility-clear")).toBeNull();
    expect(screen.getByTestId("goal-utility-readonly")).toBeInTheDocument();
  });

  it("supervisor sets the existing target and sees the ranking after reload", async () => {
    mockUseUserRole.mockReturnValue(supervisorRole);
    let resolveUtility!: (value: unknown) => void;
    getGoalUtility
      .mockReset()
      // Hold the first utility response open so the initial pre-load
      // no-target placeholder cannot be mistaken for the settled state.
      .mockReturnValueOnce(new Promise((resolve) => {
        resolveUtility = resolve;
      }))
      .mockResolvedValueOnce(ranked);
    render(<GoalRunDetailPage />);

    await waitFor(() => expect(getGoalUtility).toHaveBeenCalledTimes(1));
    await screen.findByTestId("goal-utility-loading");
    resolveUtility({
      goal_id: "goal-abcdef12-0000",
      target: null,
      ranking: [],
      winner: null,
      eligible_count: 0,
    });
    await waitFor(() => screen.getByTestId("goal-utility-no-target"));
    expect(screen.getByTestId("goal-utility-metric")).toBeInTheDocument();
    fireEvent.change(screen.getByTestId("goal-utility-metric"), {
      target: { value: "human_interventions" },
    });
    fireEvent.change(screen.getByTestId("goal-utility-direction"), {
      target: { value: "minimize" },
    });
    fireEvent.change(screen.getByTestId("goal-utility-description"), {
      target: { value: "prefer less supervision" },
    });
    fireEvent.click(screen.getByTestId("goal-utility-save"));

    await waitFor(() => expect(setGoalUtility).toHaveBeenCalledWith(
      "goal-abcdef12-0000",
      {
        metric: "human_interventions",
        direction: "minimize",
        source: "goal_run",
        description: "prefer less supervision",
      },
    ));
    expect(await screen.findByTestId("goal-utility-ranking")).toBeInTheDocument();
    expect(screen.getByTestId("goal-utility-target").textContent)
      .toContain("prefer less supervision");
  });

  it("clears the target and removes the ranking", async () => {
    mockUseUserRole.mockReturnValue(supervisorRole);
    getGoalUtility
      .mockReset()
      .mockResolvedValueOnce(ranked)
      .mockResolvedValueOnce({
        goal_id: "goal-abcdef12-0000",
        target: null,
        ranking: [],
        winner: null,
        eligible_count: 0,
      });
    render(<GoalRunDetailPage />);

    await waitFor(() => screen.getByTestId("goal-utility-clear"));
    fireEvent.click(screen.getByTestId("goal-utility-clear"));

    await waitFor(() => expect(clearGoalUtility).toHaveBeenCalledWith(
      "goal-abcdef12-0000",
    ));
    await waitFor(() =>
      expect(screen.queryByTestId("goal-utility-ranking")).toBeNull());
    expect(screen.getByTestId("goal-utility-no-target")).toBeInTheDocument();
  });

  it("shows an unknown/no-eligible state without inventing a winner", async () => {
    mockUseUserRole.mockReturnValue(supervisorRole);
    getGoalUtility.mockResolvedValue({
      goal_id: "goal-abcdef12-0000",
      target,
      ranking: [{
        id: "run-failed", utility: null, rank: null, eligible: false,
        reason: "not_completed",
      }],
      winner: null,
      eligible_count: 0,
    });
    render(<GoalRunDetailPage />);

    await waitFor(() => screen.getByTestId("goal-utility-no-eligible"));
    expect(screen.getByTestId("goal-utility-no-eligible").textContent)
      .toContain("No eligible completed trajectory");
    expect(screen.queryByTestId("goal-utility-winner")).toBeNull();
    expect(screen.getByTestId("goal-utility-withheld").textContent)
      .toContain("not completed");
  });

  it("surfaces a load error and retries without claiming a target", async () => {
    mockUseUserRole.mockReturnValue(supervisorRole);
    getGoalUtility
      .mockReset()
      .mockRejectedValueOnce(new Error("goal utility unavailable"))
      .mockResolvedValueOnce(ranked);
    render(<GoalRunDetailPage />);

    const error = await waitFor(() => screen.getByTestId("goal-utility-error"));
    expect(error.textContent).toContain("goal utility unavailable");
    expect(screen.queryByTestId("goal-utility-target")).toBeNull();
    fireEvent.click(screen.getByTestId("goal-utility-retry"));
    expect(await screen.findByTestId("goal-utility-ranking")).toBeInTheDocument();
  });
});

/**
 * Decision-log identity (2026-12-12). The reviewer is stored for overrides
 * and approvals, and an override may record the correction scope the reviewer
 * requested. Both are audit facts: show them when present, never infer a
 * missing legacy field, and never imply a lesson was saved.
 */
describe("GoalRun detail — decision log identity", () => {
  beforeEach(() => {
    mockUseUserRole.mockReturnValue(supervisorRole);
  });

  it("shows the reviewer and requested correction scope for an override", async () => {
    const reviewer = "reviewer-a1b2c3d4-e5f6-7890-abcd-ef1234567890";
    getGoalRun.mockResolvedValue(run({
      decision_log: [{
        ts: "2026-12-01T10:00:00Z",
        kind: "override",
        decision: "ASK_HUMAN",
        reviewer,
        guidance_scope: "goal",
      }],
    }));
    render(<GoalRunDetailPage />);

    const reviewerEl = await waitFor(() => screen.getByTestId("decision-reviewer"));
    expect(reviewerEl).toHaveTextContent(reviewer);
    expect(reviewerEl).toHaveTextContent(/reviewer/i);
    expect(reviewerEl.className).toContain("break-words");

    const scope = screen.getByTestId("decision-guidance-scope");
    expect(scope).toHaveTextContent("This goal only");
    expect(scope).toHaveTextContent(/requested correction scope/i);
    expect(scope.textContent).not.toMatch(/lesson|saved/i);
  });

  it("shows the global requested correction scope for an override", async () => {
    getGoalRun.mockResolvedValue(run({
      decision_log: [{
        ts: "2026-12-01T10:00:00Z",
        kind: "override",
        reviewer: "supervisor-9",
        guidance_scope: "global",
      }],
    }));
    render(<GoalRunDetailPage />);

    const scope = await waitFor(() => screen.getByTestId("decision-guidance-scope"));
    expect(scope).toHaveTextContent("All of this agent's work");
  });

  it("shows an approval's reviewer but omits a scope it did not request", async () => {
    getGoalRun.mockResolvedValue(run({
      decision_log: [{
        ts: "2026-12-01T10:00:00Z",
        kind: "approved",
        reviewer: "supervisor-9",
      }],
    }));
    render(<GoalRunDetailPage />);

    const reviewerEl = await waitFor(() => screen.getByTestId("decision-reviewer"));
    expect(reviewerEl).toHaveTextContent("supervisor-9");
    expect(screen.queryByTestId("decision-guidance-scope")).toBeNull();
  });

  it("omits missing reviewer and scope from legacy history instead of inferring", async () => {
    getGoalRun.mockResolvedValue(run({
      decision_log: [{
        ts: "2026-01-01T00:00:00Z",
        kind: "decision",
        decision: "ADVANCE",
        rationale: "legacy row",
      }],
    }));
    render(<GoalRunDetailPage />);

    await waitFor(() => screen.getByTestId("decision-rationale"));
    expect(screen.queryByTestId("decision-reviewer")).toBeNull();
    expect(screen.queryByTestId("decision-guidance-scope")).toBeNull();
  });
});

/**
 * Native pending parameter updates (2026-12-12). A reviewer must see exactly
 * what approval would change, using the backend's one-level merge semantics —
 * never a raw dump of all run parameters.
 */
describe("GoalRun detail — proposed parameter updates", () => {
  beforeEach(() => {
    mockUseUserRole.mockReturnValue(supervisorRole);
  });

  const rowFor = (path: string) => {
    const row = screen.getAllByTestId("parameter-update-row").find(
      (candidate) => candidate.querySelector("th")?.textContent === path,
    );
    if (!row) throw new Error(`Missing parameter update row ${path}`);
    return row;
  };

  it("compares only affected fields and distinguishes missing, null, false and zero", async () => {
    getGoalRun.mockResolvedValue(run({
      status: "paused_hitl",
      parameters: {
        scalar: "before",
        untouched: "hidden parameter",
        zero: 4,
        falsy: true,
        list: ["old"],
        nested: { change: "old", keep: "hidden nested" },
      },
      pending_decision: {
        ts: "", kind: "decision", decision: "UPDATE_PARAMETERS",
        rationale: "Apply new inputs",
        parameter_updates: {
          scalar: "after",
          missing: null,
          zero: 0,
          falsy: false,
          list: ["a", "b"],
          nested: { change: "new" },
        },
      } as any,
    }));
    render(<GoalRunDetailPage />);

    const preview = await screen.findByTestId("parameter-updates");
    expect(preview.textContent).toContain("Proposed parameter changes");
    expect(preview.textContent).not.toContain("untouched");
    expect(preview.textContent).not.toContain("hidden parameter");
    expect(preview.textContent).not.toContain("hidden nested");
    expect(screen.getAllByTestId("parameter-update-row")).toHaveLength(6);

    expect(within(rowFor("scalar")).getByTestId("parameter-update-current"))
      .toHaveTextContent("before");
    expect(within(rowFor("scalar")).getByTestId("parameter-update-proposed"))
      .toHaveTextContent("after");

    expect(within(rowFor("missing")).getByTestId("parameter-update-current"))
      .toHaveTextContent("missing");
    expect(within(rowFor("missing")).getByTestId("parameter-update-proposed"))
      .toHaveTextContent("null");

    expect(within(rowFor("zero")).getByTestId("parameter-update-current"))
      .toHaveTextContent("4");
    expect(within(rowFor("zero")).getByTestId("parameter-update-proposed"))
      .toHaveTextContent("0");

    expect(within(rowFor("falsy")).getByTestId("parameter-update-current"))
      .toHaveTextContent("true");
    expect(within(rowFor("falsy")).getByTestId("parameter-update-proposed"))
      .toHaveTextContent("false");

    expect(within(rowFor("list")).getByTestId("parameter-update-current"))
      .toHaveTextContent("[\"old\"]");
    expect(within(rowFor("list")).getByTestId("parameter-update-proposed"))
      .toHaveTextContent("[\"a\",\"b\"]");
  });

  it("shows an affected nested key but leaves its siblings out", async () => {
    getGoalRun.mockResolvedValue(run({
      status: "paused_hitl",
      parameters: {
        pricing: { currency: "USD", discount: 5, note: "keep hidden" },
        unrelated: "hide too",
      },
      pending_decision: {
        ts: "", kind: "decision", decision: "UPDATE_PARAMETERS",
        rationale: "Adjust the discount",
        parameter_updates: { pricing: { discount: 10 } },
      } as any,
    }));
    render(<GoalRunDetailPage />);

    const preview = await screen.findByTestId("parameter-updates");
    expect(preview.textContent).toContain("pricing.discount");
    expect(preview.textContent).toContain("5");
    expect(preview.textContent).toContain("10");
    expect(preview.textContent).not.toContain("pricing.currency");
    expect(preview.textContent).not.toContain("USD");
    expect(preview.textContent).not.toContain("pricing.note");
    expect(preview.textContent).not.toContain("keep hidden");
    expect(preview.textContent).not.toContain("unrelated");
    expect(preview.textContent).not.toContain("hide too");
    expect(screen.getAllByTestId("parameter-update-row")).toHaveLength(1);
    expect(screen.getByTestId("parameter-update-proposed").className)
      .toContain("break-all");
  });

  it("omits updates from assignment-owned runs and nested original decisions", async () => {
    getGoalRun.mockResolvedValue(run({
      status: "paused_hitl",
      parameters: {
        task_lifecycle: {
          task_version: 2,
          task_revision: { revision: 2 },
          operations: [],
        },
      },
      decision_log: [{ ts: "2026-11-02T00:00:00Z", kind: "task_created" }],
      pending_decision: {
        ts: "", kind: "decision", decision: "ADVANCE",
        rationale: "assignment projection",
        parameter_updates: { hidden_assignment: true },
      } as any,
    }));
    const assignment = render(<GoalRunDetailPage />);
    await waitFor(() =>
      expect(screen.getByTestId("assignment-continuation")).toBeInTheDocument());
    expect(screen.queryByTestId("parameter-updates")).toBeNull();
    assignment.unmount();

    getGoalRun.mockResolvedValue(run({
      status: "paused_hitl",
      pending_decision: {
        ts: "", kind: "decision", decision: "ADVANCE",
        rationale: "legacy nested shape",
        original_decision: {
          parameter_updates: { nested_hidden: true },
        },
      } as any,
    }));
    render(<GoalRunDetailPage />);
    await waitFor(() => screen.getByTestId("pending-decision"));
    expect(screen.queryByTestId("parameter-updates")).toBeNull();
  });

  it("labels decision-log applied and proposed parameter keys separately", async () => {
    getGoalRun.mockResolvedValue(run({
      status: "active",
      decision_log: [{
        ts: "2026-12-01T10:00:00Z",
        kind: "decision",
        decision: "ADVANCE",
        parameter_diff: { applied_key: 1 },
        proposed_parameter_diff: { proposed_key: 2 },
      } as any],
    }));
    render(<GoalRunDetailPage />);

    const applied = await screen.findByTestId("decision-parameter-diff");
    expect(applied).toHaveTextContent("Applied parameters");
    expect(applied).toHaveTextContent("applied_key");
    expect(applied).not.toHaveTextContent("proposed_key");

    const proposed = screen.getByTestId("decision-proposed-parameter-diff");
    expect(proposed).toHaveTextContent("Proposed parameters");
    expect(proposed).toHaveTextContent("proposed_key");
    expect(proposed).not.toHaveTextContent("applied_key");
  });
});
