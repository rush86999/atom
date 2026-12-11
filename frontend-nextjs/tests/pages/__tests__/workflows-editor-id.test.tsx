import React from "react";
import { render, screen, fireEvent, waitFor, within, act } from "@testing-library/react";
import WorkflowEditorPage from "@/pages/workflows/editor/[id]";
import { useRouter } from "next/router";
import { useToast } from "@/components/ui/use-toast";
import WorkflowBuilder from "@/components/Automations/WorkflowBuilder";

jest.mock("next/router", () => ({
  useRouter: jest.fn(() => ({
    route: "/workflows/editor/wf-1",
    pathname: "/workflows/editor/[id]",
    query: { id: "wf-1" },
    asPath: "/workflows/editor/wf-1",
    isReady: true,
    push: jest.fn(() => Promise.resolve(true)),
    replace: jest.fn(() => Promise.resolve(true)),
    back: jest.fn(),
  })),
}));

jest.mock("@/components/ui/use-toast", () => ({
  useToast: jest.fn(() => ({ toast: jest.fn() })),
}));

jest.mock("@/components/Automations/WorkflowBuilder", () => ({
  __esModule: true,
  default: (props: any) => (
    <div data-testid="workflow-builder">
      <span data-testid="builder-workflow-id">{props.workflowId || "none"}</span>
      <span data-testid="builder-nodes">{props.initialData ? props.initialData.nodes.length : 0}</span>
      <span data-testid="builder-edges">{props.initialData ? props.initialData.edges.length : 0}</span>
      <ul data-testid="builder-node-types">
        {(props.initialData?.nodes || []).map((n: any) => (
          <li key={n.id}>
            {n.id}:{n.type}:{n.data?.label}
          </li>
        ))}
      </ul>
      <button onClick={() => props.onSave({ nodes: props.initialData?.nodes || [], edges: props.initialData?.edges || [] })}>
        save-from-builder
      </button>
      <button
        onClick={() => {
          const nodes = (props.initialData?.nodes || []).map((node: any, index: number) =>
            index === 0
              ? {
                  ...node,
                  data: {
                    ...node.data,
                    label: "Edited label",
                    description: "Edited description",
                    parameters: [
                      { name: "edited_param", type: "string", default_value: "edited" },
                    ],
                  },
                }
              : node
          );
          const [first, second] = nodes;
          const editedEdges =
            first && second
              ? [
                  ...(props.initialData?.edges || []).filter(
                    (edge: any) =>
                      !(edge.source === first.id && edge.target === second.id) &&
                      !(edge.source === second.id && edge.target === first.id)
                  ),
                  {
                    id: `e-${second.id}-${first.id}`,
                    source: second.id,
                    target: first.id,
                    type: "addStepEdge",
                  },
                ]
              : props.initialData?.edges || [];
          props.onSave({ nodes, edges: editedEdges });
        }}
      >
        save-edited-from-builder
      </button>
      <button onClick={() => props.onRun?.()}>
        run-from-builder
      </button>
    </div>
  ),
}));

const mockToast = jest.fn();

const WORKFLOW = {
  template_id: "wf-1",
  name: "Competitor Watch",
  description: "Watch competitors",
  steps: [
    {
      step_id: "s1",
      name: "Fetch Competitors",
      description: "Gather pricing",
      step_type: "agent_execution",
      parameters: [{ name: "agent_id", type: "string", default_value: "competitive_intel" }],
      depends_on: [],
    },
    {
      step_id: "s2",
      name: "Summarize",
      description: "LLM summary",
      step_type: "llm_process",
      parameters: [],
      depends_on: ["s1"],
    },
    {
      step_id: "s3",
      name: "Conditional Alert",
      description: "Price drop check",
      step_type: "condition",
      parameters: [],
      depends_on: ["s2"],
    },
  ],
};

const CONDITIONED_WORKFLOW = {
  template_id: "wf-1",
  name: "Conditioned Watch",
  description: "Watch two price thresholds",
  steps: [
    {
      step_id: "cond-a",
      name: "First Condition",
      description: "Check lower bound",
      step_type: "ai_task",
      service: "pricing",
      action: "evaluate_threshold",
      condition: "${input.price} < 100",
      retry_config: { max_attempts: 3, backoff_seconds: 30 },
      estimated_duration: 45,
      is_optional: true,
      parameters: [{ name: "threshold", type: "number", default_value: 100 }],
      depends_on: [],
    },
    {
      step_id: "cond-b",
      name: "Second Condition",
      description: "Check upper bound",
      step_type: "condition",
      service: "pricing",
      action: "evaluate_threshold",
      condition: "${input.price} > 200",
      retry_config: { max_attempts: 2, backoff_seconds: 60 },
      estimated_duration: 30,
      parameters: [],
      depends_on: ["cond-a"],
    },
  ],
};

const okResponse = (body: any) => ({ ok: true, status: 200, json: async () => body });
const errResponse = (status: number, body: any) => ({ ok: false, status, json: async () => body });

