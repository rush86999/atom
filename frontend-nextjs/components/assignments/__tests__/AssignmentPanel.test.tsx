import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import "@testing-library/jest-dom";
import userEvent from "@testing-library/user-event";

jest.mock("@/lib/assignment-api", () => ({
  __esModule: true,
  listAssignments: jest.fn(),
  assignQuestionRecipient: jest.fn(),
  listAssignmentSources: jest.fn(),
  createEmployeeAssignment: jest.fn(),
  addAssignmentSource: jest.fn(),
  advanceAssignment: jest.fn(),
  getAssignment: jest.fn(),
  resumeAssignment: jest.fn(),
  cancelAssignment: jest.fn(),
  resolveAssignmentGap: jest.fn(),
  recordAssignmentResponse: jest.fn(),
  approveAssignmentStep: jest.fn(),
  reconcileAssignmentStep: jest.fn(),
}));

import {
  addAssignmentSource,
  advanceAssignment,
  approveAssignmentStep,
  assignQuestionRecipient,
  cancelAssignment,
  createEmployeeAssignment,
  getAssignment,
  listAssignments,
  listAssignmentSources,
  reconcileAssignmentStep,
  recordAssignmentResponse,
  resolveAssignmentGap,
  resumeAssignment,
} from "@/lib/assignment-api";
import { AssignmentPanel } from "../AssignmentPanel";
import { apiClient } from "@/lib/api-client";
import { beginLaunchIntent, readLaunchIntent } from "@/lib/assignment-launch-intent";
jest.mock("@/lib/api-client", () => ({ apiClient: { get: jest.fn(), post: jest.fn() } }));
const launchScope = { actor_id: "owner-1", tenant_id: "tenant-1", workspace_id: "ws-1" };
function launchResult(request: any): any {
  return { data: { run_id: "run-1", assignment: { status: "planned" },
    launch_identity: { request_id: request.idempotency_key, ...launchScope },
    launch_operation_id: "assignment-launch:original",
    launch_verification: { status: "already_applied", effect: "committed", audit_id: "assignment-launch:original" } } };
}

const detail = {
  run_id: "run-1",
  assignment: {
    assignment_id: "asg-1",
    objective: "Prepare the controlled response",
    employee_id: "owner-1",
    workspace_id: "ws-1",
    plan_revision: 1,
    status: "waiting",
    teaching_revision: "teach-r1",
    teaching_fingerprint: "fp",
    deliverables: [
      {
        deliverable_id: "doc-1",
        kind: "document",
        description: "Prepared response",
        required: true,
        step_id: "doc",
        status: "applied",
        artifact_revision: "rev-1",
        artifact_path: "/tmp/doc.docx",
        sha256: "sha",
      },
    ],
    sources: [],
    authorized_actions: ["present"],
    budget: {},
    steps: [
      {
        step_id: "doc",
        title: "Render response",
        operation_type: "present",
        adapter: "artifact.document",
        depends_on: [],
        required: true,
        effect: "local",
        status: "applied",
        recovery_class: "terminal",
        operation_id: "op-doc",
        attempts: 0,
        result_summary: "rendered",
        artifact_revision: "rev-1",
        gap_ids: [],
        waiting: {},
        approval_request: {},
        failure: {},
      },
      {
        step_id: "send",
        title: "Send response",
        operation_type: "outbound",
        adapter: "test.route.send",
        depends_on: ["doc"],
        required: true,
        effect: "external",
        status: "awaiting_approval",
        recovery_class: "awaiting_approval",
        operation_id: "op-send",
        attempts: 0,
        result_summary: null,
        artifact_revision: "rev-1",
        gap_ids: [],
        waiting: {},
        approval_request: {
          purpose: "Send the prepared response",
          payload_sha256: "abc123def456",
          artifact_revision: "rev-1",
        },
        failure: {},
      },
    ],
    created_at: null,
    updated_at: null,
    completed_at: null,
  },
  open_gaps: [
    {
      question_id: "q-1",
      question: "What expiry applies?",
      reason: "missing expiry",
      next_retrieval: "ask the owner",
      resolver: "owner",
    },
  ],
  employee_job: {
    objective: "Prepare the controlled response",
    status: "waiting",
    business_outcome: {
      state: "unresolved",
      basis: "criteria_unknown",
      verdict: null,
    },
    steps: [
      {
        step_id: "doc",
        title: "Render response",
        status: "applied",
        readiness: null,
      },
      {
        step_id: "send",
        title: "Send response",
        status: "pending",
        readiness: {
          truth: "unknown",
          blockers: [
            { kind: "qualification", fact_id: "expiry", reason: "missing" },
          ],
        },
      },
    ],
    open_obligations: [],
  },
  operations: [],
};

beforeEach(() => {
  jest.clearAllMocks();
  sessionStorage.clear();
  localStorage.setItem("auth_token", "test-session");
  Object.defineProperty(globalThis.crypto, "randomUUID", { configurable: true, value: require("crypto").randomUUID });
  (apiClient.get as jest.Mock).mockResolvedValue({ data: { scope: launchScope } });
  (apiClient.post as jest.Mock).mockReset();
  (listAssignments as jest.Mock).mockResolvedValue([
    {
      run_id: "run-1",
      status: "waiting",
      assignment: {
        assignment_id: "asg-1",
        objective: "Prepare the controlled response",
        state: "waiting",
        plan_revision: 1,
        current_action: "Send response",
      },
    },
  ]);
  (getAssignment as jest.Mock).mockResolvedValue(detail);
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "supplier-invoices",
    sheet: "Invoices",
    kind: "workbook",
    source: "onedrive",
    external_id: "invoice-drive-1",
    source_version: "v1",
  }]);
  (approveAssignmentStep as jest.Mock).mockResolvedValue({ status: "approved" });
  (resolveAssignmentGap as jest.Mock).mockResolvedValue(detail);
  (resumeAssignment as jest.Mock).mockResolvedValue(detail);
  (cancelAssignment as jest.Mock).mockResolvedValue(detail);
  (reconcileAssignmentStep as jest.Mock).mockResolvedValue(detail);
});

test("shows objective, completed work, gaps, waiting party and approval payload", async () => {
  render(<AssignmentPanel />);
  const detailNode = await screen.findByTestId("assignment-detail");
  expect(within(detailNode).getByText(
    "Prepare the controlled response")).toBeInTheDocument();
  expect(within(detailNode).getByText("Render response")).toBeInTheDocument();
  expect(within(detailNode).getByText("Prepared response")).toBeInTheDocument();
  expect(within(detailNode).getByText("What expiry applies?")).toBeInTheDocument();
  expect(within(detailNode).getByText(/Approval required/)).toBeInTheDocument();
  expect(within(detailNode).getByText(/Send the prepared response/)).toBeInTheDocument();
  expect(within(detailNode).getByTestId("assignment-employee-job").textContent)
    .toContain("unresolved");
  expect(within(detailNode).getByTestId("assignment-readiness-reasons").textContent)
    .toContain("expiry");
  expect(resumeAssignment).not.toHaveBeenCalled();
});

test("shows a business-safe configuration notice without model branding", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    employee_job: {
      ...detail.employee_job,
      routing_notice: {
        state: "configuration_required",
        code: "no_suitable_configured_model",
        message:
          "No configured model currently meets this work's requirements. "
          + "The employee's job, completed work and questions are preserved.",
        next_action:
          "Add or enable an eligible model in settings, then resume the same job.",
      },
    },
  });
  render(<AssignmentPanel />);
  const notice = await screen.findByTestId("assignment-routing-notice");
  expect(notice.textContent).toContain("No configured model");
  expect(notice.textContent).toContain("resume the same job");
  expect(notice.textContent).not.toContain("ollama");
  expect(notice.textContent).not.toContain("llama");
});

test("shows the unresolved business result after the question is answered", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    employee_job: {
      ...detail.employee_job,
      business_requirements: [{
        requirement_id: "result-invoice_reconciliation-abc",
        operation: "invoice_reconciliation",
        label: "invoice reconciliation",
        subject: "PO-8841",
        fact: "receiving",
        status: "unresolved",
        next_action: "Complete the invoice reconciliation.",
      }],
    },
  });
  render(<AssignmentPanel />);
  const requirement = await screen.findByTestId(
    "assignment-result-requirement");
  expect(requirement.textContent).toContain("invoice reconciliation");
  expect(requirement.textContent).toContain(
    "Complete the invoice reconciliation");
});