describe("WorkflowEditorPage", () => {
  const mockFetch = jest.fn();

  beforeEach(() => {
    jest.clearAllMocks();
    jest.spyOn(Storage.prototype, "getItem").mockReturnValue("test-token");
    (useToast as jest.Mock).mockReturnValue({ toast: mockToast });
    (useRouter as jest.Mock).mockReturnValue({
      route: "/workflows/editor/wf-1",
      pathname: "/workflows/editor/[id]",
      query: { id: "wf-1" },
      asPath: "/workflows/editor/wf-1",
      isReady: true,
      push: jest.fn(() => Promise.resolve(true)),
      replace: jest.fn(() => Promise.resolve(true)),
      back: jest.fn(),
    });
    global.fetch = mockFetch;
    mockFetch.mockImplementation((url: string) => {
      if (url === "/api/workflow-templates/wf-1") return Promise.resolve(okResponse(WORKFLOW));
      return Promise.resolve(okResponse({}));
    });  });

  it.each([
    ["attached", undefined, null],
    ["delivered", { status: "delivered", channel: "in_app", notification_id: "notice-1" },
      "Account owner notified in Atom."],
    ["unverified", { status: "unverified" }, "Account owner notification could not be verified."],
    ["malformed delivery", { status: "delivered", channel: "in_app", notification_id: " " },
      "Account owner notification could not be verified."],
    ["different execution", { status: "delivered", channel: "in_app", notification_id: "notice-1" }, null],
    ["refused", undefined, null],
  ] as const)(
    "reads the bookmarked invoice receipt without submitting a launch (%s)",
    async (scenario, ownerNotice, noticeText) => {
      const templateId = "htn_invoice_followup";
      const executionId = "invoice-execution";
      const runId = "saved-run";
      (useRouter as jest.Mock).mockReturnValue({
        query: { id: templateId, execution: executionId }, isReady: true,
      });
      mockFetch.mockImplementation(async (url: string) => {
        if (url === `/api/workflow-templates/${templateId}`) {
          return okResponse({ ...WORKFLOW, template_id: templateId });
        }
        if (url === `/api/workflow-templates/executions/${executionId}/status`) {
          if (scenario === "refused") return errResponse(404, {});
          return okResponse({
            success: true, workflow_id: templateId, status: "ATTACHED", run_id: runId,
            execution_id: scenario === "different execution" ? "another-execution" : executionId,
            owner_notice: ownerNotice,
          });
        }
        throw new Error(`Unexpected fetch ${url}`);
      });
      render(<WorkflowEditorPage />);
      if (scenario !== "different execution" && scenario !== "refused") {
        const link = await screen.findByRole("link", { name: "Open saved assignment history" });
        expect(link).toHaveAttribute("href", `/assignments?run=${runId}`);
        expect(screen.getByText(`Execution ${executionId}`)).toBeInTheDocument();
      } else {
        expect(await screen.findByRole("alert")).toHaveTextContent("Could not verify this invoice receipt.");
        expect(screen.queryByRole("link", { name: "Open saved assignment history" })).not.toBeInTheDocument();
      }
      if (noticeText) {
        expect(screen.getByText(noticeText)).toBeInTheDocument();
      } else {
        expect(screen.queryByText(/account owner notif/i)).not.toBeInTheDocument();
      }
      expect(mockFetch.mock.calls.some(([url]) => url.endsWith("/execute"))).toBe(false);
    }
  );

  it("shows the loading spinner while the workflow is fetched", () => {
    mockFetch.mockReturnValue(new Promise(() => {}));
    render(<WorkflowEditorPage />);
    expect(document.querySelector(".animate-spin")).not.toBeNull();
    expect(screen.queryByTestId("workflow-builder")).not.toBeInTheDocument();
  });

  it("fetches the workflow and converts steps to nodes and edges for the builder", async () => {
    render(<WorkflowEditorPage />);

    await waitFor(() => {
      expect(screen.getByTestId("workflow-builder")).toBeInTheDocument();
    });

    expect(mockFetch).toHaveBeenCalledWith(
      "/api/workflow-templates/wf-1",
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: "Bearer test-token" }),
      })
    );

    expect(screen.getByTestId("builder-workflow-id")).toHaveTextContent("wf-1");
    expect(screen.getByTestId("builder-nodes")).toHaveTextContent("3");
    expect(screen.getByTestId("builder-edges")).toHaveTextContent("2");

    // Backend step types mapped to node types
    const nodeTypes = screen.getByTestId("builder-node-types");
    expect(nodeTypes).toHaveTextContent("s1:agent:Fetch Competitors");
    expect(nodeTypes).toHaveTextContent("s2:ai_node:Summarize");
    expect(nodeTypes).toHaveTextContent("s3:condition:Conditional Alert");
  });

  it("creates a default start trigger node when the workflow has no steps", async () => {
    mockFetch.mockImplementation((url: string) =>
      Promise.resolve(
        okResponse({ template_id: "wf-1", name: "Empty Flow", description: "", steps: [] })
      )
    );

    render(<WorkflowEditorPage />);

    await waitFor(() => {
      expect(screen.getByTestId("builder-nodes")).toHaveTextContent("1");
    });
    expect(screen.getByTestId("builder-node-types")).toHaveTextContent("start:trigger:Start Trigger");
    expect(screen.getByTestId("builder-edges")).toHaveTextContent("0");
  });

  it("shows an error toast when the workflow fails to load", async () => {
    mockFetch.mockImplementation((url: string) => Promise.resolve(errResponse(404, {})));

    render(<WorkflowEditorPage />);

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Error", description: "Failed to load workflow template", variant: "error" })
      );
    });
    // Loading finishes: builder still renders (with no initial data)
    await waitFor(() => {
      expect(screen.getByTestId("workflow-builder")).toBeInTheDocument();
    });
    expect(screen.getByTestId("builder-nodes")).toHaveTextContent("0");
  });

  it("saves via the builder: PUTs mapped steps back to the backend", async () => {
    render(<WorkflowEditorPage />);
    await waitFor(() => expect(screen.getByTestId("workflow-builder")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: /save-from-builder/i }));

    await waitFor(() => {
      const saveCall = mockFetch.mock.calls.find(
        ([url, opts]) => url === "/api/workflow-templates/wf-1" && opts?.method === "PUT"
      );
      expect(saveCall).toBeTruthy();
      const body = JSON.parse(saveCall[1].body);
      expect(body.name).toBe("Competitor Watch");
      expect(body.steps).toHaveLength(3);
      // Node types mapped back to backend step types
      expect(body.steps[0].step_type).toBe("agent_execution");
      expect(body.steps[1].step_type).toBe("llm_process");
      expect(body.steps[2].step_type).toBe("condition");
      // depends_on derived from edges
      const s3 = body.steps.find((s: any) => s.step_id === "s3");
      expect(s3.depends_on).toEqual(["s2"]);
    });
    expect(mockToast).toHaveBeenCalledWith(
      expect.objectContaining({ title: "Saved", description: "Workflow template updated successfully." })
    );
  });

  it("preserves conditioned step execution metadata while saving edited dependencies", async () => {
    mockFetch.mockImplementation((url: string) => {
      if (url === "/api/workflow-templates/wf-1") {
        return Promise.resolve(okResponse(CONDITIONED_WORKFLOW));
      }
      return Promise.resolve(okResponse({}));
    });

    render(<WorkflowEditorPage />);
    await waitFor(() => {
      expect(screen.getByTestId("builder-node-types")).toHaveTextContent(
        "cond-a:action:First Condition"
      );
    });
    expect(screen.getByTestId("builder-node-types")).toHaveTextContent(
      "cond-b:condition:Second Condition"
    );
    expect(screen.getByTestId("builder-edges")).toHaveTextContent("1");

    fireEvent.click(screen.getByRole("button", { name: /save-edited-from-builder/i }));

    await waitFor(() => {
      const saveCall = mockFetch.mock.calls.find(
        ([url, opts]) => url === "/api/workflow-templates/wf-1" && opts?.method === "PUT"
      );
      expect(saveCall).toBeTruthy();
      const body = JSON.parse(saveCall[1].body);

      expect(body.steps).toHaveLength(2);
      const condA = body.steps.find((step: any) => step.step_id === "cond-a");
      const condB = body.steps.find((step: any) => step.step_id === "cond-b");

      // Editable graph values are still authoritative.
      expect(condA.name).toBe("Edited label");
      expect(condA.description).toBe("Edited description");
      expect(condA.parameters).toEqual([
        { name: "edited_param", type: "string", default_value: "edited" },
      ]);
      expect(condA.depends_on).toEqual(["cond-b"]);
      expect(condB.depends_on).toEqual([]);

      // Canonical step types and execution metadata survive the round trip as
      // their original typed values, ready for backend normalization.
      expect(condA.step_type).toBe("ai_task");
      expect(condB.step_type).toBe("condition");
      expect(condA.service).toBe("pricing");
      expect(condA.action).toBe("evaluate_threshold");
      expect(condA.condition).toEqual("${input.price} < 100");
      expect(condA.retry_config).toEqual({ max_attempts: 3, backoff_seconds: 30 });
      expect(condA.estimated_duration).toBe(45);
      expect(condA.is_optional).toBe(true);
      expect(condB.service).toBe("pricing");
      expect(condB.action).toBe("evaluate_threshold");
      expect(condB.condition).toEqual("${input.price} > 200");
      expect(condB.retry_config).toEqual({ max_attempts: 2, backoff_seconds: 60 });
      expect(condB.estimated_duration).toBe(30);
    });
  });

  it("shows an error toast when saving fails", async () => {
    mockFetch.mockImplementation((url: string, opts?: any) => {
      if (url === "/api/workflow-templates/wf-1" && opts?.method === "PUT") {
        return Promise.resolve(errResponse(500, {}));
      }
      if (url === "/api/workflow-templates/wf-1") return Promise.resolve(okResponse(WORKFLOW));
      return Promise.resolve(okResponse({}));
    });

    render(<WorkflowEditorPage />);
    await waitFor(() => expect(screen.getByTestId("workflow-builder")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: /save-from-builder/i }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Error", description: "Failed to save workflow", variant: "error" })
      );
    });
  });

  describe("first-run checklist", () => {
    const TEMPLATE_WITH_INPUTS = {
      ...WORKFLOW,
      template_id: "wf-1",
      inputs: [
        { name: "client_email_domain", label: "Client email domain", type: "string", required: false },
        { name: "overdue_days", label: "Overdue after (days)", type: "number", required: true },
      ],
    };

    it("shows required inputs and a connect CTA when not ready", async () => {
      mockFetch.mockImplementation((url: string) => {
        if (url === "/api/workflow-templates/wf-1") {
          return Promise.resolve(okResponse(TEMPLATE_WITH_INPUTS));
        }
        if (url.includes("/readiness")) {
          return Promise.resolve(
            okResponse({
              success: true,
              ready: false,
              connected: [],
              missing: ["gmail"],
              connect_urls: ["/integrations?connect=gmail"],
            }),
          );
        }
        return Promise.resolve(okResponse({}));
      });

      render(<WorkflowEditorPage />);
      const banner = await screen.findByTestId("first-run-checklist");
      expect(banner).toHaveTextContent(/Overdue after \(days\)/);
      expect(banner).not.toHaveTextContent("Client email domain");

      const cta = screen.getByRole("link", { name: /Connect gmail/i });
      expect(cta).toHaveAttribute("href", "/integrations?connect=gmail");
    });

    it("hides the checklist when ready and no required inputs", async () => {
      mockFetch.mockImplementation((url: string) => {
        if (url === "/api/workflow-templates/wf-1") {
          // WORKFLOW declares no required inputs.
          return Promise.resolve(okResponse(WORKFLOW));
        }
        if (url.includes("/readiness")) {
          return Promise.resolve(
            okResponse({ success: true, ready: true, missing: [], connect_urls: [] }),
          );
        }
        return Promise.resolve(okResponse({}));
      });

      render(<WorkflowEditorPage />);
      await waitFor(() =>
        expect(screen.getByTestId("workflow-builder")).toBeInTheDocument(),
      );
      expect(screen.queryByTestId("first-run-checklist")).not.toBeInTheDocument();
    });

  it("dismisses the checklist", async () => {
    mockFetch.mockImplementation((url: string) => {
      if (url === "/api/workflow-templates/wf-1") {
        return Promise.resolve(okResponse(TEMPLATE_WITH_INPUTS));
      }
      if (url.includes("/readiness")) {
        return Promise.resolve(
          okResponse({
            success: true,
            ready: false,
            missing: ["gmail"],
            connect_urls: ["/integrations?connect=gmail"],
          }),
        );
      }
      return Promise.resolve(okResponse({}));
    });

    render(<WorkflowEditorPage />);
    await screen.findByTestId("first-run-checklist");
    fireEvent.click(screen.getByRole("button", { name: /Dismiss/i }));
    expect(screen.queryByTestId("first-run-checklist")).not.toBeInTheDocument();
  });

  describe("run flow with parameter entry", () => {
    function mockTemplateAndReady(overrides: {
      results?: () => Promise<any>;
      status?: () => Promise<any>;
      execute?: () => Promise<any>;
    } = {}) {
      mockFetch.mockImplementation((url: string, opts?: any) => {
        if (url === "/api/workflow-templates/wf-1") {
          return Promise.resolve(okResponse(TEMPLATE_WITH_INPUTS));
        }
        if (url.includes("/readiness")) {
          return Promise.resolve(
            okResponse({ success: true, ready: true, missing: [], connect_urls: [] }),
          );
        }
        if (url === "/api/workflow-templates/wf-1/execute" && opts?.method === "POST") {
          if (overrides.execute) return overrides.execute();
          return Promise.resolve(
            okResponse({ workflow_status: "running", execution_id: "workflow_exe1" }),
          );
        }
        if (url.includes("/executions/") && url.includes("/status")) {
          if (overrides.status) return overrides.status();
          return Promise.resolve(
            okResponse({
              success: true,
              execution_id: "workflow_exe1",
              workflow_id: "workflow_exe1",
              status: "completed",
              error: null,
            }),
          );
        }
        if (url.includes("/results")) {
          if (overrides.results) return overrides.results();
          return Promise.resolve(
            okResponse({
              success: true,
              status: "completed",
              error: null,
              steps: [
                { step_id: "scan_inbox", step_type: "action", status: "completed" },
                { step_id: "approval_gate", step_type: "approval", status: "awaiting_approval", notes: "waiting for human OK" },
              ],
              outputs: { chased_count: 3 },
            }),
          );
        }
        return Promise.resolve(okResponse({}));
      });
    }

    it("opens the parameter dialog from the Run action", async () => {
      mockTemplateAndReady();
      render(<WorkflowEditorPage />);
      await screen.findByTestId("workflow-builder");

      fireEvent.click(screen.getByRole("button", { name: /run-from-builder/i }));

      const dialog = await screen.findByRole("dialog");
      expect(within(dialog).getByText(/Run "Competitor Watch"/)).toBeInTheDocument();
      expect(within(dialog).getByText("Overdue after (days)")).toBeInTheDocument();
      // Optional input renders too
      expect(within(dialog).getByText("Client email domain")).toBeInTheDocument();
    });

    it("blocks submit and lists missing required inputs", async () => {
      mockTemplateAndReady();
      render(<WorkflowEditorPage />);
      await screen.findByTestId("workflow-builder");

      fireEvent.click(screen.getByRole("button", { name: /run-from-builder/i }));
      const dialog = await screen.findByRole("dialog");
      fireEvent.click(within(dialog).getByRole("button", { name: /Run workflow/i }));

      await waitFor(() => {
        expect(mockToast).toHaveBeenCalledWith(
          expect.objectContaining({ title: "Missing required inputs" }),
        );
      });
      expect(
        mockFetch.mock.calls.filter(([u]: [string]) => u.includes("/execute")),
      ).toHaveLength(0);
    });

    it("POSTs entered parameters flat to /execute and toasts the execution id", async () => {
      mockTemplateAndReady();
      render(<WorkflowEditorPage />);
      await screen.findByTestId("workflow-builder");

      fireEvent.click(screen.getByRole("button", { name: /run-from-builder/i }));
      const dialog = await screen.findByRole("dialog");

      fireEvent.change(within(dialog).getByLabelText(/Overdue after/), {
        target: { value: "21" },
      });
      fireEvent.change(within(dialog).getByLabelText(/Client email domain/), {
        target: { value: "acmecorp.com" },
      });
      fireEvent.click(within(dialog).getByRole("button", { name: /Run workflow/i }));

      await waitFor(() => {
        expect(mockToast).toHaveBeenCalledWith(
          expect.objectContaining({
            title: "Workflow Started",
            description: expect.stringContaining("workflow_exe1"),
          }),
        );
      });
      const [, callOpts] = mockFetch.mock.calls.find(
        ([u]: [string]) => u === "/api/workflow-templates/wf-1/execute",
      )!;
      expect(callOpts.method).toBe("POST");
      expect(JSON.parse(callOpts.body)).toEqual({
        client_email_domain: "acmecorp.com",
        overdue_days: "21",
      });
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

      // Status chip polls and reflects terminal state.
      const chip = await screen.findByTestId("execution-status-chip");
      await waitFor(() => {
        expect(chip).toHaveTextContent(/completed/);
      });

      // Clicking the chip opens the step-results panel.
      fireEvent.click(within(chip).getByRole("button"));
      const panel = await screen.findByTestId("execution-results-panel");
      await waitFor(() => {
        expect(panel).toHaveTextContent("scan_inbox");
      });
      expect(panel).toHaveTextContent("awaiting_approval");
      expect(panel).toHaveTextContent("waiting for human OK");
    });

    it.each([
      [
        "structured detail.message",
        { detail: { message: "Approval gate is not configured for this workflow." } },
        "Approval gate is not configured for this workflow.",
      ],
      [
        "string detail",
        { detail: "Workflow inputs are invalid." },
        "Workflow inputs are invalid.",
      ],
      [
        "flat message",
        { message: "Execution queue is unavailable." },
        "Execution queue is unavailable.",
      ],
    ])(
      "shows the %s rejection message instead of [object Object]",
      async (_label: string, body: any, expected: string) => {
        mockTemplateAndReady({
          execute: () => Promise.resolve(errResponse(422, body)),
        });

        render(<WorkflowEditorPage />);
        await screen.findByTestId("workflow-builder");

        fireEvent.click(screen.getByRole("button", { name: /run-from-builder/i }));
        const dialog = await screen.findByRole("dialog");
        fireEvent.change(within(dialog).getByLabelText(/Overdue after/), {
          target: { value: "21" },
        });
        fireEvent.click(within(dialog).getByRole("button", { name: /Run workflow/i }));

        await waitFor(() => {
          expect(mockToast).toHaveBeenCalledWith(
            expect.objectContaining({
              title: "Error",
              description: expected,
              variant: "error",
            }),
          );
        });
        expect(mockToast).not.toHaveBeenCalledWith(
          expect.objectContaining({ description: "[object Object]" }),
        );
        expect(screen.queryByTestId("execution-status-chip")).not.toBeInTheDocument();
      },
    );

    it("toasts completion truthfully and still tracks a completed execution id", async () => {
      mockTemplateAndReady({
        execute: () => Promise.resolve(
          okResponse({ workflow_status: "completed", execution_id: "wf_exe_done" }),
        ),
      });

      render(<WorkflowEditorPage />);
      await screen.findByTestId("workflow-builder");

      fireEvent.click(screen.getByRole("button", { name: /run-from-builder/i }));
      const dialog = await screen.findByRole("dialog");
      fireEvent.change(within(dialog).getByLabelText(/Overdue after/), {
        target: { value: "21" },
      });
      fireEvent.click(within(dialog).getByRole("button", { name: /Run workflow/i }));

      await waitFor(() => {
        expect(mockToast).toHaveBeenCalledWith(
          expect.objectContaining({
            title: "Workflow Completed",
            description: "Execution wf_exe_done — status: completed",
          }),
        );
      });
      expect(mockToast).not.toHaveBeenCalledWith(
        expect.objectContaining({
          title: "Workflow started",
          description: expect.stringContaining("wf_exe_done"),
        }),
      );
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

      const chip = await screen.findByTestId("execution-status-chip");
      expect(chip).toHaveTextContent("wf_exe_done");
      await waitFor(() => expect(chip).toHaveTextContent("completed"));
      expect(
        mockFetch.mock.calls.filter(
          ([url]: [string]) => url === "/api/workflow-templates/executions/wf_exe_done/status",
        ),
      ).toHaveLength(1);
    });

    it("uses neutral copy for an unknown status with an execution id", async () => {
      mockTemplateAndReady({
        execute: () => Promise.resolve(
          okResponse({ workflow_status: "queued", execution_id: "wf_exe_unk" }),
        ),
      });

      render(<WorkflowEditorPage />);
      await screen.findByTestId("workflow-builder");

      fireEvent.click(screen.getByRole("button", { name: /run-from-builder/i }));
      const dialog = await screen.findByRole("dialog");
      fireEvent.change(within(dialog).getByLabelText(/Overdue after/), {
        target: { value: "21" },
      });
      fireEvent.click(within(dialog).getByRole("button", { name: /Run workflow/i }));

      await waitFor(() => {
        expect(mockToast).toHaveBeenCalledWith(
          expect.objectContaining({
            title: "Execution recorded",
            description: "Execution wf_exe_unk was recorded; status is not yet known.",
          }),
        );
      });
      expect(mockToast).not.toHaveBeenCalledWith(
        expect.objectContaining({
          title: "Workflow started",
          description: expect.stringContaining("wf_exe_unk"),
        }),
      );
      expect(mockToast).not.toHaveBeenCalledWith(
        expect.objectContaining({
          description: expect.stringMatching(/running|approval/i),
        }),
      );

      const chip = await screen.findByTestId("execution-status-chip");
      expect(chip).toHaveTextContent("wf_exe_unk");
    });

    it("shows a safe retry when results fail to load, then retries the same GET", async () => {
      let resultsAttempt = 0;
      mockTemplateAndReady({
        results: () => {
          resultsAttempt += 1;
          if (resultsAttempt === 1) {
            return Promise.resolve(
              errResponse(409, { detail: "results not ready: internal trace 123" }),
            );
          }
          return Promise.resolve(
            okResponse({
              success: true,
              status: "completed",
              error: null,
              steps: [{ step_id: "scan_inbox", step_type: "action", status: "completed" }],
              outputs: { chased_count: 3 },
            }),
          );
        },
      });

      render(<WorkflowEditorPage />);
      await screen.findByTestId("workflow-builder");

      fireEvent.click(screen.getByRole("button", { name: /run-from-builder/i }));
      const dialog = await screen.findByRole("dialog");
      fireEvent.change(within(dialog).getByLabelText(/Overdue after/), {
        target: { value: "21" },
      });
      fireEvent.click(within(dialog).getByRole("button", { name: /Run workflow/i }));

      const chip = await screen.findByTestId("execution-status-chip");
      fireEvent.click(within(chip).getByRole("button"));

      const panel = await screen.findByTestId("execution-results-panel");
      await waitFor(() => {
        expect(panel).toHaveTextContent("Could not load run results.");
      });
      expect(panel).not.toHaveTextContent("internal trace 123");

      fireEvent.click(within(panel).getByRole("button", { name: /retry/i }));

      await waitFor(() => {
        expect(panel).toHaveTextContent("scan_inbox");
      });
      expect(panel).not.toHaveTextContent("Could not load run results.");

      const resultCalls = mockFetch.mock.calls.filter(
        ([url]: [string]) => url === "/api/workflow-templates/executions/workflow_exe1/results",
      );
      expect(resultCalls).toHaveLength(2);
      const executeCalls = mockFetch.mock.calls.filter(
        ([url]: [string]) => url === "/api/workflow-templates/wf-1/execute",
      );
      expect(executeCalls).toHaveLength(1);
    });

    it("refreshes an open results panel with final output when a running run completes", async () => {
      jest.useFakeTimers();
      try {
        let statusAttempt = 0;
        let resultsAttempt = 0;
        mockTemplateAndReady({
          status: () => {
            statusAttempt += 1;
            return Promise.resolve(
              okResponse({
                success: true,
                execution_id: "workflow_exe1",
                workflow_id: "workflow_exe1",
                status: statusAttempt === 1 ? "running" : "completed",
                error: null,
              }),
            );
          },
          results: () => {
            resultsAttempt += 1;
            if (resultsAttempt === 1) {
              // The first GET races the run and succeeds with no history yet.
              return Promise.resolve(
                okResponse({
                  success: true,
                  status: "running",
                  error: null,
                  steps: [],
                  outputs: null,
                }),
              );
            }
            return Promise.resolve(
              okResponse({
                success: true,
                status: "completed",
                error: null,
                steps: [
                  { step_id: "scan_inbox", step_type: "action", status: "completed" },
                  { step_id: "send_digest", step_type: "action", status: "completed" },
                ],
                outputs: { chased_count: 3 },
              }),
            );
          },
        });

        render(<WorkflowEditorPage />);
        await screen.findByTestId("workflow-builder");

        fireEvent.click(screen.getByRole("button", { name: /run-from-builder/i }));
        const dialog = await screen.findByRole("dialog");
        fireEvent.change(within(dialog).getByLabelText(/Overdue after/), {
          target: { value: "21" },
        });
        fireEvent.click(within(dialog).getByRole("button", { name: /Run workflow/i }));

        // Open the panel while the status is still running, so the first
        // results GET returns an empty (but successful) payload.
        const chip = await screen.findByTestId("execution-status-chip");
        fireEvent.click(within(chip).getByRole("button"));
        const panel = await screen.findByTestId("execution-results-panel");

        await waitFor(() => {
          expect(chip).toHaveTextContent(/running/i);
          expect(panel).toHaveTextContent("No step history recorded.");
        });

        // Advance the real status poll to its terminal response.
        await act(async () => {
          jest.advanceTimersByTime(3000);
        });

        await waitFor(() => {
          expect(chip).toHaveTextContent(/completed/i);
          expect(panel).toHaveTextContent("scan_inbox");
          expect(panel).toHaveTextContent("send_digest");
          expect(panel).toHaveTextContent("chased_count");
        });
        expect(panel).not.toHaveTextContent("No step history recorded.");

        const resultCalls = mockFetch.mock.calls.filter(
          ([url]: [string]) => url === "/api/workflow-templates/executions/workflow_exe1/results",
        );
        expect(resultCalls).toHaveLength(2);
        const executeCalls = mockFetch.mock.calls.filter(
          ([url]: [string]) => url === "/api/workflow-templates/wf-1/execute",
        );
        expect(executeCalls).toHaveLength(1);
      } finally {
        jest.useRealTimers();
      }
    });
  });
});
});