test("approve sends the concrete step identity", async () => {
  render(<AssignmentPanel />);
  const approve = await screen.findByRole("button", {
    name: /Approve this payload/i,
  });
  fireEvent.click(approve);
  await waitFor(() =>
    expect(approveAssignmentStep).toHaveBeenCalledWith("run-1", "send")
  );
  expect(resumeAssignment).not.toHaveBeenCalled();
});

test("resolving a gap posts the answer and resumes through the backend", async () => {
  render(<AssignmentPanel />);
  const input = await screen.findByLabelText("Gap answer");
  fireEvent.change(input, { target: { value: "2027-01-01" } });
  fireEvent.click(screen.getByRole("button", {
    name: /Resolve gap: What expiry applies/i,
  }));
  await waitFor(() =>
    expect(resolveAssignmentGap).toHaveBeenCalledWith(
      "run-1",
      "q-1",
      "2027-01-01"
    )
  );
});

test("uncertain effect reconciliation sends evidence and verdict", async () => {
  const uncertain = JSON.parse(JSON.stringify(detail));
  uncertain.assignment.steps[1].status = "uncertain";
  uncertain.assignment.steps[1].failure = {
    message: "The provider may have accepted the effect.",
  };
  (getAssignment as jest.Mock).mockResolvedValue(uncertain);

  render(<AssignmentPanel />);
  const evidence = await screen.findByTestId("assignment-reconcile-evidence");
  fireEvent.change(evidence, {
    target: { value: "provider receipt row 42" },
  });
  fireEvent.click(screen.getByRole("button", { name: /Mark applied/i }));
  await waitFor(() =>
    expect(reconcileAssignmentStep).toHaveBeenCalledWith(
      "run-1",
      "send",
      "applied",
      "provider receipt row 42",
      undefined,
      undefined
    )
  );
});

test("provider-verifiable uncertain invoice offers only Outlook verification", async () => {
  const uncertain = JSON.parse(JSON.stringify(detail));
  uncertain.assignment.steps[1].status = "uncertain";
  uncertain.assignment.steps[1].adapter = "invoice.send_reminder_outlook";
  uncertain.assignment.steps[1].operation_id = "op-send";
  uncertain.operations = [{
    operation_id: "op-send",
    step_id: "send",
    type: "outbound",
    status: "uncertain",
    outlook_verification_available: true,
  }];
  (getAssignment as jest.Mock).mockResolvedValue(uncertain);
  (reconcileAssignmentStep as jest.Mock).mockResolvedValue({
    status: "reconciled",
    verdict: "applied",
  });

  render(<AssignmentPanel />);
  const verify = await screen.findByRole("button", {
    name: /Verify in Outlook/i,
  });
  expect(screen.queryByTestId("assignment-reconcile-evidence"))
    .not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Mark applied/i }))
    .not.toBeInTheDocument();
  fireEvent.click(verify);
  await waitFor(() =>
    expect(reconcileAssignmentStep).toHaveBeenCalledWith(
      "run-1",
      "send",
      "verify_outlook",
      ""
    )
  );
  expect((await screen.findByTestId("assignment-notice")).textContent)
    .toContain("applied");
});

test("uncertain non-provider step keeps manual reconciliation", async () => {
  const uncertain = JSON.parse(JSON.stringify(detail));
  uncertain.assignment.steps[1].status = "uncertain";
  uncertain.assignment.steps[1].operation_id = "op-send";
  uncertain.operations = [{
    operation_id: "op-send",
    step_id: "send",
    type: "outbound",
    status: "uncertain",
    outlook_verification_available: false,
  }];
  (getAssignment as jest.Mock).mockResolvedValue(uncertain);

  render(<AssignmentPanel />);
  expect(await screen.findByTestId("assignment-reconcile-evidence"))
    .toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Verify in Outlook/i }))
    .not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Mark applied/i }))
    .toBeInTheDocument();
});


test("employee-decides starts objective-only work without a supplied DAG", async () => {
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request); result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");

  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Prepare a delivery answer for the customer" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-discover-checkbox"));
  fireEvent.change(screen.getByTestId("assignment-scope-input"), {
    target: { value: "commercial notes" },
  });
  fireEvent.click(screen.getByTestId("assignment-start-button"));

  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/from-objective",
    expect.objectContaining({
      objective: "Prepare a delivery answer for the customer",
      source_scope: { query: "commercial notes" },
      authorized_actions: ["retrieve", "calculate"],
      requested_output: "document",
      use_model: true,
    }), { timeout: 300000, retry: false }
  ));
});


test("answers an open prerequisite with the selected authorized source", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    employee_job: {
      ...detail.employee_job,
      open_obligations: [{
        question_id: "q-invoice",
        question: "Which authorized source contains the invoice for PO-8?",
        kind: "missing_evidence",
      }],
    },
  });
  (addAssignmentSource as jest.Mock).mockResolvedValue({
    status: "applied", resolved_question_ids: ["q-invoice"],
  });
  render(<AssignmentPanel />);
  const button = await screen.findByTestId("assignment-use-source");
  fireEvent.click(button);
  await waitFor(() =>
    expect(addAssignmentSource).toHaveBeenCalledWith(
      "run-1",
      expect.objectContaining({
        dataset_name: "supplier-invoices",
        sheet: "Invoices",
        source_version: "v1",
      }),
      expect.stringContaining("open question"),
    )
  );
  // The source route owns the same-task continuation; a second client
  // advance would duplicate that consumer call.
  expect(advanceAssignment).not.toHaveBeenCalled();
});


test.each([false, true])("explains a durable wait with mailbox bound=%s", async (bound) => {
  const waitingDetail = {
    ...detail,
    task_version: 9,
    can_assign_question_recipient: true,
    assignment: {
      ...detail.assignment,
      status: "waiting",
      steps: [
        {
          step_id: "await",
          title: "Wait for received_quantity for PO-7",
          operation_type: "retrieve",
          adapter: "assignment.wait",
          depends_on: [],
          required: true,
          effect: "read_only",
          status: "waiting",
          recovery_class: "waiting",
          operation_id: "op-wait",
          attempts: 0,
          result_summary: null,
          artifact_revision: null,
          gap_ids: [],
          verified_reply_source_bound: bound,
          waiting: {
            typed_binding: true,
            correlation_id: "await-abc",
            party: "warehouse receiving",
            fact: "received_quantity",
            subject: "PO-7",
            detail: "received_quantity for PO-7",
            blocks: "invoice reconciliation",
            expected_answer_type: "quantity",
          },
          approval_request: {},
          failure: {},
        },
      ],
    },
    employee_job: {
      ...detail.employee_job,
      waiting: [{
        step_id: "await",
        fact: "received_quantity",
        subject: "PO-7",
        party: "warehouse receiving",
        detail: "received_quantity for PO-7",
        blocks: "invoice reconciliation",
        expected_answer_type: "quantity",
        correlation_id: "await-abc",
      }],
      ready_work: [{
        operation: "quote_calculation",
        label: "quote calculation",
      }],
    },
  };
  (getAssignment as jest.Mock).mockResolvedValue(waitingDetail);
  (recordAssignmentResponse as jest.Mock).mockResolvedValue({
    status: "resumed",
  });
  render(<AssignmentPanel />);
  await waitFor(() =>
    expect(screen.getByTestId("assignment-detail")).toBeInTheDocument());
  const panel = screen.getByTestId("assignment-detail");
  expect(panel.textContent).toContain(
    "Waiting for received_quantity for PO-7");
  expect(panel.textContent).toContain(
    "This blocks invoice reconciliation.");
  expect(panel.textContent).toContain(
    "Work that can continue: quote calculation.");
  if (bound) {
    expect(within(panel).getByText("Waiting for a reply from the verified mailbox.")).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Recover reply marker" })).toBeInTheDocument();
    expect(within(panel).queryByLabelText("Correlated response")).not.toBeInTheDocument();
    return;
  }
  expect(within(panel).getByRole("button", { name: "Wait for a mailbox reply" })).toBeInTheDocument();
  fireEvent.change(
    within(panel).getByLabelText("Correlated response"),
    { target: { value: "received 2 units" } });
  fireEvent.change(
    within(panel).getByTestId("assignment-resolution-value"),
    { target: { value: "2" } });
  fireEvent.click(within(panel).getByText("Deliver"));
  await waitFor(() => expect(recordAssignmentResponse)
    .toHaveBeenCalledWith(
      "run-1", "await-abc", "received 2 units", "", "2",
      "warehouse receiving"));
});