describe("WorkflowEditorPage workflow history", () => {
  const mockFetch = jest.fn();
  const historyUrl = "/api/workflow-templates/wf-1/receipts?limit=20";

  beforeEach(() => {
    jest.clearAllMocks();
    jest.spyOn(Storage.prototype, "getItem").mockReturnValue("test-token");
    (useToast as jest.Mock).mockReturnValue({ toast: jest.fn() });
    (useRouter as jest.Mock).mockReturnValue({
      route: "/workflows/editor/wf-1",
      pathname: "/workflows/editor/[id]",
      query: { id: "wf-1" },
      asPath: "/workflows/editor/wf-1",
      isReady: true,
      push: jest.fn(() => Promise.resolve(true)),
      replace: jest.fn(() => Promise.resolve(true)),
      back: jest.fn(),
    });
    global.fetch = mockFetch;
    mockFetch.mockImplementation((url: string) => {
      if (url === "/api/workflow-templates/wf-1") {
        return Promise.resolve(okResponse(WORKFLOW));
      }
      if (url.includes("/readiness")) {
        return Promise.resolve(
          okResponse({ success: true, ready: true, missing: [], connect_urls: [] }),
        );
      }
      return Promise.resolve(okResponse({}));
    });
  });

  it("does not read history until the section is opened", async () => {
    mockFetch.mockImplementation((url: string) => {
      if (url === "/api/workflow-templates/wf-1") {
        return Promise.resolve(okResponse(WORKFLOW));
      }
      if (url.includes("/readiness")) {
        return Promise.resolve(
          okResponse({ success: true, ready: true, missing: [], connect_urls: [] }),
        );
      }
      if (url === historyUrl) return Promise.resolve(okResponse({ items: [] }));
      return Promise.resolve(okResponse({}));
    });

    render(<WorkflowEditorPage />);
    await screen.findByTestId("workflow-builder");

    expect(
      mockFetch.mock.calls.filter(([url]: [string]) => url.includes("/receipts")),
    ).toHaveLength(0);

    fireEvent.click(screen.getByRole("button", { name: /workflow history/i }));

    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith(
        historyUrl,
        expect.objectContaining({
          headers: expect.objectContaining({ Authorization: "Bearer test-token" }),
        }),
      );
    });
    expect(await screen.findByText("No workflow history recorded yet.")).toBeInTheDocument();
  });

  it("shows imported and later edited receipts with their receipt ids", async () => {
    mockFetch.mockImplementation((url: string) => {
      if (url === "/api/workflow-templates/wf-1") {
        return Promise.resolve(okResponse(WORKFLOW));
      }
      if (url.includes("/readiness")) {
        return Promise.resolve(
          okResponse({ success: true, ready: true, missing: [], connect_urls: [] }),
        );
      }
      if (url === historyUrl) {
        return Promise.resolve(
          okResponse({
            items: [
              {
                audit_id: "audit-edited",
                operation_id: "op-edited",
                action: "updated",
                recorded_at: "2026-01-02T10:00:00.000Z",
                target_id: "wf-1",
              },
              {
                audit_id: "audit-imported",
                operation_id: "op-imported",
                action: "imported",
                recorded_at: "2026-01-01T10:00:00.000Z",
                target_id: "wf-1",
              },
            ],
          }),
        );
      }
      return Promise.resolve(okResponse({}));
    });

    render(<WorkflowEditorPage />);
    await screen.findByTestId("workflow-builder");
    fireEvent.click(screen.getByRole("button", { name: /workflow history/i }));

    expect(await screen.findByText("Imported")).toBeInTheDocument();
    expect(screen.getByText("Updated")).toBeInTheDocument();
    expect(screen.getByText("audit-imported")).toBeInTheDocument();
    expect(screen.getByText("audit-edited")).toBeInTheDocument();
    expect(screen.getByText(/workflow at the time of that change/i)).toBeInTheDocument();
  });
});