test("lost guided response survives remount and Check original never posts another launch", async () => {
  (apiClient.post as jest.Mock).mockRejectedValueOnce(new Error("response lost"));
  const view = render(<AssignmentPanel />);
  fireEvent.change(screen.getByTestId("assignment-objective-input"), { target: { value: "Original guided report" } });
  await waitFor(() => expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await screen.findByText("response lost");
  const retained = readLaunchIntent(launchScope)!;
  expect(retained.request.objective).toBe("Original guided report");
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  view.unmount();
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  const check = await screen.findByText("Check original submission");
  fireEvent.click(check);
  await screen.findByText("The original task was found. No replacement was started.");
  expect(apiClient.post).toHaveBeenCalledTimes(2);
  expect((apiClient.post as jest.Mock).mock.calls[1][0]).toBe("/api/assignments/reconcile-launch");
  expect((apiClient.post as jest.Mock).mock.calls[1][1]).toEqual((apiClient.post as jest.Mock).mock.calls[0][1]);
  expect(readLaunchIntent(launchScope)).toBeNull();
});

test("uncertain discard keeps the original and blocks a replacement", async () => {
  const intent = beginLaunchIntent(launchScope, { objective: "Keep this task", sources: [], deliverables: [] });
  (apiClient.post as jest.Mock).mockRejectedValue(new Error("cancellation unknown"));
  const user = userEvent.setup();
  render(<AssignmentPanel />);
  const discard = await screen.findByRole("button", { name: "Discard pending submission" });
  await waitFor(() => expect(discard).toBeEnabled());
  await user.click(discard);
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/cancel-launch",
    expect.objectContaining({ idempotency_key: intent.requestId, original_scope: launchScope }),
    { timeout: 60000, retry: false },
  ));
  await screen.findByText("cancellation unknown");
  expect(readLaunchIntent(launchScope)).toEqual(intent);
  expect((apiClient.post as jest.Mock).mock.calls[0][0]).toBe("/api/assignments/cancel-launch");
  expect(screen.getByText("Check original submission")).toBeInTheDocument();
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
});


test("first task arrival preserves an in-progress original recovery click", async () => {
  const intent = beginLaunchIntent(launchScope, { objective: "Keep original during list arrival", sources: [], deliverables: [] });
  let resolveList!: (rows: any[]) => void;
  (listAssignments as jest.Mock).mockReturnValueOnce(new Promise((resolve) => { resolveList = resolve; }));
  (apiClient.post as jest.Mock).mockRejectedValue(new Error("cancellation unknown"));
  const user = userEvent.setup();
  render(<AssignmentPanel />);
  const discard = await screen.findByRole("button", { name: "Discard pending submission" });
  await user.pointer({ target: discard, keys: "[MouseLeft>]" });
  await act(async () => {
    resolveList([{ run_id: "run-1", status: "waiting", assignment: detail.assignment }]);
  });
  expect(screen.getByRole("button", { name: "Discard pending submission" })).toBe(discard);
  await user.pointer({ target: discard, keys: "[/MouseLeft]" });
  await screen.findByText("cancellation unknown");
  expect(apiClient.post).toHaveBeenCalledTimes(1);
  expect((apiClient.post as jest.Mock).mock.calls[0][0]).toBe("/api/assignments/cancel-launch");
  expect(readLaunchIntent(launchScope)).toEqual(intent);
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
});


test("lost employee response survives remount without switching to guided transport", async () => {
  (apiClient.post as jest.Mock).mockRejectedValueOnce(new Error("employee response lost"));
  const view = render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Original employee work" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-discover-checkbox"));
  fireEvent.change(screen.getByTestId("assignment-scope-input"), {
    target: { value: "authorized notes" },
  });
  await waitFor(() => expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await screen.findByText("employee response lost");
  const retained = readLaunchIntent(launchScope)!;
  expect(retained.kind).toBe("employee_objective");
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  view.unmount();
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request); result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  fireEvent.click(await screen.findByText("Check original submission"));
  await screen.findByText("The original task was found. No replacement was started.");
  expect(apiClient.post).toHaveBeenCalledTimes(2);
  expect((apiClient.post as jest.Mock).mock.calls[1][0]).toBe("/api/assignments/from-objective/reconcile-launch");
  expect((apiClient.post as jest.Mock).mock.calls[1][1]).toEqual((apiClient.post as jest.Mock).mock.calls[0][1]);
  expect(readLaunchIntent(launchScope)).toBeNull();
});


test("employee can retain an initial source question without inventing a source", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  const user = userEvent.setup();
  render(<AssignmentPanel />);
  await user.type(screen.getByTestId("assignment-objective-input"), "Prepare the requested result when source access arrives");
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  await waitFor(() => expect(screen.getByTestId("assignment-empty-source-notice")).toHaveTextContent(/first/));
  await user.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  await screen.findByText(/You can save the task now/);
  expect(screen.getByTestId("assignment-empty-source-notice")).toHaveTextContent(/When available/);
  expect(screen.getByTestId("assignment-empty-source-notice")).not.toHaveTextContent(/first/);
  await waitFor(() => expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  await user.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(1));
  const [path, body, options] = (apiClient.post as jest.Mock).mock.calls[0];
  expect(path).toBe("/api/assignments/from-objective");
  expect(body.sources).toEqual([]);
  expect(body.source_scope).toBeUndefined();
  expect(body.idempotency_key).toMatch(/^assignment:/);
  expect(options.retry).toBe(false);
  await waitFor(() => expect(readLaunchIntent(launchScope)).toBeNull());
});


test("an inbox link opens and focuses the exact question", async () => {
  (listAssignments as jest.Mock).mockResolvedValue([
    {
      run_id: "different-run",
      status: "waiting",
      assignment: { ...detail.assignment, objective: "Another assignment" },
    },
  ]);
  render(<AssignmentPanel linkedRunId="run-1" linkedQuestionId="q-1" />);
  await waitFor(() => expect(getAssignment).toHaveBeenCalledWith("run-1"));
  expect(getAssignment).not.toHaveBeenCalledWith("different-run");
  const question = await screen.findByText("What expiry applies?");
  await waitFor(() => expect(question.parentElement).toHaveFocus());
});

test("the task owner routes an open question by workspace account email", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    task_version: 4,
    can_assign_question_recipient: true,
  });
  (assignQuestionRecipient as jest.Mock).mockResolvedValue({ status: "assigned" });
  render(<AssignmentPanel linkedRunId="run-1" linkedQuestionId="q-1" />);
  const email = await screen.findByRole("textbox", { name: "Workspace member email" });
  fireEvent.change(email, { target: { value: "member@example.com" } });
  fireEvent.click(screen.getByRole("button", { name: "Ask in app" }));
  await waitFor(() => expect(assignQuestionRecipient).toHaveBeenCalledWith(
    "run-1", "q-1", "member@example.com", 4,
  ));
  expect(await screen.findByText("Question routed to the member’s inbox.")).toBeInTheDocument();
});