it.each([
  { newerIntent: false, switchedAccount: false },
  { newerIntent: true, switchedAccount: false },
  { newerIntent: false, switchedAccount: true },
  { newerIntent: false, switchedAccount: false, legacy: true },
  { newerIntent: false, switchedAccount: false, storageFailure: true },
  { newerIntent: false, switchedAccount: false, malformedKey: true },
  { newerIntent: false, switchedAccount: false, incompleteReceipt: "missing-run" },
  { newerIntent: false, switchedAccount: false, incompleteReceipt: "missing-status" },
  { newerIntent: false, switchedAccount: false, settledReplay: true },
])("scopes invoice retry state after reload ($newerIntent, account switch $switchedAccount, legacy $legacy, storage failure $storageFailure, malformed key $malformedKey, incomplete receipt $incompleteReceipt, settled replay $settledReplay)", async ({ newerIntent, switchedAccount, legacy, storageFailure, malformedKey, incompleteReceipt, settledReplay }) => {
  jest.restoreAllMocks();
  sessionStorage.clear();
  const { webcrypto } = await import("node:crypto");
  const originalSubtle = Object.getOwnPropertyDescriptor(window.crypto, "subtle");
  Object.defineProperty(window.crypto, "subtle", { configurable: true, value: webcrypto.subtle });
  const templateId = "htn_invoice_followup";
  let account = "fixture-a";
  const keys: string[] = [];
  const owners: string[] = [];
  (useToast as jest.Mock).mockReturnValue({ toast: mockToast });
  (useRouter as jest.Mock).mockReturnValue({
    query: { id: templateId }, isReady: true, push: jest.fn(),
  });
  global.fetch = jest.fn(async (url, options) => {
    if (url === "/api/auth/me") {
      return okResponse({ id: account, tenant_id: "tenant-1", workspace_id: "ws-1" });
    }
    if (url === `/api/workflow-templates/${templateId}`) {
      return okResponse({
        ...WORKFLOW, template_id: templateId, name: "Invoice Follow-up",
        inputs: [{ name: "invoice_number", label: "Invoice number", required: true }],
      });
    }
    if (url === `/api/workflow-templates/${templateId}/account-owner-options`) {
      return okResponse([
        { id: "owner-original", label: "Original owner" },
        { id: "owner-other", label: "Other owner" },
      ]);
    }
    if (url === `/api/workflow-templates/${templateId}/execute`) {
      owners.push(JSON.parse(options?.body as string).account_owner_user_id);
      keys.push((options?.headers as Record<string, string>)["Idempotency-Key"]);
      if (keys.length === 1) throw new Error("Lost response");
      if (incompleteReceipt && keys.length === 2) {
        return okResponse({
          success: true, execution_id: "invoice-execution",
          ...(incompleteReceipt === "missing-run" ? { workflow_status: "attached" } : {}),
        });
      }
      if (newerIntent) {
        sessionStorage.setItem(sessionStorage.key(0)!, JSON.stringify({
          key: "2bbbcab2-3e1f-44d5-9396-e5561a2dfcda",
          owner: "owner-original",
        }));
      }
      return okResponse({
        success: true, workflow_status: "attached", execution_id: "invoice-execution",
        run_id: "original-assignment",
      });
    }
    if (url === "/api/workflow-templates/executions/invoice-execution/status") {
      return okResponse({ status: "ATTACHED", run_id: "original-assignment" });
    }
    return okResponse({});
  }) as jest.Mock;

  async function submit(owner = "owner-original", button = "Run workflow") {
    fireEvent.click(await screen.findByRole("button", { name: "run-from-builder" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/Invoice number/i), {
      target: { value: "INV-47" },
    });
    await within(dialog).findByRole("option", { name: "Original owner" });
    fireEvent.change(within(dialog).getByLabelText("Account owner"), {
      target: { value: owner },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: button }));
    return dialog;
  }

  try {
    if (legacy) {
      const digest = await webcrypto.subtle.digest("SHA-256", Buffer.from("INV-47"));
      const legacyKey = `atom.invoice-launch.pending.${Buffer.from(digest).toString("hex")}`;
      const legacyValue = JSON.stringify({ key: "legacy-request", owner: "owner-original" });
      sessionStorage.setItem(legacyKey, legacyValue);
      render(<WorkflowEditorPage />);
      await submit();
      await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({
        title: "Error", description: "An earlier invoice launch could not be matched to this account. Check its status before retrying.",
      })));
      expect(keys).toHaveLength(0);
      expect(sessionStorage.getItem(legacyKey)).toBe(legacyValue);
      return;
    }
    if (storageFailure) {
      const setItem = Storage.prototype.setItem;
      const write = jest.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key, value) {
        if (!key.startsWith("atom.invoice-launch.pending.")) setItem.call(this, key, value);
      });
      try {
        render(<WorkflowEditorPage />);
        await submit();
        await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({
          title: "Error", description: "Could not save the invoice retry key. Check browser storage and retry.",
        })));
        expect(keys).toHaveLength(0);
      } finally {
        write.mockRestore();
      }
      return;
    }
    const original = render(<WorkflowEditorPage />);
    const originalDialog = await submit();
    await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({
      title: "Error", description: "Lost response",
    })));
    expect(keys[0]).toMatch(/^[a-f0-9-]{36}$/);
    if (settledReplay) {
      fireEvent.click(within(originalDialog).getByRole("button", { name: "Start a new invoice launch" }));
      await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({
        title: "Error", description: "Confirm the current invoice launch before starting another one.",
      })));
      expect(keys).toHaveLength(1);
    }
    original.unmount();

    if (settledReplay) {
      const recovered = render(<WorkflowEditorPage />);
      await submit();
      expect(await screen.findByRole("link", { name: "Open invoice assignment" }))
        .toHaveAttribute("href", "/goal-runs/original-assignment");
      recovered.unmount();

      render(<WorkflowEditorPage />);
      await submit();
      expect(await screen.findByRole("link", { name: "Open invoice assignment" }))
        .toHaveAttribute("href", "/goal-runs/original-assignment");
      expect(keys).toEqual([keys[0], keys[0], keys[0]]);
      await submit("owner-original", "Start a new invoice launch");
      await waitFor(() => expect(keys).toHaveLength(4));
      expect(keys[3]).not.toBe(keys[0]);
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      return;
    }

    if (incompleteReceipt) {
      mockToast.mockClear();
      const storageKey = sessionStorage.key(0)!;
      const stored = sessionStorage.getItem(storageKey);
      render(<WorkflowEditorPage />);
      const dialog = await submit();
      await waitFor(() => expect(mockToast).toHaveBeenCalled());
      expect(sessionStorage.getItem(storageKey)).toBe(stored);
      expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({
        title: "Error", description: "Invoice launch could not be confirmed. Retry the same invoice.",
      }));
      fireEvent.click(within(dialog).getByRole("button", { name: "Run workflow" }));
      expect(await screen.findByRole("link", { name: "Open invoice assignment" }))
        .toHaveAttribute("href", "/goal-runs/original-assignment");
      expect(keys).toEqual([keys[0], keys[0], keys[0]]);
      expect(JSON.parse(sessionStorage.getItem(storageKey)!)).toEqual({
        key: keys[0], owner: "owner-original", settled: true,
      });
      return;
    }

    if (malformedKey) {
      mockToast.mockClear();
      const storageKey = sessionStorage.key(0)!;
      const malformed = JSON.stringify({ key: "not-a-uuid", owner: "owner-original" });
      sessionStorage.setItem(storageKey, malformed);
      render(<WorkflowEditorPage />);
      await submit();
      await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({
        title: "Error", description: "The saved invoice retry key is invalid. Check the invoice status before retrying.",
      })));
      expect(keys).toHaveLength(1);
      expect(sessionStorage.getItem(storageKey)).toBe(malformed);
      return;
    }

    if (switchedAccount) {
      account = "fixture-b";
      render(<WorkflowEditorPage />);
      await submit("owner-other");
      expect(await screen.findByRole("link", { name: "Open invoice assignment" }))
        .toHaveAttribute("href", "/goal-runs/original-assignment");
      expect(keys).toHaveLength(2);
      expect(keys[1]).not.toBe(keys[0]);
      expect(owners).toEqual(["owner-original", "owner-other"]);
      return;
    }

    render(<WorkflowEditorPage />);
    const dialog = await submit("owner-other");
    await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({
      title: "Error", description: "Retry the same invoice with its original account owner.",
    })));
    expect(keys).toHaveLength(1);
    fireEvent.change(within(dialog).getByLabelText("Account owner"), {
      target: { value: "owner-original" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Run workflow" }));
    expect(await screen.findByRole("link", { name: "Open invoice assignment" }))
      .toHaveAttribute("href", "/goal-runs/original-assignment");
    expect(keys).toEqual([keys[0], keys[0]]);
    expect(owners).toEqual(["owner-original", "owner-original"]);
    expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({
      title: "Invoice assignment ready",
    }));
    if (newerIntent) {
      expect(sessionStorage.length).toBe(1);
      expect(JSON.parse(sessionStorage.getItem(sessionStorage.key(0)!)!)).toEqual({
        key: "2bbbcab2-3e1f-44d5-9396-e5561a2dfcda",
        owner: "owner-original",
      });
    } else {
      expect(JSON.parse(sessionStorage.getItem(sessionStorage.key(0)!)!)).toEqual({
        key: keys[0], owner: "owner-original", settled: true,
      });
    }
  } finally {
    sessionStorage.clear();
    if (originalSubtle) Object.defineProperty(window.crypto, "subtle", originalSubtle);
    else Reflect.deleteProperty(window.crypto, "subtle");
  }
});