test("review evidence shows full current identifiers without sensitive extras", async () => {
  const evidenceDetail = JSON.parse(JSON.stringify(detail));
  evidenceDetail.run_id = "run-evidence";
  evidenceDetail.assignment.teaching_revision = "teach-revision-2026-07-14";
  evidenceDetail.assignment.teaching_fingerprint =
    "fingerprint-0123456789abcdef0123456789abcdef";
  evidenceDetail.assignment.effective_lesson_ids = [
    { id: "lesson-alpha", revision: 3 },
    { id: "lesson-beta", revision: 12 },
  ];
  evidenceDetail.assignment.sources = [
    {
      kind: "workbook",
      binding: {
        original_file_name: "supplier-prices.xlsx",
        dataset_name: "supplier-prices",
        sheet: "Prices",
        source_version: "source-version-2026-07-14-full",
        row_count: 412,
      },
      ignored_path: "/tmp/secret-source.xlsx",
    },
    {
      kind: "table",
      original_file_name: "direct.csv",
      dataset_name: "direct-data",
      sheet: "Rows",
      source_version: "direct-version-full-value",
      row_count: 7,
    },
  ];
  evidenceDetail.assignment.deliverables = [
    {
      deliverable_id: "artifact-1234567890",
      kind: "document",
      description: "Main output",
      required: true,
      step_id: "doc",
      status: "applied",
      artifact_revision: "artifact-revision-full-2026-07-14",
      artifact_path: "/tmp/secret-artifact.docx",
      sha256:
        "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
    },
    {
      deliverable_id: "email-secret-1",
      kind: "email_draft",
      description: "Private email body",
      required: false,
      step_id: null,
      status: "applied",
      artifact_revision: "email-revision",
      artifact_path: null,
      sha256: "email-sha",
      recipient: "secret@example.com",
    },
  ];
  (getAssignment as jest.Mock).mockResolvedValue(evidenceDetail);

  render(<AssignmentPanel linkedRunId="run-evidence" />);
  const review = await screen.findByTestId("assignment-review-evidence");
  const content = within(review);

  expect(review).not.toHaveAttribute("open");
  expect(content.getByText("run-evidence")).toBeInTheDocument();
  expect(content.getByText("teach-revision-2026-07-14")).toBeInTheDocument();
  expect(content.getByText(
    "fingerprint-0123456789abcdef0123456789abcdef")).toBeInTheDocument();
  expect(content.getByText(/lesson-alpha/)).toHaveTextContent("revision 3");
  expect(content.getByText(/lesson-beta/)).toHaveTextContent("revision 12");
  expect(content.getByText("supplier-prices.xlsx")).toBeInTheDocument();
  expect(content.getByText("supplier-prices")).toBeInTheDocument();
  expect(content.getByText("source-version-2026-07-14-full"))
    .toBeInTheDocument();
  expect(content.getByText("direct-version-full-value"))
    .toBeInTheDocument();
  expect(content.getByText("artifact-1234567890")).toBeInTheDocument();
  expect(content.getByText("artifact-revision-full-2026-07-14"))
    .toBeInTheDocument();
  expect(content.getByText(
    "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789"))
    .toBeInTheDocument();

  expect(content.queryByText("email-secret-1")).not.toBeInTheDocument();
  expect(content.queryByText("Private email body")).not.toBeInTheDocument();
  expect(content.queryByText("secret@example.com")).not.toBeInTheDocument();
  expect(content.queryByText(/\/tmp\/secret/)).not.toBeInTheDocument();
  expect(content.queryByText("ignored_path")).not.toBeInTheDocument();
  expect(content.queryByText("artifact_path")).not.toBeInTheDocument();
});

test("review evidence starts collapsed and resets when the run changes", async () => {
  const first = JSON.parse(JSON.stringify(detail));
  first.run_id = "run-a";
  first.assignment.teaching_revision = "revision-a";
  (getAssignment as jest.Mock).mockResolvedValue(first);

  const view = render(<AssignmentPanel linkedRunId="run-a" />);
  const firstReview = await screen.findByTestId(
    "assignment-review-evidence") as HTMLDetailsElement;
  expect(firstReview.open).toBe(false);
  firstReview.open = true;
  expect(firstReview.open).toBe(true);

  const second = JSON.parse(JSON.stringify(detail));
  second.run_id = "run-b";
  second.assignment.teaching_revision = "revision-b";
  (getAssignment as jest.Mock).mockResolvedValue(second);
  view.rerender(<AssignmentPanel linkedRunId="run-b" />);

  await waitFor(() => expect(
    screen.getByTestId("assignment-review-evidence").textContent,
  ).toContain("revision-b"));
  const secondReview = screen.getByTestId(
    "assignment-review-evidence") as HTMLDetailsElement;
  expect(secondReview).not.toBe(firstReview);
  expect(secondReview.open).toBe(false);
});

test("review evidence skips malformed values and states what is missing", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    run_id: "run-malformed",
    assignment: {
      ...detail.assignment,
      teaching_revision: null,
      teaching_fingerprint: { raw: "not text" },
      effective_lesson_ids: [
        null,
        {},
        { id: "", revision: 1 },
        { id: 7, revision: 1 },
        { id: "string-revision", revision: "2" },
        { id: "negative-revision", revision: -1 },
      ],
      sources: [
        null,
        {},
        {
          kind: 7,
          binding: {
            original_file_name: "  ",
            dataset_name: null,
            sheet: 0,
            source_version: {},
            row_count: "not numeric",
          },
        },
      ],
      deliverables: [
        {
          deliverable_id: "keep-doc",
          kind: "document",
          artifact_revision: undefined,
          sha256: 42,
        },
        {
          deliverable_id: "",
          kind: "document",
          artifact_revision: "rev",
          sha256: "sha",
        },
        {
          deliverable_id: "email-1",
          kind: "email_draft",
          artifact_revision: "email-rev",
          sha256: "email-sha",
        },
      ],
    },
  });

  render(<AssignmentPanel linkedRunId="run-malformed" />);
  const review = await screen.findByTestId("assignment-review-evidence");
  const content = within(review);

  expect(content.getByText("No effective lessons recorded."))
    .toBeInTheDocument();
  expect(content.getByText("No sources recorded.")).toBeInTheDocument();
  expect(content.getByText("keep-doc")).toBeInTheDocument();
  expect(content.getAllByText("Not recorded").length)
    .toBeGreaterThanOrEqual(2);
  expect(content.queryByText("[object Object]")).not.toBeInTheDocument();
  expect(content.queryByText("string-revision")).not.toBeInTheDocument();
  expect(content.queryByText("negative-revision")).not.toBeInTheDocument();
  expect(content.queryByText("email-1")).not.toBeInTheDocument();
});

test.each([true, false])("email draft download respects owner access (%s)", async (owner) => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    can_download_email_drafts: owner,
    assignment: {
      ...detail.assignment,
      deliverables: [{
        ...detail.assignment.deliverables[0],
        deliverable_id: "email-1",
        kind: "email_draft",
        description: "Reviewer note",
        artifact_path: null,
      }],
    },
  });
  render(<AssignmentPanel linkedRunId="run-1" />);
  const artifacts = await screen.findByTestId("assignment-deliverables");
  expect(within(artifacts).getByText("Reviewer note")).toBeVisible();
  if (owner) {
    expect(within(artifacts).getByRole("button", { name: "Download draft" })).toBeVisible();
  } else {
    expect(within(artifacts).queryByRole("button", { name: "Download draft" })).not.toBeInTheDocument();
  }
});


test("completed assignment hides unfinished-work controls but keeps the result, downloads, and corrections", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    assignment: {
      ...detail.assignment,
      status: "completed",
      mappings: [{
        concept: "amount",
        column: "Amount",
        sheet: "Invoices",
        source: "supplier-invoices",
        source_version: "v1",
        required_unit: "USD",
        source_unit: "USD",
        unit_authority: "source_evidence",
        revision: 1,
        teaching_revision: "teach-r1",
        correctable: true,
        available_columns: ["Amount", "Total"],
        numeric_columns: ["Amount", "Total"],
      }],
      steps: detail.assignment.steps.map((step) => step.step_id === "doc"
        ? { ...step, result_value: "42", result_unit: "USD", result_measure: "total" }
        : step),
    },
  });
  render(<AssignmentPanel />);
  const panel = await screen.findByTestId("assignment-detail");

  expect(within(panel).queryByRole("button", { name: "Resume" })).not.toBeInTheDocument();
  expect(within(panel).queryByRole("button", { name: "Reassess teaching" })).not.toBeInTheDocument();
  expect(within(panel).queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();
  expect(within(panel).getByText(/Result: 42 USD/)).toBeInTheDocument();
  expect(within(panel).getByTestId("assignment-download-doc-1")).toBeInTheDocument();
  expect(within(panel).getByTestId("mapping-correct-amount")).toBeInTheDocument();
});

test("waiting assignment still offers cancellation", async () => {
  render(<AssignmentPanel />);
  const panel = await screen.findByTestId("assignment-detail");
  const cancel = within(panel).getByRole("button", { name: "Cancel" });
  expect(cancel).toBeEnabled();

  fireEvent.click(cancel);
  await waitFor(() => expect(cancelAssignment).toHaveBeenCalledWith(
    "run-1", "cancelled from panel",
  ));
});
