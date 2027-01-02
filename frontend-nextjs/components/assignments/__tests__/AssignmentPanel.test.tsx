import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import "@testing-library/jest-dom";
import userEvent from "@testing-library/user-event";

jest.mock("@/lib/assignment-api", () => ({
  __esModule: true,
  listAssignments: jest.fn(),
  listAssignmentAgents: jest.fn(),
  assignQuestionRecipient: jest.fn(),
  listAssignmentSources: jest.fn(),
  createEmployeeAssignment: jest.fn(),
  addAssignmentSource: jest.fn(),
  advanceAssignment: jest.fn(),
  downloadAssignmentDeliverable: jest.fn(),
  getAssignment: jest.fn(),
  resumeAssignment: jest.fn(),
  recheckAssignmentRead: jest.fn(),
  recordAssignmentDisposition: jest.fn(),
  cancelAssignment: jest.fn(),
  resolveAssignmentGap: jest.fn(),
  recordAssignmentResponse: jest.fn(),
  approveAssignmentStep: jest.fn(),
  approveFormulaGuidance: jest.fn(),
  selectFormulaCandidate: jest.fn(),
  submitQuestionResearch: jest.fn(),
  reconcileAssignmentStep: jest.fn(),
  reassessAssignment: jest.fn(),
  uploadAssignmentSource: jest.fn(),
}));

import {
  addAssignmentSource,
  advanceAssignment,
  approveAssignmentStep,
  approveFormulaGuidance,
  assignQuestionRecipient,
  cancelAssignment,
  createEmployeeAssignment,
  downloadAssignmentDeliverable,
  getAssignment,
  listAssignments,
  listAssignmentAgents,
  listAssignmentSources,
  reconcileAssignmentStep,
  reassessAssignment,
  recordAssignmentDisposition,
  recordAssignmentResponse,
  resolveAssignmentGap,
  resumeAssignment,
  selectFormulaCandidate,
  submitQuestionResearch,
  uploadAssignmentSource,
  recheckAssignmentRead,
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
const sourceOptionKey = (
  datasetName: string | undefined,
  sheet: string | undefined,
  source: string,
  externalId: string,
) => JSON.stringify([datasetName || "", sheet || "", source, externalId]);
function connectedReadPlanningError(
  shape: "direct" | "technical" | "detail" | "technical-detail",
  status = 422,
  code = "connected_read_planning_unavailable",
): any {
  const payload = { error: code, message: "No records were read." };
  const data = shape === "detail" || shape === "technical-detail"
    ? { detail: payload }
    : payload;
  const error: any = new Error("No records were read.");
  if (shape === "technical" || shape === "technical-detail") {
    error.technical = { response: { status, data } };
  } else {
    error.response = { status, data };
  }
  return error;
}
function cancelledEmployeeLaunch(request: any): any {
  const result = launchResult(request);
  result.data.launch_kind = "employee_objective";
  result.data.cancelled = true;
  result.data.status = "cancelled";
  result.data.original_effect = "none";
  result.data.run_id = null;
  result.data.launch_verification.effect_scope = "request_cancellation";
  return result;
}
function existingEmployeeLaunch(request: any): any {
  const result = launchResult(request);
  result.data.launch_kind = "employee_objective";
  return result;
}
function scopeRetrySummary(
  runId: string,
  state: string,
  canLinkCorrection: boolean,
) {
  return {
    run_id: runId,
    status: state,
    can_link_correction: canLinkCorrection,
    assignment: {
      assignment_id: `asg-${runId}`,
      objective: `Objective ${runId}`,
      state,
      plan_revision: 1,
      current_action: null,
    },
  };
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
  (listAssignmentAgents as jest.Mock).mockResolvedValue([]);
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
  (recordAssignmentDisposition as jest.Mock).mockResolvedValue(detail);
});

const makeUploadFile = (name = "new.xlsx", content = "name,value\nnew,1") =>
  new File([content], name, {
    type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  });

test("uploads a new assignment source and keeps the catalog selection unchanged", async () => {
  const catalog = [{
    dataset_name: "supplier-invoices",
    sheet: "Invoices",
    kind: "workbook",
    source: "onedrive",
    external_id: "invoice-drive-1",
    source_version: "v1",
  }];
  (listAssignmentSources as jest.Mock).mockResolvedValue(catalog);
  (uploadAssignmentSource as jest.Mock).mockResolvedValue({});

  render(<AssignmentPanel />);

  const uploadInput = (await screen.findByTestId("assignment-source-upload")) as HTMLInputElement;
  const sourceSelect = (await screen.findByTestId("assignment-source-select")) as HTMLSelectElement;
  await waitFor(() => expect(sourceSelect.value).not.toBe(""));
  const originalSourceValue = sourceSelect.value;

  expect(uploadInput.files).toHaveLength(0);
  expect(sourceSelect.value).toBe(originalSourceValue);

  fireEvent.change(uploadInput, { target: { files: [makeUploadFile()] } });

  await waitFor(() => {
    expect(screen.getByTestId("assignment-notice")).toHaveTextContent(
      "Uploaded new.xlsx. Currently selected — supplier-invoices / Invoices.",
    );
  });
  await waitFor(() => expect(uploadInput).toBeEnabled());

  expect(sourceSelect.value).toBe(originalSourceValue);
});

test("expands the Source unavailable fallback while keeping the authorized upload available", async () => {
  const user = userEvent.setup();
  render(<AssignmentPanel />);

  const uploadInput = await screen.findByTestId("assignment-source-upload");
  const disclosure = screen.getByTestId(
    "assignment-source-fallback",
  ) as HTMLDetailsElement;
  expect(disclosure).not.toHaveAttribute("open");
  expect(uploadInput).toBeEnabled();

  await user.click(within(disclosure).getByText("Source unavailable?"));

  expect(disclosure).toHaveAttribute("open");
  const setupLink = within(disclosure).getByRole("link", {
    name: "Selection Evidence extension setup",
  });
  expect(setupLink).toHaveAttribute(
    "href",
    "https://github.com/rush86999/atom/tree/main/extensions/selection-evidence#unpacked-install-for-development",
  );
  expect(setupLink).toHaveAttribute("target", "_blank");
  expect(setupLink).toHaveAttribute("rel", "noopener noreferrer");
  const fallbackText = disclosure.textContent ?? "";
  const selectTextAt = fallbackText.indexOf("select text explicitly");
  const previewAt = fallbackText.indexOf("Preview selection");
  expect(selectTextAt).toBeGreaterThan(-1);
  expect(previewAt).toBeGreaterThan(selectTextAt);
  expect(disclosure).toHaveTextContent("Open the authorized page in Chrome");
  expect(disclosure).toHaveTextContent("Preview selection");
  expect(disclosure).toHaveTextContent("Selection Evidence extension");
  expect(disclosure).toHaveTextContent(
    "Review the preview, then click Save evidence",
  );
  expect(disclosure).toHaveTextContent("Upload the saved text file");
  expect(screen.getByLabelText("Upload an authorized source")).toBe(
    uploadInput,
  );
  expect(uploadInput).toBeEnabled();
});

test("shows a catalog refresh error after upload and clears it when Refresh data succeeds", async () => {
  const user = userEvent.setup();
  const catalog = [{
    dataset_name: "supplier-invoices",
    sheet: "Invoices",
    kind: "workbook",
    source: "onedrive",
    external_id: "invoice-drive-1",
    source_version: "v1",
  }];
  (listAssignmentSources as jest.Mock)
    .mockResolvedValueOnce(catalog)
    .mockRejectedValueOnce(new Error("catalog refresh failed"))
    .mockResolvedValue(catalog);
  (uploadAssignmentSource as jest.Mock).mockResolvedValue({});

  render(<AssignmentPanel />);

  const uploadInput = (await screen.findByTestId("assignment-source-upload")) as HTMLInputElement;
  const sourceSelect = (await screen.findByTestId("assignment-source-select")) as HTMLSelectElement;
  await waitFor(() => expect(sourceSelect.value).not.toBe(""));
  const originalSourceValue = sourceSelect.value;

  fireEvent.change(uploadInput, { target: { files: [makeUploadFile()] } });

  await waitFor(() => {
    expect(screen.getByTestId("assignment-notice")).toHaveTextContent(
      "Uploaded new.xlsx. Currently selected — supplier-invoices / Invoices.",
    );
    expect(screen.getByTestId("assignment-source-search-error")).toBeInTheDocument();
  });
  await waitFor(() => expect(uploadInput).toBeEnabled());

  await user.click(screen.getByRole("button", { name: /refresh data/i }));

  await waitFor(() => {
    expect(screen.queryByTestId("assignment-source-search-error")).not.toBeInTheDocument();
  });
  await waitFor(() => expect(uploadInput).toBeEnabled());

  expect(sourceSelect.value).toBe(originalSourceValue);
});

test("clears the previous upload notice when a second upload fails", async () => {
  const catalog = [{
    dataset_name: "supplier-invoices",
    sheet: "Invoices",
    kind: "workbook",
    source: "onedrive",
    external_id: "invoice-drive-1",
    source_version: "v1",
  }];
  (listAssignmentSources as jest.Mock).mockResolvedValue(catalog);
  (uploadAssignmentSource as jest.Mock)
    .mockResolvedValueOnce({})
    .mockRejectedValueOnce(new Error("second upload failed"));

  render(<AssignmentPanel />);

  const uploadInput = (await screen.findByTestId("assignment-source-upload")) as HTMLInputElement;

  fireEvent.change(uploadInput, { target: { files: [makeUploadFile()] } });

  await waitFor(() => {
    expect(screen.getByTestId("assignment-notice")).toHaveTextContent(
      "Uploaded new.xlsx. Currently selected — supplier-invoices / Invoices.",
    );
  });
  await waitFor(() => expect(uploadInput).toBeEnabled());

  fireEvent.change(uploadInput, {
    target: { files: [makeUploadFile("failed.xlsx", "name,value\nfailed,1")] },
  });

  await waitFor(() => {
    expect(screen.getByText(/second upload failed/i)).toBeInTheDocument();
    const notice = screen.queryByTestId("assignment-notice");
    expect(notice?.textContent ?? "").not.toContain("Uploaded new.xlsx");
  });
  await waitFor(() => expect(uploadInput).toBeEnabled());
});

test("updates the upload notice when the selected source changes", async () => {
  const user = userEvent.setup();
  const catalog = [
    {
      dataset_name: "supplier-invoices",
      sheet: "Invoices",
      kind: "workbook",
      source: "onedrive",
      external_id: "invoice-drive-1",
      source_version: "v1",
    },
    {
      dataset_name: "employee-expenses",
      sheet: "Expenses",
      kind: "workbook",
      source: "onedrive",
      external_id: "expense-drive-1",
      source_version: "v2",
    },
  ];
  (listAssignmentSources as jest.Mock).mockResolvedValue(catalog);
  (uploadAssignmentSource as jest.Mock).mockResolvedValue({});

  render(<AssignmentPanel />);

  const uploadInput = (await screen.findByTestId("assignment-source-upload")) as HTMLInputElement;
  const sourceSelect = (await screen.findByTestId("assignment-source-select")) as HTMLSelectElement;
  await waitFor(() => {
    expect(sourceSelect.value).not.toBe("");
    expect(screen.getByTestId("assignment-selected-source-name")).toBeInTheDocument();
  });
  const initialLabel = screen.getByTestId("assignment-selected-source-name").textContent ?? "";
  expect(initialLabel).not.toBe("");

  fireEvent.change(uploadInput, { target: { files: [makeUploadFile()] } });

  await waitFor(() => {
    expect(screen.getByTestId("assignment-notice")).toHaveTextContent(
      `Uploaded new.xlsx. Currently selected — ${initialLabel}.`,
    );
  });
  await waitFor(() => expect(uploadInput).toBeEnabled());

  const initialSourceValue = sourceSelect.value;
  const nextOption = Array.from(sourceSelect.options).find(
    (option) => option.value !== "" && option.value !== initialSourceValue,
  );
  expect(nextOption).toBeDefined();

  await user.selectOptions(sourceSelect, nextOption!.value);

  await waitFor(() => {
    const updatedLabel = screen.getByTestId("assignment-selected-source-name").textContent ?? "";
    expect(updatedLabel).not.toBe(initialLabel);
    expect(screen.getByTestId("assignment-notice")).toHaveTextContent(
      `Uploaded new.xlsx. Currently selected — ${updatedLabel}.`,
    );
    expect(screen.getByTestId("assignment-notice")).not.toHaveTextContent(initialLabel);
  });
});

test("says when no source is selected in the upload notice", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([]);
  (uploadAssignmentSource as jest.Mock).mockResolvedValue({});

  render(<AssignmentPanel />);

  const uploadInput = (await screen.findByTestId("assignment-source-upload")) as HTMLInputElement;
  const sourceSelect = (await screen.findByTestId("assignment-source-select")) as HTMLSelectElement;
  await waitFor(() => expect(sourceSelect.value).toBe(""));

  fireEvent.change(uploadInput, { target: { files: [makeUploadFile()] } });

  await waitFor(() => {
    expect(screen.getByTestId("assignment-notice")).toHaveTextContent(
      "Uploaded new.xlsx. No source selected.",
    );
  });
  await waitFor(() => expect(uploadInput).toBeEnabled());
  expect(sourceSelect.value).toBe("");
});

test("duplicated summary objectives show local time with dateTime and a short run label", async () => {
  const createdAt = "2026-12-11T10:20:30.000Z";
  (listAssignments as jest.Mock).mockResolvedValue([
    {
      run_id: "run-alpha-1234",
      created_at: createdAt,
      status: "completed",
      assignment: {
        assignment_id: "asg-alpha",
        objective: "Prepare the weekly report",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
    {
      run_id: "run-beta-5678",
      created_at: null,
      status: "completed",
      assignment: {
        assignment_id: "asg-beta",
        objective: "Prepare the weekly report",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
  ]);
  render(<AssignmentPanel />);
  const first = await screen.findByTestId("assignment-summary-run-alpha-1234");
  const second = screen.getByTestId("assignment-summary-run-beta-5678");

  expect(first).toHaveTextContent("Run run-alph");
  expect(second).toHaveTextContent("Run run-beta");
  const time = first.querySelector("time");
  expect(time).not.toBeNull();
  expect(time?.getAttribute("dateTime")).toBe(createdAt);
  expect(time?.textContent).toBe(new Date(createdAt).toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }));
  expect(second.querySelector("time")).toBeNull();
});

test("duplicated summaries omit invalid or missing times but keep the run label", async () => {
  (listAssignments as jest.Mock).mockResolvedValue([
    {
      run_id: "invalid-run-1",
      created_at: "not-a-date",
      status: "completed",
      assignment: {
        assignment_id: "asg-invalid",
        objective: "Repeated objective",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
    {
      run_id: "missing-run-2",
      created_at: null,
      status: "completed",
      assignment: {
        assignment_id: "asg-missing",
        objective: "Repeated objective",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
  ]);
  render(<AssignmentPanel />);
  const first = await screen.findByTestId("assignment-summary-invalid-run-1");
  const second = screen.getByTestId("assignment-summary-missing-run-2");

  expect(first).toHaveTextContent("Run invalid-");
  expect(second).toHaveTextContent("Run missing-");
  expect(first.querySelector("time")).toBeNull();
  expect(second.querySelector("time")).toBeNull();
  expect(first).not.toHaveTextContent("Invalid Date");
});

test("duplicated summary run labels use the full ID when the first 8 characters collide", async () => {
  (listAssignments as jest.Mock).mockResolvedValue([
    {
      run_id: "abcdefgh-one",
      status: "completed",
      assignment: {
        assignment_id: "asg-collision-one",
        objective: "Repeated objective",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
    {
      run_id: "abcdefgh-two",
      status: "completed",
      assignment: {
        assignment_id: "asg-collision-two",
        objective: "Repeated objective",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
  ]);
  render(<AssignmentPanel />);
  const first = await screen.findByTestId("assignment-summary-abcdefgh-one");
  const second = screen.getByTestId("assignment-summary-abcdefgh-two");

  expect(first).toHaveTextContent("Run abcdefgh-one");
  expect(second).toHaveTextContent("Run abcdefgh-two");
});

test("unique summary objectives keep the existing row without duplicate context", async () => {
  (listAssignments as jest.Mock).mockResolvedValue([
    {
      run_id: "dup-run-1111",
      status: "completed",
      assignment: {
        assignment_id: "asg-dup-one",
        objective: "Repeated objective",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
    {
      run_id: "dup-run-2222",
      status: "completed",
      assignment: {
        assignment_id: "asg-dup-two",
        objective: "Repeated objective",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
    {
      run_id: "solo-run-3333",
      created_at: "2026-12-11T10:20:30.000Z",
      status: "completed",
      assignment: {
        assignment_id: "asg-solo",
        objective: "Unique objective",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
  ]);
  render(<AssignmentPanel />);
  const unique = await screen.findByTestId("assignment-summary-solo-run-3333");

  expect(unique).toHaveTextContent("Unique objective");
  expect(unique).not.toHaveTextContent("Run ");
  expect(unique.querySelector("time")).toBeNull();
  expect(screen.queryByTestId(
    "assignment-summary-identity-solo-run-3333")).not.toBeInTheDocument();
});

test("document + reply draft starts an internal document with a review reply draft", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "quote-lines",
    sheet: "Lines",
    kind: "workbook",
    source: "onedrive",
    external_id: "quote-1",
    source_version: "v1",
    numeric_columns: ["Total"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote 20 units for the customer" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-price-0"), {
    target: { value: "100.00" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "contract" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-freight"), {
    target: { value: "0" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-tax"), {
    target: { value: "0" },
  });
  const note = screen.getByTestId("assignment-document-reply-note");
  expect(note.textContent).toContain("Nothing is sent");
  expect(note.textContent).toContain("internal");
  expect(note.textContent).toContain("per single unit");
  expect(note.textContent).toContain("not looked up");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.deliverables).toEqual([
    { kind: "document", description: "Quote 20 units for the customer" },
    {
      kind: "email_draft",
      description: "Reply for review",
      subject: "Your quote",
      reply_from_total: true,
    },
  ]);
  expect(body.calculation).toEqual({
    line_items: [{
      item_id: "WIDGET-1",
      quantity: "2",
      unit: "each",
      pack_size: "1",
      unit_price: "100.00",
      price_basis: "contract",
      currency: "USD",
    }],
    currency: "USD",
    freight: "0",
    tax: { basis: "amount", amount: "0" },
  });
  expect(body).not.toHaveProperty("outbound");
  expect(body).not.toHaveProperty("wait");
  expect(body).not.toHaveProperty("standing_authority");
  expect(body).not.toHaveProperty("transport");
  expect(body.deliverables[0]).not.toHaveProperty("content");
});

test("guided document + reply draft requires complete item lines and currency, with optional freight and tax", async () => {
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote without a calculation" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  const start = screen.getByTestId("assignment-start-button");
  expect(screen.getByTestId("assignment-guided-quote")).toBeInTheDocument();
  expect(screen.getByTestId("assignment-quote-mode-select"))
    .toHaveValue("guided");
  expect(start).toBeDisabled();
  expect(screen.queryByTestId("assignment-quote-remove-item-0"))
    .not.toBeInTheDocument();

  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "A" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-price-0"), {
    target: { value: "0" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "contract" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "US" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-freight"), {
    target: { value: "0" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-tax"), {
    target: { value: "0" },
  });
  expect(start).toBeDisabled();

  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "USD" },
  });
  expect(start).toBeEnabled();
  fireEvent.change(screen.getByTestId("assignment-quote-freight"), {
    target: { value: "" },
  });
  expect(start).toBeEnabled();
  fireEvent.change(screen.getByTestId("assignment-quote-freight"), {
    target: { value: "-1" },
  });
  expect(start).toBeDisabled();
  fireEvent.change(screen.getByTestId("assignment-quote-freight"), {
    target: { value: "0" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-tax"), {
    target: { value: "" },
  });
  expect(start).toBeEnabled();
  fireEvent.change(screen.getByTestId("assignment-quote-tax"), {
    target: { value: "-1" },
  });
  expect(start).toBeDisabled();
  fireEvent.change(screen.getByTestId("assignment-quote-tax"), {
    target: { value: "0" },
  });
  expect(start).toBeEnabled();

  fireEvent.click(screen.getByTestId("assignment-quote-add-item"));
  expect(screen.getByTestId("assignment-quote-remove-item-1"))
    .toBeInTheDocument();
  expect(start).toBeDisabled();
  fireEvent.click(screen.getByTestId("assignment-quote-remove-item-1"));
  expect(start).toBeEnabled();
  expect(apiClient.post).not.toHaveBeenCalled();
  fireEvent.change(screen.getByTestId("assignment-quote-freight"), {
    target: { value: "" },
  });
  fireEvent.click(start);
  const calls = (apiClient.post as jest.Mock).mock.calls;
  await waitFor(() =>
    expect(calls.some(([url]) => url === "/api/assignments")).toBe(true));
  const request = calls.find(([url]) => url === "/api/assignments")![1];
  expect(request.calculation).toMatchObject({
    currency: "USD", tax: { basis: "amount", amount: "0" },
  });
  expect(request.calculation).not.toHaveProperty("freight");
});

test("guided document + reply draft requires a positive quantity and a valid price basis", async () => {
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote with validated line terms" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  const start = screen.getByTestId("assignment-start-button");
  const basis = screen.getByTestId("assignment-quote-price-basis-0");
  expect(basis.tagName).toBe("SELECT");
  expect(basis).toHaveValue("");
  expect(within(basis).getAllByRole("option").map((option) => option.textContent))
    .toEqual(["Select price basis", "list", "contract", "selling", "quoted", "rate"]);

  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "A" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "0" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-price-0"), {
    target: { value: "100.00" },
  });
  fireEvent.change(basis, { target: { value: "contract" } });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "USD" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-freight"), {
    target: { value: "0" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-tax"), {
    target: { value: "0" },
  });
  expect(start).toBeDisabled();

  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "1" },
  });
  expect(start).toBeEnabled();

  fireEvent.change(basis, { target: { value: "" } });
  expect(start).toBeDisabled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("document + reply draft never uses stale send, wait or authority fields", async () => {
  const originalTransport = process.env.NEXT_PUBLIC_ASSIGNMENT_TRANSPORT;
  process.env.NEXT_PUBLIC_ASSIGNMENT_TRANSPORT = "smtp";
  try {
    (apiClient.post as jest.Mock).mockImplementation(
      async (_url, request) => launchResult(request));
    render(<AssignmentPanel />);
    await screen.findByTestId("assignment-start");
    fireEvent.change(screen.getByTestId("assignment-objective-input"), {
      target: { value: "Stale fields quote" },
    });
    await waitFor(() =>
      expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
    fireEvent.click(screen.getByText("Advanced (optional)"));
    fireEvent.change(screen.getByTestId("assignment-recipient-input"), {
      target: { value: "customer@example.com" },
    });
    fireEvent.change(screen.getByTestId("assignment-correlation-input"), {
      target: { value: "wait-1" },
    });
    fireEvent.change(screen.getByTestId("assignment-missing-fact-input"), {
      target: { value: "delivery_term" },
    });
    fireEvent.change(screen.getByTestId("assignment-standing-recipients"), {
      target: { value: "customer@example.com" },
    });
    fireEvent.change(screen.getByTestId("assignment-standing-max"), {
      target: { value: "2" },
    });
    fireEvent.change(screen.getByLabelText("Artifact content"), {
      target: { value: "Stale body" },
    });
    fireEvent.change(screen.getByLabelText("Calculation expression"), {
      target: { value: "quantity * price" },
    });
    fireEvent.change(screen.getByTestId("assignment-line-items-input"), {
      target: { value: JSON.stringify({
        line_items: [{
          item_id: "A",
          quantity: "2",
          unit: "each",
          pack_size: "1",
          unit_price: "100.00",
          price_basis: "contract",
          currency: "USD",
        }],
        currency: "USD",
      }) },
    });
    fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
      target: { value: "document_reply" },
    });
    expect(screen.getByTestId("assignment-quote-mode-select"))
      .toHaveValue("guided");
    fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
      target: { value: "GUIDED" },
    });
    fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
      target: { value: "3" },
    });
    fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
      target: { value: "box" },
    });
    fireEvent.change(screen.getByTestId("assignment-quote-unit-price-0"), {
      target: { value: "12.50" },
    });
    fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
      target: { value: "contract" },
    });
    fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
      target: { value: "EUR" },
    });
    fireEvent.change(screen.getByTestId("assignment-quote-freight"), {
      target: { value: "5" },
    });
    fireEvent.change(screen.getByTestId("assignment-quote-tax"), {
      target: { value: "1" },
    });
    fireEvent.click(screen.getByTestId("assignment-start-button"));
    await waitFor(() => expect(
      (apiClient.post as jest.Mock).mock.calls.some(
        ([path]) => path === "/api/assignments")).toBe(true));
    const body = (apiClient.post as jest.Mock).mock.calls.find(
      ([path]) => path === "/api/assignments")![1];
    expect(body.deliverables).toEqual([
      { kind: "document", description: "Stale fields quote" },
      {
        kind: "email_draft",
        description: "Reply for review",
        subject: "Your quote",
        reply_from_total: true,
      },
    ]);
    expect(body.calculation).toEqual({
      line_items: [{
        item_id: "GUIDED",
        quantity: "3",
        unit: "box",
        pack_size: "1",
        unit_price: "12.50",
        price_basis: "contract",
        currency: "EUR",
      }],
      currency: "EUR",
      freight: "5",
      tax: { basis: "amount", amount: "1" },
    });
    expect(body.calculation.expression).toBeUndefined();
    expect(body.calculation.aggregate).toBeUndefined();
    expect(body).not.toHaveProperty("outbound");
    expect(body).not.toHaveProperty("wait");
    expect(body).not.toHaveProperty("standing_authority");
    expect(body).not.toHaveProperty("transport");
    expect(body.deliverables[0]).not.toHaveProperty("content");
    expect(body.deliverables[1]).not.toHaveProperty("content");
    expect(body.deliverables[1]).not.toHaveProperty("body");
    expect(body.deliverables[1]).not.toHaveProperty("recipient");
    expect(body.deliverables[1]).not.toHaveProperty("send");
  } finally {
    if (originalTransport === undefined) {
      delete process.env.NEXT_PUBLIC_ASSIGNMENT_TRANSPORT;
    } else {
      process.env.NEXT_PUBLIC_ASSIGNMENT_TRANSPORT = originalTransport;
    }
  }
});

test("explicit sum mode warns that the sum covers the whole source", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "quote-lines",
    sheet: "Lines",
    kind: "workbook",
    source: "onedrive",
    external_id: "quote-1",
    source_version: "v1",
    numeric_columns: ["Total"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Sum the whole source quote" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-mode-select"), {
    target: { value: "sum" },
  });
  const warning = screen.getByTestId(
    "assignment-document-reply-sum-warning");
  expect(warning.textContent).toContain("whole source");
  expect(warning.textContent).toContain("every selected row");
  expect(warning.textContent).toContain("one currency across all selected rows");
  expect(warning.textContent).toContain("unit column, choose Sum measurements.");
  expect(screen.queryByTestId("assignment-guided-quote"))
    .not.toBeInTheDocument();
  await screen.findByRole("option", { name: "Sum Total" });
  fireEvent.change(screen.getByTestId("assignment-measure-select"), {
    target: { value: "Total" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.calculation).toEqual({
    aggregate: { operation: "sum", value_column: "Total" },
  });
  expect(body.calculation.line_items).toBeUndefined();
  expect(body.calculation.currency).toBeUndefined();
  expect(body.calculation.freight).toBeUndefined();
  expect(body.calculation.tax).toBeUndefined();
  expect(body.calculation.aggregate.filters).toBeUndefined();
});

test("non-sales expense report sum uses the requested total without quote fields or send", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "expense-report",
    sheet: "Expenses",
    kind: "workbook",
    source: "onedrive",
    external_id: "expenses-1",
    source_version: "v1",
    numeric_columns: ["Amount"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Total the expense report for finance" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  expect(screen.getByRole("option", { name: "Document + total reply" }))
    .toBeInTheDocument();
  const modeSelect = screen.getByLabelText("Total source");
  expect(within(modeSelect).getAllByRole("option")
    .map((option) => option.textContent)).toEqual([
      "Quote line items",
      "Sum source rows",
      "Count source rows",
      "Sum measurements",
      "Advanced quote JSON",
    ]);
  fireEvent.change(modeSelect, { target: { value: "sum" } });
  await screen.findByRole("option", { name: "Sum Amount" });
  fireEvent.change(screen.getByTestId("assignment-measure-select"), {
    target: { value: "Amount" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.deliverables).toEqual([
    { kind: "document", description: "Total the expense report for finance" },
    {
      kind: "email_draft",
      description: "Reply for review",
      subject: "Requested total",
      reply_from_total: true,
    },
  ]);
  expect(body.calculation).toEqual({
    aggregate: { operation: "sum", value_column: "Amount" },
  });
  expect(body.calculation.line_items).toBeUndefined();
  expect(body.calculation.currency).toBeUndefined();
  expect(body.calculation.freight).toBeUndefined();
  expect(body.calculation.tax).toBeUndefined();
  expect(body).not.toHaveProperty("outbound");
  expect(body).not.toHaveProperty("wait");
  expect(body).not.toHaveProperty("standing_authority");
  expect(body).not.toHaveProperty("transport");
  expect(body.deliverables[1]).not.toHaveProperty("content");
  expect(body.deliverables[1]).not.toHaveProperty("body");
  expect(body.deliverables[1]).not.toHaveProperty("recipient");
  expect(body.deliverables[1]).not.toHaveProperty("send");
  expect(body.calculation.aggregate.filters).toBeUndefined();
});

test("row label column shows shareable labels and sends an explicit choice", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "expense-report",
    sheet: "Expenses",
    kind: "workbook",
    source: "onedrive",
    external_id: "expenses-1",
    source_version: "v1",
    columns: ["Article", "Stage", "__sheet_row", "__row_id"],
    numeric_columns: [],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Count rows by article" },
  });
  fireEvent.change(screen.getByTestId("assignment-measure-select"), {
    target: { value: "__count__" },
  });
  const labelSelect = screen.getByTestId("assignment-row-label-column");
  expect(within(labelSelect).getAllByRole("option")
    .map((option) => option.textContent))
    .toEqual(["Automatic", "Article", "Stage"]);
  expect(within(labelSelect).queryByRole("option", { name: "__sheet_row" }))
    .toBeNull();
  expect(within(labelSelect).queryByRole("option", { name: "__row_id" }))
    .toBeNull();
  fireEvent.change(labelSelect, { target: { value: "Article" } });
  expect(labelSelect).toHaveValue("Article");
  expect(screen.getByText(/Selected label values appear in the report/))
    .toBeTruthy();
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.calculation).toEqual({
    aggregate: {
      operation: "count",
      identity_column: "Article",
    },
  });
});

test("row label identity column is omitted by default", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "expense-report",
    sheet: "Expenses",
    kind: "workbook",
    source: "onedrive",
    external_id: "expenses-1",
    source_version: "v1",
    columns: ["Article", "Stage", "__sheet_row", "Amount"],
    numeric_columns: ["Amount"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Total expense amount" },
  });
  await screen.findByRole("option", { name: "Sum Amount" });
  fireEvent.change(screen.getByTestId("assignment-measure-select"), {
    target: { value: "Amount" },
  });
  expect(screen.getByTestId("assignment-row-label-column")).toHaveValue("");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.calculation).toEqual({
    aggregate: {
      operation: "sum",
      value_column: "Amount",
    },
  });
  expect(body.calculation.aggregate.identity_column).toBeUndefined();
});

test("scoped expense sum totals only exact matching rows", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "expense-report",
    sheet: "Expenses",
    kind: "workbook",
    source: "onedrive",
    external_id: "expenses-1",
    source_version: "v1",
    columns: ["Category", "Amount", "__row_id"],
    numeric_columns: ["Amount"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Total travel expenses for finance" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-mode-select"), {
    target: { value: "sum" },
  });
  await screen.findByRole("option", { name: "Sum Amount" });
  fireEvent.change(screen.getByTestId("assignment-measure-select"), {
    target: { value: "Amount" },
  });
  const scopeColumns = within(screen.getByTestId("assignment-row-scope-column"))
    .getAllByRole("option").map((option) => option.textContent);
  expect(scopeColumns).toEqual(["All rows", "Category", "Amount"]);
  fireEvent.change(screen.getByTestId("assignment-row-scope-column"), {
    target: { value: "Category" },
  });
  fireEvent.change(screen.getByTestId("assignment-row-scope-value"), {
    target: { value: "Travel" },
  });
  expect(screen.getByTestId("assignment-row-scope-note").textContent)
    .toContain("Only rows matching this exact value are included.");
  expect(screen.getByTestId("assignment-document-reply-sum-warning").textContent)
    .toContain("Check the selected rows before using the total.");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.calculation).toEqual({
    aggregate: {
      operation: "sum",
      value_column: "Amount",
      filters: [{ column: "Category", operator: "eq", value: "Travel" }],
    },
  });
  expect(body.calculation.line_items).toBeUndefined();
});

test("filtered measurement sum requires an expected unit and sends unit details without sending", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "energy-list",
    sheet: "Usage",
    kind: "workbook",
    source: "onedrive",
    external_id: "usage-1",
    source_version: "v1",
    columns: ["Status", "Usage", "Unit"],
    numeric_columns: ["Usage"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Sum open usage measurements for review" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  expect(screen.getByRole("option", { name: "Document + total reply" }))
    .toBeInTheDocument();
  const modeSelect = screen.getByLabelText("Total source");
  expect(within(modeSelect).getByRole("option", { name: "Sum measurements" }))
    .toBeInTheDocument();
  fireEvent.change(modeSelect, { target: { value: "measurement" } });
  fireEvent.change(screen.getByTestId("assignment-row-scope-column"), {
    target: { value: "Status" },
  });
  fireEvent.change(screen.getByTestId("assignment-row-scope-value"), {
    target: { value: "Open" },
  });
  fireEvent.change(screen.getByTestId("assignment-measure-select"), {
    target: { value: "Usage" },
  });
  fireEvent.change(screen.getByLabelText("Unit column"), {
    target: { value: "Unit" },
  });
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Expected unit"), {
    target: { value: "kWh" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.deliverables).toEqual([
    { kind: "document", description: "Sum open usage measurements for review" },
    {
      kind: "email_draft",
      description: "Reply for review",
      subject: "Requested total",
      reply_from_total: true,
    },
  ]);
  expect(body.calculation).toEqual({
    aggregate: {
      operation: "sum",
      value_column: "Usage",
      unit_column: "Unit",
      measurement_unit: "kWh",
      filters: [{ column: "Status", operator: "eq", value: "Open" }],
    },
  });
  expect((apiClient.post as jest.Mock).mock.calls.some(
    ([path]) => path !== "/api/assignments" && /send/i.test(String(path))))
    .toBe(false);
});

test("filtered document_reply count with no numeric columns uses the requested row count without sending", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "contact-list",
    sheet: "Contacts",
    kind: "workbook",
    source: "onedrive",
    external_id: "contacts-1",
    source_version: "v1",
    columns: ["Status"],
    numeric_columns: [],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Count open contact rows for review" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  fireEvent.change(screen.getByTestId("assignment-email-audience-input"), {
    target: { value: "  open contacts  " },
  });
  expect(screen.getByRole("option", { name: "Document + total reply" }))
    .toBeInTheDocument();
  const modeSelect = screen.getByLabelText("Total source");
  expect(within(modeSelect).getByRole("option", { name: "Count source rows" }))
    .toBeInTheDocument();
  fireEvent.change(modeSelect, { target: { value: "count" } });
  fireEvent.change(screen.getByTestId("assignment-row-scope-column"), {
    target: { value: "Status" },
  });
  fireEvent.change(screen.getByTestId("assignment-row-scope-value"), {
    target: { value: "Open" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.deliverables).toEqual([
    { kind: "document", description: "Count open contact rows for review" },
    {
      kind: "email_draft",
      description: "Reply for review",
      subject: "Requested row count",
      reply_from_total: true,
    },
  ]);
  expect(body.calculation).toEqual({
    aggregate: {
      operation: "count",
      filters: [{ column: "Status", operator: "eq", value: "Open" }],
    },
  });
  expect(body.calculation.aggregate.value_column).toBeUndefined();
  expect(body.task_context).toEqual(expect.objectContaining({
    audience: "open contacts",
  }));
  expect(body).not.toHaveProperty("outbound");
  expect((apiClient.post as jest.Mock).mock.calls.some(
    ([path]) => path !== "/api/assignments" && /send/i.test(String(path))))
    .toBe(false);
});
test("scoped count totals rows matching an exact source value", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "expense-report",
    sheet: "Expenses",
    kind: "workbook",
    source: "onedrive",
    external_id: "expenses-1",
    source_version: "v1",
    columns: ["Status", "Amount"],
    numeric_columns: ["Amount"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Count open expense rows" },
  });
  fireEvent.change(screen.getByTestId("assignment-measure-select"), {
    target: { value: "__count__" },
  });
  fireEvent.change(screen.getByTestId("assignment-row-scope-column"), {
    target: { value: "Status" },
  });
  fireEvent.change(screen.getByTestId("assignment-row-scope-value"), {
    target: { value: "Open" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.calculation).toEqual({
    aggregate: {
      operation: "count",
      filters: [{ column: "Status", operator: "eq", value: "Open" }],
    },
  });
  expect(body.calculation.aggregate.value_column).toBeUndefined();
});

test("blank exact row scope blocks launch instead of summing all rows", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "expense-report",
    sheet: "Expenses",
    kind: "workbook",
    source: "onedrive",
    external_id: "expenses-1",
    source_version: "v1",
    columns: ["Category", "Amount"],
    numeric_columns: ["Amount"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Total a scoped expense subset" },
  });
  fireEvent.change(screen.getByTestId("assignment-measure-select"), {
    target: { value: "Amount" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.change(screen.getByTestId("assignment-row-scope-column"), {
    target: { value: "Category" },
  });
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  fireEvent.change(screen.getByTestId("assignment-row-scope-value"), {
    target: { value: "   " },
  });
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  expect(apiClient.post).not.toHaveBeenCalled();
  fireEvent.change(screen.getByTestId("assignment-row-scope-value"), {
    target: { value: "Travel" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
});

test("row scope resets on source change and successful launch", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "expense-report",
      sheet: "Expenses",
      kind: "workbook",
      source: "onedrive",
      external_id: "expenses-1",
      source_version: "v1",
      columns: ["Category", "Amount"],
      numeric_columns: ["Amount"],
    },
    {
      dataset_name: "other-report",
      sheet: "Other",
      kind: "workbook",
      source: "onedrive",
      external_id: "other-1",
      source_version: "v1",
      columns: ["Status", "Amount"],
      numeric_columns: ["Amount"],
    },
  ]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Total travel expenses" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-mode-select"), {
    target: { value: "sum" },
  });
  await screen.findByRole("option", { name: "Sum Amount" });
  fireEvent.change(screen.getByTestId("assignment-measure-select"), {
    target: { value: "Amount" },
  });
  fireEvent.change(screen.getByTestId("assignment-row-scope-column"), {
    target: { value: "Category" },
  });
  fireEvent.change(screen.getByTestId("assignment-row-scope-value"), {
    target: { value: "Travel" },
  });
  fireEvent.change(screen.getByTestId("assignment-source-select"), {
    target: { value: sourceOptionKey("other-report", "Other", "onedrive", "other-1") },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-row-scope-column")).toHaveValue(""));
  expect(screen.queryByTestId("assignment-row-scope-value"))
    .not.toBeInTheDocument();
  fireEvent.change(screen.getByTestId("assignment-source-select"), {
    target: { value: sourceOptionKey("expense-report", "Expenses", "onedrive", "expenses-1") },
  });
  await screen.findByRole("option", { name: "Sum Amount" });
  fireEvent.change(screen.getByTestId("assignment-measure-select"), {
    target: { value: "Amount" },
  });
  fireEvent.change(screen.getByTestId("assignment-row-scope-column"), {
    target: { value: "Category" },
  });
  fireEvent.change(screen.getByTestId("assignment-row-scope-value"), {
    target: { value: "Travel" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  await waitFor(() => expect(
    screen.getByTestId("assignment-deliverable-kind")).toHaveValue("document"));
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  await waitFor(() => expect(
    screen.getByTestId("assignment-quote-mode-select")).toHaveValue("guided"));
  fireEvent.change(screen.getByTestId("assignment-quote-mode-select"), {
    target: { value: "sum" },
  });
  await screen.findByRole("option", { name: "Sum Amount" });
  expect(screen.getByTestId("assignment-row-scope-column")).toHaveValue("");
  expect(screen.queryByTestId("assignment-row-scope-value"))
    .not.toBeInTheDocument();
});

test("applied aggregate shows calculation sources without exposing raw data", async () => {
  const scoped = JSON.parse(JSON.stringify(detail));
  const step = scoped.assignment.steps[0];
  step.step_id = "step-aggregate";
  step.result_value = "1";
  step.status = "applied";
  step.aggregate_proof = {
    operation: "sum",
    unit_column: "Unit",
    sources: [
      {
        sheet: "Usage",
        version: "usage-2026-12-12T00:00:00.000Z-full",
        selected_count: 0,
      },
      {
        sheet: "Charges",
        version: "charges-2026-12-12T00:00:00.000Z-full",
        selected_count: 1,
      },
    ],
    filter_values: ["secret-filter"],
    raw_rows: [{ secret: "secret-row" }],
  };
  (getAssignment as jest.Mock).mockResolvedValue(scoped);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const proof = await screen.findByTestId(
    "assignment-aggregate-proof-step-aggregate",
  );

  expect(proof.hasAttribute("open")).toBe(false);
  expect(proof.textContent).toContain("Calculation sources");
  expect(proof.textContent).toContain("sum");
  expect(proof.textContent).toContain("Unit column: Unit");
  expect(proof.textContent).toContain("Usage");
  expect(proof.textContent).toContain("0 rows");
  expect(proof.textContent).toContain("Charges");
  expect(proof.textContent).toContain("1 row");
  expect(proof.textContent).toContain(
    "usage-2026-12-12T00:00:00.000Z-full",
  );
  expect(proof.textContent).toContain(
    "charges-2026-12-12T00:00:00.000Z-full",
  );
  expect(proof.textContent).not.toContain("secret-filter");
  expect(proof.textContent).not.toContain("secret-row");
  expect(
    Array.from(proof.querySelectorAll(".break-all")).map(
      (node) => node.textContent,
    ),
  ).toEqual([
    "usage-2026-12-12T00:00:00.000Z-full",
    "charges-2026-12-12T00:00:00.000Z-full",
  ]);
});

test("applied result shows an exact row scope match without exposing the value", async () => {
  const scoped = JSON.parse(JSON.stringify(detail));
  scoped.assignment.steps[0].result_value = "0";
  scoped.assignment.steps[0].result_unit = "USD";
  scoped.assignment.steps[0].result_measure = "Total";
  scoped.assignment.steps[0].row_scope = {
    column: "Category",
    selected_count: 0,
    value: "Travel",
  };
  (getAssignment as jest.Mock).mockResolvedValue(scoped);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  expect(result.textContent).toContain(
    "Exact match on Category · 0 matching rows.");
  expect(result.textContent).not.toContain("Travel");
});

test("applied result suppresses a duplicate measure but keeps distinct measures and row scope", async () => {
  const scoped = JSON.parse(JSON.stringify(detail));
  scoped.assignment.steps[0].result_value = "2";
  scoped.assignment.steps[0].result_unit = "rows";
  scoped.assignment.steps[0].result_measure = " rows ";
  scoped.assignment.steps[0].row_scope = {
    column: "Status",
    selected_count: 2,
    value: "Done",
  };
  scoped.assignment.steps[1].status = "applied";
  scoped.assignment.steps[1].result_value = "3";
  scoped.assignment.steps[1].result_unit = "rows";
  scoped.assignment.steps[1].result_measure = "Total";
  scoped.assignment.steps[1].row_scope = {
    column: "Status",
    selected_count: 1,
    value: "Open",
  };
  (getAssignment as jest.Mock).mockResolvedValue(scoped);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const duplicate = await screen.findByTestId("assignment-result-doc");
  expect(duplicate.textContent).toBe(
    "Result: 2 rows · Exact match on Status · 2 matching rows.");

  const distinct = screen.getByTestId("assignment-result-send");
  expect(distinct.textContent).toBe(
    "Result: 3 rows · Total · Exact match on Status · 1 matching row.");
});

test("guided source prices require three distinct real columns and omit manual prices", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "price-list",
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: "price-1",
    source_version: "v1",
    columns: ["Item", "SellingPrice", "Currency", "Unit Cost", "Total", "__row_id"],
    numeric_columns: ["Unit Cost", "Total"],
    quote_price_columns: ["SellingPrice"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote approved source prices" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  await screen.findByRole("option", { name: /price-list/ });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-price-0"), {
    target: { value: "99.00" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-freight"), {
    target: { value: "0" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-tax"), {
    target: { value: "0" },
  });
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());

  fireEvent.click(screen.getByTestId("assignment-quote-price-lookup-enabled"));
  expect(screen.queryByTestId("assignment-quote-unit-price-0"))
    .not.toBeInTheDocument();
  expect(start).toBeDisabled();

  const item = screen.getByTestId("assignment-quote-price-lookup-item-column");
  const price = screen.getByTestId("assignment-quote-price-lookup-price-column");
  const currency = screen.getByTestId(
    "assignment-quote-price-lookup-currency-column");
  expect(within(item).getAllByRole("option").map((o) => o.textContent))
    .toEqual([
      "Select item column", "Item", "SellingPrice", "Currency", "Unit Cost",
      "Total",
    ]);
  expect(within(price).getAllByRole("option").map((o) => o.textContent))
    .toEqual(["Select price column", "SellingPrice"]);
  expect(within(currency).getAllByRole("option").map((o) => o.textContent))
    .toEqual([
      "Select currency column", "Item", "SellingPrice", "Currency", "Unit Cost",
      "Total",
    ]);
  expect(
    screen.getByTestId("assignment-quote-price-lookup-price-column-help")
  ).toHaveTextContent(
    "Costs, quantities, and totals cannot serve as approved selling prices."
  );

  fireEvent.change(item, { target: { value: "Item" } });
  fireEvent.change(price, { target: { value: "SellingPrice" } });
  expect(start).toBeDisabled();
  fireEvent.change(currency, { target: { value: "Item" } });
  expect(start).toBeDisabled();
  expect(screen.getByTestId("assignment-quote-price-lookup-invalid").textContent)
    .toContain("three different source columns");
  fireEvent.change(currency, { target: { value: "Currency" } });
  await waitFor(() => expect(start).toBeEnabled());

  const lookup = screen.getByTestId("assignment-quote-price-lookup");
  expect(lookup.textContent).toContain("approved selling prices per single unit");
  expect(lookup.textContent).toContain("exact and case-sensitive");
  expect(lookup.textContent).toContain("currency conflicts stop the quote");
  expect(lookup.textContent).toContain("nothing is sent");

  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.calculation).toEqual({
    line_items: [{
      item_id: "WIDGET-1",
      quantity: "2",
      unit: "each",
      pack_size: "1",
      price_basis: "selling",
      currency: "USD",
    }],
    price_lookup: {
      item_column: "Item",
      price_column: "SellingPrice",
      currency_column: "Currency",
    },
    currency: "USD",
    freight: "0",
    tax: { basis: "amount", amount: "0" },
  });
  expect(body.calculation.line_items[0]).not.toHaveProperty("unit_price");
});


test("source price lookup does not leak into sum or advanced JSON modes", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "price-list",
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: "price-1",
    source_version: "v1",
    columns: ["Item", "SellingPrice", "Currency", "Total"],
    numeric_columns: ["SellingPrice", "Total"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Keep source prices out of other quote modes" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  await screen.findByRole("option", { name: /price-list/ });
  fireEvent.click(screen.getByTestId("assignment-quote-price-lookup-enabled"));
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-item-column"),
    { target: { value: "Item" } });
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-price-column"),
    { target: { value: "SellingPrice" } });
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-currency-column"),
    { target: { value: "Currency" } });

  fireEvent.change(screen.getByTestId("assignment-quote-mode-select"), {
    target: { value: "sum" },
  });
  expect(screen.queryByTestId("assignment-quote-price-lookup"))
    .not.toBeInTheDocument();
  fireEvent.change(screen.getByTestId("assignment-measure-select"), {
    target: { value: "Total" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  let body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.calculation).toEqual({
    aggregate: { operation: "sum", value_column: "Total" },
  });
  expect(body.calculation.price_lookup).toBeUndefined();
  expect(body.calculation.line_items).toBeUndefined();

  (apiClient.post as jest.Mock).mockClear();
  await waitFor(() =>
    expect(screen.getByTestId("assignment-deliverable-kind"))
      .toHaveValue("document"));
  await waitFor(() =>
    expect(screen.getByTestId("assignment-objective-input")).toHaveValue(""));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Keep source prices out of advanced JSON mode" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-mode-select"), {
    target: { value: "guided" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-mode-select"), {
    target: { value: "json" },
  });
  const jsonCalculation = {
    line_items: [{
      item_id: "J",
      quantity: "1",
      unit: "each",
      pack_size: "1",
      unit_price: "7",
      price_basis: "contract",
      currency: "CAD",
    }],
    currency: "CAD",
    freight: "2",
    tax: { basis: "amount", amount: "1" },
  };
  fireEvent.change(screen.getByTestId("assignment-line-items-input"), {
    target: { value: JSON.stringify(jsonCalculation) },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.calculation).toEqual(jsonCalculation);
  expect(body.calculation.price_lookup).toBeUndefined();
});


test("source price mapping resets on source change and successful launch", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "price-list-a",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "price-a",
      source_version: "v1",
      columns: ["Item", "Price", "Currency"],
      numeric_columns: ["Price"],
    },
    {
      dataset_name: "price-list-b",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "price-b",
      source_version: "v1",
      columns: ["Sku", "Amount", "Currency"],
      numeric_columns: ["Amount"],
    },
  ]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Reset source price mapping" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  await screen.findByRole("option", { name: /price-list-a/ });
  fireEvent.click(screen.getByTestId("assignment-quote-price-lookup-enabled"));
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-item-column"),
    { target: { value: "Item" } });
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-price-column"),
    { target: { value: "Price" } });
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-currency-column"),
    { target: { value: "Currency" } });

  fireEvent.change(screen.getByTestId("assignment-source-select"), {
    target: { value: sourceOptionKey("price-list-b", "Prices", "onedrive", "price-b") },
  });
  await waitFor(() =>
    expect(screen.getByTestId(
      "assignment-quote-price-lookup-item-column")).toHaveValue(""));
  expect(screen.getByTestId("assignment-quote-price-lookup-enabled"))
    .toBeChecked();
  expect(screen.getByTestId(
    "assignment-quote-price-lookup-price-column")).toHaveValue("");
  expect(screen.getByTestId(
    "assignment-quote-price-lookup-currency-column")).toHaveValue("");

  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-item-column"),
    { target: { value: "Sku" } });
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-price-column"),
    { target: { value: "Amount" } });
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-currency-column"),
    { target: { value: "Currency" } });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "SKU-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "USD" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-freight"), {
    target: { value: "0" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-tax"), {
    target: { value: "0" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() =>
    expect(screen.getByTestId("assignment-deliverable-kind"))
      .toHaveValue("document"));
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  expect(screen.getByTestId("assignment-quote-price-lookup-enabled"))
    .toBeChecked();
  expect(screen.getByTestId(
    "assignment-quote-price-lookup-item-column")).toHaveValue("");
  expect(screen.getByTestId(
    "assignment-quote-price-lookup-price-column")).toHaveValue("");
  expect(screen.getByTestId(
    "assignment-quote-price-lookup-currency-column")).toHaveValue("");
});
test("header currency price lookup requires explicit confirmation and resets on changes", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "price-list-a",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "price-a",
      source_version: "v1",
      columns: ["Item", "Sku", "SellingPrice"],
      numeric_columns: ["SellingPrice"],
    },
    {
      dataset_name: "price-list-b",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "price-b",
      source_version: "v1",
      columns: ["Item", "SellingPrice"],
      numeric_columns: ["SellingPrice"],
    },
  ]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote header currency prices" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  await screen.findByRole("option", { name: /price-list-a/ });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-freight"), {
    target: { value: "0" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-tax"), {
    target: { value: "0" },
  });
  fireEvent.click(screen.getByTestId("assignment-quote-price-lookup-enabled"));
  const start = screen.getByTestId("assignment-start-button");
  const noCurrency = screen.getByTestId(
    "assignment-quote-price-lookup-no-currency-column");
  expect(screen.getByTestId("assignment-quote-price-lookup-currency-column"))
    .toBeInTheDocument();
  expect(screen.queryByTestId(
    "assignment-quote-price-lookup-confirmed-currency"))
    .not.toBeInTheDocument();

  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-item-column"),
    { target: { value: "Item" } });
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-price-column"),
    { target: { value: "SellingPrice" } });
  fireEvent.click(noCurrency);

  expect(screen.queryByTestId("assignment-quote-price-lookup-currency-column"))
    .not.toBeInTheDocument();
  expect(screen.getByTestId(
    "assignment-quote-price-lookup-confirmed-source-note")).toBeInTheDocument();
  const confirmed = screen.getByTestId(
    "assignment-quote-price-lookup-confirmed-currency");
  expect(confirmed).not.toBeChecked();
  expect(start).toBeDisabled();
  const confirmLabel = confirmed.closest("label");
  expect(confirmLabel?.textContent).toContain("I confirm that");
  expect(confirmLabel?.textContent).toContain("SellingPrice");
  expect(confirmLabel?.textContent).toContain("USD");
  expect(confirmLabel?.textContent).toContain("for every selected item");
  expect(confirmLabel?.textContent).not.toContain("no currency column is read");

  fireEvent.click(confirmed);
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "eur" },
  });
  await waitFor(() => expect(screen.getByTestId(
    "assignment-quote-price-lookup-confirmed-currency")).not.toBeChecked());
  expect(start).toBeDisabled();

  fireEvent.click(screen.getByTestId(
    "assignment-quote-price-lookup-confirmed-currency"));
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-item-column"),
    { target: { value: "Sku" } });
  await waitFor(() => expect(screen.getByTestId(
    "assignment-quote-price-lookup-confirmed-currency")).not.toBeChecked());
  expect(start).toBeDisabled();

  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-item-column"),
    { target: { value: "Item" } });
  fireEvent.click(screen.getByTestId(
    "assignment-quote-price-lookup-confirmed-currency"));
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.change(screen.getByTestId("assignment-quote-mode-select"), {
    target: { value: "sum" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-mode-select"), {
    target: { value: "guided" },
  });
  await waitFor(() => expect(screen.getByTestId(
    "assignment-quote-price-lookup-confirmed-currency")).not.toBeChecked());

  fireEvent.click(screen.getByTestId(
    "assignment-quote-price-lookup-confirmed-currency"));
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  await waitFor(() => expect(screen.getByTestId(
    "assignment-quote-price-lookup-confirmed-currency")).not.toBeChecked());
  expect(start).toBeDisabled();
  fireEvent.click(screen.getByTestId(
    "assignment-quote-price-lookup-confirmed-currency"));
  await waitFor(() => expect(start).toBeEnabled());

  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "price-list-a",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "price-a",
      source_version: "v2",
      columns: ["Item", "Sku", "SellingPrice"],
      numeric_columns: ["SellingPrice"],
    },
    {
      dataset_name: "price-list-b",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "price-b",
      source_version: "v1",
      columns: ["Item", "SellingPrice"],
      numeric_columns: ["SellingPrice"],
    },
  ]);
  fireEvent.click(screen.getByRole("button", { name: "Refresh data" }));
  await waitFor(() => expect(screen.getByTestId(
    "assignment-quote-price-lookup-confirmed-currency")).not.toBeChecked());
  expect(start).toBeDisabled();
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toBeEnabled());
  fireEvent.change(screen.getByTestId("assignment-source-select"), {
    target: { value: sourceOptionKey("price-list-b", "Prices", "onedrive", "price-b") },
  });
  await waitFor(() => expect(screen.getByTestId(
    "assignment-quote-price-lookup-item-column")).toHaveValue(""));
  expect(screen.getByTestId("assignment-quote-price-lookup-currency-column"))
    .toBeInTheDocument();
  expect(screen.queryByTestId(
    "assignment-quote-price-lookup-confirmed-currency"))
    .not.toBeInTheDocument();
});

test("header currency confirmation stays disabled until valid currency, item and price columns are selected", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "header-price-list",
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: "header-price-1",
    source_version: "v1",
    columns: ["Item", "SellingPrice"],
    numeric_columns: ["SellingPrice"],
  }]);
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  await screen.findByRole("option", { name: /header-price-list/ });
  fireEvent.click(screen.getByTestId("assignment-quote-price-lookup-enabled"));
  fireEvent.click(screen.getByTestId(
    "assignment-quote-price-lookup-no-currency-column"));
  const confirmed = screen.getByTestId(
    "assignment-quote-price-lookup-confirmed-currency");
  expect(screen.getByTestId("assignment-quote-currency")).toHaveValue("");
  expect(confirmed).toBeDisabled();
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-item-column"),
    { target: { value: "Item" } });
  expect(confirmed).toBeDisabled();
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-price-column"),
    { target: { value: "SellingPrice" } });
  expect(confirmed).toBeDisabled();
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "USD" },
  });
  expect(confirmed).toBeEnabled();
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "US" },
  });
  expect(confirmed).toBeDisabled();
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "USD" },
  });
  expect(confirmed).toBeEnabled();
});

test("confirmed header currency sends only item, price and the uppercase currency", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "header-price-list",
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: "header-price-1",
    source_version: "v1",
    columns: ["Item", "SellingPrice"],
    numeric_columns: ["SellingPrice"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote with header currency" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  await screen.findByRole("option", { name: /header-price-list/ });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-freight"), {
    target: { value: "0" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-tax"), {
    target: { value: "0" },
  });
  fireEvent.click(screen.getByTestId("assignment-quote-price-lookup-enabled"));
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-item-column"),
    { target: { value: "Item" } });
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-price-column"),
    { target: { value: "SellingPrice" } });
  fireEvent.click(screen.getByTestId(
    "assignment-quote-price-lookup-no-currency-column"));
  fireEvent.click(screen.getByTestId(
    "assignment-quote-price-lookup-confirmed-currency"));
  await waitFor(() => expect(
    screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.calculation.price_lookup).toEqual({
    item_column: "Item",
    price_column: "SellingPrice",
    confirmed_price_currency: "USD",
  });
  expect(body.calculation.price_lookup)
    .not.toHaveProperty("currency_column");
  expect(body.calculation.price_lookup).not.toHaveProperty("unit_price");
  expect(body.calculation.line_items[0]).not.toHaveProperty("unit_price");
});

test("header currency alternative stays hidden when a currency column is clear", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "clear-currency-list",
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: "clear-currency-1",
    source_version: "v1",
    columns: ["Item", "SellingPrice", "CURRENCY_CODE"],
    numeric_columns: ["SellingPrice"],
  }]);
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  await screen.findByRole("option", { name: /clear-currency-list/ });
  fireEvent.click(screen.getByTestId("assignment-quote-price-lookup-enabled"));
  expect(screen.queryByTestId(
    "assignment-quote-price-lookup-no-currency-column"))
    .not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-quote-price-lookup-currency-column"))
    .toBeInTheDocument();
});

test("confirmed header currency stays out of advanced JSON mode", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "header-price-list",
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: "header-price-1",
    source_version: "v1",
    columns: ["Item", "SellingPrice"],
    numeric_columns: ["SellingPrice"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Keep confirmed header currency out of JSON" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  await screen.findByRole("option", { name: /header-price-list/ });
  fireEvent.click(screen.getByTestId("assignment-quote-price-lookup-enabled"));
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-item-column"),
    { target: { value: "Item" } });
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-price-column"),
    { target: { value: "SellingPrice" } });
  fireEvent.click(screen.getByTestId(
    "assignment-quote-price-lookup-no-currency-column"));
  fireEvent.change(screen.getByTestId("assignment-quote-mode-select"), {
    target: { value: "json" },
  });
  expect(screen.queryByTestId("assignment-quote-price-lookup"))
    .not.toBeInTheDocument();
  const jsonCalculation = {
    line_items: [{
      item_id: "J",
      quantity: "1",
      unit: "each",
      pack_size: "1",
      unit_price: "7",
      price_basis: "contract",
      currency: "CAD",
    }],
    currency: "CAD",
    freight: "2",
    tax: { basis: "amount", amount: "1" },
  };
  fireEvent.change(screen.getByTestId("assignment-line-items-input"), {
    target: { value: JSON.stringify(jsonCalculation) },
  });
  await waitFor(() => expect(
    screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.calculation).toEqual(jsonCalculation);
  expect(body.calculation.price_lookup).toBeUndefined();
});

test("applied result renders a reviewer confirmed price currency from proof", async () => {
  const priced = JSON.parse(JSON.stringify(detail));
  priced.assignment.steps[0].result_value = "42";
  priced.assignment.steps[0].result_unit = "USD";
  priced.assignment.steps[0].result_measure = "Total";
  priced.assignment.steps[0].price_proof = {
    sheet: "Prices",
    version: "source-version-confirmed",
    column: "SellingPrice",
    rows: [1, 4],
    confirmed_price_currency: "EUR",
  };
  (getAssignment as jest.Mock).mockResolvedValue(priced);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  const proof = within(result).getByTestId("assignment-result-price-proof-doc");
  fireEvent.click(within(proof).getByText("Price source"));
  expect(proof).toHaveTextContent("Price column: SellingPrice");
  expect(proof).toHaveTextContent("Row numbers: 1, 4");
  expect(proof).toHaveTextContent("Reviewer confirmed currency: EUR");
  expect(within(proof).getByTestId(
    "assignment-result-price-proof-confirmed-currency-doc").textContent)
    .toContain("EUR");
});

test("applied result exposes an expandable price source proof", async () => {
  const priced = JSON.parse(JSON.stringify(detail));
  const version = "source-version-2026-12-11-abcdefghijklmnopqrstuvwxyz";
  priced.assignment.steps[0].result_value = "42";
  priced.assignment.steps[0].result_unit = "USD";
  priced.assignment.steps[0].result_measure = "Total";
  priced.assignment.steps[0].price_proof = {
    sheet: "Prices",
    version,
    column: "Unit price",
    rows: [2, 5, 11],
  };
  (getAssignment as jest.Mock).mockResolvedValue(priced);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  const proof = within(result).getByTestId("assignment-result-price-proof-doc");
  expect(proof).not.toHaveAttribute("open");
  expect(proof).toHaveTextContent("Price source");
  fireEvent.click(within(proof).getByText("Price source"));
  expect(proof).toHaveAttribute("open");
  expect(within(proof).getByTestId(
    "assignment-result-price-proof-reminder-doc").textContent)
    .toContain("Prices use the saved workbook values.");
  expect(within(proof).getByTestId(
    "assignment-result-price-proof-reminder-doc").textContent)
    .toContain("Recalculate formulas in the workbook before relying on a new price.");
  expect(proof).toHaveTextContent("Sheet: Prices");
  expect(proof).toHaveTextContent("Price column: Unit price");
  expect(proof).toHaveTextContent("Row numbers: 2, 5, 11");
  expect(proof).toHaveTextContent(`Version: ${version}`);
  expect(within(proof).getByText(`Version: ${version}`)).toHaveClass("break-all");
  expect(within(proof).queryByTestId(
    "assignment-result-price-proof-dates-doc")).not.toBeInTheDocument();
  expect(proof.textContent).not.toContain("Checked on");
  expect(proof.textContent).not.toContain(
    "Recheck before using a saved quote.");
});

test("applied result shows source price dates with mixed bounds and skips empty dates", async () => {
  const priced = JSON.parse(JSON.stringify(detail));
  priced.assignment.steps[0].result_value = "42";
  priced.assignment.steps[0].result_unit = "USD";
  priced.assignment.steps[0].result_measure = "Total";
  priced.assignment.steps[0].price_proof = {
    sheet: "Prices",
    version: "source-version-dates",
    column: "SellingPrice",
    rows: [2, 5, 11, 14],
    evaluated_date: "2026-12-12",
    row_dates: [
      { row: 2, valid_from: "2026-01-01", valid_to: "2026-06-30" },
      { row: 5, valid_from: "2026-03-01" },
      { row: 11, valid_to: "2026-12-31" },
      { row: 14, valid_from: " ", valid_to: "" },
    ],
  };
  (getAssignment as jest.Mock).mockResolvedValue(priced);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  const proof = within(result).getByTestId("assignment-result-price-proof-doc");
  fireEvent.click(within(proof).getByText("Price source"));
  const dates = within(proof).getByTestId(
    "assignment-result-price-proof-dates-doc");
  expect(dates.textContent?.match(/Checked on 2026-12-12 UTC/g))
    .toHaveLength(1);
  expect(within(dates).getAllByText(/^Row \d/).map((line) => line.textContent))
    .toEqual([
      "Row 2 · From 2026-01-01 · Through 2026-06-30",
      "Row 5 · From 2026-03-01",
      "Row 11 · Through 2026-12-31",
    ]);
  expect(dates.textContent).toContain(
    "These dates apply to the source prices.");
  expect(dates.textContent).toContain(
    "Recheck before using a saved quote.");
  expect(dates.textContent).not.toMatch(/expir/i);
});

test("applied result omits source price dates that are empty", async () => {
  const priced = JSON.parse(JSON.stringify(detail));
  priced.assignment.steps[0].result_value = "42";
  priced.assignment.steps[0].result_unit = "USD";
  priced.assignment.steps[0].result_measure = "Total";
  priced.assignment.steps[0].price_proof = {
    sheet: "Prices",
    version: "source-version-empty-dates",
    column: "SellingPrice",
    rows: [2, 5],
    row_dates: [
      { row: 2 },
      { row: 5, valid_from: "", valid_to: " " },
    ],
  };
  (getAssignment as jest.Mock).mockResolvedValue(priced);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  const proof = within(result).getByTestId("assignment-result-price-proof-doc");
  fireEvent.click(within(proof).getByText("Price source"));
  expect(within(proof).queryByTestId(
    "assignment-result-price-proof-dates-doc")).not.toBeInTheDocument();
  expect(proof.textContent).not.toContain("Checked on");
  expect(proof.textContent).not.toContain("From ");
  expect(proof.textContent).not.toContain("Through ");
});

test("applied result hides price source when the proof is absent", async () => {
  const plain = JSON.parse(JSON.stringify(detail));
  plain.assignment.steps[0].result_value = "42";
  plain.assignment.steps[0].result_unit = "USD";
  plain.assignment.steps[0].result_measure = "Total";
  (getAssignment as jest.Mock).mockResolvedValue(plain);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  expect(within(result).queryByTestId("assignment-result-price-proof-doc"))
    .not.toBeInTheDocument();
  expect(within(result).queryByText("Price source")).not.toBeInTheDocument();
});

test("explicit advanced JSON mode sends only the JSON alternative", async () => {
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Advanced JSON quote" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "GBP" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-freight"), {
    target: { value: "9" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-tax"), {
    target: { value: "4" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-mode-select"), {
    target: { value: "json" },
  });
  expect(screen.queryByTestId("assignment-guided-quote"))
    .not.toBeInTheDocument();
  const jsonCalculation = {
    line_items: [{
      item_id: "J",
      quantity: "1",
      unit: "each",
      pack_size: "1",
      unit_price: "7",
      price_basis: "contract",
      currency: "CAD",
    }],
    currency: "CAD",
    freight: "2",
    tax: { basis: "amount", amount: "1" },
  };
  fireEvent.change(screen.getByTestId("assignment-line-items-input"), {
    target: { value: JSON.stringify(jsonCalculation) },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.calculation).toEqual(jsonCalculation);
  expect(body.calculation.line_items[0].item_id).toBe("J");
  expect(body.calculation.currency).toBe("CAD");
  expect(body.calculation.freight).toBe("2");
});

test("shows the first 40 reviewed cells and a truncation note", async () => {
  const items = Array.from({ length: 60 }, (_, index) => `Cell ${index + 1}`);
  const scoped = JSON.parse(JSON.stringify(detail));
  scoped.open_gaps[0].inputs = {
    cell_review: {
      total: 60,
      items,
      sheet: "Sheet1",
      file_name: "workbook.xlsx",
      version: "v1",
    },
  };
  (getAssignment as jest.Mock).mockResolvedValue(scoped);

  render(<AssignmentPanel linkedRunId="run-1" />);

  const summary = await screen.findByText("Review 60 source cells");
  fireEvent.click(summary);

  expect(screen.getByText("Cell 40")).toBeInTheDocument();
  expect(screen.queryByText("Cell 41")).not.toBeInTheDocument();
  expect(screen.getByText(/Showing 40 of 60 cells/)).toBeInTheDocument();
  expect(screen.getByText("Sheet1")).toBeInTheDocument();
  expect(screen.getByText("workbook.xlsx")).toBeInTheDocument();
  expect(screen.getByText("v1")).toBeInTheDocument();
});

test("ignores invalid cell review data", async () => {
  const scoped = JSON.parse(JSON.stringify(detail));
  scoped.open_gaps[0].inputs = {
    cell_review: {
      total: 0,
      items: "not-an-array",
      sheet: null,
      file_name: null,
      version: null,
    },
  };
  (getAssignment as jest.Mock).mockResolvedValue(scoped);

  render(<AssignmentPanel linkedRunId="run-1" />);

  await screen.findByTestId("assignment-detail");
  expect(screen.queryByText("Review 0 source cells")).not.toBeInTheDocument();
  expect(screen.queryByText(/Showing 0 of 0 cells/)).not.toBeInTheDocument();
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

test("offers one resume action inside the model setup notice and opens AI settings in a new tab", async () => {
  const setupNotice = {
    state: "configuration_required",
    code: "no_suitable_configured_model",
    message:
      "No configured model currently meets this work's requirements. "
      + "The employee's job, completed work and questions are preserved.",
    next_action:
      "Add or enable an eligible model in settings, then resume the same job.",
  };
  (resumeAssignment as jest.Mock).mockResolvedValue(undefined);
  (resumeAssignment as jest.Mock).mockClear();
  (advanceAssignment as jest.Mock).mockResolvedValue(undefined);
  (advanceAssignment as jest.Mock).mockClear();
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    model_planning_enabled: true,
    assignment: {
      ...detail.assignment,
      status: "blocked",
      steps: [detail.assignment.steps[0]],
    },
    open_gaps: [],
    employee_job: {
      ...detail.employee_job,
      steps: [detail.employee_job.steps[0]],
      routing_notice: setupNotice,
    },
  });
  render(<AssignmentPanel />);
  const notice = await screen.findByTestId("assignment-routing-notice");
  expect(notice.textContent).not.toContain(
    "Add or enable an eligible model in settings, then resume the same job.",
  );
  expect(screen.getAllByRole("button", { name: /resume/i })).toHaveLength(1);
  const resume = within(notice).getByRole("button", { name: /resume/i });
  const settingsLink = within(notice).getByRole("link", {
    name: "Open AI Settings (new tab)",
  });
  expect(settingsLink.getAttribute("href")).toBe("/settings/ai");
  expect(settingsLink.getAttribute("target")).toBe("_blank");
  expect(settingsLink.getAttribute("rel")).toBe("noopener noreferrer");
  expect(
    screen.queryAllByText(
      /Open AI Settings to add or enable a model, then resume this job\./,
    ).length,
  ).toBeGreaterThan(0);
  expect(screen.queryAllByText(/Continue with the current step\./)).toHaveLength(0);
  expect(resumeAssignment).not.toHaveBeenCalled();
  expect(advanceAssignment).not.toHaveBeenCalled();
  fireEvent.click(resume);
  await waitFor(() => {
    expect(advanceAssignment).toHaveBeenCalledWith(detail.run_id, {
      use_model: true,
      max_adaptations: 1,
    });
  });
  expect(advanceAssignment).toHaveBeenCalledTimes(1);
  expect(resumeAssignment).not.toHaveBeenCalled();
});

test("resumes ordinarily inside the model setup notice when model planning is opted out", async () => {
  const setupNotice = {
    state: "configuration_required",
    code: "no_suitable_configured_model",
    message:
      "No configured model currently meets this work's requirements. "
      + "The employee's job, completed work and questions are preserved.",
    next_action:
      "Add or enable an eligible model in settings, then resume the same job.",
  };
  (resumeAssignment as jest.Mock).mockResolvedValue(undefined);
  (resumeAssignment as jest.Mock).mockClear();
  (advanceAssignment as jest.Mock).mockClear();
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    model_planning_enabled: false,
    assignment: {
      ...detail.assignment,
      status: "blocked",
      steps: [detail.assignment.steps[0]],
    },
    open_gaps: [],
    employee_job: {
      ...detail.employee_job,
      steps: [detail.employee_job.steps[0]],
      routing_notice: setupNotice,
    },
  });
  render(<AssignmentPanel />);
  const notice = await screen.findByTestId("assignment-routing-notice");
  const resume = within(notice).getByRole("button", { name: /resume/i });
  expect(resumeAssignment).not.toHaveBeenCalled();
  expect(advanceAssignment).not.toHaveBeenCalled();
  fireEvent.click(resume);
  await waitFor(() => {
    expect(resumeAssignment).toHaveBeenCalledWith(detail.run_id);
  });
  expect(resumeAssignment).toHaveBeenCalledTimes(1);
  expect(advanceAssignment).not.toHaveBeenCalled();
});

test("ordinary blocked assignments resume existing steps without model planning", async () => {
  (resumeAssignment as jest.Mock).mockResolvedValue(undefined);
  (resumeAssignment as jest.Mock).mockClear();
  (advanceAssignment as jest.Mock).mockClear();
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    assignment: {
      ...detail.assignment,
      status: "blocked",
      steps: [detail.assignment.steps[0]],
    },
    open_gaps: [],
    employee_job: {
      ...detail.employee_job,
      steps: [detail.employee_job.steps[0]],
      routing_notice: null,
    },
  });
  render(<AssignmentPanel />);
  const [resume] = await screen.findAllByRole("button", { name: /resume/i });
  expect(resumeAssignment).not.toHaveBeenCalled();
  expect(advanceAssignment).not.toHaveBeenCalled();
  fireEvent.click(resume);
  await waitFor(() => {
    expect(resumeAssignment).toHaveBeenCalledWith(detail.run_id);
  });
  expect(resumeAssignment).toHaveBeenCalledTimes(1);
  expect(advanceAssignment).not.toHaveBeenCalled();
});

test("keeps an open question ahead of model setup guidance for a blocked job", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    assignment: {
      ...detail.assignment,
      status: "blocked",
      steps: detail.assignment.steps.map((step) => ({
        ...step,
        status: step.step_id === "send" ? "pending" : step.status,
      })),
    },
    employee_job: {
      ...detail.employee_job,
      steps: detail.employee_job.steps.map((step) => ({
        ...step,
        status: step.step_id === "send" ? "pending" : step.status,
      })),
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
  expect(
    screen.queryAllByText(/Answer the open question to continue\./).length,
  ).toBeGreaterThan(0);
  expect(
    screen.queryAllByText(/Open AI Settings to add or enable a model/).length,
  ).toBe(0);
  expect(
    within(notice).queryByRole("button", { name: /resume/i }),
  ).toBeNull();
  expect(
    within(notice).queryByRole("link", { name: /Open AI Settings/ }),
  ).toBeNull();
});

test("does not offer model setup actions for a completed job with a stale routing notice", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    assignment: {
      ...detail.assignment,
      status: "completed",
      steps: [detail.assignment.steps[0]],
    },
    open_gaps: [],
    employee_job: {
      ...detail.employee_job,
      steps: [detail.employee_job.steps[0]],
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
  expect(
    within(notice).queryByRole("button", { name: /resume/i }),
  ).toBeNull();
  expect(
    within(notice).queryByRole("link", { name: /Open AI Settings/ }),
  ).toBeNull();
  expect(screen.queryAllByRole("button", { name: /resume/i })).toHaveLength(0);
  expect(
    screen.queryAllByText(/Review completed work and download any available artifacts\./).length,
  ).toBeGreaterThan(0);
  expect(
    screen.queryAllByText(/Open AI Settings to add or enable a model/).length,
  ).toBe(0);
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

test("scope effective date gap shows the item and windows and blocks invalid dates", async () => {
  const scoped = JSON.parse(JSON.stringify(detail));
  scoped.open_gaps = [
    {
      question_id: "q-1",
      question: "What effective date applies?",
      inputs: {
        quote_discount: {
          mode: "scope",
          line_item_id: "LI-42",
          missing_fields: ["effective_date"],
          candidate_rules: [
            {
              effective_from: "2026-01-01",
              effective_to: "2026-12-31",
            },
            {
              effective_from: "2026-01-01",
              effective_to: "2026-12-31",
            },
            {
              effective_from: "2027-01-01",
              effective_to: "2027-12-31",
            },
          ],
        },
      },
    },
  ];
  (getAssignment as jest.Mock).mockResolvedValue(scoped);
  render(<AssignmentPanel />);
  expect(await screen.findByText("LI-42")).toBeInTheDocument();
  expect(screen.getAllByText("2026-01-01 → 2026-12-31")).toHaveLength(1);
  expect(screen.getByText("2027-01-01 → 2027-12-31")).toBeInTheDocument();
  const input = await screen.findByLabelText("Effective date (YYYY-MM-DD)");
  const button = screen.getByRole("button", {
    name: /Resolve gap: What effective date applies/i,
  });
  fireEvent.change(input, { target: { value: "" } });
  fireEvent.click(button);
  expect(resolveAssignmentGap).not.toHaveBeenCalled();
  fireEvent.change(input, { target: { value: "2026-04-31" } });
  fireEvent.click(button);
  expect(resolveAssignmentGap).not.toHaveBeenCalled();
  fireEvent.change(input, { target: { value: "2026-05-15" } });
  fireEvent.click(button);
  await waitFor(() =>
    expect(resolveAssignmentGap).toHaveBeenCalledWith(
      "run-1",
      "q-1",
      "2026-05-15"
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

test("employee catalog quote sends exact unique requester lines without prices or sends", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "catalog-price-list",
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: "catalog-1",
    source_version: "v1",
    columns: ["Item", "Price", "Currency"],
    numeric_columns: ["Price"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        "catalog-price-list", "Prices", "onedrive", "catalog-1",
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Prepare a catalog quote for the requested lines" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  expect(screen.queryByTestId("assignment-quote-item-id-0"))
    .not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-employee-catalog-quote"))
    .not.toBeChecked();
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  expect(screen.getByTestId("assignment-discover-checkbox")).toBeDisabled();

  const start = screen.getByTestId("assignment-start-button");
  const container = screen.getByTestId("assignment-catalog-quote-lines");
  expect(container.textContent).toContain("Exact requester line entries");
  const itemColumn = screen.getByTestId(
    "assignment-catalog-quote-item-column") as HTMLSelectElement;
  expect(itemColumn).toBeRequired();
  expect(itemColumn).toHaveValue("");
  expect(within(itemColumn).getAllByRole("option").map(
    (option) => option.textContent,
  )).toEqual(["Select Item ID column", "Item", "Price", "Currency"]);
  expect(screen.queryByTestId(
    "assignment-catalog-quote-confirmed-currency"))
    .not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-quote-unit-price-0"))
    .not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-quote-item-id-0")).toHaveValue("");
  expect(screen.getByTestId("assignment-quote-quantity-0")).toHaveValue("");
  expect(screen.getByTestId("assignment-quote-unit-0")).toHaveValue("");
  expect(screen.getByTestId("assignment-quote-price-basis-0")).toHaveValue("");
  expect(screen.getByTestId("assignment-quote-currency")).toHaveValue("");
  expect(start).toBeDisabled();
  fireEvent.change(itemColumn, { target: { value: "Item" } });

  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2.5" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "contract" },
  });
  expect(start).toBeDisabled();
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  expect(start).toBeEnabled();

  fireEvent.click(screen.getByTestId("assignment-quote-add-item"));
  expect(start).toBeDisabled();
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-1"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-1"), {
    target: { value: "1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-1"), {
    target: { value: "box" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-1"), {
    target: { value: "list" },
  });
  expect(start).toBeDisabled();
  expect(screen.getByTestId("assignment-catalog-quote-duplicate-error"))
    .toHaveTextContent(/unique/i);
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-1"), {
    target: { value: "WIDGET-2" },
  });
  expect(screen.queryByTestId("assignment-catalog-quote-duplicate-error"))
    .not.toBeInTheDocument();
  expect(start).toBeEnabled();
  expect(screen.queryByTestId("assignment-quote-unit-price-1"))
    .not.toBeInTheDocument();

  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.quote_lines).toEqual([
    {
      item_id: "WIDGET-1",
      quantity: "2.5",
      unit: "each",
      price_basis: "contract",
      pack_size: "1",
      currency: "USD",
    },
    {
      item_id: "WIDGET-2",
      quantity: "1",
      unit: "box",
      price_basis: "list",
      pack_size: "1",
      currency: "USD",
    },
  ]);
  expect(body.quote_lines[0]).not.toHaveProperty("unit_price");
  expect(body.quote_lines[0]).not.toHaveProperty("quote_item_column");
  expect(body.requested_output).toBe("document");
  expect(body.authorized_actions).toEqual(["retrieve", "calculate"]);
  expect(body.sources).toEqual([
    expect.objectContaining({ dataset_name: "catalog-price-list" }),
  ]);
  expect(body).not.toHaveProperty("confirmed_price_currency");
  expect(screen.queryByTestId(
    "assignment-catalog-quote-confirmed-currency"))
    .not.toBeInTheDocument();
  expect(body).not.toHaveProperty("calculation");
  expect(body).not.toHaveProperty("outbound");
  expect(body).not.toHaveProperty("wait");
  expect(body).not.toHaveProperty("standing_authority");
  expect(body).not.toHaveProperty("transport");
  expect((apiClient.post as jest.Mock).mock.calls.some(
    ([path]) => path !== "/api/assignments/from-objective"
      && /send/i.test(String(path)))).toBe(false);
});

test("employee catalog quote requires a source-backed Item ID column without internal markers", async () => {
  const first = {
    dataset_name: "item-column-a",
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: "item-column-a-1",
    source_version: "v1",
    columns: ["Item", "Price", "__sheet_row", "_internal"],
    numeric_columns: ["Price"],
  };
  const second = {
    ...first,
    dataset_name: "item-column-b",
    external_id: "item-column-b-1",
    columns: ["Sku", "Price", "__row_id"],
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([first, second]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        "item-column-a", "Prices", "onedrive", "item-column-a-1",
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Catalog quote with explicit Item ID column" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  const itemColumn = () => screen.getByTestId(
    "assignment-catalog-quote-item-column") as HTMLSelectElement;
  const start = screen.getByTestId("assignment-start-button");
  const optionLabels = () => within(itemColumn()).getAllByRole("option")
    .map((option) => option.textContent);
  expect(itemColumn()).toBeRequired();
  expect(itemColumn()).toHaveValue("");
  expect(optionLabels()).toEqual(["Select Item ID column", "Item", "Price"]);
  expect(itemColumn()).toHaveClass(
    "dark:border-slate-600",
    "dark:bg-slate-950",
    "dark:text-slate-100",
  );
  expect(screen.getByTestId("assignment-catalog-quote-item-column-error"))
    .toHaveTextContent("Choose an Item ID column");

  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));
  expect(start).toBeDisabled();

  fireEvent.change(itemColumn(), { target: { value: "Item" } });
  expect(start).toBeEnabled();
  expect(screen.queryByTestId("assignment-catalog-quote-item-column-error"))
    .not.toBeInTheDocument();

  fireEvent.click(screen.getByTestId("assignment-source-checkbox-item-column-a"));
  fireEvent.click(screen.getByTestId("assignment-source-checkbox-item-column-b"));
  await waitFor(() => expect(itemColumn()).toHaveValue(""));
  expect(optionLabels()).toEqual(["Select Item ID column", "Sku", "Price"]);
  expect(start).toBeDisabled();
  expect(screen.getByTestId("assignment-catalog-quote-item-column-error"))
    .toHaveTextContent("Choose an Item ID column");
  fireEvent.click(start);
  expect(apiClient.post).not.toHaveBeenCalled();

  fireEvent.change(itemColumn(), { target: { value: "Sku" } });
  expect(start).toBeDisabled();
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Sku");
  expect(body.quote_lines).toEqual([{
    item_id: "WIDGET-1",
    quantity: "1",
    unit: "each",
    price_basis: "selling",
    pack_size: "1",
    currency: "USD",
  }]);
  expect(body.quote_lines[0]).not.toHaveProperty("quote_item_column");
  expect(JSON.stringify(body)).not.toContain("__sheet_row");
  expect(JSON.stringify(body)).not.toContain("_internal");
  expect(JSON.stringify(body)).not.toContain("__row_id");
});

test("employee catalog quote plus reply draft requests document_reply with exact inputs retained", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "catalog-price-list",
    sheet: "Prices",
    kind: "workbook",
    file_name: "Catalog.xlsx",
    source: "zoho_workdrive",
    external_id: "catalog-1",
    source_version: "v7",
    columns: ["Item", "Price", "Freight"],
    numeric_columns: ["Price"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        "catalog-price-list", "Prices", "zoho_workdrive", "catalog-1",
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Pair this catalog quote with a local reply draft" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  const kindBeforeCatalog = screen.getByTestId("assignment-deliverable-kind");
  expect(within(kindBeforeCatalog).queryByRole(
    "option", { name: "Document + total reply" },
  )).not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-catalog-quote-lines"))
    .not.toBeInTheDocument();

  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  const catalogSetup = screen.getByTestId("assignment-catalog-quote-lines");
  const kind = within(catalogSetup).getByLabelText(
    "Deliverable kind",
  ) as HTMLSelectElement;
  expect(kind).toBe(screen.getByTestId("assignment-deliverable-kind"));
  expect(screen.getAllByLabelText("Deliverable kind")).toHaveLength(1);
  expect(within(catalogSetup).getByRole(
    "option", { name: "Document + total reply" },
  )).toBeInTheDocument();
  expect(within(catalogSetup).getByTestId(
    "assignment-catalog-quote-item-column",
  )).toBeInTheDocument();
  expect(kindBeforeCatalog).not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-employee-catalog-quote")
    .compareDocumentPosition(kind) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(kind).toHaveValue("document");
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });

  const setup = await screen.findByTestId("assignment-formula-setup");
  fireEvent.click(within(setup).getByText("Workbook formula (optional)"));
  fireEvent.change(within(setup).getByLabelText("Formula column"), {
    target: { value: "Freight" },
  });
  fireEvent.change(within(setup).getByLabelText("Formula row"), {
    target: { value: "180" },
  });
  fireEvent.change(within(setup).getByLabelText("Formula category"), {
    target: { value: "machinery" },
  });
  fireEvent.change(within(setup).getByLabelText("Formula measurement unit"), {
    target: { value: "lb" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2.5" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "contract" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));

  fireEvent.change(kind, { target: { value: "document_reply" } });
  expect(screen.getByTestId("assignment-employee-decides-checkbox"))
    .toBeChecked();
  expect(screen.getByTestId("assignment-employee-decides-checkbox"))
    .toBeEnabled();
  expect(screen.getByTestId("assignment-employee-catalog-quote"))
    .toBeChecked();
  expect(screen.getByTestId("assignment-catalog-quote-lines"))
    .toBeInTheDocument();
  expect(screen.queryByTestId("assignment-guided-quote"))
    .not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-quote-mode-select"))
    .not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-document-reply-note"))
    .not.toBeInTheDocument();
  expect(within(setup).getByLabelText("Formula column"))
    .toHaveValue("Freight");
  expect(within(setup).getByLabelText("Formula row")).toHaveValue(180);
  expect(within(setup).getByLabelText("Formula category"))
    .toHaveValue("machinery");
  expect(within(setup).getByLabelText("Formula measurement unit"))
    .toHaveValue("lb");

  fireEvent.change(screen.getByTestId("assignment-email-audience-input"), {
    target: { value: "  regional buyers  " },
  });

  fireEvent.click(screen.getByText("Advanced (optional)"));
  fireEvent.change(screen.getByTestId("assignment-recipient-input"), {
    target: { value: "customer@example.com" },
  });
  fireEvent.change(screen.getByLabelText("Artifact content"), {
    target: { value: "Custom body" },
  });

  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const calls = (apiClient.post as jest.Mock).mock.calls;
  expect(calls.some(([path]) => path === "/api/assignments")).toBe(false);
  const body = calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.requested_output).toBe("document_reply");
  expect(body.quote_item_column).toBe("Item");
  expect(body.quote_lines).toEqual([{
    item_id: "WIDGET-1",
    quantity: "2.5",
    unit: "each",
    price_basis: "contract",
    pack_size: "1",
    currency: "USD",
  }]);
  expect(body.quote_lines[0]).not.toHaveProperty("unit_price");
  expect(body.confirmed_price_currency).toBe("USD");
  expect(body.sources).toEqual([
    expect.objectContaining({
      dataset_name: "catalog-price-list",
      sheet: "Prices",
      source: "zoho_workdrive",
      external_id: "catalog-1",
      source_version: "v7",
      formula_column: "Freight",
      formula_row: 180,
    }),
  ]);
  expect(body.authorized_actions).toEqual(["retrieve", "calculate"]);
  expect(body.task_context).toEqual({
    audience: "regional buyers",
    formula_scope: { task: "quote", category: "machinery", unit: "lb" },
  });
  expect(body).not.toHaveProperty("calculation");
  expect(body).not.toHaveProperty("deliverables");
  expect(body).not.toHaveProperty("outbound");
  expect(body).not.toHaveProperty("wait");
  expect(body).not.toHaveProperty("standing_authority");
  expect(body).not.toHaveProperty("transport");
  expect(body).not.toHaveProperty("content");
  expect(body).not.toHaveProperty("recipient");
  expect(body).not.toHaveProperty("body");
  expect(calls.some(
    ([path]) => path !== "/api/assignments/from-objective"
      && /send/i.test(String(path)))).toBe(false);
});


test("email audience is limited to supported guided paths and clears when ineligible", async () => {
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  expect(screen.queryByTestId("assignment-email-audience-input"))
    .not.toBeInTheDocument();

  const kind = screen.getByTestId("assignment-deliverable-kind");
  fireEvent.change(kind, { target: { value: "email_draft" } });
  const audience = screen.getByTestId("assignment-email-audience-input");
  expect(audience).toHaveAttribute("maxlength", "200");
  expect(audience).toHaveClass("text-base");
  expect(audience).toHaveAttribute(
    "placeholder",
    "For example, enterprise customers",
  );
  expect(screen.getByLabelText("Email audience")).toBe(audience);
  expect(screen.getByText(
    "Use the audience from the approved lesson. Recipients stay unchanged.",
  )).toBeInTheDocument();
  expect(screen.getByTestId("assignment-employee-decides-checkbox"))
    .toBeDisabled();

  fireEvent.change(audience, { target: { value: "  new buyers  " } });
  expect(audience).toHaveValue("  new buyers  ");

  fireEvent.change(kind, { target: { value: "document" } });
  expect(screen.queryByTestId("assignment-email-audience-input"))
    .not.toBeInTheDocument();

  fireEvent.change(kind, { target: { value: "email_draft" } });
  expect(screen.getByTestId("assignment-email-audience-input"))
    .toHaveValue("");

  fireEvent.change(kind, { target: { value: "document" } });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  expect(screen.queryByTestId("assignment-email-audience-input"))
    .not.toBeInTheDocument();
  expect(within(screen.getByTestId("assignment-deliverable-kind"))
    .queryByRole("option", { name: "Email draft" })).not.toBeInTheDocument();
});
test("employee catalog quote requires one selected source and omits stale lines outside catalog mode", async () => {
  const first = {
    dataset_name: "first-report",
    sheet: "Main",
    kind: "workbook",
    source: "onedrive",
    external_id: "first-1",
    source_version: "v1",
    columns: ["Item", "Price", "Currency"],
    numeric_columns: ["Price"],
  };
  const second = {
    dataset_name: "second-report",
    sheet: "Main",
    kind: "workbook",
    source: "onedrive",
    external_id: "second-1",
    source_version: "v1",
    columns: ["Item", "Price", "Currency"],
    numeric_columns: ["Price"],
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([first, second]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        first.dataset_name, first.sheet, first.source, first.external_id,
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Catalog quote with source validation" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  expect(screen.queryByTestId(
    "assignment-catalog-quote-confirmed-currency"))
    .not.toBeInTheDocument();
  const itemColumn = () => screen.getByTestId(
    "assignment-catalog-quote-item-column") as HTMLSelectElement;
  fireEvent.change(itemColumn(), { target: { value: "Item" } });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "USD" },
  });
  const start = screen.getByTestId("assignment-start-button");
  expect(start).toBeEnabled();

  const firstSource = screen.getByTestId(
    "assignment-source-checkbox-first-report",
  );
  const secondSource = screen.getByTestId(
    "assignment-source-checkbox-second-report",
  );
  fireEvent.click(secondSource);
  expect(start).toBeDisabled();
  expect(screen.getByTestId("assignment-catalog-quote-source-error"))
    .toHaveTextContent("Select exactly one source");
  await waitFor(() => expect(itemColumn()).toHaveValue(""));
  expect(itemColumn()).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByTestId("assignment-catalog-quote-item-column-error"))
    .toHaveTextContent("Choose an Item ID column");
  fireEvent.click(firstSource);
  await waitFor(() => expect(
    screen.queryByTestId("assignment-catalog-quote-source-error"))
    .not.toBeInTheDocument());
  expect(itemColumn()).toHaveValue("");
  expect(start).toBeDisabled();
  fireEvent.click(start);
  expect(apiClient.post).not.toHaveBeenCalled();
  fireEvent.change(itemColumn(), { target: { value: "Item" } });
  expect(start).toBeEnabled();

  fireEvent.click(firstSource);
  expect(start).toBeDisabled();
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  expect(screen.getByTestId("assignment-discover-checkbox")).toBeEnabled();
  expect(screen.queryByTestId("assignment-catalog-quote-lines"))
    .not.toBeInTheDocument();
  expect(start).toBeEnabled();
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body).not.toHaveProperty("quote_lines");
  expect(body).not.toHaveProperty("quote_item_column");
  expect(body).not.toHaveProperty("confirmed_price_currency");
  expect(body.requested_output).toBe("document");
  expect(body.authorized_actions).toEqual(["retrieve", "calculate"]);
  expect(body.sources).toHaveLength(2);
  expect(body).not.toHaveProperty("outbound");
  expect(body).not.toHaveProperty("wait");
  expect(body).not.toHaveProperty("standing_authority");
  expect(body).not.toHaveProperty("transport");
});


test("catalog quote without a clear currency header requires explicit currency confirmation", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "no-currency-prices-a",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "no-currency-a",
      source_version: "v1",
      columns: ["Item", "Price"],
      numeric_columns: ["Price"],
    },
    {
      dataset_name: "no-currency-prices-b",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "no-currency-b",
      source_version: "v1",
      columns: ["Sku", "Amount"],
      numeric_columns: ["Amount"],
    },
  ]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        "no-currency-prices-a", "Prices", "onedrive", "no-currency-a",
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote request against a no-currency price list" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  const start = screen.getByTestId("assignment-start-button");
  const confirmed = screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency");
  expect(confirmed).not.toBeChecked();
  expect(confirmed.closest("label")?.textContent).toContain("USD");
  expect(start).toBeDisabled();
  fireEvent.click(start);
  expect(apiClient.post).not.toHaveBeenCalled();

  fireEvent.click(confirmed);
  expect(start).toBeEnabled();
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "eur" },
  });
  await waitFor(() => expect(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency")).not.toBeChecked());
  expect(start).toBeDisabled();
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  expect(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency")).not.toBeChecked();
  expect(start).toBeDisabled();

  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));
  await waitFor(() => expect(start).toBeEnabled());
  const firstSource = screen.getByTestId(
    "assignment-source-checkbox-no-currency-prices-a");
  const secondSource = screen.getByTestId(
    "assignment-source-checkbox-no-currency-prices-b");
  fireEvent.click(secondSource);
  expect(screen.getByTestId("assignment-catalog-quote-source-error"))
    .toHaveTextContent("Select exactly one source");
  expect(start).toBeDisabled();
  expect(screen.queryByTestId(
    "assignment-catalog-quote-confirmed-currency"))
    .not.toBeInTheDocument();
  fireEvent.click(firstSource);
  const confirmedSecond = screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency");
  const itemColumnSecond = screen.getByTestId(
    "assignment-catalog-quote-item-column") as HTMLSelectElement;
  await waitFor(() => expect(itemColumnSecond).toHaveValue(""));
  expect(confirmedSecond).not.toBeChecked();
  expect(start).toBeDisabled();
  fireEvent.change(itemColumnSecond, { target: { value: "Sku" } });
  expect(start).toBeDisabled();
  fireEvent.click(confirmedSecond);
  await waitFor(() => expect(start).toBeEnabled());

  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Sku");
  expect(body.confirmed_price_currency).toBe("USD");
  expect(body.quote_lines).toEqual([{
    item_id: "WIDGET-1",
    quantity: "2",
    unit: "each",
    price_basis: "selling",
    pack_size: "1",
    currency: "USD",
  }]);
  expect(body.quote_lines[0]).not.toHaveProperty("confirmed_price_currency");
  expect(body).not.toHaveProperty("calculation");
  expect(body).not.toHaveProperty("outbound");
  expect(body).not.toHaveProperty("wait");
  expect(body).not.toHaveProperty("standing_authority");
  expect(body).not.toHaveProperty("transport");
});


test.each([
  "direct",
  "technical",
  "detail",
  "technical-detail",
] as const)(
  "employee objective connected-read 422 (%s) verifies discard and keeps the draft",
  async (shape) => {
    (apiClient.post as jest.Mock)
      .mockRejectedValueOnce(connectedReadPlanningError(shape))
      .mockImplementationOnce(async (_url, request) =>
        cancelledEmployeeLaunch(request));
    render(<AssignmentPanel />);
    await screen.findByTestId("assignment-start");
    fireEvent.change(screen.getByTestId("assignment-objective-input"), {
      target: { value: "Review the connected records" },
    });
    fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
    const start = screen.getByTestId("assignment-start-button");
    await waitFor(() => expect(start).toBeEnabled());
    fireEvent.click(start);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveFocus();
    expect(alert).toHaveTextContent("No records were read.");
    expect(screen.getByText("No records were read.").tagName).toBe("P");
    expect(alert).toHaveTextContent(
      "Your draft stays here. Return after choosing a model.",
    );
    const settingsLink = screen.getByRole("link", {
      name: "Open AI Settings (new tab)",
    });
    expect(settingsLink).toHaveAttribute("href", "/settings/ai");
    expect(settingsLink).toHaveAttribute("target", "_blank");
    expect(settingsLink).toHaveAttribute("rel", "noopener noreferrer");
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(2));
    const submit = (apiClient.post as jest.Mock).mock.calls[0];
    const discard = (apiClient.post as jest.Mock).mock.calls[1];
    expect(submit[0]).toBe("/api/assignments/from-objective");
    expect(discard[0]).toBe("/api/assignments/from-objective/cancel-launch");
    expect(discard[1]).toEqual(submit[1]);
    expect(discard[2]).toEqual({ timeout: 60000, retry: false });
    expect(readLaunchIntent(launchScope)).toBeNull();
    expect(screen.getByTestId("assignment-objective-input"))
      .toHaveValue("Review the connected records");
    expect(screen.queryByText(
      "An original task submission needs confirmation"))
      .not.toBeInTheDocument();
    expect(start).toBeEnabled();

    fireEvent.change(screen.getByTestId("assignment-objective-input"), {
      target: { value: "Review the connected records after choosing a model" },
    });
    await waitFor(() =>
      expect(screen.queryByRole("alert")).not.toBeInTheDocument(),
    );
    expect(
      screen.queryByRole("link", { name: "Open AI Settings (new tab)" }),
    ).not.toBeInTheDocument();
    expect(apiClient.post).toHaveBeenCalledTimes(2);
  }
);

test.each([
  ["a different status", 409, "connected_read_planning_unavailable"],
  ["a different code", 422, "another_error"],
])(
  "employee objective %s keeps pending without discarding",
  async (_label, status, code) => {
    (apiClient.post as jest.Mock)
      .mockRejectedValueOnce(connectedReadPlanningError("direct", status, code));
    render(<AssignmentPanel />);
    await screen.findByTestId("assignment-start");
    fireEvent.change(screen.getByTestId("assignment-objective-input"), {
      target: { value: "Keep this ambiguous request" },
    });
    fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
    const start = screen.getByTestId("assignment-start-button");
    await waitFor(() => expect(start).toBeEnabled());
    fireEvent.click(start);

    await screen.findByText("No records were read.");
    expect(apiClient.post).toHaveBeenCalledTimes(1);
    expect(readLaunchIntent(launchScope)).not.toBeNull();
    expect(screen.getByText(
      "An original task submission needs confirmation")).toBeInTheDocument();
    expect(start).toBeDisabled();
  }
);

test("employee objective connected-read 422 keeps pending when discard fails", async () => {
  (apiClient.post as jest.Mock)
    .mockRejectedValueOnce(connectedReadPlanningError("direct"))
    .mockRejectedValueOnce(new Error("cancellation unknown"));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Keep this request while cancellation is unknown" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);

  await screen.findByText("cancellation unknown");
  expect(apiClient.post).toHaveBeenCalledTimes(2);
  expect(readLaunchIntent(launchScope)).not.toBeNull();
  expect(screen.getByText(
    "An original task submission needs confirmation")).toBeInTheDocument();
  expect(start).toBeDisabled();
  expect(
    screen.queryByRole("link", { name: "Open AI Settings (new tab)" }),
  ).not.toBeInTheDocument();
});

test("employee objective connected-read 422 keeps pending when discard finds a task", async () => {
  (apiClient.post as jest.Mock)
    .mockRejectedValueOnce(connectedReadPlanningError("technical"))
    .mockImplementationOnce(async (_url, request) =>
      existingEmployeeLaunch(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Keep this request when the task already started" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);

  await screen.findByText("No records were read.");
  expect(apiClient.post).toHaveBeenCalledTimes(2);
  expect(readLaunchIntent(launchScope)).not.toBeNull();
  expect(screen.getByText(
    "An original task submission needs confirmation")).toBeInTheDocument();
  expect(start).toBeDisabled();
  expect(
    screen.queryByRole("link", { name: "Open AI Settings (new tab)" }),
  ).not.toBeInTheDocument();
});

test("answers an open prerequisite with the selected authorized source", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    employee_job: {
      ...detail.employee_job,
      business_outcome: {
        ...detail.employee_job.business_outcome,
        basis: "criteria_not_met",
      },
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
  const job = await screen.findByTestId("assignment-employee-job");
  expect(within(job).getByText("Waiting for your answer"))
    .toBeInTheDocument();
  const rawStatus = within(job).getByTestId(
    "assignment-outcome-raw-status");
  expect(rawStatus.tagName).toBe("DETAILS");
  expect(rawStatus).not.toHaveAttribute("open");
  expect(rawStatus).toHaveTextContent("unresolved · criteria_not_met");
  const answerSource = await screen.findByTestId(
    "assignment-answer-source-name");
  expect(answerSource).toHaveTextContent("supplier-invoices / Invoices");
  expect(answerSource).toHaveClass("[overflow-wrap:anywhere]");
  expect(answerSource.className).not.toContain("truncate");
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


test("a business decision question opens the real controls instead of a source", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "receipts",
    sheet: "Samples",
    kind: "workbook",
    source: "onedrive",
    external_id: "receipt-1",
    source_version: "v1",
  }]);
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    open_gaps: [{
      question_id: "q-decision",
      question: "Which receipt ID belongs to this business decision?",
      reason: "The business decision needs a receipt ID",
      next_retrieval: "ask the owner",
      resolver: "owner",
      kind: "business_decision",
    }],
    employee_job: {
      ...detail.employee_job,
      open_obligations: [{
        question_id: "q-decision",
        question: "Which receipt ID belongs to this business decision?",
        kind: "business_decision",
      }],
    },
  });
  render(<AssignmentPanel linkedRunId="run-1" />);
  const review = await screen.findByTestId("assignment-review-question");
  expect(review).toHaveTextContent("Review question");
  expect(screen.queryByTestId("assignment-answer-source-select"))
    .not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-use-source"))
    .not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-use-source-for-new-quote"))
    .not.toBeInTheDocument();

  const gap = document.getElementById(
    "assignment-question-q-decision") as HTMLElement;
  expect(gap).not.toBeNull();
  expect(within(gap).getByLabelText("Gap answer")).toBeInTheDocument();
  expect(gap).not.toHaveFocus();
  fireEvent.click(review);
  await waitFor(() => expect(gap).toHaveFocus());
});


test("an open gap does not repeat its reason as Next but keeps a distinct next step", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    open_gaps: [
      {
        question_id: "q-reason",
        question: "Which receipt applies?",
        reason: "missing receipt ID",
        next_retrieval: "  missing receipt ID  ",
        resolver: "owner",
        kind: "missing_evidence",
      },
      {
        question_id: "q-next",
        question: "Who approved the receipt?",
        reason: "missing approval",
        next_retrieval: "ask the owner",
        kind: "missing_evidence",
      },
    ],
  });
  render(<AssignmentPanel linkedRunId="run-1" />);
  await screen.findByTestId("assignment-detail");
  await waitFor(() => expect(
    document.getElementById("assignment-question-q-reason")).not.toBeNull());

  const repeated = document.getElementById(
    "assignment-question-q-reason") as HTMLElement;
  expect(repeated.textContent).not.toContain("Next:");
  expect(repeated.textContent?.match(/missing receipt ID/g)).toHaveLength(1);

  const distinct = document.getElementById(
    "assignment-question-q-next") as HTMLElement;
  expect(distinct.textContent).toContain(
    "missing approval · Next: ask the owner");
});


test("an open-question source choice stays independent of the new assignment draft", async () => {
  const selectedFileName =
    "quarterly-price-list-alpha-from-preferred-supplier-with-long-file-name.xlsx";
  const answerFileName =
    "quarterly-price-list-beta-from-alternate-supplier-with-long-file-name.xlsx";
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "price-list-a",
      sheet: "Prices",
      file_name: selectedFileName,
      kind: "workbook",
      source: "onedrive",
      external_id: "price-a",
      source_version: "v1",
      columns: ["Item", "Price", "Currency"],
      numeric_columns: ["Price"],
    },
    {
      dataset_name: "price-list-b",
      sheet: "Prices",
      file_name: answerFileName,
      kind: "workbook",
      source: "onedrive",
      external_id: "price-b",
      source_version: "v1",
      columns: ["Sku", "Amount", "Currency"],
      numeric_columns: ["Amount"],
    },
  ]);
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    employee_job: {
      ...detail.employee_job,
      open_obligations: [{
        question_id: "q-invoice",
        question: "Which authorized source contains the invoice?",
        kind: "missing_evidence",
      }],
    },
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-answer-source-select");
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  fireEvent.click(screen.getByTestId("assignment-quote-price-lookup-enabled"));
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-item-column"),
    { target: { value: "Item" } });
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-price-column"),
    { target: { value: "Price" } });
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-currency-column"),
    { target: { value: "Currency" } });

  expect(screen.getByTestId("assignment-source-select"))
    .toHaveValue(sourceOptionKey("price-list-a", "Prices", "onedrive", "price-a"));
  fireEvent.change(screen.getByTestId("assignment-answer-source-select"), {
    target: { value: sourceOptionKey("price-list-b", "Prices", "onedrive", "price-b") },
  });

  expect(screen.getByTestId("assignment-answer-source-select"))
    .toHaveValue(sourceOptionKey("price-list-b", "Prices", "onedrive", "price-b"));
  expect(screen.getByTestId("assignment-selected-source-name"))
    .toHaveTextContent(`${selectedFileName} / Prices`);
  expect(screen.getByTestId("assignment-answer-source-name"))
    .toHaveTextContent(`${answerFileName} / Prices`);
  expect(screen.getByTestId("assignment-source-select"))
    .toHaveValue(sourceOptionKey("price-list-a", "Prices", "onedrive", "price-a"));
  expect(screen.getByTestId(
    "assignment-quote-price-lookup-item-column")).toHaveValue("Item");
  expect(screen.getByTestId(
    "assignment-quote-price-lookup-price-column")).toHaveValue("Price");
  expect(screen.getByTestId(
    "assignment-quote-price-lookup-currency-column")).toHaveValue("Currency");
});


test("finding an older worksheet keeps selections, draft and row scope and does not launch", async () => {
  const current = {
    dataset_name: "current-report",
    sheet: "Current",
    kind: "workbook",
    source: "onedrive",
    external_id: "current-1",
    source_version: "v1",
    columns: ["Category", "Amount"],
    numeric_columns: ["Amount"],
  };
  const other = {
    dataset_name: "other-report",
    sheet: "Other",
    kind: "workbook",
    source: "onedrive",
    external_id: "other-1",
    source_version: "v1",
    columns: ["Category", "Amount"],
    numeric_columns: ["Amount"],
  };
  const older = {
    dataset_name: "older-report",
    sheet: "Archive",
    kind: "workbook",
    source: "onedrive",
    external_id: "older-1",
    source_version: "v1",
    columns: ["Category", "Amount"],
    numeric_columns: ["Amount"],
  };
  (listAssignmentSources as jest.Mock)
    .mockResolvedValueOnce([current, other])
    .mockResolvedValueOnce([older]);
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    employee_job: {
      ...detail.employee_job,
      open_obligations: [{
        question_id: "q-source",
        question: "Which source contains the older invoice?",
        kind: "missing_evidence",
      }],
    },
  });
  render(<AssignmentPanel />);
  const sourceSelect = await screen.findByTestId("assignment-source-select");
  await waitFor(() =>
    expect(sourceSelect).toHaveValue(sourceOptionKey("current-report", "Current", "onedrive", "current-1")));
  fireEvent.change(sourceSelect, {
    target: { value: sourceOptionKey("other-report", "Other", "onedrive", "other-1") },
  });
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Keep this draft" },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "presentation" },
  });
  fireEvent.change(screen.getByTestId("assignment-measure-select"), {
    target: { value: "Amount" },
  });
  fireEvent.change(screen.getByTestId("assignment-row-scope-column"), {
    target: { value: "Category" },
  });
  fireEvent.change(screen.getByTestId("assignment-row-scope-value"), {
    target: { value: "Travel" },
  });
  const answerSelect = await screen.findByTestId(
    "assignment-answer-source-select");
  fireEvent.change(answerSelect, {
    target: { value: sourceOptionKey("other-report", "Other", "onedrive", "other-1") },
  });

  expect(listAssignmentSources).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByTestId("assignment-source-query"), {
    target: { value: "older" },
  });
  fireEvent.click(screen.getByTestId("assignment-source-search"));

  await waitFor(() => expect(within(sourceSelect).getByRole(
    "option", { name: /older-report/ })).toBeInTheDocument());
  expect(screen.getByTestId("assignment-source-search-status").textContent)
    .toContain("Choose a result in the source lists below");
  expect((listAssignmentSources as jest.Mock).mock.calls[1]).toEqual(["older"]);
  expect(sourceSelect).toHaveValue(sourceOptionKey("other-report", "Other", "onedrive", "other-1"));
  expect(screen.getByTestId("assignment-objective-input"))
    .toHaveValue("Keep this draft");
  expect(screen.getByTestId("assignment-deliverable-kind"))
    .toHaveValue("presentation");
  expect(screen.getByTestId("assignment-measure-select")).toHaveValue("Amount");
  expect(screen.getByTestId("assignment-row-scope-column"))
    .toHaveValue("Category");
  expect(screen.getByTestId("assignment-row-scope-value"))
    .toHaveValue("Travel");
  expect(answerSelect).toHaveValue(sourceOptionKey("other-report", "Other", "onedrive", "other-1"));
  expect(listAssignmentSources).toHaveBeenCalledTimes(2);
  expect(apiClient.post).not.toHaveBeenCalled();
  expect(addAssignmentSource).not.toHaveBeenCalled();
});

test("source search appends unique results to every source picker in order", async () => {
  const first = {
    dataset_name: "first-report",
    sheet: "Main",
    kind: "workbook",
    source: "onedrive",
    external_id: "first-1",
    source_version: "v1",
  };
  const second = {
    dataset_name: "second-report",
    sheet: "Main",
    kind: "workbook",
    source: "onedrive",
    external_id: "second-1",
    source_version: "v1",
  };
  const found = {
    dataset_name: "found-report",
    sheet: "Old",
    kind: "workbook",
    source: "onedrive",
    external_id: "found-1",
    source_version: "v1",
  };
  (listAssignmentSources as jest.Mock)
    .mockResolvedValueOnce([first, second])
    .mockResolvedValueOnce([first, found]);
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    employee_job: {
      ...detail.employee_job,
      open_obligations: [{
        question_id: "q-source",
        question: "Which source contains the invoice?",
        kind: "missing_evidence",
      }],
    },
  });
  const optionValues = (select: HTMLElement) =>
    within(select).getAllByRole("option").map(
      (option) => (option as HTMLOptionElement).value);
  const checklistLabels = (checklist: HTMLElement) =>
    within(checklist).getAllByRole("checkbox").map(
      (checkbox) => checkbox.closest("label")?.textContent?.trim() || "");

  render(<AssignmentPanel />);
  const sourceSelect = await screen.findByTestId("assignment-source-select");
  await waitFor(() => expect(optionValues(sourceSelect)).toEqual([
    sourceOptionKey("first-report", "Main", "onedrive", "first-1"), sourceOptionKey("second-report", "Main", "onedrive", "second-1"),
  ]));
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  const checklist = await screen.findByTestId("assignment-source-checklist");
  expect(checklistLabels(checklist)).toEqual([
    "first-report / Main", "second-report / Main",
  ]);

  fireEvent.change(screen.getByTestId("assignment-source-query"), {
    target: { value: "found" },
  });
  fireEvent.click(screen.getByTestId("assignment-source-search"));
  await screen.findByText(/Found 2 matching sources/);

  expect(checklistLabels(checklist)).toEqual([
    "first-report / Main", "second-report / Main", "found-report / Old",
  ]);
  expect(within(checklist).getAllByRole("checkbox").map(
    (checkbox) => (checkbox as HTMLInputElement).checked,
  )).toEqual([true, false, false]);
  expect(screen.getByTestId("assignment-answer-source-select"))
    .toHaveValue(sourceOptionKey("first-report", "Main", "onedrive", "first-1"));
  expect(optionValues(
    screen.getByTestId("assignment-answer-source-select"))).toEqual([
    sourceOptionKey("first-report", "Main", "onedrive", "first-1"), sourceOptionKey("second-report", "Main", "onedrive", "second-1"), sourceOptionKey("found-report", "Old", "onedrive", "found-1"),
  ]);
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  const primary = await screen.findByTestId("assignment-source-select");
  expect(primary).toHaveValue(sourceOptionKey("first-report", "Main", "onedrive", "first-1"));
  expect(optionValues(primary)).toEqual([
    sourceOptionKey("first-report", "Main", "onedrive", "first-1"), sourceOptionKey("second-report", "Main", "onedrive", "second-1"), sourceOptionKey("found-report", "Old", "onedrive", "found-1"),
  ]);
  expect(listAssignmentSources).toHaveBeenCalledTimes(2);
});

test("employee decides keeps a non-first guided source for the checklist, formula picker, and outgoing sources", async () => {
  const first = {
    dataset_name: "first-workbook",
    sheet: "First",
    file_name: "First.xlsx",
    kind: "workbook",
    source: "zoho_workdrive",
    external_id: "first-1",
    source_version: "v1",
    columns: ["FirstColumn", "__sheet_row"],
  };
  const second = {
    dataset_name: "second-workbook",
    sheet: "Second",
    file_name: "Second.xlsx",
    kind: "workbook",
    source: "zoho_workdrive",
    external_id: "second-1",
    source_version: "v1",
    columns: ["SecondFreight", "SecondQuantity", "__sheet_row"],
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([first, second]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  const sourceSelect = await screen.findByTestId(
    "assignment-source-select") as HTMLSelectElement;
  const firstKey = sourceOptionKey(
    first.dataset_name, first.sheet, first.source, first.external_id);
  const secondKey = sourceOptionKey(
    second.dataset_name, second.sheet, second.source, second.external_id);
  await waitFor(() => expect(sourceSelect).toHaveValue(firstKey));
  fireEvent.change(sourceSelect, { target: { value: secondKey } });
  expect(sourceSelect).toHaveValue(secondKey);
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Use the chosen worksheet" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));

  const checklist = within(screen.getByTestId("assignment-source-checklist"));
  expect(checklist.getByRole("checkbox", { name: /First\.xlsx/ }))
    .not.toBeChecked();
  expect(checklist.getByRole("checkbox", { name: /Second\.xlsx/ }))
    .toBeChecked();
  const fields = await screen.findByTestId("assignment-formula-setup");
  fireEvent.click(within(fields).getByText("Workbook formula (optional)"));
  expect(within(within(fields).getByLabelText("Formula column"))
    .getAllByRole("option").map((option) => option.textContent))
    .toEqual(["Choose a formula column", "SecondFreight", "SecondQuantity"]);

  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.sources).toHaveLength(1);
  expect(body.sources).toEqual([
    expect.objectContaining({
      dataset_name: "second-workbook",
      sheet: "Second",
      external_id: "second-1",
    }),
  ]);
});

test("employee source multi-selection survives toggles until the guided source changes", async () => {
  const a = {
    dataset_name: "spring",
    sheet: "Main",
    kind: "workbook",
    source: "onedrive",
    external_id: "first",
    source_version: "v1",
  };
  const b = { ...a, dataset_name: "summer", external_id: "second" };
  const c = { ...a, dataset_name: "autumn", external_id: "third" };
  (listAssignmentSources as jest.Mock).mockResolvedValue([a, b, c]);
  render(<AssignmentPanel />);
  const sourceSelect = await screen.findByTestId(
    "assignment-source-select") as HTMLSelectElement;
  const keyFor = (source: typeof a) => sourceOptionKey(
    source.dataset_name, source.sheet, source.source, source.external_id);
  const checkbox = (name: string) => screen.getByTestId(
    `assignment-source-checkbox-${name}`) as HTMLInputElement;
  const employeeToggle = () => screen.getByTestId(
    "assignment-employee-decides-checkbox");
  await waitFor(() => expect(sourceSelect).toHaveValue(keyFor(a)));

  fireEvent.change(sourceSelect, { target: { value: keyFor(b) } });
  fireEvent.click(employeeToggle());
  expect(checkbox("spring")).not.toBeChecked();
  expect(checkbox("summer")).toBeChecked();
  expect(checkbox("autumn")).not.toBeChecked();

  fireEvent.click(checkbox("autumn"));
  fireEvent.click(employeeToggle());
  fireEvent.click(employeeToggle());
  expect(checkbox("spring")).not.toBeChecked();
  expect(checkbox("summer")).toBeChecked();
  expect(checkbox("autumn")).toBeChecked();

  fireEvent.click(employeeToggle());
  const guidedSelect = await screen.findByTestId(
    "assignment-source-select") as HTMLSelectElement;
  expect(guidedSelect).toHaveValue(keyFor(b));
  fireEvent.change(guidedSelect, { target: { value: keyFor(c) } });
  fireEvent.click(employeeToggle());
  expect(checkbox("spring")).not.toBeChecked();
  expect(checkbox("summer")).not.toBeChecked();
  expect(checkbox("autumn")).toBeChecked();
});

test("employee decides does not inject a guided source that disappeared from the catalog", async () => {
  const a = {
    dataset_name: "spring",
    sheet: "Main",
    kind: "workbook",
    source: "onedrive",
    external_id: "first",
    source_version: "v1",
  };
  const b = { ...a, dataset_name: "summer", external_id: "second" };
  (listAssignmentSources as jest.Mock)
    .mockResolvedValueOnce([a, b])
    .mockResolvedValue([a]);
  render(<AssignmentPanel />);
  const sourceSelect = await screen.findByTestId(
    "assignment-source-select") as HTMLSelectElement;
  const keyFor = (source: typeof a) => sourceOptionKey(
    source.dataset_name, source.sheet, source.source, source.external_id);
  await waitFor(() => expect(sourceSelect).toHaveValue(keyFor(a)));
  fireEvent.change(sourceSelect, { target: { value: keyFor(b) } });
  fireEvent.click(screen.getByRole("button", { name: /refresh data/i }));
  await waitFor(() => expect(listAssignmentSources).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(
    screen.getByRole("button", { name: /refresh data/i })).toBeEnabled());
  expect(sourceSelect).toHaveValue("");

  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Keep the available source" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  expect(screen.getByTestId("assignment-source-checkbox-spring")).toBeChecked();
  expect(screen.queryByText(/Some selected sources are no longer available/i))
    .not.toBeInTheDocument();
  await waitFor(() => expect(
    screen.getByTestId("assignment-start-button")).toBeEnabled());
});

test("same-named sources stay distinct across search, labels, selection and checklist", async () => {
  const fileName = "shared-price-list.xlsx";
  const first = {
    dataset_name: "shared-price-list",
    sheet: "Prices",
    file_name: fileName,
    kind: "workbook",
    source: "onedrive",
    external_id: "price-a",
    source_version: "v1",
    columns: ["Item", "Price", "Currency"],
    numeric_columns: ["Price"],
  };
  const second = {
    ...first,
    external_id: "price-b",
  };
  (listAssignmentSources as jest.Mock)
    .mockResolvedValueOnce([first])
    .mockResolvedValueOnce([second]);
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    employee_job: {
      ...detail.employee_job,
      open_obligations: [{
        question_id: "q-source",
        question: "Which source contains the price?",
        kind: "missing_evidence",
      }],
    },
  });
  (addAssignmentSource as jest.Mock).mockResolvedValue({
    status: "applied", resolved_question_ids: ["q-source"],
  });
  const firstKey = sourceOptionKey(
    first.dataset_name, first.sheet, first.source, first.external_id);
  const secondKey = sourceOptionKey(
    second.dataset_name, second.sheet, second.source, second.external_id);
  const optionValues = (select: HTMLElement) =>
    within(select).getAllByRole("option").map(
      (option) => (option as HTMLOptionElement).value);
  const optionLabels = (select: HTMLElement) =>
    within(select).getAllByRole("option").map(
      (option) => option.textContent?.trim() || "");

  render(<AssignmentPanel />);
  const sourceSelect = await screen.findByTestId("assignment-source-select");
  await waitFor(() => expect(sourceSelect).toHaveValue(firstKey));

  fireEvent.change(screen.getByTestId("assignment-source-query"), {
    target: { value: "price-b" },
  });
  fireEvent.click(screen.getByTestId("assignment-source-search"));

  await waitFor(() => expect(optionValues(sourceSelect)).toEqual([
    firstKey, secondKey,
  ]));
  const labels = optionLabels(sourceSelect);
  expect(labels).toHaveLength(2);
  expect(labels[0]).not.toBe(labels[1]);
  expect(labels[0]).toContain(fileName);
  expect(labels[1]).toContain(fileName);

  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  const checklist = await screen.findByTestId("assignment-source-checklist");
  const checkboxes = within(checklist).getAllByRole("checkbox");
  expect(checkboxes).toHaveLength(2);
  expect(checkboxes[0]).toBeChecked();
  expect(checkboxes[1]).not.toBeChecked();
  fireEvent.click(checkboxes[1]);
  expect(checkboxes[0]).toBeChecked();
  expect(checkboxes[1]).toBeChecked();
  fireEvent.click(checkboxes[0]);
  expect(checkboxes[0]).not.toBeChecked();
  expect(checkboxes[1]).toBeChecked();

  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  await screen.findByTestId("assignment-source-select");
  const answerSelect = screen.getByTestId("assignment-answer-source-select");
  expect(optionValues(answerSelect)).toEqual([firstKey, secondKey]);
  fireEvent.change(answerSelect, { target: { value: secondKey } });
  expect(answerSelect).toHaveValue(secondKey);
  fireEvent.click(screen.getByTestId("assignment-use-source"));
  await waitFor(() => expect(addAssignmentSource).toHaveBeenCalledWith(
    "run-1",
    expect.objectContaining({
      dataset_name: "shared-price-list",
      sheet: "Prices",
      source: "onedrive",
      external_id: "price-b",
      source_version: "v1",
    }),
    expect.stringContaining("open question"),
  ));
  expect((addAssignmentSource as jest.Mock).mock.calls[0][1].external_id)
    .toBe("price-b");
});

test("source search with no matches explains the result and keeps existing options", async () => {
  const current = {
    dataset_name: "current-report",
    sheet: "Current",
    kind: "workbook",
    source: "onedrive",
    external_id: "current-1",
    source_version: "v1",
  };
  (listAssignmentSources as jest.Mock)
    .mockResolvedValueOnce([current])
    .mockResolvedValueOnce([]);
  render(<AssignmentPanel />);
  const sourceSelect = await screen.findByTestId("assignment-source-select");
  await waitFor(() =>
    expect(within(sourceSelect).getAllByRole("option")).toHaveLength(1));

  fireEvent.change(screen.getByTestId("assignment-source-query"), {
    target: { value: "absent" },
  });
  fireEvent.click(screen.getByTestId("assignment-source-search"));

  const status = await screen.findByTestId(
    "assignment-source-search-status");
  await waitFor(() => expect(status.textContent).toContain(
    'No files or sheets matched "absent".'));
  expect(status.textContent).toContain("Existing source options are unchanged.");
  expect(within(sourceSelect).getAllByRole("option")).toHaveLength(1);
  expect(sourceSelect).toHaveValue(sourceOptionKey("current-report", "Current", "onedrive", "current-1"));
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("source search errors keep existing options and do not launch", async () => {
  const current = {
    dataset_name: "current-report",
    sheet: "Current",
    kind: "workbook",
    source: "onedrive",
    external_id: "current-1",
    source_version: "v1",
  };
  (listAssignmentSources as jest.Mock)
    .mockResolvedValueOnce([current])
    .mockRejectedValueOnce(new Error("Source search unavailable"));
  render(<AssignmentPanel />);
  const sourceSelect = await screen.findByTestId("assignment-source-select");
  await waitFor(() =>
    expect(sourceSelect).toHaveValue(sourceOptionKey("current-report", "Current", "onedrive", "current-1")));

  fireEvent.change(screen.getByTestId("assignment-source-query"), {
    target: { value: "older" },
  });
  fireEvent.click(screen.getByTestId("assignment-source-search"));

  const searchError = await screen.findByTestId(
    "assignment-source-search-error");
  expect(searchError.textContent).toContain("Source search unavailable");
  expect(searchError.textContent).toContain(
    "Existing source options are unchanged.");
  expect(within(sourceSelect).getAllByRole("option")).toHaveLength(1);
  expect(sourceSelect).toHaveValue(sourceOptionKey("current-report", "Current", "onedrive", "current-1"));
  expect(apiClient.post).not.toHaveBeenCalled();
  expect(addAssignmentSource).not.toHaveBeenCalled();
});

test("a late obsolete source query does not merge after a newer search", async () => {
  const current = {
    dataset_name: "current-report",
    sheet: "Current",
    kind: "workbook",
    source: "onedrive",
    external_id: "current-1",
    source_version: "v1",
  };
  const oldFound = {
    dataset_name: "old-found",
    sheet: "Old",
    kind: "workbook",
    source: "onedrive",
    external_id: "old-found-1",
    source_version: "v1",
  };
  const newFound = {
    dataset_name: "new-found",
    sheet: "New",
    kind: "workbook",
    source: "onedrive",
    external_id: "new-found-1",
    source_version: "v1",
  };
  let resolveOld!: (rows: any[]) => void;
  let resolveNew!: (rows: any[]) => void;
  (listAssignmentSources as jest.Mock)
    .mockResolvedValueOnce([current])
    .mockReturnValueOnce(new Promise<any[]>((resolve) => { resolveOld = resolve; }))
    .mockReturnValueOnce(new Promise<any[]>((resolve) => { resolveNew = resolve; }));
  const optionValues = (select: HTMLElement) =>
    within(select).getAllByRole("option").map(
      (option) => (option as HTMLOptionElement).value);

  render(<AssignmentPanel />);
  const sourceSelect = await screen.findByTestId("assignment-source-select");
  await waitFor(() =>
    expect(sourceSelect).toHaveValue(sourceOptionKey("current-report", "Current", "onedrive", "current-1")));
  const query = screen.getByTestId("assignment-source-query");
  fireEvent.change(query, { target: { value: "old" } });
  fireEvent.click(screen.getByTestId("assignment-source-search"));
  fireEvent.change(query, { target: { value: "new" } });
  fireEvent.click(screen.getByTestId("assignment-source-search"));

  await act(async () => { resolveNew([newFound]); });
  await waitFor(() => expect(optionValues(sourceSelect)).toEqual([
    sourceOptionKey("current-report", "Current", "onedrive", "current-1"), sourceOptionKey("new-found", "New", "onedrive", "new-found-1"),
  ]));
  await act(async () => { resolveOld([oldFound]); });
  expect(optionValues(sourceSelect)).toEqual([
    sourceOptionKey("current-report", "Current", "onedrive", "current-1"), sourceOptionKey("new-found", "New", "onedrive", "new-found-1"),
  ]);
  expect((listAssignmentSources as jest.Mock).mock.calls.slice(1))
    .toEqual([["old"], ["new"]]);
});

test("a delayed source search cannot re-add results after Refresh data", async () => {
  const current = {
    dataset_name: "current-report",
    sheet: "Current",
    kind: "workbook",
    source: "onedrive",
    external_id: "current-1",
    source_version: "v1",
  };
  const refreshed = {
    dataset_name: "refreshed-report",
    sheet: "Current",
    kind: "workbook",
    source: "onedrive",
    external_id: "refreshed-1",
    source_version: "v2",
  };
  const staleFound = {
    dataset_name: "stale-found",
    sheet: "Old",
    kind: "workbook",
    source: "onedrive",
    external_id: "stale-found-1",
    source_version: "v1",
  };
  let resolveSearch!: (rows: any[]) => void;
  (listAssignmentSources as jest.Mock)
    .mockResolvedValueOnce([current])
    .mockReturnValueOnce(new Promise<any[]>((resolve) => { resolveSearch = resolve; }))
    .mockResolvedValueOnce([refreshed]);
  const optionValues = (select: HTMLElement) =>
    within(select).getAllByRole("option").map(
      (option) => (option as HTMLOptionElement).value);

  render(<AssignmentPanel />);
  const sourceSelect = await screen.findByTestId("assignment-source-select");
  await waitFor(() =>
    expect(sourceSelect).toHaveValue(sourceOptionKey("current-report", "Current", "onedrive", "current-1")));
  fireEvent.change(screen.getByTestId("assignment-source-query"), {
    target: { value: "stale" },
  });
  fireEvent.click(screen.getByTestId("assignment-source-search"));
  fireEvent.click(screen.getByRole("button", { name: "Refresh data" }));

  await waitFor(() => expect(optionValues(sourceSelect)).toEqual([
    "",
    sourceOptionKey("refreshed-report", "Current", "onedrive", "refreshed-1"),
  ]));
  expect(sourceSelect).toHaveValue("");
  await act(async () => { resolveSearch([staleFound]); });
  expect(optionValues(sourceSelect)).toEqual(["", sourceOptionKey("refreshed-report", "Current", "onedrive", "refreshed-1")]);
  expect(sourceSelect).toHaveValue("");
});


test("a verified price lookup gap chooses its source for a new quote without launching", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "price-list-a",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "price-a",
      source_version: "v1",
      columns: ["Item", "Price", "Currency"],
      numeric_columns: ["Price"],
    },
    {
      dataset_name: "price-list-b",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "price-b",
      source_version: "v2",
      columns: ["Sku", "Amount", "Currency"],
      numeric_columns: ["Amount"],
    },
  ]);
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    employee_job: {
      ...detail.employee_job,
      open_obligations: [{
        question_id: "q-price",
        question: "Which source should the new quote use?",
        kind: "missing_evidence",
      }],
    },
    open_gaps: [{
      question_id: "q-price",
      question: "Which source should the new quote use?",
      reason: "the quote prices are pinned to the original source version",
      kind: "missing_evidence",
      concept: "verified_price_lookup",
    }],
  });
  render(<AssignmentPanel />);
  const answerSource = await screen.findByTestId(
    "assignment-answer-source-select");
  fireEvent.change(answerSource, {
    target: { value: sourceOptionKey("price-list-b", "Prices", "onedrive", "price-b") },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  fireEvent.click(screen.getByTestId("assignment-quote-price-lookup-enabled"));
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-item-column"),
    { target: { value: "Item" } });
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-price-column"),
    { target: { value: "Price" } });
  fireEvent.change(
    screen.getByTestId("assignment-quote-price-lookup-currency-column"),
    { target: { value: "Currency" } });

  const guidance = screen.getByTestId(
    "assignment-verified-price-lookup-guidance");
  expect(guidance.textContent).toContain(
    "This quote uses the original price sheet.");
  expect(guidance.textContent).toContain(
    "This resets price mappings, delivery settings and any correction link in the start form.");
  expect(guidance.textContent).toContain(
    "Check all items and terms before starting.");
  expect(guidance.textContent).toContain(
    "The original quote stays waiting.");
  expect(screen.queryByTestId("assignment-use-source"))
    .not.toBeInTheDocument();
  const choose = screen.getByTestId("assignment-use-source-for-new-quote");
  expect(choose).toHaveTextContent("Choose this source for a new quote");

  fireEvent.click(choose);

  const newSource = screen.getByTestId("assignment-source-select");
  expect(newSource).toHaveValue(sourceOptionKey("price-list-b", "Prices", "onedrive", "price-b"));
  expect(newSource).toHaveFocus();
  expect(screen.getByTestId(
    "assignment-quote-price-lookup-item-column")).toHaveValue("");
  expect(screen.getByTestId(
    "assignment-quote-price-lookup-price-column")).toHaveValue("");
  expect(screen.getByTestId(
    "assignment-quote-price-lookup-currency-column")).toHaveValue("");
  expect(screen.getByTestId("assignment-answer-source-select"))
    .toHaveValue(sourceOptionKey("price-list-b", "Prices", "onedrive", "price-b"));
  expect(addAssignmentSource).not.toHaveBeenCalled();
  expect(cancelAssignment).not.toHaveBeenCalled();
  expect(apiClient.post).not.toHaveBeenCalled();
});


test("verified price gap keeps its reason, hides answer controls, and leaves an ordinary gap answer working", async () => {
  const pinnedReason =
    "the quote is pinned to the verified price sheet and terms";
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    task_version: 9,
    can_assign_question_recipient: true,
    employee_job: {
      ...detail.employee_job,
      open_obligations: [{
        question_id: "q-price",
        question: "Which price should the new quote use?",
        kind: "missing_evidence",
      }],
    },
    open_gaps: [
      {
        question_id: "q-price",
        question: "Which price should the new quote use?",
        reason: pinnedReason,
        kind: "missing_evidence",
        concept: "verified_price_lookup",
        next_retrieval: "read the pinned sheet",
        resolver: "owner",
        recipient_binding: { member: "owner-1" },
      },
      {
        question_id: "q-expiry",
        question: "What expiry applies?",
        reason: "missing expiry",
        kind: "missing_evidence",
        next_retrieval: "ask the owner",
        resolver: "owner",
      },
    ],
  });
  render(<AssignmentPanel linkedRunId="run-1" />);
  const panel = await screen.findByTestId("assignment-detail");

  expect(within(panel).getByTestId(
    "assignment-verified-price-lookup-reason").textContent)
    .toContain(pinnedReason);
  expect(within(panel).getByTestId(
    "assignment-verified-price-lookup-guidance").textContent)
    .toContain("This quote uses the original price sheet.");
  expect(within(panel).getByTestId(
    "assignment-use-source-for-new-quote")).toBeInTheDocument();

  const pinned = document.getElementById(
    "assignment-question-q-price") as HTMLElement;
  expect(pinned).not.toBeNull();
  expect(pinned).toHaveTextContent("Which price should the new quote use?");
  expect(pinned).toHaveTextContent(pinnedReason);
  expect(pinned).toHaveTextContent("Routed to a workspace member");
  expect(within(pinned).getByTestId(
    "assignment-verified-price-lookup-gap-note").textContent)
    .toContain("Typed answers cannot change the price or quantity.");
  expect(pinned.querySelectorAll("input, select, textarea, button"))
    .toHaveLength(0);

  const ordinary = document.getElementById(
    "assignment-question-q-expiry") as HTMLElement;
  expect(ordinary).not.toBeNull();
  expect(within(ordinary).getByRole("button", { name: "Ask in app" }))
    .toBeInTheDocument();
  fireEvent.change(within(ordinary).getByLabelText("Gap answer"), {
    target: { value: "2027-01-01" },
  });
  fireEvent.click(within(ordinary).getByRole("button", {
    name: /Resolve gap: What expiry applies/i,
  }));
  await waitFor(() => expect(resolveAssignmentGap).toHaveBeenCalledWith(
    "run-1", "q-expiry", "2027-01-01",
  ));

  expect(resolveAssignmentGap).not.toHaveBeenCalledWith(
    "run-1", "q-price", expect.anything());
  expect(addAssignmentSource).not.toHaveBeenCalled();
  expect(assignQuestionRecipient).not.toHaveBeenCalled();
  expect(cancelAssignment).not.toHaveBeenCalled();
  expect(apiClient.post).not.toHaveBeenCalled();
});


test("authorized tax hold gap shows one readable status card with dark styling while an unrelated gap stays answerable", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    task_version: 9,
    can_assign_question_recipient: true,
    open_gaps: [
      {
        question_id: "q-tax",
        question: "Which authorized tax terms apply to this catalog quote?",
        reason: "this catalog quote is blocked without authorized tax terms",
        kind: "missing_evidence",
        concept: "quote_tax",
        next_retrieval: "obtain approved teaching terms",
        resolver: "owner",
        inputs: {
          requires_authorized_tax_terms: true,
        },
      },
      {
        question_id: "q-expiry",
        question: "What expiry applies?",
        reason: "missing expiry",
        kind: "missing_evidence",
        next_retrieval: "ask the owner",
        resolver: "owner",
      },
    ],
  });
  render(<AssignmentPanel linkedRunId="run-1" />);
  await screen.findByTestId("assignment-detail");

  const hold = document.getElementById(
    "assignment-question-q-tax") as HTMLElement;
  expect(hold).not.toBeNull();
  expect(hold).toHaveAttribute("data-testid", "assignment-quote-tax-hold-gap");
  expect(hold).toHaveAttribute("tabindex", "-1");
  expect(within(hold).getAllByRole("status")).toHaveLength(1);
  expect(within(hold).getAllByTestId("assignment-quote-tax-hold-note"))
    .toHaveLength(1);
  const notice = within(hold).getByTestId("assignment-quote-tax-hold-note");
  expect(notice).toHaveAttribute("role", "status");
  expect(notice).toHaveTextContent("Quote on hold");
  expect(notice).toHaveTextContent(
    "This quote needs approved tax instructions. A typed reply cannot change the calculation.",
  );
  expect(notice).toHaveTextContent(
    "For a before-tax estimate, start a new Catalog quote and select “Quote before tax”. If tax must be included, ask your mentor for approved teaching terms.",
  );
  expect(notice).not.toHaveTextContent(
    "Which authorized tax terms apply to this catalog quote?");
  expect(notice).not.toHaveTextContent(
    "this catalog quote is blocked without authorized tax terms");
  expect(notice).not.toHaveTextContent("cannot be resolved with a typed reply");
  expect(notice).not.toHaveTextContent("only when explicitly requested");
  expect(notice).not.toHaveTextContent("Otherwise, obtain approved teaching terms");
  expect(hold).not.toHaveTextContent(
    "Which authorized tax terms apply to this catalog quote?");
  expect(hold).not.toHaveTextContent(
    "this catalog quote is blocked without authorized tax terms");
  expect(hold).not.toHaveTextContent(
    "This quote requires authorized tax terms");
  expect(notice).toHaveClass(
    "rounded-lg",
    "border",
    "border-amber-300",
    "bg-amber-50",
    "p-3",
    "text-base",
    "leading-7",
    "text-amber-950",
    "dark:border-amber-700",
    "dark:bg-amber-950/40",
    "dark:text-amber-50",
    "sm:p-4",
  );
  expect(notice.className).not.toContain("text-[10px]");
  expect(hold.querySelectorAll("input, select, textarea, button"))
    .toHaveLength(0);
  expect(within(hold).queryByText("Workspace member email"))
    .not.toBeInTheDocument();
  expect(within(hold).queryByText("Ask in app")).not.toBeInTheDocument();
  expect(within(hold).queryByText("Routed to a workspace member"))
    .not.toBeInTheDocument();

  const ordinary = document.getElementById(
    "assignment-question-q-expiry") as HTMLElement;
  expect(ordinary).not.toBeNull();
  expect(within(ordinary).getByRole("button", { name: "Ask in app" }))
    .toBeInTheDocument();
  fireEvent.change(within(ordinary).getByLabelText("Gap answer"), {
    target: { value: "2027-01-01" },
  });
  fireEvent.click(within(ordinary).getByRole("button", {
    name: /Resolve gap: What expiry applies/i,
  }));
  await waitFor(() => expect(resolveAssignmentGap).toHaveBeenCalledWith(
    "run-1", "q-expiry", "2027-01-01",
  ));
  expect(resolveAssignmentGap).not.toHaveBeenCalledWith(
    "run-1", "q-tax", expect.anything());
  expect(assignQuestionRecipient).not.toHaveBeenCalled();
  expect(addAssignmentSource).not.toHaveBeenCalled();
  expect(cancelAssignment).not.toHaveBeenCalled();
  expect(apiClient.post).not.toHaveBeenCalled();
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

test("guided artifact content rejection opens Advanced, focuses the field, and keeps the draft for retry", async () => {
  const originalScrollIntoView = Object.getOwnPropertyDescriptor(
    HTMLElement.prototype,
    "scrollIntoView",
  );
  const scrollIntoView = jest.fn();
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
    configurable: true,
    writable: true,
    value: scrollIntoView,
  });
  try {
    const rejection: any = new Error("Artifact content is required before starting.");
    rejection.response = {
      status: 409,
      data: {
        error: "artifact_content_required",
        message: "Artifact content is required before starting.",
        clarifications: [{ missing: ["content"] }],
      },
    };
    (apiClient.post as jest.Mock)
      .mockRejectedValueOnce(rejection)
      .mockImplementationOnce(async (_url, request) => launchResult(request));
    render(<AssignmentPanel />);
    fireEvent.change(screen.getByTestId("assignment-objective-input"), {
      target: { value: "Guided report that needs artifact content" },
    });
    const start = screen.getByTestId("assignment-start-button");
    await waitFor(() => expect(start).toBeEnabled());
    fireEvent.click(start);

    const inlineError = await screen.findByTestId(
      "assignment-artifact-content-error",
    );
    const content = screen.getByLabelText("Artifact content");
    const advanced = screen.getByTestId(
      "assignment-advanced",
    ) as HTMLDetailsElement;
    await waitFor(() => expect(content).toHaveFocus());
    expect(advanced.open).toBe(true);
    expect(inlineError).toHaveTextContent(
      "Add the text for this document, then start again.",
    );
    expect(inlineError).toHaveAttribute("role", "alert");
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.getAllByText(
      "Add the text for this document, then start again.",
    )).toHaveLength(1);
    expect(content).toHaveAttribute("aria-invalid", "true");
    expect(content).toHaveAttribute("aria-describedby", inlineError.id);
    expect(document.getElementById(inlineError.id)).toBe(inlineError);
    expect(scrollIntoView).toHaveBeenCalledWith({ block: "center" });
    const errorDetails = screen.getByTestId(
      "assignment-artifact-content-error-details",
    ) as HTMLDetailsElement;
    expect(errorDetails.open).toBe(false);
    expect(errorDetails).toHaveTextContent(
      "Artifact content is required before starting. (missing content)",
    );
    expect(screen.queryByText(/Enter artifact content under Advanced/))
      .not.toBeInTheDocument();
    expect(screen.getAllByText(/Artifact content is required before starting/))
      .toHaveLength(1);
    expect(readLaunchIntent(launchScope)).toBeNull();
    expect(screen.queryByText(
      "An original task submission needs confirmation",
    )).not.toBeInTheDocument();
    expect(screen.getByTestId("assignment-objective-input"))
      .toHaveValue("Guided report that needs artifact content");
    expect(content).toHaveValue("");
    expect(start).toBeEnabled();
    expect(apiClient.post).toHaveBeenCalledTimes(1);

    fireEvent.change(content, {
      target: { value: "Prepared report body" },
    });
    expect(screen.queryByTestId("assignment-artifact-content-error"))
      .not.toBeInTheDocument();
    expect(screen.queryByTestId("assignment-artifact-content-error-details"))
      .not.toBeInTheDocument();
    expect(content).not.toHaveAttribute("aria-invalid");
    expect(content).not.toHaveAttribute("aria-describedby");
    expect(content).toHaveValue("Prepared report body");
    expect(apiClient.post).toHaveBeenCalledTimes(1);

    fireEvent.click(start);
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(2));
    const retried = (apiClient.post as jest.Mock).mock.calls[1][1];
    expect(retried.deliverables[0].content).toBe("Prepared report body");
    await waitFor(() => expect(readLaunchIntent(launchScope)).toBeNull());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  } finally {
    if (originalScrollIntoView) {
      Object.defineProperty(
        HTMLElement.prototype,
        "scrollIntoView",
        originalScrollIntoView,
      );
    } else {
      delete (HTMLElement.prototype as any).scrollIntoView;
    }
  }
});

test.each([
  ["presentation", "presentation"],
  ["email_draft", "email draft"],
] as const)(
  "artifact content rejection names the %s output without duplicating the error",
  async (deliverableKind, outputLabel) => {
    const rejection: any = new Error("Artifact content is required before starting.");
    rejection.response = {
      status: 409,
      data: {
        detail: {
          error: "artifact_content_required",
          message: "Artifact content is required before starting.",
        },
      },
    };
    (apiClient.post as jest.Mock).mockRejectedValueOnce(rejection);
    render(<AssignmentPanel />);
    fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
      target: { value: deliverableKind },
    });
    fireEvent.change(screen.getByTestId("assignment-objective-input"), {
      target: { value: `Prepare the ${outputLabel}` },
    });
    const start = screen.getByTestId("assignment-start-button");
    await waitFor(() => expect(start).toBeEnabled());
    fireEvent.click(start);

    const message = `Add the text for this ${outputLabel}, then start again.`;
    const inlineError = await screen.findByTestId(
      "assignment-artifact-content-error",
    );
    await waitFor(() => expect(
      screen.getByLabelText("Artifact content"),
    ).toHaveFocus());
    expect(inlineError).toHaveTextContent(message);
    expect(screen.getByTestId("assignment-advanced")).toHaveProperty("open", true);
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.getAllByText(message)).toHaveLength(1);
    expect(screen.getByTestId("assignment-objective-input"))
      .toHaveValue(`Prepare the ${outputLabel}`);
    expect(screen.getByLabelText("Artifact content")).toHaveAttribute(
      "aria-describedby",
      inlineError.id,
    );
    expect(apiClient.post).toHaveBeenCalledTimes(1);
  },
);

test("non-definitive artifact rejection stays pending and does not open Advanced", async () => {
  const rejection: any = new Error("Gateway timeout");
  rejection.response = {
    status: 500,
    data: {
      error: "artifact_content_required",
      message: "Gateway timeout",
    },
  };
  (apiClient.post as jest.Mock).mockRejectedValueOnce(rejection);
  render(<AssignmentPanel />);
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Report behind an ambiguous gateway failure" },
  });
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);

  await screen.findByText("Gateway timeout");
  expect(screen.getByTestId("assignment-advanced")).toHaveProperty("open", false);
  expect(screen.queryByTestId("assignment-artifact-content-error"))
    .not.toBeInTheDocument();
  expect(screen.getByLabelText("Artifact content")).not.toHaveFocus();
  expect(screen.getByText(
    "An original task submission needs confirmation",
  )).toBeInTheDocument();
  expect(start).toBeDisabled();
  expect(readLaunchIntent(launchScope)).not.toBeNull();
  expect(apiClient.post).toHaveBeenCalledTimes(1);
});

test("Advanced starts collapsed, keeps Artifact content first, and collapses each optional group", async () => {
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  const advanced = screen.getByTestId(
    "assignment-advanced",
  ) as HTMLDetailsElement;
  expect(advanced.open).toBe(false);

  fireEvent.click(screen.getByText("Advanced (optional)"));
  expect(advanced.open).toBe(true);

  const content = within(advanced).getByLabelText("Artifact content");
  const contentLabel = within(advanced).getByText("Artifact content", {
    selector: "label",
  });
  expect(contentLabel).toBeVisible();
  expect(contentLabel).toHaveAttribute("for", "assignment-artifact-content");
  expect(content).toHaveAttribute("id", "assignment-artifact-content");
  expect(content).toHaveAttribute("rows", "4");
  expect(content).toHaveClass(
    "text-base",
    "dark:border-slate-600",
    "dark:bg-slate-950",
    "dark:text-slate-100",
  );

  const calculations = within(advanced).getByTestId(
    "assignment-advanced-calculations",
  ) as HTMLDetailsElement;
  const conditions = within(advanced).getByTestId(
    "assignment-advanced-conditions",
  ) as HTMLDetailsElement;
  const sendPermissions = within(advanced).getByTestId(
    "assignment-advanced-send-permissions",
  ) as HTMLDetailsElement;
  for (const [group, label] of [
    [calculations, "Optional calculations"],
    [conditions, "Task conditions"],
    [sendPermissions, "Send permissions"],
  ] as const) {
    expect(group.tagName).toBe("DETAILS");
    expect(group.open).toBe(false);
    expect(group.querySelector("summary")).toHaveTextContent(label);
    expect(group.querySelector("summary")).toHaveClass(
      "min-h-[44px]",
      "text-sm",
    );
  }
  expect(
    content.compareDocumentPosition(calculations)
    & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(
    calculations.compareDocumentPosition(conditions)
    & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(
    conditions.compareDocumentPosition(sendPermissions)
    & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(
    within(advanced).queryByTestId("assignment-advanced-configured"),
  ).not.toBeInTheDocument();
  expect(
    within(advanced).queryByTestId(
      "assignment-advanced-calculations-configured",
    ),
  ).not.toBeInTheDocument();
  expect(
    within(advanced).queryByTestId("assignment-advanced-conditions-configured"),
  ).not.toBeInTheDocument();
  expect(
    within(advanced).queryByTestId(
      "assignment-advanced-send-permissions-configured",
    ),
  ).not.toBeInTheDocument();

  expect(
    screen.getByTestId("assignment-qualification-input").parentElement,
  ).toHaveClass("grid-cols-1", "sm:grid-cols-2");
  expect(
    screen.getByTestId("assignment-correlation-input").parentElement,
  ).toHaveClass("grid-cols-1", "sm:grid-cols-2");
  expect(
    screen.getByTestId("assignment-standing-recipients").parentElement,
  ).toHaveClass("grid-cols-1", "sm:grid-cols-2");
});

test("Advanced summaries flag configured groups while their details stay collapsed", async () => {
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  const advanced = screen.getByTestId(
    "assignment-advanced",
  ) as HTMLDetailsElement;
  expect(advanced.open).toBe(false);

  fireEvent.change(screen.getByLabelText("Calculation expression"), {
    target: { value: "quantity * price" },
  });
  fireEvent.change(screen.getByTestId("assignment-correlation-input"), {
    target: { value: "await-123" },
  });
  fireEvent.change(screen.getByTestId("assignment-recipient-input"), {
    target: { value: "reviewer@example.com" },
  });

  expect(advanced.open).toBe(false);
  expect(
    screen.getByTestId("assignment-advanced-configured"),
  ).toHaveTextContent("Configured");
  expect(
    screen.getByTestId("assignment-advanced-calculations-configured"),
  ).toHaveTextContent("Configured");
  expect(
    screen.getByTestId("assignment-advanced-conditions-configured"),
  ).toHaveTextContent("Configured");
  expect(
    screen.getByTestId("assignment-advanced-send-permissions-configured"),
  ).toHaveTextContent("Configured");

  const calculations = screen.getByTestId(
    "assignment-advanced-calculations",
  ) as HTMLDetailsElement;
  const conditions = screen.getByTestId(
    "assignment-advanced-conditions",
  ) as HTMLDetailsElement;
  const sendPermissions = screen.getByTestId(
    "assignment-advanced-send-permissions",
  ) as HTMLDetailsElement;
  expect(calculations.open).toBe(false);
  expect(conditions.open).toBe(false);
  expect(sendPermissions.open).toBe(false);

  fireEvent.click(calculations.querySelector("summary")!);
  expect(calculations.open).toBe(true);
  expect(screen.getByLabelText("Calculation expression"))
    .toHaveValue("quantity * price");
});

test("hidden saved quote calculation JSON stays discoverable through Optional calculations", async () => {
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-line-items-input"), {
    target: { value: '{"line_items":[]}' },
  });
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  expect(screen.queryByTestId("assignment-line-items-input"))
    .not.toBeInTheDocument();

  const calculations = screen.getByTestId(
    "assignment-advanced-calculations",
  ) as HTMLDetailsElement;
  expect(calculations.open).toBe(false);
  expect(
    screen.getByTestId("assignment-advanced-calculations-configured"),
  ).toHaveTextContent("Configured");
  expect(
    screen.getByTestId("assignment-advanced-configured"),
  ).toHaveTextContent("Configured");

  fireEvent.click(calculations.querySelector("summary")!);
  expect(calculations.open).toBe(true);
  expect(
    screen.getByTestId("assignment-advanced-hidden-line-items"),
  ).toHaveTextContent(
    "Saved quote calculation JSON is kept but is not used in this reply mode.",
  );
});

test("configured send authority stays visible before Start and keeps the same payload", async () => {
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Send the reviewed report" },
  });
  fireEvent.change(screen.getByTestId("assignment-recipient-input"), {
    target: { value: "reviewer@example.com" },
  });
  fireEvent.change(screen.getByTestId("assignment-standing-recipients"), {
    target: { value: "ops@example.com, finance@example.com" },
  });
  fireEvent.change(screen.getByTestId("assignment-standing-max"), {
    target: { value: "3" },
  });

  const advanced = screen.getByTestId(
    "assignment-advanced",
  ) as HTMLDetailsElement;
  expect(advanced.open).toBe(false);
  const summary = screen.getByTestId("assignment-send-permissions-summary");
  expect(summary).toBeVisible();
  expect(summary).toHaveTextContent("reviewer@example.com");
  expect(summary).toHaveTextContent(
    "Standing authority: up to 3 sends to ops@example.com, finance@example.com.",
  );
  expect(summary).toHaveTextContent(
    "Optional bounded authority: the named recipients and send count are "
    + "granted now; matching sends need no per-step approval.",
  );
  expect(summary).toHaveTextContent(
    "Sending stays disabled unless this local build enables the controlled "
    + "transport or a separate live-send authorization is in force. Any send "
    + "step still requires explicit approval.",
  );
  expect(screen.getAllByText(/Sending stays disabled unless/)).toHaveLength(1);

  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(1));
  const body = (apiClient.post as jest.Mock).mock.calls[0][1];
  expect(body.outbound).toEqual({
    to: ["reviewer@example.com"],
    subject: "Send the reviewed report",
  });
  expect(body.standing_authority).toEqual({
    actions: ["outbound"],
    max_effects: 3,
    recipients: ["ops@example.com", "finance@example.com"],
  });
});
test("guided document source note appears for explicit content only in guided document mode", async () => {
  render(<AssignmentPanel />);
  const sourceSelect = (await screen.findByTestId(
    "assignment-source-select",
  )) as HTMLSelectElement;
  const defaultKey = sourceOptionKey(
    "supplier-invoices",
    "Invoices",
    "onedrive",
    "invoice-drive-1",
  );
  await waitFor(() => expect(sourceSelect).toHaveValue(defaultKey));

  const content = screen.getByLabelText(
    "Artifact content",
  ) as HTMLTextAreaElement;
  const kindSelect = screen.getByTestId("assignment-deliverable-kind");
  expect(screen.queryByTestId("assignment-document-source-note"))
    .not.toBeInTheDocument();

  fireEvent.change(content, { target: { value: "   " } });
  expect(screen.queryByTestId("assignment-document-source-note"))
    .not.toBeInTheDocument();

  fireEvent.change(content, { target: { value: "Synthetic report body" } });
  const note = screen.getByTestId("assignment-document-source-note");
  expect(note).toHaveAttribute("role", "note");
  expect(note).toHaveTextContent(
    "Selected source: supplier-invoices / Invoices.",
  );
  expect(note).toHaveTextContent(
    "Use facts from this source and name it in the document.",
  );
  expect(note).toHaveTextContent(
    "You can upload your own .txt source instead and select it if needed.",
  );
  expect(note).toHaveClass(
    "text-sm",
    "break-words",
    "[overflow-wrap:anywhere]",
    "dark:border-indigo-800",
    "dark:bg-indigo-950/40",
    "dark:text-indigo-50",
  );
  expect(note.className).not.toContain("text-xs");
  expect(within(note).getByRole("button", { name: "Change source" }))
    .toHaveAttribute("type", "button");
  expect(screen.getByTestId("assignment-advanced")).not.toContainElement(note);
  expect(note.nextElementSibling?.contains(
    screen.getByTestId("assignment-start-button"),
  )).toBe(true);

  for (const deliverableKind of [
    "presentation",
    "email_draft",
    "document_reply",
  ]) {
    fireEvent.change(kindSelect, { target: { value: deliverableKind } });
    expect(screen.queryByTestId("assignment-document-source-note"))
      .not.toBeInTheDocument();
  }

  fireEvent.change(kindSelect, { target: { value: "document" } });
  expect(screen.getByTestId("assignment-document-source-note"))
    .toBeInTheDocument();
  expect(content).toHaveValue("Synthetic report body");

  const discover = screen.getByTestId("assignment-discover-checkbox");
  fireEvent.click(discover);
  expect(discover).toBeChecked();
  expect(screen.queryByTestId("assignment-document-source-note"))
    .not.toBeInTheDocument();
  fireEvent.click(discover);
  expect(screen.getByTestId("assignment-document-source-note"))
    .toBeInTheDocument();

  const employeeDecides = screen.getByTestId(
    "assignment-employee-decides-checkbox",
  );
  fireEvent.click(employeeDecides);
  expect(employeeDecides).toBeChecked();
  expect(screen.queryByTestId("assignment-document-source-note"))
    .not.toBeInTheDocument();
  fireEvent.click(employeeDecides);
  expect(screen.getByTestId("assignment-document-source-note"))
    .toBeInTheDocument();
});

test("guided document source note appears for a missing-content error with an empty draft", async () => {
  const rejection: any = new Error(
    "Artifact content is required before starting.",
  );
  rejection.response = {
    status: 409,
    data: {
      detail: {
        error: "artifact_content_required",
        message: "Artifact content is required before starting.",
      },
    },
  };
  (apiClient.post as jest.Mock).mockRejectedValueOnce(rejection);
  render(<AssignmentPanel />);
  const sourceSelect = await screen.findByTestId("assignment-source-select");
  await waitFor(() => expect(sourceSelect).toHaveValue(sourceOptionKey(
    "supplier-invoices",
    "Invoices",
    "onedrive",
    "invoice-drive-1",
  )));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Synthetic report with missing content" },
  });
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  expect(screen.queryByTestId("assignment-document-source-note"))
    .not.toBeInTheDocument();

  fireEvent.click(start);

  await screen.findByTestId("assignment-artifact-content-error");
  const note = await screen.findByTestId("assignment-document-source-note");
  expect(note).toHaveTextContent(
    "Selected source: supplier-invoices / Invoices.",
  );
  expect(note).toHaveTextContent(
    "Use facts from this source and name it in the document.",
  );
  expect(screen.getByLabelText("Artifact content")).toHaveValue("");
  expect(screen.getByTestId("assignment-advanced")).not.toContainElement(note);
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(within(note).queryByRole("alert")).not.toBeInTheDocument();
  expect(apiClient.post).toHaveBeenCalledTimes(1);
});

test("guided document source note stays hidden without a selected source", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([]);
  render(<AssignmentPanel />);
  await screen.findByRole("option", { name: "No data available yet" });
  fireEvent.change(screen.getByLabelText("Artifact content"), {
    target: { value: "Synthetic report body" },
  });
  expect(screen.queryByTestId("assignment-document-source-note"))
    .not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Change source" }))
    .not.toBeInTheDocument();
});

test("guided document source note follows the source and Change source focuses it without changing the draft", async () => {
  const originalScrollIntoView = Object.getOwnPropertyDescriptor(
    HTMLElement.prototype,
    "scrollIntoView",
  );
  const scrollIntoView = jest.fn();
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
    configurable: true,
    writable: true,
    value: scrollIntoView,
  });
  try {
    const longFileName =
      "synthetic-report-from-an-unrelated-auto-selected-workbook-with-a-very-long-file-name.xlsx";
    const first = {
      dataset_name: "synthetic-report",
      sheet: "Synthetic Report",
      file_name: longFileName,
      kind: "workbook",
      source: "onedrive",
      external_id: "synthetic-1",
      source_version: "v1",
    };
    const second = {
      dataset_name: "budget-workbook",
      sheet: "Draft Budget",
      file_name: "budget-draft.xlsx",
      kind: "workbook",
      source: "onedrive",
      external_id: "budget-1",
      source_version: "v2",
    };
    (listAssignmentSources as jest.Mock).mockResolvedValue([first, second]);
    (apiClient.post as jest.Mock).mockImplementation(
      async (_url, request) => launchResult(request),
    );
    const firstKey = sourceOptionKey(
      first.dataset_name,
      first.sheet,
      first.source,
      first.external_id,
    );
    const secondKey = sourceOptionKey(
      second.dataset_name,
      second.sheet,
      second.source,
      second.external_id,
    );
    const user = userEvent.setup();
    render(<AssignmentPanel />);
    const sourceSelect = (await screen.findByTestId(
      "assignment-source-select",
    )) as HTMLSelectElement;
    await waitFor(() => expect(sourceSelect).toHaveValue(firstKey));
    fireEvent.change(screen.getByTestId("assignment-objective-input"), {
      target: { value: "Prepare the synthetic report" },
    });
    const content = screen.getByLabelText(
      "Artifact content",
    ) as HTMLTextAreaElement;
    fireEvent.change(content, { target: { value: "Synthetic report body" } });

    const note = screen.getByTestId("assignment-document-source-note");
    expect(note).toHaveTextContent(
      `Selected source: ${longFileName} / Synthetic Report.`,
    );
    const changeSource = within(note).getByRole("button", {
      name: "Change source",
    });
    changeSource.focus();
    await user.keyboard("{Enter}");

    expect(sourceSelect).toHaveFocus();
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    expect(scrollIntoView).toHaveBeenCalledWith({ block: "center" });
    expect(sourceSelect).toHaveValue(firstKey);
    expect(content).toHaveValue("Synthetic report body");
    expect(screen.getByTestId("assignment-objective-input"))
      .toHaveValue("Prepare the synthetic report");
    expect(listAssignmentSources).toHaveBeenCalledTimes(1);
    expect(apiClient.post).not.toHaveBeenCalled();
    expect(addAssignmentSource).not.toHaveBeenCalled();
    expect(assignQuestionRecipient).not.toHaveBeenCalled();
    expect(uploadAssignmentSource).not.toHaveBeenCalled();

    fireEvent.change(sourceSelect, { target: { value: secondKey } });
    expect(sourceSelect).toHaveValue(secondKey);
    const updatedNote = screen.getByTestId("assignment-document-source-note");
    expect(updatedNote).toHaveTextContent(
      "Selected source: budget-draft.xlsx / Draft Budget.",
    );
    expect(updatedNote).not.toHaveTextContent(longFileName);
    expect(content).toHaveValue("Synthetic report body");
    expect(screen.getByTestId("assignment-objective-input"))
      .toHaveValue("Prepare the synthetic report");
    expect(apiClient.post).not.toHaveBeenCalled();

    const start = screen.getByTestId("assignment-start-button");
    await waitFor(() => expect(start).toBeEnabled());
    fireEvent.click(start);
    await waitFor(() => expect(
      (apiClient.post as jest.Mock).mock.calls.some(
        ([path]) => path === "/api/assignments",
      ),
    ).toBe(true));
    const body = (apiClient.post as jest.Mock).mock.calls.find(
      ([path]) => path === "/api/assignments",
    )![1];
    expect(body.sources).toEqual([
      expect.objectContaining({
        kind: "workbook",
        dataset_name: "budget-workbook",
        sheet: "Draft Budget",
        source: "onedrive",
        external_id: "budget-1",
        source_version: "v2",
      }),
    ]);
    expect(body.sources).toHaveLength(1);
    expect(body.deliverables).toEqual([
      {
        kind: "document",
        description: "Prepare the synthetic report",
        content: "Synthetic report body",
      },
    ]);
    await waitFor(() => expect(
      screen.queryByTestId("assignment-document-source-note"),
    ).not.toBeInTheDocument());
  } finally {
    if (originalScrollIntoView) {
      Object.defineProperty(
        HTMLElement.prototype,
        "scrollIntoView",
        originalScrollIntoView,
      );
    } else {
      delete (HTMLElement.prototype as any).scrollIntoView;
    }
  }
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

test("email audience clears only when recovery finds the original submission", async () => {
  (apiClient.post as jest.Mock).mockRejectedValueOnce(new Error("response lost"));
  const user = userEvent.setup();
  render(<AssignmentPanel />);
  const kind = await screen.findByTestId("assignment-deliverable-kind");
  await user.selectOptions(kind, "email_draft");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {target:{value:"Prepare a customer update"}});
  const audience = screen.getByTestId("assignment-email-audience-input");
  await user.type(audience, "enterprise");
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  await user.click(start);
  const retry = await screen.findByRole("button", { name: "Retry original submission" });
  expect(audience).toHaveValue("enterprise");
  const request = (apiClient.post as jest.Mock).mock.calls[0][1];
  (apiClient.post as jest.Mock).mockRejectedValueOnce(new Error("original submission still unknown"));
  await user.click(retry);
  await screen.findByText("original submission still unknown");
  expect(screen.getByTestId("assignment-email-audience-input")).toHaveValue("enterprise");
  (apiClient.post as jest.Mock).mockResolvedValueOnce(launchResult(request));
  await user.click(screen.getByRole("button", { name: "Retry original submission" }));
  await waitFor(() => expect(screen.getByTestId("assignment-email-audience-input")).toHaveValue(""));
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

test.each([false, true])(
  "employee public research can explicitly request a Word brief (brief: %s)",
  async (brief) => {
    (listAssignmentSources as jest.Mock).mockResolvedValue([]);
    (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
      const result = launchResult(request);
      result.data.launch_kind = "employee_objective";
      return result;
    });
    const user = userEvent.setup();
    render(<AssignmentPanel />);
    await user.type(screen.getByTestId("assignment-objective-input"), "Find the published replacement procedure");
    await user.click(screen.getByTestId("assignment-employee-decides-checkbox"));
    await user.click(await screen.findByRole("checkbox", { name: /start with public research/i }));
    const deliverable = screen.getByRole("combobox", { name: "Deliverable kind" });
    expect(within(deliverable).queryByRole("option", { name: "Email draft" })).not.toBeInTheDocument();
    if (brief) {
      await user.selectOptions(deliverable, "research_brief");
      await user.type(screen.getByRole("textbox", { name: /publisher domain/i }), "EXAMPLE.ORG");
    }
    await user.click(screen.getByTestId("assignment-start-button"));
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(1));
    const [path, body, options] = (apiClient.post as jest.Mock).mock.calls[0];
    expect(path).toBe("/api/assignments/from-objective");
    expect(body).toMatchObject({ request_public_terms: true, sources: [], idempotency_key: expect.stringMatching(/^assignment:/) });
    expect(body.requested_output).toBe(brief ? "research_brief" : "document");
    expect(body.public_search_publisher_domain).toBe(brief ? "example.org" : undefined);
    expect(body.source_scope).toBeUndefined();
    expect(options.retry).toBe(false);
  },
);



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


test("guided assignment can opt in to linking a completed correction and resets after launch", async () => {
  (listAssignments as jest.Mock).mockResolvedValue([
    {
      run_id: "run-original-completed",
      created_at: null,
      status: "completed",
      can_link_correction: true,
      assignment: {
        assignment_id: "asg-original",
        objective: "Prepare the earlier correction",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
    {
      run_id: "run-active",
      status: "waiting",
      assignment: {
        assignment_id: "asg-active",
        objective: "Current guided work",
        state: "waiting",
        plan_revision: 1,
        current_action: "Review",
      },
    },
  ]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  const select = await screen.findByTestId("assignment-correction-select");
  expect(within(select).getAllByRole("option").map((option) => option.textContent))
    .toEqual([
      "None",
      "Prepare the earlier correction · run-original-completed",
    ]);
  expect(within(select).getByRole("option", {
    name: "Prepare the earlier correction · run-original-completed",
  })).toHaveValue("run-original-completed");

  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Correct the earlier result" },
  });
  fireEvent.change(select, { target: { value: "run-original-completed" } });
  const reminder = screen.getByTestId("assignment-correction-reminder");
  expect(reminder.textContent).toContain("run-original-completed");
  expect(reminder.textContent).toContain("original stays unchanged");
  expect(reminder.textContent).toContain("no settings are copied");

  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.filter(
      ([path]) => path === "/api/assignments").length).toBe(1));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.corrects_run_id).toBe("run-original-completed");

  await waitFor(() =>
    expect(screen.getByTestId("assignment-correction-select")).toHaveValue(""));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "A later unrelated assignment" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.filter(
      ([path]) => path === "/api/assignments").length).toBe(2));
  const nextBody = (apiClient.post as jest.Mock).mock.calls.filter(
    ([path]) => path === "/api/assignments")[1][1];
  expect(nextBody).not.toHaveProperty("corrects_run_id");
});

test("guided assignment can opt in to linking an eligible waiting correction and resets after launch", async () => {
  (listAssignments as jest.Mock).mockResolvedValue([
    {
      run_id: "run-original-waiting",
      created_at: null,
      status: "waiting",
      can_link_correction: true,
      assignment: {
        assignment_id: "asg-original-waiting",
        objective: "Awaiting evidence for the earlier quote",
        state: "waiting",
        plan_revision: 1,
        current_action: "Waiting for owner evidence",
      },
    },
    {
      run_id: "run-active",
      status: "waiting",
      assignment: {
        assignment_id: "asg-active",
        objective: "Current guided work",
        state: "waiting",
        plan_revision: 1,
        current_action: "Review",
      },
    },
  ]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  const select = await screen.findByTestId("assignment-correction-select");
  expect(select).toHaveValue("");
  expect(within(select).getByRole("option", {
    name: "Awaiting evidence for the earlier quote · run-original-waiting · waiting for evidence",
  })).toHaveValue("run-original-waiting");
  expect(screen.queryByTestId("assignment-correction-reminder"))
    .not.toBeInTheDocument();

  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Correct the earlier waiting result" },
  });
  fireEvent.change(select, { target: { value: "run-original-waiting" } });
  const reminder = screen.getByTestId("assignment-correction-reminder");
  expect(reminder.textContent).toContain("run-original-waiting");
  expect(reminder.textContent).toContain("original stays waiting");
  expect(reminder.textContent).toContain("can still resume");
  expect(reminder.textContent).toContain("nothing is copied or cancelled");

  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.filter(
      ([path]) => path === "/api/assignments").length).toBe(1));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.corrects_run_id).toBe("run-original-waiting");

  await waitFor(() =>
    expect(screen.getByTestId("assignment-correction-select")).toHaveValue(""));
  expect(screen.queryByTestId("assignment-correction-reminder"))
    .not.toBeInTheDocument();
});

test("correction picker lists completed and eligible waiting summaries but not ineligible or running ones", async () => {
  const summary = (
    runId: string,
    state: string,
    canLink: boolean | undefined,
    status = state,
  ) => ({
    run_id: runId,
    created_at: null,
    status,
    can_link_correction: canLink,
    assignment: {
      assignment_id: `asg-${runId}`,
      objective: `Objective ${runId}`,
      state,
      plan_revision: 1,
      current_action: null,
    },
  });
  (listAssignments as jest.Mock).mockResolvedValue([
    summary("eligible-waiting", "waiting", true),
    summary("eligible-completed-one", "completed", true),
    summary("eligible-completed-two", "completed", true),
    summary("ineligible-waiting-flag-false", "waiting", false),
    summary("ineligible-waiting-flag-missing", "waiting", undefined),
    summary("running-eligible-flag", "running", true),
    summary("flag-false", "completed", false),
    summary("flag-missing", "completed", undefined),
  ]);
  render(<AssignmentPanel />);
  const select = await screen.findByTestId("assignment-correction-select");

  expect(within(select).getAllByRole("option").map(
    (option) => (option as HTMLOptionElement).value,
  )).toEqual([
    "",
    "eligible-waiting",
    "eligible-completed-one",
    "eligible-completed-two",
  ]);
  expect(within(select).getByRole("option", {
    name: "Objective eligible-waiting · eligible-waiting · waiting for evidence",
  })).toHaveValue("eligible-waiting");
  expect(within(select).getByRole("option", {
    name: "Objective eligible-completed-one · eligible-completed-one",
  })).toHaveValue("eligible-completed-one");
  expect(within(select).queryByRole("option", {
    name: /ineligible-waiting|running-eligible|flag-false|flag-missing/,
  })).not.toBeInTheDocument();
});

test("a successful refresh clears an ineligible waiting correction and never submits it", async () => {
  const summary = (
    runId: string,
    state: string,
    canLink: boolean,
    status = state,
  ) => ({
    run_id: runId,
    created_at: null,
    status,
    can_link_correction: canLink,
    assignment: {
      assignment_id: `asg-${runId}`,
      objective: `Objective ${runId}`,
      state,
      plan_revision: 1,
      current_action: null,
    },
  });
  const active = summary("run-1", "waiting", true);
  const firstCorrection = summary("correction-waiting", "waiting", true);
  const secondCorrection = summary("correction-completed", "completed", true);
  (listAssignments as jest.Mock)
    .mockResolvedValueOnce([active, firstCorrection, secondCorrection])
    .mockResolvedValue([
      active,
      { ...firstCorrection, can_link_correction: false },
      secondCorrection,
    ]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));

  render(<AssignmentPanel />);
  const select = await screen.findByTestId("assignment-correction-select");
  fireEvent.change(select, { target: { value: "correction-waiting" } });
  expect(screen.getByTestId("assignment-correction-reminder").textContent)
    .toContain("correction-waiting");

  fireEvent.click(screen.getByRole("button", {
    name: "Refresh assignments",
  }));

  await waitFor(() =>
    expect(screen.getByTestId("assignment-correction-select")).toHaveValue(""));
  expect(screen.queryByTestId("assignment-correction-reminder"))
    .not.toBeInTheDocument();
  expect(within(screen.getByTestId("assignment-correction-select"))
    .getByRole("option", {
      name: "Objective correction-completed · correction-completed",
    }))
    .toHaveValue("correction-completed");
  expect(within(screen.getByTestId("assignment-correction-select"))
    .queryByRole("option", { name: /correction-waiting/ }))
    .not.toBeInTheDocument();

  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Start without the stale correction" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body).not.toHaveProperty("corrects_run_id");
});

test("detail lists recent direct linked corrections without title inference or self links", async () => {
  (listAssignments as jest.Mock).mockResolvedValue([
    {
      run_id: "run-1",
      status: "completed",
      corrects_run_id: "run-1",
      assignment: {
        assignment_id: "asg-1",
        objective: "Original work",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
    {
      run_id: "correction/a 1",
      status: "completed",
      corrects_run_id: "run-1",
      assignment: {
        assignment_id: "asg-correction-one",
        objective: "Correction one",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
    {
      run_id: "correction-two",
      status: "completed",
      corrects_run_id: "run-1",
      assignment: {
        assignment_id: "asg-correction-two",
        objective: "Correction two",
        state: "waiting",
        plan_revision: 1,
        current_action: null,
      },
    },
    {
      run_id: "unrelated-child",
      status: "completed",
      corrects_run_id: "another-run",
      assignment: {
        assignment_id: "asg-unrelated",
        objective: "Correction one",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
    {
      run_id: "title-lookalike",
      status: "completed",
      assignment: {
        assignment_id: "asg-lookalike",
        objective: "Correction one",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
  ]);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const section = await screen.findByTestId(
    "assignment-linked-corrections");
  expect(section).toHaveTextContent("Recent linked corrections");
  expect(section).toHaveTextContent("recent direct corrections");
  expect(section).toHaveTextContent("original remains unchanged");
  expect(section).toHaveTextContent("correction/a 1");
  expect(section).toHaveTextContent("correction-two");
  expect(section).toHaveTextContent("completed");
  expect(section).toHaveTextContent("waiting");
  expect(section).not.toHaveTextContent("unrelated-child");
  expect(section).not.toHaveTextContent("title-lookalike");

  const links = within(section).getAllByRole("link");
  expect(links).toHaveLength(2);
  expect(links[0]).toHaveAccessibleName(
    "Open linked correction correction/a 1");
  expect(links[0]).toHaveAttribute(
    "href", "/assignments?run=correction%2Fa%201");
  expect(links[1]).toHaveAccessibleName(
    "Open linked correction correction-two");
  expect(links[1]).toHaveAttribute(
    "href", "/assignments?run=correction-two");
  for (const link of links) {
    expect(link).toHaveClass(
      "order-1", "inline-flex", "min-h-[44px]", "items-center",
      "justify-center", "text-sm", "font-medium", "underline", "break-words");
    expect(link.className).toMatch(/focus-visible:/);
    expect(link.className).toMatch(/dark:text-/);
  }
  const correctionRunId = within(section).getByText("correction/a 1");
  expect(correctionRunId).toHaveClass("order-2", "text-xs", "break-all");
  expect(correctionRunId.className).not.toMatch(/truncate|line-clamp/);

  expect(getAssignment).not.toHaveBeenCalledWith("correction/a 1");
  expect(getAssignment).not.toHaveBeenCalledWith("correction-two");
  expect((getAssignment as jest.Mock).mock.calls.every(
    ([runId]) => runId === "run-1",
  )).toBe(true);
});

test("detail omits recent linked corrections when no direct children are visible", async () => {
  (listAssignments as jest.Mock).mockResolvedValue([
    {
      run_id: "run-1",
      status: "completed",
      assignment: {
        assignment_id: "asg-1",
        objective: "Original work",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
    {
      run_id: "unrelated-run",
      status: "completed",
      corrects_run_id: "another-run",
      assignment: {
        assignment_id: "asg-unrelated",
        objective: "Unrelated work",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
  ]);
  render(<AssignmentPanel linkedRunId="run-1" />);
  await screen.findByTestId("assignment-detail");
  expect(screen.queryByTestId("assignment-linked-corrections"))
    .not.toBeInTheDocument();
});

test("employee-decides keeps the same eligible correction choices and selected link as manual mode", async () => {
  const summary = (
    runId: string,
    state: string,
    canLink: boolean,
    status = state,
  ) => ({
    run_id: runId,
    status,
    can_link_correction: canLink,
    assignment: {
      assignment_id: `asg-${runId}`,
      objective: `Objective ${runId}`,
      state,
      plan_revision: 1,
      current_action: null,
    },
  });
  (listAssignments as jest.Mock).mockResolvedValue([
    summary("correction-completed", "completed", true),
    summary("correction-waiting", "waiting", true),
    summary("correction-ineligible", "waiting", false),
    summary("correction-running", "running", true),
  ]);
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  const manualSelect = await screen.findByTestId("assignment-correction-select");
  const eligibleValues = ["", "correction-completed", "correction-waiting"];
  expect(within(manualSelect).getAllByRole("option").map(
    (option) => (option as HTMLOptionElement).value,
  )).toEqual(eligibleValues);

  fireEvent.change(manualSelect, { target: { value: "correction-waiting" } });
  expect(screen.getByTestId("assignment-correction-reminder").textContent)
    .toContain("correction-waiting");

  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  const employeeSelect = screen.getByTestId(
    "assignment-correction-select") as HTMLSelectElement;
  expect(employeeSelect).toHaveValue("correction-waiting");
  expect(within(employeeSelect).getAllByRole("option").map(
    (option) => (option as HTMLOptionElement).value,
  )).toEqual(eligibleValues);
  const employeeReminder = screen.getByTestId("assignment-correction-reminder");
  expect(employeeReminder.textContent).toContain("correction-waiting");
  expect(employeeReminder.textContent).toContain("original stays waiting");
  expect(employeeReminder.textContent).toContain("can still resume");

  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  expect(screen.getByTestId("assignment-correction-select"))
    .toHaveValue("correction-waiting");
  expect(screen.getByTestId("assignment-correction-reminder").textContent)
    .toContain("correction-waiting");
});

test("employee-decides unlinked launch omits corrects_run_id from from-objective", async () => {
  (listAssignments as jest.Mock).mockResolvedValue([{
    run_id: "run-original-completed",
    status: "completed",
    can_link_correction: true,
    assignment: {
      assignment_id: "asg-original",
      objective: "Prepare the earlier correction",
      state: "completed",
      plan_revision: 1,
      current_action: null,
    },
  }]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  expect(await screen.findByTestId("assignment-correction-select")).toHaveValue("");
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  expect(screen.getByTestId("assignment-correction-select")).toHaveValue("");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Let the employee decide unlinked work" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body).not.toHaveProperty("corrects_run_id");
});

test("employee-decides linked launch sends top-level corrects_run_id and resets after launch", async () => {
  (listAssignments as jest.Mock).mockResolvedValue([{
    run_id: "run-original-waiting",
    status: "waiting",
    can_link_correction: true,
    assignment: {
      assignment_id: "asg-original-waiting",
      objective: "Awaiting evidence for the earlier quote",
      state: "waiting",
      plan_revision: 1,
      current_action: "Waiting for owner evidence",
    },
  }]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  const select = await screen.findByTestId("assignment-correction-select");
  fireEvent.change(select, { target: { value: "run-original-waiting" } });
  expect(screen.getByTestId("assignment-correction-reminder").textContent)
    .toContain("run-original-waiting");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Let the employee decide the linked correction work" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.filter(
      ([path]) => path === "/api/assignments/from-objective").length).toBe(1));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.corrects_run_id).toBe("run-original-waiting");
  expect(body.task_context).not.toHaveProperty("corrects_run_id");

  await waitFor(() =>
    expect(screen.getByTestId("assignment-correction-select")).toHaveValue(""));
  expect(screen.queryByTestId("assignment-correction-reminder"))
    .not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-employee-decides-checkbox"))
    .not.toBeChecked();
});

test("employee-decides pending retry preserves a linked correction in the original request", async () => {
  (listAssignments as jest.Mock).mockResolvedValue([{
    run_id: "run-original-completed",
    status: "completed",
    can_link_correction: true,
    assignment: {
      assignment_id: "asg-original",
      objective: "Prepare the earlier correction",
      state: "completed",
      plan_revision: 1,
      current_action: null,
    },
  }]);
  (apiClient.post as jest.Mock).mockRejectedValueOnce(
    new Error("employee response lost"));
  const view = render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  const select = await screen.findByTestId("assignment-correction-select");
  fireEvent.change(select, { target: { value: "run-original-completed" } });
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Let the employee decide the linked correction" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await screen.findByText("employee response lost");
  const retained = readLaunchIntent(launchScope)!;
  expect(retained.kind).toBe("employee_objective");
  expect((retained.request as Record<string, unknown>).corrects_run_id)
    .toBe("run-original-completed");
  expect((apiClient.post as jest.Mock).mock.calls[0][1].corrects_run_id)
    .toBe("run-original-completed");
  expect(screen.getByTestId("assignment-correction-select"))
    .toHaveValue("run-original-completed");

  view.unmount();
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  fireEvent.click(await screen.findByText("Check original submission"));
  await screen.findByText(
    "The original task was found. No replacement was started.");
  const calls = (apiClient.post as jest.Mock).mock.calls;
  expect(calls).toHaveLength(2);
  expect(calls[1][0]).toBe("/api/assignments/from-objective/reconcile-launch");
  expect(calls[1][1]).toEqual(calls[0][1]);
  expect(calls[1][1].corrects_run_id).toBe("run-original-completed");
  expect(readLaunchIntent(launchScope)).toBeNull();
});

test("Refresh assignments retries a failed launch scope check and preserves the draft and correction target", async () => {
  (listAssignments as jest.Mock).mockResolvedValue([
    scopeRetrySummary("run-1", "waiting", false),
    scopeRetrySummary("correction-waiting", "waiting", true),
  ]);
  (apiClient.get as jest.Mock)
    .mockRejectedValueOnce(new Error("scope temporarily unavailable"))
    .mockResolvedValue({ data: { scope: launchScope } });
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);

  const recovery = await screen.findByText(/scope temporarily unavailable/i);
  expect(recovery).toHaveTextContent(/Refresh assignments/i);
  const correction = await screen.findByTestId("assignment-correction-select");
  await waitFor(() => expect(
    screen.getByTestId("assignment-source-select"),
  ).not.toHaveValue(""));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Draft kept while task access recovers" },
  });
  fireEvent.change(correction, { target: { value: "correction-waiting" } });
  const start = screen.getByTestId("assignment-start-button");
  expect(start).toBeDisabled();

  fireEvent.click(screen.getByRole("button", { name: "Refresh assignments" }));
  await waitFor(() => expect(start).toBeEnabled());

  expect(screen.getByTestId("assignment-objective-input")).toHaveValue(
    "Draft kept while task access recovers");
  expect(screen.getByTestId("assignment-correction-select")).toHaveValue(
    "correction-waiting");
  expect(screen.getByTestId("assignment-correction-reminder"))
    .toHaveTextContent("correction-waiting");
  expect(screen.queryByText(/scope temporarily unavailable/i))
    .not.toBeInTheDocument();
  expect(apiClient.get).toHaveBeenCalledTimes(2);
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("Refresh assignments success clears only the launch recovery error", async () => {
  (apiClient.get as jest.Mock)
    .mockRejectedValueOnce(new Error("scope offline"))
    .mockResolvedValue({ data: { scope: launchScope } });
  (listAssignments as jest.Mock)
    .mockResolvedValueOnce([scopeRetrySummary("run-1", "waiting", false)])
    .mockRejectedValueOnce(new Error("unrelated list failure"))
    .mockResolvedValue([scopeRetrySummary("run-1", "waiting", false)]);
  render(<AssignmentPanel />);

  await screen.findByText(/scope offline/i);
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Draft stays after unrelated error" },
  });
  const start = screen.getByTestId("assignment-start-button");
  fireEvent.click(screen.getByRole("button", { name: "Refresh assignments" }));

  await waitFor(() => {
    expect(start).toBeEnabled();
    expect(screen.queryByText(/scope offline/i)).not.toBeInTheDocument();
    expect(screen.getByText(/unrelated list failure/i)).toBeInTheDocument();
  });
  expect(screen.getByTestId("assignment-objective-input")).toHaveValue(
    "Draft stays after unrelated error");
});

test("Refresh assignments does not recheck launch scope after readiness", async () => {
  (listAssignments as jest.Mock).mockResolvedValue([
    scopeRetrySummary("run-1", "waiting", false),
    scopeRetrySummary("correction-completed", "completed", true),
  ]);
  render(<AssignmentPanel />);
  const correction = await screen.findByTestId("assignment-correction-select");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Ready draft stays ready" },
  });
  fireEvent.change(correction, { target: { value: "correction-completed" } });
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  expect(apiClient.get).toHaveBeenCalledTimes(1);

  fireEvent.click(screen.getByRole("button", { name: "Refresh assignments" }));
  await waitFor(() => expect(listAssignments).toHaveBeenCalledTimes(2));

  expect(apiClient.get).toHaveBeenCalledTimes(1);
  expect(start).toBeEnabled();
  expect(screen.getByTestId("assignment-objective-input")).toHaveValue(
    "Ready draft stays ready");
  expect(screen.getByTestId("assignment-correction-select")).toHaveValue(
    "correction-completed");
});

test("Refresh assignments preserves a pending launch intent without submitting or discarding it", async () => {
  const intent = beginLaunchIntent(launchScope, {
    objective: "Retained original task",
    sources: [],
    deliverables: [],
  });
  (listAssignments as jest.Mock).mockResolvedValue([
    scopeRetrySummary("run-1", "waiting", false),
    scopeRetrySummary("correction-waiting", "waiting", true),
  ]);
  (apiClient.get as jest.Mock)
    .mockRejectedValueOnce(new Error("scope offline"))
    .mockResolvedValue({ data: { scope: launchScope } });
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));
  render(<AssignmentPanel />);

  const recovery = await screen.findByText(/scope offline/i);
  expect(recovery).toHaveTextContent(/Refresh assignments/i);
  const correction = await screen.findByTestId("assignment-correction-select");
  await waitFor(() => expect(
    screen.getByTestId("assignment-source-select"),
  ).not.toHaveValue(""));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Draft kept with pending intent" },
  });
  fireEvent.change(correction, { target: { value: "correction-waiting" } });
  expect(screen.queryByText("An original task submission needs confirmation"))
    .not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();

  fireEvent.click(screen.getByRole("button", { name: "Refresh assignments" }));
  await screen.findByText("An original task submission needs confirmation");

  expect(screen.getByText("Retained original task")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Check original submission" }))
    .toBeEnabled();
  expect(screen.getByRole("button", { name: "Retry original submission" }))
    .toBeEnabled();
  expect(screen.getByRole("button", { name: "Discard pending submission" }))
    .toBeEnabled();
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  expect(screen.getByTestId("assignment-objective-input")).toHaveValue(
    "Draft kept with pending intent");
  expect(screen.getByTestId("assignment-correction-select")).toHaveValue(
    "correction-waiting");
  expect(screen.getByTestId("assignment-correction-reminder"))
    .toHaveTextContent("correction-waiting");
  expect(readLaunchIntent(launchScope)).toEqual(intent);
  expect(apiClient.post).not.toHaveBeenCalled();
  expect(screen.queryByText(/scope offline/i)).not.toBeInTheDocument();
});

test("a stale failed launch scope response cannot break a newer successful check", async () => {
  localStorage.removeItem("auth_token");
  let rejectFirst!: (reason?: any) => void;
  const firstScope = new Promise((_resolve, reject) => {
    rejectFirst = reject;
  });
  (apiClient.get as jest.Mock).mockReturnValueOnce(firstScope);
  render(<AssignmentPanel />);
  localStorage.setItem("auth_token", "test-session");

  await waitFor(() => expect(apiClient.get).toHaveBeenCalledTimes(2));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Draft survives stale failure" },
  });
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());

  await act(async () => {
    rejectFirst(new Error("stale scope failure"));
    await Promise.resolve();
  });

  expect(screen.queryByText(/stale scope failure/i)).not.toBeInTheDocument();
  expect(start).toBeEnabled();
  expect(screen.getByTestId("assignment-objective-input")).toHaveValue(
    "Draft survives stale failure");
});

test("a stale successful launch scope response cannot unlock after a newer failure", async () => {
  localStorage.removeItem("auth_token");
  let resolveFirst!: (value: any) => void;
  const firstScope = new Promise<any>((resolve) => { resolveFirst = resolve; });
  (apiClient.get as jest.Mock)
    .mockReturnValueOnce(firstScope)
    .mockRejectedValueOnce(new Error("newer scope failure"));
  render(<AssignmentPanel />);
  localStorage.setItem("auth_token", "test-session");

  await waitFor(() => expect(apiClient.get).toHaveBeenCalledTimes(2));
  const recovery = await screen.findByText(/newer scope failure/i);
  expect(recovery).toHaveTextContent(/Refresh assignments/i);
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Draft stays locked" },
  });
  await waitFor(() => expect(
    screen.getByTestId("assignment-source-select"),
  ).not.toHaveValue(""));
  const start = screen.getByTestId("assignment-start-button");
  expect(start).toBeDisabled();

  await act(async () => {
    resolveFirst({ data: { scope: launchScope } });
    await Promise.resolve();
  });

  expect(start).toBeDisabled();
  expect(screen.getByText(/newer scope failure/i)).toBeInTheDocument();
  expect(screen.queryByText("An original task submission needs confirmation"))
    .not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Refresh assignments" }));
  await waitFor(() => expect(start).toBeEnabled());
  expect(screen.queryByText(/newer scope failure/i)).not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-objective-input")).toHaveValue(
    "Draft stays locked");
});

test("employee-decides refresh clears an ineligible correction and never sends it", async () => {
  const summary = (
    runId: string,
    state: string,
    canLink: boolean,
    status = state,
  ) => ({
    run_id: runId,
    status,
    can_link_correction: canLink,
    assignment: {
      assignment_id: `asg-${runId}`,
      objective: `Objective ${runId}`,
      state,
      plan_revision: 1,
      current_action: null,
    },
  });
  const active = summary("run-1", "waiting", false);
  const firstCorrection = summary("correction-waiting", "waiting", true);
  const secondCorrection = summary("correction-completed", "completed", true);
  (listAssignments as jest.Mock)
    .mockResolvedValueOnce([active, firstCorrection, secondCorrection])
    .mockResolvedValue([
      active,
      { ...firstCorrection, can_link_correction: false },
      secondCorrection,
    ]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  const select = await screen.findByTestId("assignment-correction-select");
  fireEvent.change(select, { target: { value: "correction-waiting" } });
  expect(screen.getByTestId("assignment-correction-reminder").textContent)
    .toContain("correction-waiting");

  fireEvent.click(screen.getByRole("button", { name: "Refresh assignments" }));
  await waitFor(() =>
    expect(screen.getByTestId("assignment-correction-select")).toHaveValue(""));
  expect(screen.queryByTestId("assignment-correction-reminder"))
    .not.toBeInTheDocument();
  expect(within(screen.getByTestId("assignment-correction-select"))
    .queryByRole("option", { name: /correction-waiting/ }))
    .not.toBeInTheDocument();

  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Let the employee decide without the stale correction" },
  });
  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body).not.toHaveProperty("corrects_run_id");
});

test("detail shows an explicit original assignment link with the encoded run id", async () => {
  const corrected = JSON.parse(JSON.stringify(detail));
  corrected.corrects_run_id = "run/original 1";
  (getAssignment as jest.Mock).mockResolvedValue(corrected);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const link = await screen.findByTestId("assignment-original-link");
  expect(link).toHaveTextContent("Open original assignment");
  expect(link).toHaveAttribute("href", "/assignments?run=run%2Foriginal%201");
  expect(link).toHaveClass(
    "order-1", "inline-flex", "min-h-[44px]", "items-center",
    "justify-center", "text-sm", "font-medium", "underline", "break-words");
  expect(link.className).toMatch(/focus-visible:/);
  expect(link.className).toMatch(/dark:text-/);
  const originalRunId = screen.getByText("run/original 1");
  expect(originalRunId).toHaveClass("order-2", "text-xs", "break-all");
  expect(originalRunId.className).not.toMatch(/truncate|line-clamp/);
  expect(screen.getByTestId("assignment-detail").textContent)
    .toContain("run/original 1");
});

test("detail does not infer an original assignment link without an explicit correction", async () => {
  render(<AssignmentPanel linkedRunId="run-1" />);
  await screen.findByTestId("assignment-detail");
  expect(screen.queryByTestId("assignment-original-link"))
    .not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-correction-select"))
    .not.toBeInTheDocument();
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
  expect(content.getByText("Run-level effective lessons"))
    .toBeInTheDocument();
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

test("review evidence source references match colliding workbook option labels", async () => {
  const evidenceDetail = JSON.parse(JSON.stringify(detail));
  evidenceDetail.run_id = "run-workbook-source-reference";
  const externalIds = ["workbook-binding-alpha", "workbook-binding-beta"];
  const workbookBinding = (externalId: string) => ({
    original_file_name: "supplier-prices.xlsx",
    dataset_name: "supplier-prices",
    sheet: "Prices",
    source: "upload",
    external_id: externalId,
    source_version: "shared-version-2026-07-14",
    row_count: 10,
  });
  const listSource = (externalId: string) => ({
    ...workbookBinding(externalId),
    file_name: "supplier-prices.xlsx",
    kind: "workbook",
  });
  evidenceDetail.assignment.sources = [
    { kind: "workbook", binding: workbookBinding(externalIds[0]) },
    { kind: "workbook", binding: workbookBinding(externalIds[1]) },
  ];
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    listSource(externalIds[0]),
    listSource(externalIds[1]),
  ]);
  (getAssignment as jest.Mock).mockResolvedValue(evidenceDetail);

  render(<AssignmentPanel linkedRunId="run-workbook-source-reference" />);
  const review = await screen.findByTestId("assignment-review-evidence");
  const sourceSelect = await screen.findByTestId("assignment-source-select");
  const options = await within(sourceSelect).findAllByRole("option");

  const optionReferences = options
    .map((option) => (option.textContent ?? "").match(/#[0-9a-z]{7}/)?.[0] ?? "")
    .filter(Boolean)
    .sort();
  const reviewReferences = (review.textContent ?? "")
    .match(/#[0-9a-z]{7}/g)
    ?.sort() ?? [];

  expect(options).toHaveLength(2);
  expect(optionReferences).toHaveLength(2);
  expect(optionReferences).toEqual(reviewReferences);
  for (const externalId of externalIds) {
    expect(review.textContent ?? "").not.toContain(externalId);
    expect(sourceSelect.textContent ?? "").not.toContain(externalId);
  }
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

test("review evidence reports model decisions, hides rejected identities, and stays collapsed", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  reviewed.run_id = "run-model-review";
  reviewed.model_review = [
    {
      stage: "employee_proposal",
      profile: "balanced",
      version: "2026-01",
      provider: "Provider One",
      model: "model-one",
      attempt_id: "attempt-7",
      generation_id: "generation-9",
      state: "reported",
    },
    {
      stage: "employee_adaptation",
      profile: "strict",
      version: "2026-02",
      provider: "hidden-provider",
      model: "hidden-model",
      attempt_id: "attempt-8",
      generation_id: null,
      state: "rejected",
    },
    {
      stage: "employee_proposal",
      profile: "other",
      version: "2026-03",
      provider: "unconfirmed-provider",
      model: "unconfirmed-model",
      attempt_id: null,
      generation_id: "generation-10",
      state: "unconfirmed",
    },
    { stage: "employee_proposal", state: "reported" },
    null,
  ];
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);

  render(<AssignmentPanel linkedRunId="run-model-review" />);
  const review = await screen.findByTestId(
    "assignment-review-evidence") as HTMLDetailsElement;
  expect(review.open).toBe(false);

  const content = review.textContent ?? "";
  expect(content).toContain("Recorded model decisions");
  expect(content).toContain("Employee proposal");
  expect(content).toContain("Profile balanced");
  expect(content).toContain("Version 2026-01");
  expect(content).toContain("Attempt attempt-7");
  expect(content).toContain("Generation generation-9");
  expect(content).toContain("Provider reported");
  expect(content).toContain("Provider One");
  expect(content).toContain("model-one");
  expect(content).toContain("Employee adaptation");
  expect(content).toContain("Profile strict");
  expect(content).toContain("Version 2026-02");
  expect(content).toContain("Attempt attempt-8");
  expect(content).toContain("No response accepted");
  expect(content).toContain("Model identity unconfirmed");
  expect(content).toContain("Model responses do not establish task success.");
  expect(content).not.toContain("hidden-provider");
  expect(content).not.toContain("hidden-model");
  expect(content).not.toContain("unconfirmed-provider");
  expect(content).not.toContain("unconfirmed-model");
  expect(review.open).toBe(false);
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

  expect(content.getByText("Run-level effective lessons"))
    .toBeInTheDocument();
  expect(content.getByText("No run-level effective lessons recorded."))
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

test("historical applied results are shown as previous results without current treatment", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    assignment: {
      ...detail.assignment,
      status: "completed",
      steps: detail.assignment.steps.map((step) => {
        if (step.step_id === "doc") {
          return {
            ...step,
            historical_result: true,
            result_value: "42",
            result_unit: "USD",
            result_measure: "total",
            row_scope: { column: "Invoice", selected_count: 2 },
            price_proof: {
              sheet: "Invoices",
              version: "v1",
              column: "Amount",
              rows: [2, 3],
            },
          };
        }
        if (step.step_id === "send") {
          return {
            ...step,
            status: "applied",
            result_value: "7",
            result_unit: "USD",
          };
        }
        return step;
      }),
    },
  });

  render(<AssignmentPanel linkedRunId="run-1" />);
  const panel = await screen.findByTestId("assignment-detail");

  const historical = within(panel).getByTestId("assignment-result-doc");
  expect(historical).toHaveTextContent("Previous result: 42 USD");
  expect(historical).not.toHaveTextContent(/^Result: 42 USD/);
  expect(within(panel).getByTestId("assignment-result-row-scope-doc")).toBeInTheDocument();
  expect(within(panel).getByTestId("assignment-result-price-proof-doc")).toBeInTheDocument();
  expect(within(panel).getByTestId("assignment-result-price-proof-reminder-doc")).toHaveTextContent(
    "Prices use the saved workbook values",
  );

  const current = within(panel).getByTestId("assignment-result-send");
  expect(current).toHaveTextContent("Result: 7 USD");
  expect(current).not.toHaveTextContent(/^Previous result/);

  const previousWork = within(panel).getByText("Previous").closest("li");
  expect(previousWork).toHaveTextContent("Render response");
  expect(previousWork?.querySelector(".text-emerald-600")).toBeNull();
});

test("applied results show discount dates as considered agreement windows", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    assignment: {
      ...detail.assignment,
      steps: detail.assignment.steps.map((step) =>
        step.step_id === "send"
          ? {
              ...step,
              status: "applied",
              result_value: "95.00",
              adapter: "quote.calculate",
              discount_dates: {
                as_of: "2026-01-15",
                windows: [
                  { effective_from: "2026-01-01", effective_to: "2026-01-31" },
                  { effective_from: "2026-02-01" },
                ],
              },
            }
          : step
      ),
    },
  });

  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-send");
  expect(result.querySelector("details")).not.toHaveAttribute("open");
  expect(result).toHaveTextContent("Discount dates");
  expect(result).toHaveTextContent("Pricing date: 2026-01-15");
  expect(result).toHaveTextContent("Agreement window: 2026-01-01 to 2026-01-31");
  expect(result).toHaveTextContent("Agreement window: From 2026-02-01");
  expect(result).toHaveTextContent("Check the line totals to see which discounts applied.");
});

test("outdated artifacts show guidance instead of a download while valid artifacts remain downloadable", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    can_download_email_drafts: true,
    assignment: {
      ...detail.assignment,
      deliverables: [
        {
          ...detail.assignment.deliverables[0],
          deliverable_id: "old-1",
          description: "Superseded workbook",
          status: "outdated",
          artifact_path: "/tmp/old.xlsx",
        },
        {
          ...detail.assignment.deliverables[0],
          deliverable_id: "new-1",
          description: "Updated workbook",
          status: "applied",
          artifact_path: "/tmp/new.xlsx",
        },
      ],
    },
  });

  render(<AssignmentPanel linkedRunId="run-1" />);
  const panel = await screen.findByTestId("assignment-detail");

  expect(within(panel).getByText("Superseded workbook")).toBeVisible();
  expect(within(panel).queryByTestId("assignment-download-old-1")).not.toBeInTheDocument();
  expect(
    within(panel).getByTestId("assignment-outdated-guidance-old-1"),
  ).toHaveTextContent(
    "Source changed. Review the updated result before downloading.",
  );
  expect(within(panel).getByTestId("assignment-download-new-1")).toBeVisible();
});

test("outdated email drafts stay hidden even for an authorized owner", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    can_download_email_drafts: true,
    assignment: {
      ...detail.assignment,
      deliverables: [
        {
          ...detail.assignment.deliverables[0],
          deliverable_id: "email-old-1",
          kind: "email_draft",
          description: "Superseded reviewer note",
          status: "outdated",
          artifact_path: "/tmp/old-email.txt",
        },
      ],
    },
  });

  render(<AssignmentPanel linkedRunId="run-1" />);
  const panel = await screen.findByTestId("assignment-detail");

  expect(within(panel).getByText("Superseded reviewer note")).toBeVisible();
  expect(within(panel).queryByRole("button", { name: "Download draft" })).not.toBeInTheDocument();
  expect(
    within(panel).getByTestId("assignment-outdated-guidance-email-old-1"),
  ).toHaveTextContent(
    "Source changed. Review the updated result before downloading.",
  );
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
      teaching_revision: "untrained",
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
  expect(within(panel).getByText(/Plan revision/)).toBeInTheDocument();
  expect(within(panel).queryByText(/teaching untrained/i)).not.toBeInTheDocument();
  expect(within(panel).queryByTestId("teaching-snapshot-note")).not.toBeInTheDocument();
  expect(within(panel).getByTestId("assignment-download-doc-1")).toBeInTheDocument();
  expect(within(panel).getByTestId("mapping-correct-amount")).toBeInTheDocument();
});

test("completed assignment shows criteria met as the business outcome basis", async () => {
  (getAssignment as jest.Mock).mockResolvedValue({
    ...detail,
    employee_job: {
      ...detail.employee_job,
      business_outcome: {
        state: "satisfied",
        basis: "criteria_met",
        verdict: null,
      },
    },
    assignment: {
      ...detail.assignment,
      status: "completed",
      teaching_revision: "untrained",
    },
  });
  render(<AssignmentPanel />);
  const panel = await screen.findByTestId("assignment-detail");

  expect(within(panel).getByTestId("assignment-employee-job")).toHaveTextContent(/criteria met/i);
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

test("legacy running assignment stopped by the work limit shows Stopped, keeps history, and hides run controls", async () => {
  const stopped = JSON.parse(JSON.stringify(detail));
  stopped.assignment.status = "running";
  stopped.assignment.steps = [{
    ...stopped.assignment.steps[0],
    step_id: "review",
    title: "Read supplier records",
    status: "failed",
    effect: "read_only",
    adapter: "action.registry",
    operation_type: "retrieve",
    failure: { reason: "assignment_budget_exhausted" },
  }];
  delete stopped.assignment.steps[0].operation_id;
  stopped.operations = [
    { step_id: "review", type: "retrieve", operation_id: "attempt-one", status: "applied" },
    { step_id: "review", type: "retrieve", operation_id: "attempt-zero", status: "failed" },
  ];
  (getAssignment as jest.Mock).mockResolvedValue(stopped);

  render(<AssignmentPanel linkedRunId="run-1" />);
  const panel = await screen.findByTestId("assignment-detail");
  const status = within(panel).getByTestId("assignment-detail-status");
  expect(status).toHaveTextContent(/^Stopped$/);
  expect(status).not.toHaveTextContent(/running/i);
  expect(within(panel).queryByText(/\brunning\b/i)).not.toBeInTheDocument();

  const notice = within(panel).getByTestId("assignment-stopped-notice");
  expect(notice).toHaveAttribute("role", "status");
  expect(notice).toHaveTextContent(
    "The work limit was reached before this read could start. Read history shows earlier attempts only. Start a new assignment to check the records again.",
  );
  expect(notice).toHaveClass("text-base");
  expect(notice).toHaveClass("dark:border-slate-600", "dark:bg-slate-900", "dark:text-slate-100");

  expect(within(panel).queryByRole("button", { name: "Resume" })).not.toBeInTheDocument();
  expect(within(panel).queryByRole("button", { name: "Reassess teaching" })).not.toBeInTheDocument();
  expect(within(panel).queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();

  const summary = within(panel).getByText(/Read history \(2\)/);
  const history = summary.closest("details")!;
  await userEvent.setup().click(summary);
  expect(within(history).getByText("attempt-one")).toBeVisible();
  expect(within(history).getByText("attempt-zero")).toBeVisible();
  expect(within(history).getByText("Read succeeded")).toBeVisible();
  expect(within(history).getByText("Failed")).toBeVisible();
  expect(cancelAssignment).not.toHaveBeenCalled();
  expect(reassessAssignment).not.toHaveBeenCalled();
  expect(resumeAssignment).not.toHaveBeenCalled();
  expect(recheckAssignmentRead).not.toHaveBeenCalled();
});

test("legacy stopped assignment with a single generic failed retrieve receipt shows read history without arithmetic", async () => {
  const stopped = JSON.parse(JSON.stringify(detail));
  stopped.assignment.status = "running";
  stopped.assignment.steps = [{
    ...stopped.assignment.steps[0],
    step_id: "review",
    title: "Read supplier records",
    status: "failed",
    effect: "read_only",
    adapter: "action.registry",
    operation_type: "retrieve",
    failure: { reason: "assignment_budget_exhausted" },
  }];
  delete stopped.assignment.steps[0].operation_id;
  stopped.operations = [
    { step_id: "review", type: "retrieve", operation_id: "attempt-generic", status: "failed" },
  ];
  (getAssignment as jest.Mock).mockResolvedValue(stopped);

  render(<AssignmentPanel linkedRunId="run-1" />);
  const panel = await screen.findByTestId("assignment-detail");
  expect(within(panel).getByTestId("assignment-detail-status")).toHaveTextContent(/^Stopped$/);
  expect(within(panel).getByTestId("assignment-stopped-notice")).toHaveTextContent(
    "The work limit was reached before this read could start. Read history shows earlier attempts only. Start a new assignment to check the records again.",
  );

  const summary = within(panel).getByText(/Read history \(1\)/);
  const history = summary.closest("details")!;
  expect(history).not.toHaveAttribute("open");
  await userEvent.setup().click(summary);
  expect(within(history).getByText("attempt-generic")).toBeVisible();
  expect(within(history).getByText("Failed")).toBeVisible();
  expect(within(history).queryByText(/Source arithmetic/)).toBeNull();
});

test("legacy stopped assignment without a matching failed retrieve receipt omits the read history promise", async () => {
  const stopped = JSON.parse(JSON.stringify(detail));
  stopped.assignment.status = "running";
  stopped.assignment.steps = [{
    ...stopped.assignment.steps[0],
    step_id: "review",
    title: "Read supplier records",
    status: "failed",
    effect: "read_only",
    adapter: "action.registry",
    operation_type: "retrieve",
    failure: { reason: "assignment_budget_exhausted" },
  }];
  delete stopped.assignment.steps[0].operation_id;
  stopped.operations = [
    { step_id: "review", type: "retrieve", operation_id: "attempt-applied", status: "applied" },
    { step_id: "other", type: "retrieve", operation_id: "attempt-unrelated", status: "failed" },
  ];
  (getAssignment as jest.Mock).mockResolvedValue(stopped);

  render(<AssignmentPanel linkedRunId="run-1" />);
  const panel = await screen.findByTestId("assignment-detail");
  expect(within(panel).getByTestId("assignment-detail-status")).toHaveTextContent(/^Stopped$/);
  const notice = within(panel).getByTestId("assignment-stopped-notice");
  expect(notice).toHaveTextContent(
    "The work limit was reached before this read could start. Start a new assignment to check the records again.",
  );
  expect(notice).not.toHaveTextContent(/Read history shows earlier attempts only/);
  expect(within(panel).queryByText(/Read history/)).not.toBeInTheDocument();
});

test("running assignment with a failed budget-exhausted read plus another running step keeps running status and controls", async () => {
  const running = JSON.parse(JSON.stringify(detail));
  running.assignment.status = "running";
  running.assignment.steps = [
    {
      ...running.assignment.steps[0],
      step_id: "review",
      title: "Read supplier records",
      status: "failed",
      effect: "read_only",
      adapter: "action.registry",
      operation_type: "retrieve",
      failure: { reason: "assignment_budget_exhausted" },
    },
    {
      ...running.assignment.steps[0],
      step_id: "follow-up",
      title: "Read remaining records",
      status: "running",
      effect: "read_only",
      adapter: "action.registry",
      operation_type: "retrieve",
      operation_id: "attempt-current",
    },
  ];
  delete running.assignment.steps[0].operation_id;
  (getAssignment as jest.Mock).mockResolvedValue(running);

  render(<AssignmentPanel linkedRunId="run-1" />);
  const panel = await screen.findByTestId("assignment-detail");
  expect(within(panel).getByTestId("assignment-detail-status")).toHaveTextContent(/^running$/);
  expect(within(panel).queryByTestId("assignment-stopped-notice")).not.toBeInTheDocument();
  expect(within(panel).getByRole("button", { name: "Resume" })).toBeEnabled();
  expect(within(panel).getByRole("button", { name: "Reassess teaching" })).toBeEnabled();
  expect(within(panel).getByRole("button", { name: "Cancel" })).toBeEnabled();
});

test("genuine running assignment keeps running status and run controls", async () => {
  const running = JSON.parse(JSON.stringify(detail));
  running.assignment.status = "running";
  running.assignment.steps = [{
    ...running.assignment.steps[0],
    step_id: "review",
    title: "Read supplier records",
    status: "running",
    effect: "read_only",
    adapter: "action.registry",
    operation_type: "retrieve",
    operation_id: "attempt-current",
  }];
  (getAssignment as jest.Mock).mockResolvedValue(running);

  render(<AssignmentPanel linkedRunId="run-1" />);
  const panel = await screen.findByTestId("assignment-detail");
  expect(within(panel).getByTestId("assignment-detail-status")).toHaveTextContent(/^running$/);
  expect(within(panel).queryByTestId("assignment-stopped-notice")).not.toBeInTheDocument();
  expect(within(panel).getByRole("button", { name: "Resume" })).toBeEnabled();
  expect(within(panel).getByRole("button", { name: "Reassess teaching" })).toBeEnabled();
  expect(within(panel).getByRole("button", { name: "Cancel" })).toBeEnabled();
});

function completedSavedPriceDetail(
  configure: (priced: any) => void = () => {},
) {
  const priced = JSON.parse(JSON.stringify(detail));
  priced.assignment.status = "completed";
  priced.assignment.steps[0].result_value = "42";
  priced.assignment.steps[0].result_unit = "USD";
  priced.assignment.steps[0].result_measure = "Total";
  configure(priced);
  return priced;
}

describe("assignment saved price warning", () => {
  afterEach(() => {
    jest.useRealTimers();
  });

  test("saved price warning treats the UTC end date as inclusive and rolls over at midnight", async () => {
    jest.useFakeTimers();
    jest.setSystemTime(Date.UTC(2026, 11, 12, 23, 59, 0, 0));
    const priced = completedSavedPriceDetail((value) => {
      value.assignment.steps[0].price_proof = {
        sheet: "Prices",
        version: "source-version-boundary",
        column: "SellingPrice",
        rows: [2],
        row_dates: [{ row: 2, valid_to: "2026-12-12" }],
      };
    });
    (getAssignment as jest.Mock).mockResolvedValue(priced);
    render(<AssignmentPanel linkedRunId="run-1" />);
    await screen.findByTestId("assignment-deliverables");
    expect(screen.queryByTestId("assignment-saved-price-warning"))
      .not.toBeInTheDocument();

    await act(async () => {
      jest.advanceTimersByTime(61_000);
    });

    const warning = screen.getByTestId("assignment-saved-price-warning");
    expect(warning).toHaveTextContent("Earliest lapsed date: 2026-12-12");
    expect(warning).toHaveTextContent("Sheet: Prices");
    expect(warning).toHaveTextContent("Row 2");
    expect(warning.textContent).not.toMatch(/expir/i);
  });

  test("saved price warning shows the earliest lapsed date across multiple prices", async () => {
    const priced = completedSavedPriceDetail((value) => {
      value.assignment.steps[0].price_proof = {
        sheet: "Retail prices",
        version: "source-version-retail",
        column: "SellingPrice",
        rows: [2, 3],
        row_dates: [
          { row: 2, valid_to: "2020-02-01" },
          { row: 3, valid_to: "2020-01-15" },
        ],
      };
      value.assignment.steps[1].status = "applied";
      value.assignment.steps[1].result_value = "7";
      value.assignment.steps[1].price_proof = {
        sheet: "Supplier prices",
        version: "source-version-supplier",
        column: "Cost",
        rows: [5],
        row_dates: [{ row: 5, valid_to: "2020-03-01" }],
      };
    });
    (getAssignment as jest.Mock).mockResolvedValue(priced);
    render(<AssignmentPanel linkedRunId="run-1" />);

    const warning = await screen.findByTestId("assignment-saved-price-warning");
    expect(warning).toHaveTextContent("Earliest lapsed date: 2020-01-15");
    expect(warning).toHaveTextContent("Sheet: Retail prices");
    expect(warning).toHaveTextContent("Row 3");
    expect(warning.textContent).not.toContain("2020-02-01");
    expect(warning.textContent).not.toContain("2020-03-01");
  });


  test("historical expired proof does not warn for a current unexpired price", async () => {
    jest.useFakeTimers();
    jest.setSystemTime(Date.UTC(2026, 11, 12, 12, 0, 0, 0));
    const priced = completedSavedPriceDetail((value) => {
      value.assignment.steps[0].historical_result = true;
      value.assignment.steps[0].price_proof = {
        sheet: "Historical prices",
        version: "source-version-historical",
        column: "SellingPrice",
        rows: [2],
        row_dates: [{ row: 2, valid_to: "2020-01-01" }],
      };
      value.assignment.steps[1].status = "applied";
      value.assignment.steps[1].result_value = "7";
      value.assignment.steps[1].price_proof = {
        sheet: "Current prices",
        version: "source-version-current",
        column: "SellingPrice",
        rows: [3],
        row_dates: [{ row: 3, valid_to: "2026-12-20" }],
      };
    });
    (getAssignment as jest.Mock).mockResolvedValue(priced);
    render(<AssignmentPanel linkedRunId="run-1" />);
    await screen.findByTestId("assignment-deliverables");

    expect(screen.queryByTestId("assignment-saved-price-warning"))
      .not.toBeInTheDocument();
  });

  test("current expired price warns with its own date despite an earlier historical proof", async () => {
    jest.useFakeTimers();
    jest.setSystemTime(Date.UTC(2026, 11, 12, 12, 0, 0, 0));
    const priced = completedSavedPriceDetail((value) => {
      value.assignment.steps[0].historical_result = true;
      value.assignment.steps[0].price_proof = {
        sheet: "Historical prices",
        version: "source-version-historical",
        column: "SellingPrice",
        rows: [2],
        row_dates: [{ row: 2, valid_to: "2020-01-01" }],
      };
      value.assignment.steps[1].status = "applied";
      value.assignment.steps[1].result_value = "7";
      value.assignment.steps[1].price_proof = {
        sheet: "Current prices",
        version: "source-version-current",
        column: "SellingPrice",
        rows: [3],
        row_dates: [{ row: 3, valid_to: "2026-12-11" }],
      };
    });
    (getAssignment as jest.Mock).mockResolvedValue(priced);
    render(<AssignmentPanel linkedRunId="run-1" />);

    const warning = await screen.findByTestId("assignment-saved-price-warning");
    expect(warning).toHaveTextContent("Earliest lapsed date: 2026-12-11");
    expect(warning).toHaveTextContent("Sheet: Current prices");
    expect(warning).toHaveTextContent("Row 3");
    expect(warning.textContent).not.toContain("2020-01-01");
  });
  test("saved price warning caps a large list at the first three rows", async () => {
    const priced = completedSavedPriceDetail((value) => {
      value.assignment.steps[0].price_proof = {
        sheet: "Prices",
        version: "source-version-large-list",
        column: "SellingPrice",
        rows: [2, 2, 3, 4, 5, 6],
        row_dates: [
          { row: 2, valid_to: "2020-01-01" },
          { row: 2, valid_to: "2020-01-01" },
          { row: 3, valid_to: "2020-01-01" },
          { row: 4, valid_to: "2020-01-01" },
          { row: 5, valid_to: "2020-01-01" },
          { row: 6, valid_to: "2020-01-01" },
        ],
      };
    });
    (getAssignment as jest.Mock).mockResolvedValue(priced);
    render(<AssignmentPanel linkedRunId="run-1" />);

    const warning = await screen.findByTestId("assignment-saved-price-warning");
    expect(warning).toHaveTextContent("Earliest lapsed date: 2020-01-01");
    expect(warning).toHaveTextContent("Sheet: Prices");
    expect(warning).toHaveTextContent("Row 2");
    expect(warning).toHaveTextContent("Row 3");
    expect(warning).toHaveTextContent("Row 4");
    expect(warning).not.toHaveTextContent("Row 5");
    expect(warning).not.toHaveTextContent("Row 6");
    expect(warning.textContent).toMatch(/(?:\band\s+|\+\s*)?2 more\b/);
    expect(warning.textContent?.match(/\b2 more\b/g)).toHaveLength(1);
    expect(
      within(warning)
        .getAllByRole("listitem")
        .filter((li) => li.textContent?.endsWith("Row 2")),
    ).toHaveLength(1);
  });

  test("saved price warning ignores undated, unrelated, unconfirmed and valid rows", async () => {
    const priced = completedSavedPriceDetail((value) => {
      value.assignment.steps[0].price_proof = {
        sheet: "Prices",
        version: "source-version-ignored",
        column: "SellingPrice",
        rows: [2, 3],
        row_dates: [
          { row: 2, valid_to: "" },
          { row: 3 },
          { row: 8, valid_to: "2020-01-01" },
          { row: 2, valid_to: "2999-01-01" },
        ],
      };
      value.assignment.steps[1].price_proof = {
        sheet: "Unconfirmed prices",
        version: "source-version-unconfirmed",
        column: "Cost",
        rows: [5],
        row_dates: [{ row: 5, valid_to: "2020-01-01" }],
      };
    });
    (getAssignment as jest.Mock).mockResolvedValue(priced);
    render(<AssignmentPanel linkedRunId="run-1" />);
    await screen.findByTestId("assignment-deliverables");

    expect(screen.queryByTestId("assignment-saved-price-warning"))
      .not.toBeInTheDocument();
  });

  test("saved price warning follows a reopened selection", async () => {
    const priced = completedSavedPriceDetail((value) => {
      value.assignment.steps[0].price_proof = {
        sheet: "Prices",
        version: "source-version-selection",
        column: "SellingPrice",
        rows: [2],
        row_dates: [{ row: 2, valid_to: "2020-01-01" }],
      };
    });
    const other = JSON.parse(JSON.stringify(detail));
    other.run_id = "run-2";
    other.assignment.assignment_id = "asg-2";
    other.assignment.objective = "Other completed work";
    other.assignment.status = "completed";
    other.assignment.steps[0].result_value = "7";
    other.assignment.steps[0].result_unit = "USD";
    (listAssignments as jest.Mock).mockResolvedValue([
      {
        run_id: "run-1",
        status: "completed",
        assignment: {
          ...priced.assignment,
          state: "completed",
          current_action: null,
        },
      },
      {
        run_id: "run-2",
        status: "completed",
        assignment: {
          ...other.assignment,
          state: "completed",
          current_action: null,
        },
      },
    ]);
    (getAssignment as jest.Mock).mockImplementation(
      async (runId: string) => runId === "run-1" ? priced : other);
    render(<AssignmentPanel linkedRunId="run-1" />);

    expect(await screen.findByTestId("assignment-saved-price-warning"))
      .toBeVisible();
    fireEvent.click(screen.getByTestId("assignment-summary-run-2"));
    await waitFor(() => expect(
      screen.queryByTestId("assignment-saved-price-warning"),
    ).not.toBeInTheDocument());
    await waitFor(() => expect(
      screen.getByTestId("assignment-detail"),
    ).toHaveTextContent("Other completed work"));
    fireEvent.click(screen.getByTestId("assignment-summary-run-1"));

    expect(await screen.findByTestId("assignment-saved-price-warning"))
      .toBeVisible();
  });

  test("saved price warning leaves the artifact download available", async () => {
    const priced = completedSavedPriceDetail((value) => {
      value.assignment.steps[0].price_proof = {
        sheet: "Prices",
        version: "source-version-download",
        column: "SellingPrice",
        rows: [2],
        row_dates: [{ row: 2, valid_to: "2020-01-01" }],
      };
    });
    (getAssignment as jest.Mock).mockResolvedValue(priced);
    render(<AssignmentPanel linkedRunId="run-1" />);

    const warning = await screen.findByTestId("assignment-saved-price-warning");
    const artifacts = screen.getByTestId("assignment-deliverables");
    const overview = screen.getByTestId("assignment-overview");
    const download = within(overview).getByTestId("assignment-download-doc-1");
    expect(warning).toBeVisible();
    expect(artifacts).toBeVisible();
    expect(within(artifacts).queryByTestId("assignment-download-doc-1"))
      .not.toBeInTheDocument();
    expect(download).toBeVisible();
    expect(download).toBeEnabled();
  });

  test("saved price warning appears in the overview before ready downloads only once", async () => {
    const priced = completedSavedPriceDetail((value) => {
      value.assignment.steps[0].price_proof = {
        sheet: "Prices",
        version: "source-version-overview-order",
        column: "SellingPrice",
        rows: [2],
        row_dates: [{ row: 2, valid_to: "2020-01-01" }],
      };
    });
    (getAssignment as jest.Mock).mockResolvedValue(priced);
    render(<AssignmentPanel linkedRunId="run-1" />);

    const overview = await screen.findByTestId("assignment-overview");
    const warning = await within(overview)
      .findByTestId("assignment-saved-price-warning");
    const actions = within(overview).getByTestId("assignment-overview-actions");
    const artifacts = screen.getByTestId("assignment-deliverables");
    const download = within(actions).getByTestId("assignment-download-doc-1");

    expect(screen.getAllByTestId("assignment-saved-price-warning"))
      .toHaveLength(1);
    expect(within(artifacts).queryByTestId("assignment-saved-price-warning"))
      .not.toBeInTheDocument();
    expect(warning).toHaveTextContent("Saved price date needs review");
    expect(warning).toHaveTextContent("Earliest lapsed date: 2020-01-01");
    expect(warning).toHaveTextContent(
      "Recheck the source and prepare a new quote before using the quote or draft.",
    );
    expect(
      warning.compareDocumentPosition(actions) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(download).toBeVisible();
    expect(download).toBeEnabled();
  });

  test("saved price warning stays with artifacts when no overview downloads exist", async () => {
    const priced = completedSavedPriceDetail((value) => {
      value.assignment.deliverables[0].status = "outdated";
      value.assignment.steps[0].price_proof = {
        sheet: "Prices",
        version: "source-version-artifact-only",
        column: "SellingPrice",
        rows: [2],
        row_dates: [{ row: 2, valid_to: "2020-01-01" }],
      };
    });
    (getAssignment as jest.Mock).mockResolvedValue(priced);
    render(<AssignmentPanel linkedRunId="run-1" />);

    const artifacts = await screen.findByTestId("assignment-deliverables");
    const overview = screen.getByTestId("assignment-overview");
    const warning = await within(artifacts)
      .findByTestId("assignment-saved-price-warning");
    const artifactLabel = within(artifacts).getByText("Prepared response");

    expect(within(overview).queryByTestId("assignment-overview-actions"))
      .not.toBeInTheDocument();
    expect(screen.getAllByTestId("assignment-saved-price-warning"))
      .toHaveLength(1);
    expect(
      warning.compareDocumentPosition(artifactLabel)
        & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });
});

test.each([
  [
    "same second file, dataset, and sheet",
    "shared-price-list.xlsx",
    "shared-price-list",
    "Prices",
  ],
  [
    "different second file, dataset, and sheet",
    "autumn-price-list.xlsx",
    "autumn-price-list",
    "Autumn Prices",
  ],
])(
  "repeated refresh clears removed selections for %s in both selects",
  async (_variant, secondFileName, secondDatasetName, secondSheet) => {
    const fileName = "shared-price-list.xlsx";
    const first = {
      dataset_name: "shared-price-list",
      sheet: "Prices",
      file_name: fileName,
      kind: "workbook",
      source: "onedrive",
      external_id: "price-a",
      source_version: "v1",
      columns: ["Item", "Price", "Currency"],
      numeric_columns: ["Price"],
    };
    const second = {
      ...first,
      dataset_name: secondDatasetName,
      sheet: secondSheet,
      file_name: secondFileName,
      external_id: "price-b",
    };
    (listAssignmentSources as jest.Mock)
      .mockResolvedValueOnce([first])
      .mockResolvedValueOnce([second])
      .mockResolvedValueOnce([first])
      .mockResolvedValueOnce([first]);
    (getAssignment as jest.Mock).mockResolvedValue({
      ...detail,
      employee_job: {
        ...detail.employee_job,
        open_obligations: [{
          question_id: "q-source",
          question: "Which source contains the price?",
          kind: "missing_evidence",
        }],
      },
    });
    const firstKey = sourceOptionKey(
      first.dataset_name, first.sheet, first.source, first.external_id);
    const secondKey = sourceOptionKey(
      second.dataset_name, second.sheet, second.source, second.external_id);
    const optionValues = (select: HTMLElement) =>
      within(select).getAllByRole("option").map(
        (option) => (option as HTMLOptionElement).value);

    render(<AssignmentPanel />);
    const sourceSelect = await screen.findByTestId("assignment-source-select");
    await waitFor(() => expect(sourceSelect).toHaveValue(firstKey));

    fireEvent.change(screen.getByTestId("assignment-source-query"), {
      target: { value: "price-b" },
    });
    fireEvent.click(screen.getByTestId("assignment-source-search"));
    const answerSelect = await screen.findByTestId(
      "assignment-answer-source-select",
    );
    await waitFor(() => expect(optionValues(sourceSelect)).toEqual([
      firstKey, secondKey,
    ]));

    fireEvent.change(sourceSelect, { target: { value: secondKey } });
    fireEvent.change(answerSelect, { target: { value: secondKey } });
    expect(sourceSelect).toHaveValue(secondKey);
    expect(answerSelect).toHaveValue(secondKey);

    const refresh = screen.getByRole("button", { name: /refresh data/i });
    fireEvent.click(refresh);
    await waitFor(() => expect(listAssignmentSources).toHaveBeenCalledTimes(3));
    await waitFor(() => expect(sourceSelect).toHaveValue(""));
    await waitFor(() => expect(answerSelect).toHaveValue(""));
    expect(screen.getByText("Choose a data source")).toBeInTheDocument();
    expect(screen.getByText("Choose a source")).toBeInTheDocument();

    fireEvent.click(refresh);
    await waitFor(() => expect(listAssignmentSources).toHaveBeenCalledTimes(4));
    await waitFor(() => expect(sourceSelect).toHaveValue(""));
    await waitFor(() => expect(answerSelect).toHaveValue(""));
    expect(screen.getByText("Choose a data source")).toBeInTheDocument();
    expect(screen.getByText("Choose a source")).toBeInTheDocument();

    fireEvent.change(sourceSelect, { target: { value: firstKey } });
    fireEvent.change(answerSelect, { target: { value: firstKey } });
    expect(sourceSelect).toHaveValue(firstKey);
    expect(answerSelect).toHaveValue(firstKey);
  },
);

test.each(["none", "reorder", "removed"])(
  "checklist selection stays intentional on %s",
  async (scenario) => {
    const a = {
      dataset_name: "spring",
      sheet: "Main",
      kind: "workbook",
      source: "onedrive",
      external_id: "first",
      source_version: "v1",
    };
    const b = {
      ...a,
      dataset_name: "autumn",
      external_id: "second",
    };
    (listAssignmentSources as jest.Mock)
      .mockResolvedValueOnce([a, b])
      .mockResolvedValue(scenario === "removed" ? [b] : [b, a]);

    render(<AssignmentPanel />);
    await screen.findByTestId("assignment-source-select");
    fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));

    const first = await screen.findByTestId(
      "assignment-source-checkbox-spring",
    );
    expect(first).toBeChecked();
    if (scenario === "none") {
      fireEvent.click(first);
    }

    fireEvent.click(screen.getByRole("button", { name: /refresh data/i }));
    await waitFor(() => expect(listAssignmentSources).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: /refresh data/i }),
      ).toBeEnabled(),
    );

    expect(
      screen.getByTestId("assignment-source-checkbox-autumn"),
    ).not.toBeChecked();
    if (scenario === "reorder") {
      expect(
        screen.getByTestId("assignment-source-checkbox-spring"),
      ).toBeChecked();
    }
    if (scenario === "removed") {
      expect(
        screen.getByText(/Some selected sources are no longer available/i),
      ).toBeVisible();
    }
  },
);
test("employee opts into exactly one connected read and can clear the choice", async () => {
  const action = "connected.books.review_supplier_bill";
  (listAssignmentSources as jest.Mock).mockResolvedValue([]);
  (apiClient.get as jest.Mock).mockImplementation(async (path) =>
    path === "/api/assignments/connected-reads" ? { data: { actions: [
      { action, description: "Review a supplier bill", parameters_schema: {
        required: ["bill_id", "receive_ids"],
        properties: {
          bill_id: { type: "string" },
          receive_ids: { type: "array", title: "Receipt IDs" },
        },
      } },
      { action: "connected.inventory.get_purchase_order" },
    ] } } : { data: { scope: launchScope } });
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  const user = userEvent.setup();
  render(<AssignmentPanel />);
  await user.type(screen.getByTestId("assignment-objective-input"), "Review bill 501 for organization 123 against order 601 and receipt 11");
  await user.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  expect((apiClient.get as jest.Mock).mock.calls.some(([path]) =>
    path === "/api/assignments/connected-reads")).toBe(false);
  await user.click(screen.getByRole("button", { name: "Add a connected read" }));
  const picker = await screen.findByLabelText("Connected read");
  expect(picker).toHaveValue("");
  await user.selectOptions(picker, action);
  expect(screen.getByText("Bill ID")).toBeInTheDocument();
  expect(screen.getByText("Receipt IDs")).toBeInTheDocument();
  expect(screen.getByText(/one or more/)).toBeInTheDocument();
  expect(screen.getByText(/exact internal IDs/i)).toBeInTheDocument();
  const fieldNames = screen.getByText("Field names").closest("details");
  expect(fieldNames).not.toBeNull();
  expect(fieldNames).not.toHaveAttribute("open");
  expect(fieldNames).toHaveTextContent("bill_id");
  expect(fieldNames).toHaveTextContent("receive_ids");
  await user.click(screen.getByRole("button", { name: "Clear" }));
  expect(picker).toHaveValue("");
  expect(screen.queryByText("Bill ID")).not.toBeInTheDocument();
  expect(screen.queryByText("Receipt IDs")).not.toBeInTheDocument();
  await user.selectOptions(picker, action);
  await user.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(1));
  const [path, body] = (apiClient.post as jest.Mock).mock.calls[0];
  expect(path).toBe("/api/assignments/from-objective");
  expect(body.authorized_actions).toEqual(["retrieve", "calculate", action]);
  expect(body.sources).toEqual([]);
});

test("a connected read ignores the populated workspace default source", async () => {
  const action = "connected.books.review_supplier_bill";
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "supplier-invoices",
      sheet: "Invoices",
      kind: "workbook",
      source: "onedrive",
      external_id: "invoice-drive-1",
      source_version: "v1",
    },
    {
      dataset_name: "price-list",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "price-drive-1",
      source_version: "v1",
    },
  ]);
  (apiClient.get as jest.Mock).mockImplementation(async (path) =>
    path === "/api/assignments/connected-reads"
      ? { data: { actions: [{ action }] } }
      : { data: { scope: launchScope } });
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  const user = userEvent.setup();
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() => expect(screen.getByTestId("assignment-source-select"))
    .toHaveValue(sourceOptionKey("supplier-invoices", "Invoices", "onedrive", "invoice-drive-1")));
  await user.type(screen.getByTestId("assignment-objective-input"),
    "Review supplier bill 501 against receipt 11");
  await user.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  const checklist = await screen.findByTestId("assignment-source-checklist");
  const checkboxStates = () => within(checklist).getAllByRole("checkbox")
    .map((checkbox) => (checkbox as HTMLInputElement).checked);
  expect(checkboxStates()).toEqual([true, false]);

  await user.click(screen.getByRole("button", { name: "Add a connected read" }));
  const picker = await screen.findByLabelText("Connected read");
  await user.selectOptions(picker, action);
  expect(checkboxStates()).toEqual([false, false]);

  await waitFor(() => expect(
    screen.getByTestId("assignment-start-button")).toBeEnabled());
  await user.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(1));
  const [path, body] = (apiClient.post as jest.Mock).mock.calls[0];
  expect(path).toBe("/api/assignments/from-objective");
  expect(body.sources).toEqual([]);
  expect(body.authorized_actions).toEqual(["retrieve", "calculate", action]);
});

test("a connected read preserves explicit choices and manual deselection across refresh and a fresh task", async () => {
  const action = "connected.books.review_supplier_bill";
  const first = {
    dataset_name: "first-report",
    sheet: "Main",
    kind: "workbook",
    source: "onedrive",
    external_id: "first-1",
    source_version: "v1",
  };
  const second = {
    dataset_name: "second-report",
    sheet: "Main",
    kind: "workbook",
    source: "onedrive",
    external_id: "second-1",
    source_version: "v1",
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([first, second]);
  (apiClient.get as jest.Mock).mockImplementation(async (path) =>
    path === "/api/assignments/connected-reads"
      ? { data: { actions: [{ action }] } }
      : { data: { scope: launchScope } });
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  const sourceCheckbox = (name: string) =>
    screen.getByTestId(`assignment-source-checkbox-${name}`) as HTMLInputElement;
  const waitForCatalog = () =>
    waitFor(() => expect(screen.getByRole(
      "button", { name: "Refresh data" })).toBeEnabled());
  const user = userEvent.setup();
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() => expect(screen.getByTestId("assignment-source-select"))
    .toHaveValue(sourceOptionKey(first.dataset_name, first.sheet, first.source, first.external_id)));
  await user.type(screen.getByTestId("assignment-objective-input"),
    "Review the chosen supplier files");
  await user.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  await screen.findByTestId("assignment-source-checklist");
  expect(sourceCheckbox("first-report")).toBeChecked();
  expect(sourceCheckbox("second-report")).not.toBeChecked();

  await user.click(sourceCheckbox("second-report"));
  expect(sourceCheckbox("first-report")).toBeChecked();
  expect(sourceCheckbox("second-report")).toBeChecked();

  await user.click(screen.getByRole("button", { name: "Add a connected read" }));
  const picker = await screen.findByLabelText("Connected read");
  await user.selectOptions(picker, action);
  expect(sourceCheckbox("first-report")).not.toBeChecked();
  expect(sourceCheckbox("second-report")).toBeChecked();

  let resolveRefresh!: (rows: any[]) => void;
  (listAssignmentSources as jest.Mock).mockReturnValueOnce(
    new Promise<any[]>((resolve) => { resolveRefresh = resolve; }));
  await user.click(screen.getByRole("button", { name: "Refresh data" }));
  await act(async () => { resolveRefresh([first, second]); });
  await waitForCatalog();
  expect(sourceCheckbox("first-report")).not.toBeChecked();
  expect(sourceCheckbox("second-report")).toBeChecked();

  await user.click(sourceCheckbox("second-report"));
  expect(sourceCheckbox("second-report")).not.toBeChecked();

  let resolveDeselectRefresh!: (rows: any[]) => void;
  (listAssignmentSources as jest.Mock).mockReturnValueOnce(
    new Promise<any[]>((resolve) => { resolveDeselectRefresh = resolve; }));
  await user.click(screen.getByRole("button", { name: "Refresh data" }));
  await act(async () => { resolveDeselectRefresh([first, second]); });
  await waitForCatalog();
  expect(sourceCheckbox("first-report")).not.toBeChecked();
  expect(sourceCheckbox("second-report")).not.toBeChecked();

  await user.click(sourceCheckbox("second-report"));
  await waitFor(() => expect(
    screen.getByTestId("assignment-start-button")).toBeEnabled());
  await user.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(1));
  const firstBody = (apiClient.post as jest.Mock).mock.calls[0][1];
  expect(firstBody.sources).toEqual([
    expect.objectContaining({ dataset_name: "second-report", sheet: "Main" }),
  ]);

  await waitFor(() => expect(
    screen.getByTestId("assignment-objective-input")).toHaveValue(""));
  await user.type(screen.getByTestId("assignment-objective-input"),
    "Start a fresh connected review");
  await user.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  await user.click(screen.getByRole("button", { name: "Add a connected read" }));
  const freshPicker = await screen.findByLabelText("Connected read");
  await user.selectOptions(freshPicker, action);
  expect(sourceCheckbox("first-report")).not.toBeChecked();
  expect(sourceCheckbox("second-report")).not.toBeChecked();
  await waitFor(() => expect(
    screen.getByTestId("assignment-start-button")).toBeEnabled());
  await user.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(2));
  const nextBody = (apiClient.post as jest.Mock).mock.calls[1][1];
  expect(nextBody.sources).toEqual([]);
});

test("read review shows the amount with optional source versions", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  delete reviewed.assignment.steps[0].result_breakdown;
  Object.assign(reviewed.assignment.steps[0], {
    result_value: "43.00", result_unit: "CAD",
    result_sources: [
      {kind: "bill", resource_id: "501", version: "v2"},
      {kind: "purchase_receive", resource_id: "11", version: ""},
    ],
  });
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const summary = await screen.findByText("Verify sources (2)");
  expect(summary.closest("details")).not.toHaveAttribute("open");
  await userEvent.setup().click(summary);
  expect(screen.getByText(/bill · 501 · v2/)).toBeVisible();
  expect(screen.getByText(/purchase receive · 11 · Version unavailable/)).toBeVisible();
  expect(screen.queryByText("Accountant review note")).not.toBeInTheDocument();
});

test.each(["added", "included"])("shows %s tax inside the source review", async (treatment) => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  Object.assign(reviewed.assignment.steps[0], {
    result_value: treatment === "added" ? "43.00" : "40.00",
    result_unit: "CAD",
    result_sources: [{kind: "bill", resource_id: "501", version: "v2"}],
    result_breakdown: {
      item_subtotal: "35.00", freight: "5.00", tax_amount: "3.00",
      tax_treatment: treatment,
    },
  });
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const summary = await screen.findByText("Verify sources (1)");
  expect(summary.closest("details")).not.toHaveAttribute("open");
  await userEvent.setup().click(summary);
  expect(screen.getByText("Item subtotal")).toBeVisible();
  expect(screen.getByText("35.00 CAD")).toBeVisible();
  expect(screen.getByText("Freight")).toBeVisible();
  expect(screen.getByText("5.00 CAD")).toBeVisible();
  expect(screen.getByText("Tax " + treatment)).toBeVisible();
  expect(screen.getByText("3.00 CAD")).toBeVisible();

  const noteSummary = screen.getByText("Accountant review note");
  expect(noteSummary.closest("details")).not.toHaveAttribute("open");
  await userEvent.setup().click(noteSummary);
  const draft = screen.getByLabelText("Accountant review draft") as HTMLTextAreaElement;
  expect(draft.readOnly).toBe(true);
  expect(draft.value).toContain("Item subtotal: 35.00 CAD");
  expect(draft.value).toContain("Freight: 5.00 CAD");
  expect(draft.value).toContain("Tax " + treatment + ": 3.00 CAD");
  expect(draft.value).toContain("Total: " + (treatment === "added" ? "43.00" : "40.00") + " CAD");
  expect(draft.value).toContain("bill · 501 · v2");
  expect(draft.value).toContain("Open questions");
  expect(draft.value).toContain("Business purpose?");
  expect(draft.value).toContain("Jurisdiction?");
  expect(draft.value).toContain("Reporting period?");
  expect(draft.value).toContain("Registration?");
  expect(draft.value).toContain("Ledger account?");
  expect(draft.value).toContain("Tax eligibility?");
  expect(draft.value).toContain("Correction reason: ____________________");
  expect(draft.value).toContain("Reviewer: ____________________");
  expect(draft.value).toContain("Date: ____________________");
});

test("accountant review note flags unavailable versions for recheck", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  Object.assign(reviewed.assignment.steps[0], {
    result_value: "43.00", result_unit: "CAD",
    result_sources: [
      {kind: "bill", resource_id: "501", version: "v2"},
      {kind: "purchase_receive", resource_id: "11", version: ""},
    ],
    result_breakdown: {
      item_subtotal: "35.00", freight: "5.00", tax_amount: "3.00",
      tax_treatment: "added",
    },
  });
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const summary = await screen.findByText("Verify sources (2)");
  await userEvent.setup().click(summary);
  const noteSummary = screen.getByText("Accountant review note");
  expect(noteSummary.closest("details")).not.toHaveAttribute("open");
  await userEvent.setup().click(noteSummary);
  const draft = screen.getByLabelText("Accountant review draft") as HTMLTextAreaElement;
  expect(draft.value).toContain("purchase receive · 11 · Version unavailable");
  expect(draft.value).toContain("Recheck sources marked Version unavailable before filing.");
});

function quoteMathReviewDetail(lines?: unknown) {
  const reviewed = JSON.parse(JSON.stringify(detail));
  Object.assign(reviewed.assignment.steps[0], {
    adapter: "quote.calculate",
    result_value: "43.00",
    result_unit: "CAD",
    result_sources: [
      { kind: "bill", resource_id: "501", version: "v2" },
      { kind: "purchase_receive", resource_id: "11", version: "" },
    ],
    result_breakdown: {
      item_subtotal: "35.00",
      freight: "5.00",
      tax_amount: "3.00",
      tax_treatment: "added",
    },
  });
  if (lines !== undefined) {
    reviewed.assignment.steps[0].quote_review_lines = lines;
  }
  return reviewed;
}

test("quote math review starts collapsed and opens plain lines in order", async () => {
  const lines = [
    "Item subtotal 35.00 CAD plus freight 5.00 CAD.",
    "Tax on freight: 0.65 CAD.",
    "Optional method unavailable; the standard tax method was used.",
    "<script>alert('not html')</script>",
  ];
  (getAssignment as jest.Mock).mockResolvedValue(quoteMathReviewDetail(lines));
  render(<AssignmentPanel linkedRunId="run-1" />);

  const result = await screen.findByTestId("assignment-result-doc");
  const summary = within(result).getByText("Check quote math");
  const details = summary.closest("details") as HTMLDetailsElement;
  expect(details).not.toHaveAttribute("open");
  expect(details).toHaveClass(
    "border-border",
    "bg-card",
    "text-base",
    "text-foreground",
  );
  expect(summary.tagName).toBe("SUMMARY");
  expect(summary).toHaveClass(
    "min-h-[44px]",
    "cursor-pointer",
    "text-base",
  );
  expect(summary.className).toMatch(/focus-visible:ring-2/);

  await userEvent.setup().click(summary);
  expect(details).toHaveAttribute("open");
  const items = within(details).getAllByRole("listitem");
  expect(items.map((item) => item.textContent)).toEqual(lines);
  for (const item of items) {
    expect(item).toBeVisible();
  }
  expect(details).toHaveTextContent("Tax on freight: 0.65 CAD.");
  expect(details).toHaveTextContent(
    "Optional method unavailable; the standard tax method was used.",
  );
  expect(details.querySelector("script")).toBeNull();
});

test("quote math review renders the real summary table and trailing prose without raw markup", async () => {
  const lines = [
    "| Summary | Amount |",
    "|---|---|",
    "| Subtotal | 475.00 CAD |",
    "| Freight | 25.00 CAD |",
    "| Tax amount | 65.00 CAD |",
    "| Total | 565.00 CAD |",
    "Tax calculated at 13% on 475.00 CAD plus 3.25 CAD tax on 25.00 CAD freight.",
    "Optional payment method Credit card: unavailable, use another method.",
  ];
  const reviewed = quoteMathReviewDetail(lines);
  Object.assign(reviewed.assignment.steps[0], {
    result_value: "565.00",
    result_unit: "CAD",
    result_measure: "quote_total",
  });
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const result = await screen.findByTestId("assignment-result-doc");
  expect(result).not.toHaveTextContent("quote_total");
  const summary = within(result).getByText("Check quote math");
  const details = summary.closest("details") as HTMLDetailsElement;
  expect(details).not.toHaveAttribute("open");
  expect(details).toHaveClass(
    "max-w-[40rem]",
    "border-border",
    "bg-card",
    "text-base",
    "text-foreground",
  );
  expect(summary).toHaveClass("list-item", "min-h-[44px]", "cursor-pointer", "text-base");
  expect(summary.className).not.toMatch(/(?:^|\s)flex(?:\s|$)/);

  await userEvent.setup().click(summary);
  expect(details).toHaveAttribute("open");

  const table = details.querySelector("dl") as HTMLDListElement;
  expect(table).toBeInTheDocument();
  expect(table).toHaveClass("min-w-0", "max-w-[40rem]");
  const rows = Array.from(table.children) as HTMLDivElement[];
  expect(rows).toHaveLength(4);
  for (const row of rows) {
    expect(row.tagName).toBe("DIV");
    expect(row).toHaveClass(
      "grid",
      "min-w-0",
      "grid-cols-[repeat(auto-fit,minmax(min(100%,7em),1fr))]",
      "gap-x-2",
    );
  }
  const terms = Array.from(table.querySelectorAll("dt"));
  const definitions = Array.from(table.querySelectorAll("dd"));
  expect(terms.map((term) => term.textContent)).toEqual([
    "Subtotal",
    "Freight",
    "Tax amount",
    "Total",
  ]);
  expect(definitions.map((definition) => definition.textContent)).toEqual([
    "475.00 CAD",
    "25.00 CAD",
    "65.00 CAD",
    "565.00 CAD",
  ]);
  rows.forEach((row, index) => {
    expect(Array.from(row.children).map((cell) => cell.tagName)).toEqual(["DT", "DD"]);
    expect(row.children[0]).toBe(terms[index]);
    expect(row.children[1]).toBe(definitions[index]);
  });
  for (const term of terms) {
    expect(term).toHaveClass("min-w-0", "text-muted-foreground");
    expect(term).not.toHaveClass("pr-4");
  }
  for (const definition of definitions) {
    expect(definition).toHaveClass("min-w-0", "text-right", "tabular-nums");
  }
  expect(rows[3]).toHaveClass("font-semibold", "border-t", "border-border");
  expect(terms[3]).toHaveClass("font-semibold");
  expect(definitions[3]).toHaveClass("font-semibold");
  expect(terms[3]).not.toHaveClass("border-t", "border-border");
  expect(definitions[3]).not.toHaveClass("border-t", "border-border");

  const paragraphs = Array.from(details.querySelectorAll("p"));
  expect(paragraphs.map((paragraph) => paragraph.textContent)).toEqual([
    "Tax calculated at 13% on 475.00 CAD plus 3.25 CAD tax on 25.00 CAD freight.",
    "Optional payment method Credit card: unavailable, use another method.",
  ]);
  expect(details.textContent).not.toMatch(/\|/);
  expect(details.textContent).not.toContain("---");
  expect(details.textContent).not.toContain("quote_total");
});

test("quote math review omits an invalid pipe table while keeping trailing prose", async () => {
  const reviewed = quoteMathReviewDetail([
    "| Summary | Amount |",
    "|---|---|",
    "| Subtotal | 475.00 CAD |",
    "| Broken row |",
    "Tax note stays visible.",
  ]);
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const result = await screen.findByTestId("assignment-result-doc");
  const summary = within(result).getByText("Check quote math");
  const details = summary.closest("details") as HTMLDetailsElement;
  await userEvent.setup().click(summary);
  expect(details.querySelector("dl")).toBeNull();
  expect(details.textContent).not.toMatch(/\|/);
  expect(within(details).getByText("Tax note stays visible.")).toBeVisible();
});

test("quote math review renders without result sources", async () => {
  const reviewed = quoteMathReviewDetail(["Tax on freight: 0.65 CAD."]);
  delete reviewed.assignment.steps[0].result_sources;
  delete reviewed.assignment.steps[0].result_breakdown;
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const result = await screen.findByTestId("assignment-result-doc");
  expect(within(result).queryByText(/Verify sources/)).not.toBeInTheDocument();
  const summary = within(result).getByText("Check quote math");
  expect(summary.closest("details")).not.toHaveAttribute("open");
  await userEvent.setup().click(summary);
  expect(within(result).getByText("Tax on freight: 0.65 CAD.")).toBeVisible();
});

test("quote math review is omitted for legacy results without lines", async () => {
  (getAssignment as jest.Mock).mockResolvedValue(quoteMathReviewDetail());
  render(<AssignmentPanel linkedRunId="run-1" />);

  const result = await screen.findByTestId("assignment-result-doc");
  expect(result).toHaveTextContent("Result: 43.00 CAD");
  expect(within(result).queryByText("Check quote math")).not.toBeInTheDocument();
});

test.each([
  ["non-array", "Tax on freight: 0.65 CAD."],
  ["null", null],
  ["empty array", []],
  ["blank entry", ["Tax on freight: 0.65 CAD.", "   "]],
  ["non-string entry", ["Tax on freight: 0.65 CAD.", { text: "hidden" }]],
] as Array<[string, unknown]>)(
  "quote math review is omitted for malformed lines (%s)",
  async (_label, lines) => {
    (getAssignment as jest.Mock).mockResolvedValue(quoteMathReviewDetail(lines));
    render(<AssignmentPanel linkedRunId="run-1" />);

    const result = await screen.findByTestId("assignment-result-doc");
    expect(result).toHaveTextContent("Result: 43.00 CAD");
    expect(within(result).queryByText("Check quote math")).not.toBeInTheDocument();
  },
);

test.each([
  ["historical", { historical_result: true }],
  ["non-quote", { adapter: "dataset.read" }],
] as Array<[string, Record<string, unknown>]>)(
  "quote math review is omitted for %s results",
  async (_label, overrides) => {
    const reviewed = quoteMathReviewDetail(["Tax on freight: 0.65 CAD."]);
    Object.assign(reviewed.assignment.steps[0], overrides);
    (getAssignment as jest.Mock).mockResolvedValue(reviewed);
    render(<AssignmentPanel linkedRunId="run-1" />);

    const result = await screen.findByTestId("assignment-result-doc");
    expect(result).toHaveTextContent(/result: 43\.00 CAD/i);
    expect(within(result).queryByText("Check quote math")).not.toBeInTheDocument();
  },
);

test("shows the recheck limit guidance and keeps the failure message when no rechecks remain", async () => {
  const failed = JSON.parse(JSON.stringify(detail));
  failed.assignment.status = "failed";
  failed.assignment.steps = [{
    ...failed.assignment.steps[0], step_id: "review", status: "failed",
    effect: "read_only", adapter: "action.registry", operation_type: "retrieve",
    operation_id: "attempt-one", rechecks_remaining: 0,
    failure: {message: "registered action connected.example did not apply: bill total does not reconcile"},
  }];
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  expect(await screen.findByText("bill total does not reconcile")).toBeVisible();
  expect(screen.getByText(/recheck limit reached/i)).toBeVisible();
  expect(screen.getByText(/kept for history/i)).toBeVisible();
  expect(screen.queryByLabelText(/correction note/i)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", {name: "Recheck records"})).not.toBeInTheDocument();
  expect(recheckAssignmentRead).not.toHaveBeenCalled();
});

test("warns when exactly one recheck remains", async () => {
  const failed = JSON.parse(JSON.stringify(detail));
  failed.assignment.status = "failed";
  failed.assignment.steps = [{
    ...failed.assignment.steps[0], step_id: "review", status: "failed",
    effect: "read_only", adapter: "action.registry", operation_type: "retrieve",
    operation_id: "attempt-one", rechecks_remaining: 1,
    failure: {message: "registered action connected.example did not apply: bill total does not reconcile"},
  }];
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  expect(await screen.findByText(/one recheck left/i)).toBeVisible();
  expect(screen.getByLabelText(/correction note/i)).toBeVisible();
  expect(screen.getByRole("button", {name: "Recheck records"})).toBeVisible();
  expect(recheckAssignmentRead).not.toHaveBeenCalled();
});

test("rechecks the failed read once against the displayed operation", async () => {
  const failed = JSON.parse(JSON.stringify(detail));
  failed.assignment.status = "failed";
  failed.assignment.steps = [{
    ...failed.assignment.steps[0], step_id: "review", status: "failed",
    effect: "read_only", adapter: "action.registry", operation_type: "retrieve",
    operation_id: "attempt-one",
    failure: {message: "registered action connected.example did not apply: bill total does not reconcile"},
  }];
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const retry = await screen.findByRole("button", {name: "Recheck records"});
  expect(screen.getByText("bill total does not reconcile")).toBeVisible();
  expect(recheckAssignmentRead).not.toHaveBeenCalled();
  await userEvent.setup().click(retry);
  await waitFor(() => expect(recheckAssignmentRead).toHaveBeenCalledTimes(1));
  expect(recheckAssignmentRead).toHaveBeenCalledWith("run-1", "review", "attempt-one");
  expect(resumeAssignment).not.toHaveBeenCalled();
});

test("sends a trimmed optional correction note with the recheck", async () => {
  const failed = JSON.parse(JSON.stringify(detail));
  failed.assignment.status = "failed";
  failed.assignment.steps = [{
    ...failed.assignment.steps[0], step_id: "review", status: "failed",
    effect: "read_only", adapter: "action.registry", operation_type: "retrieve",
    operation_id: "attempt-one",
    failure: {message: "registered action connected.example did not apply: bill total does not reconcile"},
  }];
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const retry = await screen.findByRole("button", {name: "Recheck records"});
  const note = screen.getByLabelText("Correction note (optional)");
  expect(note).toHaveAttribute("maxlength", "300");
  await userEvent.setup().type(note, "  bill total corrected  ");
  await userEvent.setup().click(retry);
  await waitFor(() => expect(recheckAssignmentRead).toHaveBeenCalledWith(
    "run-1", "review", "attempt-one", "bill total corrected",
  ));
});

test("does not send a blank correction note with the recheck", async () => {
  const failed = JSON.parse(JSON.stringify(detail));
  failed.assignment.status = "failed";
  failed.assignment.steps = [{
    ...failed.assignment.steps[0], step_id: "review", status: "failed",
    effect: "read_only", adapter: "action.registry", operation_type: "retrieve",
    operation_id: "attempt-one",
    failure: {message: "registered action connected.example did not apply: bill total does not reconcile"},
  }];
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const retry = await screen.findByRole("button", {name: "Recheck records"});
  await userEvent.setup().type(screen.getByLabelText("Correction note (optional)"), "   ");
  await userEvent.setup().click(retry);
  await waitFor(() => expect(recheckAssignmentRead).toHaveBeenCalledWith(
    "run-1", "review", "attempt-one",
  ));
});

test("shows a valid correction note only under a failed read", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  reviewed.assignment.status = "completed";
  reviewed.assignment.steps = [{
    ...reviewed.assignment.steps[0], step_id: "review", status: "applied",
    effect: "read_only", adapter: "action.registry", operation_type: "retrieve",
    operation_id: "attempt-two",
  }];
  reviewed.operations = [
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-one", status: "failed",
      review_code: "bill_total_mismatch",
      correction_note: {
        text: "Bill total now matches the purchase order.",
        reviewer_id: "reviewer-7",
        at: "2026-12-13T10:00:00Z",
      },
    },
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-two", status: "applied",
      review_code: "unmapped_review_code",
      correction_note: {
        text: "This note belongs to a successful read.",
        reviewer_id: "reviewer-8",
        at: "2026-12-13T11:00:00Z",
      },
    },
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-three", status: "failed",
      review_code: "receipt_void",
      correction_note: {text: 42, reviewer_id: {bad: true}, at: null},
    },
  ];
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const history = (await screen.findByText(/Read history/)).closest("details")!;
  await userEvent.setup().click(within(history).getByText(/Read history/));
  expect(within(history).getByText("Bill total now matches the purchase order.")).toBeVisible();
  expect(within(history).getByText("reviewer-7")).toBeVisible();
  expect(within(history).getByText("2026-12-13T10:00:00Z")).toBeVisible();
  expect(within(history).queryByText("This note belongs to a successful read.")).toBeNull();
});

test("review history separates earlier failed reads from the verified record", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  reviewed.assignment.status = "completed";
  reviewed.assignment.steps = [{
    ...reviewed.assignment.steps[0], step_id: "review", status: "applied",
    effect: "read_only", adapter: "action.registry", operation_type: "retrieve",
    operation_id: "attempt-two",
  }];
  reviewed.operations = [
    {step_id: "review", type: "retrieve", operation_id: "attempt-one", status: "failed", review_code: "bill_total_mismatch"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-zero", status: "failed", review_code: "order_tax_total_mismatch"},
    {step_id: "another", type: "retrieve", operation_id: "unrelated", status: "failed"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-two", status: "applied", review_code: "unmapped_review_code"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-three", status: "failed", review_code: "receipt_bill_link_mismatch"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-four", status: "failed", review_code: "receipt_void"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-five", status: "failed", review_code: "receipt_quantity_total_mismatch"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-six", status: "failed", review_code: "bill_tax_breakdown_mismatch"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-seven", status: "failed", review_code: "receipt_line_identity"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-eight", status: "failed", review_code: "bill_line_identity"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-nine", status: "failed", review_code: "order_line_identity"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-ten", status: "failed", review_code: "receipt_line_identity"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-eleven", status: "failed", review_code: "bill_order_line_link"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-twelve", status: "failed", review_code: "receipt_bill_line_link"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-thirteen", status: "failed", review_code: "order_received_quantity_mismatch"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-fourteen", status: "failed", review_code: "receipt_bill_total_mismatch"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-fifteen", status: "failed", review_code: "order_bill_link_mismatch"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-sixteen", status: "failed", review_code: "order_receipt_link_mismatch"},
    {step_id: "review", type: "retrieve", operation_id: "attempt-seventeen", status: "failed", review_code: "bill_item_unlinked"},
  ];
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const summary = await screen.findByText(/Read history \(18\)/);
  const history = summary.closest("details")!;
  expect(history).not.toHaveAttribute("open");
  await userEvent.setup().click(summary);
  expect(within(history).getByText("attempt-one")).toBeVisible();
  expect(within(history).getByText("attempt-two")).toBeVisible();
  expect(within(history).getByText("attempt-six")).toBeVisible();
  expect(within(history).getByText("attempt-ten")).toBeVisible();
  expect(within(history).getByText("attempt-eleven")).toBeVisible();
  expect(within(history).getByText("attempt-twelve")).toBeVisible();
  expect(within(history).getByText("attempt-thirteen")).toBeVisible();
  expect(within(history).getByText("attempt-fourteen")).toBeVisible();
  expect(within(history).getByText("attempt-fifteen")).toBeVisible();
  expect(within(history).getByText("attempt-sixteen")).toBeVisible();
  expect(within(history).getByText("attempt-seventeen")).toBeVisible();
  expect(within(history).getByText("Is this a separate charge such as freight, or does the merchandise need an item link? Check the original bill before retrying.")).toBeVisible();
  expect(within(history).getByText("Compare the linked bill total on the receipt with the original bill total, not the balance due.")).toBeVisible();
  expect(within(history).getByText("Compare the purchase order linked bill with the original bill ID, number and total.")).toBeVisible();
  expect(within(history).getByText("Compare the purchase order receipt list against the selected deliveries, including split receipts.")).toBeVisible();
  expect(within(history).getByText("Bill total did not match the calculation.")).toBeVisible();
  expect(within(history).getByText("Purchase order tax total did not match the bill.")).toBeVisible();
  expect(within(history).getByText("Check the received quantity on each purchase order line against the order and linked receipts.")).toBeVisible();
  expect(within(history).getByText("Check the receipt's billing status and linked bill lines, as well as the bill ID, supplier, currency and purchase order against the original bill.")).toBeVisible();
  expect(within(history).getByText("Check each bill line against its purchase order line.")).toBeVisible();
  expect(within(history).getByText("Check each receipt line against its bill line.")).toBeVisible();
  expect(within(history).getByText("Supplier receipt or linked bill is void.")).toBeVisible();
  expect(within(history).getByText("Check the receipt total against its line quantities.")).toBeVisible();
  expect(within(history).getByText("Bill tax amounts did not add up to the stated tax total.")).toBeVisible();
  expect(within(history).getAllByText("Receipt line identifiers must be unique. Check the original receiving records for duplicate or malformed line IDs.")).toHaveLength(2);
  expect(within(history).getByText("Bill line identifiers must be unique. Check the original bill records for duplicate or malformed line IDs.")).toBeVisible();
  expect(within(history).getByText("Order line identifiers must be unique. Check the original order records for duplicate or malformed line IDs.")).toBeVisible();
  expect(within(history).queryByText("receipt_line_identity")).toBeNull();
  expect(within(history).queryByText("bill_line_identity")).toBeNull();
  expect(within(history).queryByText("order_line_identity")).toBeNull();
  expect(within(history).queryByText("bill_total_mismatch")).toBeNull();
  expect(within(history).queryByText("order_tax_total_mismatch")).toBeNull();
  expect(within(history).queryByText("order_received_quantity_mismatch")).toBeNull();
  expect(within(history).queryByText("receipt_bill_link_mismatch")).toBeNull();
  expect(within(history).queryByText("order_bill_link_mismatch")).toBeNull();
  expect(within(history).queryByText("order_receipt_link_mismatch")).toBeNull();
  expect(within(history).queryByText("receipt_bill_total_mismatch")).toBeNull();
  expect(within(history).queryByText("bill_order_line_link")).toBeNull();
  expect(within(history).queryByText("receipt_bill_line_link")).toBeNull();
  expect(within(history).queryByText("receipt_void")).toBeNull();
  expect(within(history).queryByText("receipt_quantity_total_mismatch")).toBeNull();
  expect(within(history).queryByText("bill_tax_breakdown_mismatch")).toBeNull();
  expect(within(history).queryByText("bill_item_unlinked")).toBeNull();
  expect(within(history).queryByText("unmapped_review_code")).toBeNull();
  expect(within(history).queryByText("unrelated")).toBeNull();
  expect(screen.queryByRole("button", {name: "Recheck records"})).toBeNull();
});

test("failed bill_item_unlinked history shows validated source arithmetic alongside the reason", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  reviewed.assignment.status = "completed";
  reviewed.assignment.steps = [{
    ...reviewed.assignment.steps[0], step_id: "review", status: "applied",
    effect: "read_only", adapter: "action.registry", operation_type: "retrieve",
    operation_id: "attempt-success",
  }];
  reviewed.operations = [
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-positive", status: "failed",
      review_code: "bill_item_unlinked",
      review_arithmetic: "Source totals (USD): bill 125.00, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.",
    },
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-negative", status: "failed",
      review_code: "bill_item_unlinked",
      review_arithmetic: "Source totals (EUR): bill 100.00, PO 125.50, difference -25.50. Line 1 amount 125.50. Unreconciled.",
    },
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-zero", status: "failed",
      review_code: "bill_item_unlinked",
      review_arithmetic: "Source totals (CAD): bill 0.00, PO 0.00, difference 0.00. Line 999999999 amount 0.00. Unreconciled.",
    },
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-max", status: "failed",
      review_code: "bill_item_unlinked",
      review_arithmetic: "Source totals (JPY): bill 999999999999.99, PO 0.00, difference +999999999999.99. Line 123456789 amount 999999999999.99. Unreconciled.",
    },
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-applied", status: "applied",
      review_code: "bill_item_unlinked",
      review_arithmetic: "Source totals (GBP): bill 10.00, PO 0.00, difference +10.00. Line 1 amount 10.00. Unreconciled.",
    },
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-wrong-code", status: "failed",
      review_code: "bill_total_mismatch",
      review_arithmetic: "Source totals (AUD): bill 10.00, PO 0.00, difference +10.00. Line 1 amount 10.00. Unreconciled.",
    },
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-success", status: "applied",
    },
  ];
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const summary = await screen.findByText(/Read history \(7\)/);
  const history = summary.closest("details")!;
  await userEvent.setup().click(summary);
  expect(within(history).getAllByText("Is this a separate charge such as freight, or does the merchandise need an item link? Check the original bill before retrying.")).toHaveLength(4);
  for (const arithmetic of [
    "Source totals (USD): bill 125.00, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.",
    "Source totals (EUR): bill 100.00, PO 125.50, difference -25.50. Line 1 amount 125.50. Unreconciled.",
    "Source totals (CAD): bill 0.00, PO 0.00, difference 0.00. Line 999999999 amount 0.00. Unreconciled.",
    "Source totals (JPY): bill 999999999999.99, PO 0.00, difference +999999999999.99. Line 123456789 amount 999999999999.99. Unreconciled.",
  ]) {
    expect(within(history).getByText(arithmetic)).toBeVisible();
  }
  expect(within(history).queryByText("Source totals (GBP): bill 10.00, PO 0.00, difference +10.00. Line 1 amount 10.00. Unreconciled.")).toBeNull();
  expect(within(history).queryByText("Source totals (AUD): bill 10.00, PO 0.00, difference +10.00. Line 1 amount 10.00. Unreconciled.")).toBeNull();
});

test("failed bill_item_unlinked history rejects raw text and malformed source arithmetic", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  reviewed.assignment.status = "completed";
  reviewed.assignment.steps = [{
    ...reviewed.assignment.steps[0], step_id: "review", status: "applied",
    effect: "read_only", adapter: "action.registry", operation_type: "retrieve",
    operation_id: "attempt-success",
  }];
  const valid = "Source totals (USD): bill 125.00, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.";
  const invalid = [
    "Bill is 25.00 higher than the PO on line 2.",
    `${valid} `,
    ` ${valid}`,
    `${valid}\n`,
    "Source totals (usd): bill 125.00, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.",
    "Source totals (US1): bill 125.00, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.",
    "Source totals (US): bill 125.00, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.",
    "Source totals (USDT): bill 125.00, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.",
    "Source totals (USD): bill 125.0, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.",
    "Source totals (USD): bill 1234567890123.00, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.",
    "Source totals (USD): bill 125.00, PO 100.00, difference +25.00. Line 2 amount .00. Unreconciled.",
    "Source totals (USD): bill 125.00, PO 100.00, difference 25.00. Line 2 amount 25.00. Unreconciled.",
    "Source totals (USD): bill 125.00, PO 100.00, difference +0.00. Line 2 amount 25.00. Unreconciled.",
    "Source totals (USD): bill 125.00, PO 100.00, difference -0.00. Line 2 amount 25.00. Unreconciled.",
    "Source totals (USD): bill 125.00, PO 100.00, difference 0.00. Line 0 amount 25.00. Unreconciled.",
    "Source totals (USD): bill 125.00, PO 100.00, difference 0.00. Line 02 amount 25.00. Unreconciled.",
    "Source totals (USD): bill 125.00, PO 100.00, difference 0.00. Line 1234567890 amount 25.00. Unreconciled.",
    "Source totals (USD): bill 125.00, PO 100.00, difference 0.00. Line 2 amount 1234567890123.00. Unreconciled.",
    "Source totals (USD): bill 125.00, PO 100.00, difference 0.00. Line 2 amount 25.00. unreconciled.",
    "Source totals (USD): bill 125.00, PO 100.00, difference 0.00. Line 2 amount 25.00. Unreconciled",
    "Source totals (USD): bill 125.00, PO 100.00, difference 0.00. Line 2 amount 25.00 Unreconciled.",
    "Source totals (USD): bill 125.00, PO 100.00, difference +25.000. Line 2 amount 25.00. Unreconciled.",
    "Source totals (USD): bill 125.00, PO 100.00, difference --25.00. Line 2 amount 25.00. Unreconciled.",
    `${valid.slice(0, -1)} ${valid}`,
  ];
  reviewed.operations = [
    ...invalid.map((review_arithmetic, index) => ({
      step_id: "review", type: "retrieve", operation_id: `attempt-invalid-${index}`, status: "failed",
      review_code: "bill_item_unlinked", review_arithmetic,
    })),
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-invalid-object", status: "failed",
      review_code: "bill_item_unlinked", review_arithmetic: { text: valid },
    },
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-invalid-number", status: "failed",
      review_code: "bill_item_unlinked", review_arithmetic: 42,
    },
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-valid", status: "failed",
      review_code: "bill_item_unlinked", review_arithmetic: valid,
    },
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-success", status: "applied",
    },
  ];
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const summary = await screen.findByText(`Read history (${invalid.length + 4})`, { exact: false });
  const history = summary.closest("details")!;
  await userEvent.setup().click(summary);
  expect(within(history).getByText(valid)).toBeVisible();
  for (const arithmetic of invalid) {
    expect(within(history).queryByText(arithmetic, { trim: false, collapseWhitespace: false })).toBeNull();
  }
  expect(within(history).getAllByText("Is this a separate charge such as freight, or does the merchandise need an item link? Check the original bill before retrying.")).toHaveLength(invalid.length + 3);
  expect(within(history).queryByText("Bill is 25.00 higher than the PO on line 2.")).toBeNull();
});

const failedRegisteredReadDetail = (
  overrides: Record<string, unknown> = {},
) => {
  const failed: any = JSON.parse(JSON.stringify(detail));
  failed.assignment.status = "failed";
  failed.assignment.steps = [{
    ...failed.assignment.steps[0], step_id: "review", status: "failed",
    effect: "read_only", adapter: "action.registry", operation_type: "retrieve",
    operation_id: "attempt-one", rechecks_remaining: 1,
    failure: {message: "registered action connected.example did not apply: bill total does not reconcile"},
    ...overrides,
  }];
  failed.operations = [{
    step_id: "review", type: "retrieve", operation_id: "attempt-one", status: "failed",
    review_code: "bill_item_unlinked",
    review_arithmetic: "Source totals (USD): bill 125.00, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.",
  }];
  return failed;
};

test("shows validated arithmetic for a single failed unlinked read before review", async () => {
  const arithmetic =
    "Source totals (CAD): bill 640.75, PO 512.25, difference +128.50. Line 3 amount 128.50. Unreconciled.";
  const failed = failedRegisteredReadDetail({
    failure: {
      message: "registered action connected.example did not apply: bill item is unlinked",
    },
  });
  failed.operations = [{
    step_id: "review",
    type: "retrieve",
    operation_id: "attempt-one",
    status: "failed",
    review_code: "bill_item_unlinked",
    review_arithmetic: arithmetic,
    review_sources: [
      { kind: "bill", resource_id: "900001", version: "2025-04-17" },
      { kind: "purchase_order", resource_id: "900002", version: "PO:44/7+v2" },
      { kind: "purchase_receive", resource_id: "900003", version: "" },
    ],
  }];
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-supplier-review-focus");
  expect(within(card).getByText("Bill line 3 needs review")).toBeVisible();
  expect(within(card).getByText("Unresolved line amount")).toBeVisible();
  expect(within(card).getByText("CAD 128.50")).toBeVisible();
  expect(within(card).getByText("Difference")).toBeVisible();
  expect(within(card).getByText("CAD +128.50")).toBeVisible();
  const arithmeticSummary = within(card).getByText("Arithmetic details");
  const arithmeticDetails = arithmeticSummary.closest("details")!;
  expect(arithmeticSummary).toHaveClass("min-h-[44px]");
  expect(arithmeticDetails).not.toHaveAttribute("open");
  fireEvent.click(arithmeticSummary);
  expect(arithmeticDetails).toHaveAttribute("open");
  expect(within(arithmeticDetails).getByText("Bill total")).toBeVisible();
  expect(within(arithmeticDetails).getByText("CAD 640.75")).toBeVisible();
  expect(within(arithmeticDetails).getByText("Purchase order total")).toBeVisible();
  expect(within(arithmeticDetails).getByText("CAD 512.25")).toBeVisible();
  expect(within(card).getByText("Bill")).toBeVisible();
  expect(within(card).getByText("900001")).toBeVisible();
  expect(within(card).getByText("Purchase order")).toBeVisible();
  expect(within(card).getByText("900002")).toBeVisible();
  expect(within(card).getByText("Receipt")).toBeVisible();
  expect(within(card).getByText("900003")).toBeVisible();
  const currentDetails = within(card).getByText("Details").closest("details")!;
  fireEvent.click(within(card).getByText("Details"));
  expect(currentDetails).toHaveAttribute("open");
  expect(within(currentDetails).getByText("Version 2025-04-17")).toBeVisible();
  expect(within(currentDetails).getByText("Version PO:44/7+v2")).toBeVisible();
  expect(within(currentDetails).getByText("Version unavailable")).toBeVisible();
  expect(within(card).getByRole("button", { name: "Record reviewer decision" })).toBeVisible();
  expect(within(card).getByRole("button", { name: "Recheck records" })).toBeVisible();
  expect(within(card).getByLabelText("Correction note (optional)")).toBeVisible();
  expect(within(card).getByLabelText("Review note (required)")).toBeVisible();
  expect(card).toHaveTextContent(/does not change Zoho or resolve the line/i);
  expect(recordAssignmentDisposition).not.toHaveBeenCalled();
  expect(recheckAssignmentRead).not.toHaveBeenCalled();
  const summary = await screen.findByText(/Read history \(1\)/);
  const history = summary.closest("details")!;
  expect(history).toHaveAttribute("open");
  expect(within(history).getByText("attempt-one")).toBeVisible();
  expect(within(history).getByText(
    "Is this a separate charge such as freight, or does the merchandise need an item link? Check the original bill before retrying.",
  )).toBeVisible();
  expect(within(history).getByText(arithmetic)).toBeVisible();
  const verify = within(history).getByText(/Verify records \(3\)/);
  expect(verify).toHaveClass("list-item", "min-h-[44px]", "text-base");
  const recordsDetails = verify.closest("details")!;
  expect(recordsDetails).not.toHaveAttribute("open");
  fireEvent.click(verify);
  expect(recordsDetails).toHaveAttribute("open");
  const records = within(recordsDetails).getByRole("list");
  expect(within(records).getAllByRole("listitem")).toHaveLength(3);
  expect(within(records).getByText("Bill")).toBeVisible();
  expect(within(records).getByText("900001")).toBeVisible();
  expect(within(records).getByText("Version 2025-04-17")).toBeVisible();
  expect(within(records).getByText("Purchase order")).toBeVisible();
  expect(within(records).getByText("900002")).toBeVisible();
  expect(within(records).getByText("Version PO:44/7+v2")).toBeVisible();
  expect(within(records).getByText("Receipt")).toBeVisible();
  expect(within(records).getByText("900003")).toBeVisible();
  expect(within(records).getByText("Version unavailable")).toBeVisible();
  expect(within(history).queryByText(/Review recorded/)).toBeNull();
});

test("typed bill review uses the complete generic item-link summary and keeps the long diagnostic in Details", async () => {
  const longDiagnostic =
    "bill line 4 is missing its purchase order item link because the supplier bill row "
    + "still describes a separate charge instead of a linked merchandise item; recheck "
    + "the original bill row totals bill 125.00, PO 100.00 and difference +25.00 before "
    + "retrying, and confirm the final audit token tail-unlinked-4f9c";
  expect(longDiagnostic.length).toBeGreaterThan(240);
  const failed = failedRegisteredReadDetail({
    failure: {
      message: `registered action connected.example did not apply: ${longDiagnostic}`,
    },
  });
  failed.operations = [{
    step_id: "review",
    type: "retrieve",
    operation_id: "attempt-one",
    status: "failed",
    review_code: "bill_item_unlinked",
    review_arithmetic:
      "Source totals (USD): bill 125.00, PO 100.00, difference +25.00. Line 4 amount 25.00. Unreconciled.",
    review_sources: [
      { kind: "bill", resource_id: "900001", version: "bill-version-2026-12-15-full" },
      { kind: "purchase_order", resource_id: "900002", version: "PO:44/7+v4" },
      { kind: "purchase_receive", resource_id: "900003", version: "" },
    ],
  }];
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-supplier-review-focus");
  const heading = within(card).getByRole("heading", { name: "Bill line 4 needs review" });
  expect(heading).toBeVisible();
  const topSummary = within(card).getByText(
    "A bill line is missing an item link. Check the original bill before retrying.",
  );
  expect(topSummary).toBeVisible();
  expect(topSummary).not.toHaveTextContent(longDiagnostic.slice(0, 40));
  expect(topSummary).not.toHaveTextContent("125.00");
  expect(topSummary).not.toHaveTextContent("…");
  expect(within(card).getByText("Unresolved line amount")).toBeVisible();
  expect(within(card).getByText("USD 25.00")).toBeVisible();
  expect(within(card).getByText("Difference")).toBeVisible();
  expect(within(card).getByText("USD +25.00")).toBeVisible();
  const arithmeticSummary = within(card).getByText("Arithmetic details");
  const arithmeticDetails = arithmeticSummary.closest("details")!;
  expect(arithmeticDetails).not.toHaveAttribute("open");
  fireEvent.click(arithmeticSummary);
  expect(arithmeticDetails).toHaveAttribute("open");
  expect(within(arithmeticDetails).getByText("Bill total")).toBeVisible();
  expect(within(arithmeticDetails).getByText("USD 125.00")).toBeVisible();
  expect(within(arithmeticDetails).getByText("Purchase order total")).toBeVisible();
  expect(within(arithmeticDetails).getByText("USD 100.00")).toBeVisible();

  const detailsSummary = within(card).getByText("Details");
  const details = detailsSummary.closest("details")!;
  expect(details).not.toHaveAttribute("open");
  expect(within(details).getByText(longDiagnostic)).toBeInTheDocument();
  expect(details).not.toHaveTextContent("registered action connected.example did not apply:");
  expect(within(details).getByText("Version bill-version-2026-12-15-full"))
    .toBeInTheDocument();
  expect(within(details).getByText("Version PO:44/7+v4")).toBeInTheDocument();
  expect(within(details).getByText("Version unavailable")).toBeInTheDocument();
  fireEvent.click(detailsSummary);
  expect(details).toHaveAttribute("open");
  expect(within(details).getByText(longDiagnostic)).toBeVisible();
  expect(within(details).getByText("Version bill-version-2026-12-15-full"))
    .toBeVisible();

  const arithmeticLabel = within(card).getByText("Unresolved line amount");
  const recheckButton = within(card).getByRole("button", { name: "Recheck records" });
  const decisionButton = within(card).getByRole("button", { name: "Record reviewer decision" });
  expect(heading.compareDocumentPosition(topSummary) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(topSummary.compareDocumentPosition(arithmeticLabel) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(arithmeticLabel.compareDocumentPosition(detailsSummary) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(arithmeticLabel.compareDocumentPosition(decisionButton) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(arithmeticSummary.compareDocumentPosition(decisionButton) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(arithmeticSummary.compareDocumentPosition(detailsSummary) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(decisionButton.compareDocumentPosition(detailsSummary) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(detailsSummary.compareDocumentPosition(recheckButton) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
});

test("hides malformed review sources while keeping source arithmetic visible", async () => {
  const failed = failedRegisteredReadDetail();
  failed.operations = failed.operations.map((operation) => {
    const candidate = operation as { status?: unknown; review_arithmetic?: unknown };
    if (candidate.status === "failed" && typeof candidate.review_arithmetic === "string") {
      return {
        ...operation,
        review_sources: [
          { kind: "bill", resource_id: "101", version: "" },
          { kind: "purchase_order", resource_id: "202", version: "1" },
          { kind: "purchase_receive", resource_id: "303", version: "1" },
          { kind: "purchase_receive", resource_id: "303", version: "2" },
        ],
      };
    }
    return operation;
  });
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-supplier-review-focus");
  expect(within(card).getByText("Bill line 2 needs review")).toBeVisible();
  expect(within(card).getByText(
    "A bill line is missing an item link. Check the original bill before retrying.",
  )).toBeVisible();
  expect(within(card).getByText("USD 25.00")).toBeVisible();
  expect(within(card).queryByText("101")).toBeNull();
  expect(within(card).queryByText("202")).toBeNull();
  expect(within(card).queryByText("303")).toBeNull();
  const details = within(card).getByText("Details").closest("details")!;
  expect(details).not.toHaveAttribute("open");
  fireEvent.click(within(card).getByText("Details"));
  expect(details).toHaveAttribute("open");
  expect(within(details).getByText("bill total does not reconcile")).toBeVisible();
  expect(within(details).queryByText(/Version/)).toBeNull();
  expect(within(card).getByLabelText("Review note (required)")).toBeVisible();
  expect(within(card).getByLabelText("Correction note (optional)")).toBeVisible();
  const summary = await screen.findByText(/Read history \(1\)/);
  const history = summary.closest("details")!;
  expect(card.nextElementSibling).toBe(history);
  expect(within(history).getByText(/^Source totals \(/)).toBeVisible();
  expect(screen.queryByText(/Verify records/)).toBeNull();
});

test("records a required bounded review note separately from a recheck", async () => {
  const failed = failedRegisteredReadDetail();
  const reviewed = JSON.parse(JSON.stringify(failed));
  reviewed.operations[0].disposition = {
    decision: "accept_failure",
    note: "Bill line 2 remains unmatched; reviewed and accepted.",
    reviewer_id: "reviewer-7",
    operation_id: "attempt-one",
    at: "2026-12-14T09:30:00Z",
  };
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  (recordAssignmentDisposition as jest.Mock).mockResolvedValue({
    ...reviewed,
    disposition: reviewed.operations[0].disposition,
    status: "recorded",
  });
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-supplier-review-focus");
  const submit = within(card).getByRole("button", { name: "Record reviewer decision" });
  expect(within(card).getByRole("button", { name: "Recheck records" })).toBeVisible();
  expect(within(card).getByText("Reviewer decision")).toBeVisible();
  expect(within(card).getByText("Recheck")).toBeVisible();
  const note = within(card).getByLabelText("Review note (required)");
  expect(note).toHaveAttribute("maxlength", "300");
  expect(note).toBeRequired();
  expect(submit).toBeDisabled();
  expect(recordAssignmentDisposition).not.toHaveBeenCalled();
  expect(recheckAssignmentRead).not.toHaveBeenCalled();
  await userEvent.setup().type(note, "   ");
  expect(submit).toBeDisabled();
  await userEvent.setup().clear(note);
  await userEvent.setup().type(note, "  Bill line 2 remains unmatched; reviewed and accepted.  ");
  expect(submit).toBeEnabled();
  expect(recordAssignmentDisposition).not.toHaveBeenCalled();
  await userEvent.setup().click(submit);

  await waitFor(() => expect(recordAssignmentDisposition).toHaveBeenCalledTimes(1));
  expect(recordAssignmentDisposition).toHaveBeenCalledWith(
    "run-1", "review", "attempt-one", "Bill line 2 remains unmatched; reviewed and accepted.",
  );
  expect(recheckAssignmentRead).not.toHaveBeenCalled();
  expect(reconcileAssignmentStep).not.toHaveBeenCalled();
  expect(resumeAssignment).not.toHaveBeenCalled();
  await waitFor(() => expect(
    screen.queryByRole("button", { name: "Record reviewer decision" }),
  ).not.toBeInTheDocument());
  const focusCard = screen.getByTestId("assignment-supplier-review-focus");
  expect(within(focusCard).getByText(
    "A bill line is missing an item link. Check the original bill before retrying.",
  )).toBeVisible();
  const focusDetails = within(focusCard).getByText("Details").closest("details")!;
  expect(focusDetails).not.toHaveAttribute("open");
  fireEvent.click(within(focusCard).getByText("Details"));
  expect(focusDetails).toHaveAttribute("open");
  expect(within(focusDetails).getByText("bill total does not reconcile")).toBeVisible();
  const summary = await screen.findByText(/Read history \(1\)/);
  await userEvent.setup().click(summary);
  const history = summary.closest("details")!;
  expect(history).toHaveTextContent("Review recorded · Decision: Failure accepted");
  expect(within(history).getByText("Bill line 2 remains unmatched; reviewed and accepted.")).toBeVisible();
  expect(within(history).getByText("reviewer-7")).toBeVisible();
  expect(within(history).getByText("2026-12-14T09:30:00Z")).toBeVisible();
  expect(within(history).getByText("Source totals (USD): bill 125.00, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.")).toBeVisible();
});

test("renders an existing review disposition in Read history without a duplicate control", async () => {
  const failed = failedRegisteredReadDetail({ rechecks_remaining: 0 });
  failed.operations = [
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-zero", status: "failed",
      review_code: "bill_total_mismatch",
    },
    ...failed.operations,
  ];
  failed.operations[1].disposition = {
    decision: "accept_failure",
    note: "Reviewed: the original bill remains unmatched.",
    reviewer_id: "reviewer-9",
    operation_id: "attempt-one",
    at: "2026-12-14T10:00:00Z",
  };
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-supplier-review-focus");
  expect(within(card).getByText(
    "A bill line is missing an item link. Check the original bill before retrying.",
  )).toBeVisible();
  const details = within(card).getByText("Details").closest("details")!;
  expect(details).not.toHaveAttribute("open");
  fireEvent.click(within(card).getByText("Details"));
  expect(details).toHaveAttribute("open");
  expect(within(details).getByText("bill total does not reconcile")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Record review" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Record reviewer decision" })).not.toBeInTheDocument();
  expect(screen.queryByLabelText("Review note (required)")).not.toBeInTheDocument();
  const summary = screen.getByText(/Read history \(2\)/);
  await userEvent.setup().click(summary);
  const history = summary.closest("details")!;
  const recorded = within(history).getByTestId("assignment-read-disposition-attempt-one");
  expect(recorded).toHaveTextContent("Review recorded · Decision: Failure accepted");
  expect(recorded).toHaveTextContent("Reviewed: the original bill remains unmatched.");
  expect(recorded).toHaveTextContent("reviewer-9");
  expect(recorded).toHaveTextContent("2026-12-14T10:00:00Z");
  expect(within(history).getByText("Bill total did not match the calculation.")).toBeVisible();
  expect(within(history).getByText("Source totals (USD): bill 125.00, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.")).toBeVisible();
  expect(history).toHaveTextContent("Failed");
  expect(recordAssignmentDisposition).not.toHaveBeenCalled();
});

test("keeps the generic Record review action for a non-bill failed read", async () => {
  const failed = failedRegisteredReadDetail();
  failed.operations = [{
    step_id: "review", type: "retrieve", operation_id: "attempt-one", status: "failed",
    review_code: "bill_total_mismatch",
    review_arithmetic: failed.operations[0].review_arithmetic,
  }];
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const submit = await screen.findByRole("button", { name: "Record review" });
  expect(submit).toBeVisible();
  expect(screen.queryByTestId("assignment-supplier-review-focus")).toBeNull();
  expect(screen.queryByText(/Bill line \d+ needs review/)).toBeNull();
  expect(screen.getByText("Check source records")).toBeVisible();
  expect(screen.getByText("bill total does not reconcile")).toBeVisible();
  expect(screen.queryByText("Details")).toBeNull();
  expect(screen.queryByRole("button", { name: "Record reviewer decision" })).toBeNull();
  expect(screen.getByRole("button", { name: "Recheck records" })).toBeVisible();
});

test("falls back to the supplier bill heading when review arithmetic is malformed", async () => {
  const failed = failedRegisteredReadDetail();
  failed.operations[0].review_arithmetic = "Source totals (USD): bill nope";
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-supplier-review-focus");
  expect(within(card).getByText("Supplier bill needs review")).toBeVisible();
  expect(within(card).getByText(
    "A bill line is missing an item link. Check the original bill before retrying.",
  )).toBeVisible();
  expect(within(card).queryByText(/Bill line \d+ needs review/)).toBeNull();
  expect(within(card).queryByText("Unresolved line amount")).toBeNull();
  expect(within(card).queryByText("Bill total")).toBeNull();
  const details = within(card).getByText("Details").closest("details")!;
  expect(details).not.toHaveAttribute("open");
  fireEvent.click(within(card).getByText("Details"));
  expect(details).toHaveAttribute("open");
  expect(within(details).getByText("bill total does not reconcile")).toBeVisible();
  expect(within(details).queryByText(/Version/)).toBeNull();
  expect(within(card).getByLabelText("Review note (required)")).toBeVisible();
  expect(within(card).getByLabelText("Correction note (optional)")).toBeVisible();
  expect(screen.queryByText(/Read history \(1\)/)).not.toBeInTheDocument();
});

test("keeps the failed read and arithmetic visible when recording a review fails as stale", async () => {
  const failed = failedRegisteredReadDetail();
  failed.operations = [
    {
      step_id: "review", type: "retrieve", operation_id: "attempt-zero", status: "failed",
      review_code: "bill_total_mismatch",
    },
    ...failed.operations,
  ];
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  (recordAssignmentDisposition as jest.Mock).mockRejectedValue({
    response: {
      status: 409,
      data: { detail: "The failed read changed. Reload before recording a review." },
    },
  });
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-supplier-review-focus");
  const submit = within(card).getByRole("button", { name: "Record reviewer decision" });
  const note = within(card).getByLabelText("Review note (required)");
  expect(recordAssignmentDisposition).not.toHaveBeenCalled();
  expect(recheckAssignmentRead).not.toHaveBeenCalled();
  await userEvent.setup().type(note, "Accepted after checking the original bill.");
  await userEvent.setup().click(submit);

  await waitFor(() => expect(
    screen.getByText("The failed read changed. Reload before recording a review."),
  ).toBeVisible());
  expect(recordAssignmentDisposition).toHaveBeenCalledTimes(1);
  expect(recordAssignmentDisposition).toHaveBeenCalledWith(
    "run-1", "review", "attempt-one", "Accepted after checking the original bill.",
  );
  expect(recheckAssignmentRead).not.toHaveBeenCalled();
  expect(reconcileAssignmentStep).not.toHaveBeenCalled();
  expect(resumeAssignment).not.toHaveBeenCalled();
  expect(within(card).getByText(
    "A bill line is missing an item link. Check the original bill before retrying.",
  )).toBeVisible();
  const details = within(card).getByText("Details").closest("details")!;
  expect(details).not.toHaveAttribute("open");
  fireEvent.click(within(card).getByText("Details"));
  expect(details).toHaveAttribute("open");
  expect(within(details).getByText("bill total does not reconcile")).toBeVisible();
  expect(within(card).getByRole("button", { name: "Record reviewer decision" })).toBeEnabled();
  expect(note).toHaveValue("Accepted after checking the original bill.");
  const summary = screen.getByText(/Read history/);
  await userEvent.setup().click(summary);
  const history = summary.closest("details")!;
  expect(within(history).queryByText(/Review recorded/)).toBeNull();
  const failedAttempt = within(history).getByText("attempt-one").closest("li")!;
  expect(within(failedAttempt).getByText("Source totals (USD): bill 125.00, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.")).toBeVisible();
  expect(within(failedAttempt).queryByText(/Review recorded/)).toBeNull();
  expect(document.querySelector("[data-testid='assignment-record-review-review']")?.textContent)
    .not.toMatch(/reconcil|\bwrite\b/i);
});

test("records an explicit separate-charge bill review as charge_outside_po and shows readable history without retry", async () => {
  const failed = failedRegisteredReadDetail();
  const reviewed = JSON.parse(JSON.stringify(failed));
  const reviewerNote = "Freight charge documented outside the purchase order.";
  reviewed.operations[0].disposition = {
    decision: "charge_outside_po",
    note: reviewerNote,
    reviewer_id: "reviewer-11",
    operation_id: "attempt-one",
    at: "2026-12-21T08:15:00Z",
  };
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  (recordAssignmentDisposition as jest.Mock).mockResolvedValue({
    ...reviewed,
    disposition: reviewed.operations[0].disposition,
    status: "recorded",
  });
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-supplier-review-focus");
  const checkbox = within(card).getByRole("checkbox", {
    name: /Document as a separate charge outside the purchase order/i,
  });
  expect(checkbox).toBeVisible();
  expect(checkbox).not.toBeChecked();
  expect(checkbox).toHaveAttribute(
    "aria-describedby",
    "review-charge-outside-po-help-review",
  );
  expect(within(card).getByTestId("assignment-review-charge-outside-po-help-review"))
    .toHaveTextContent(
      "The mismatch stays open. This note does not approve or post the charge and creates no future rule.",
    );
  const submit = within(card).getByRole("button", { name: "Record reviewer decision" });
  const note = within(card).getByLabelText("Review note (required)");
  const user = userEvent.setup();
  expect(submit).toBeDisabled();
  await user.type(note, reviewerNote);
  expect(submit).toBeEnabled();
  expect(recordAssignmentDisposition).not.toHaveBeenCalled();
  await user.click(checkbox);
  expect(checkbox).toBeChecked();
  await user.click(submit);

  await waitFor(() => expect(recordAssignmentDisposition).toHaveBeenCalledTimes(1));
  expect(recordAssignmentDisposition).toHaveBeenCalledWith(
    "run-1",
    "review",
    "attempt-one",
    reviewerNote,
    "charge_outside_po",
  );
  expect(recheckAssignmentRead).not.toHaveBeenCalled();
  expect(resumeAssignment).not.toHaveBeenCalled();
  expect(reconcileAssignmentStep).not.toHaveBeenCalled();
  expect(reassessAssignment).not.toHaveBeenCalled();
  expect(cancelAssignment).not.toHaveBeenCalled();
  expect(advanceAssignment).not.toHaveBeenCalled();
  await waitFor(() => expect(
    within(screen.getByTestId("assignment-supplier-review-focus")).queryByRole("checkbox"),
  ).not.toBeInTheDocument());
  const historySummary = await screen.findByText(/Read history \(1\)/);
  await user.click(historySummary);
  const history = historySummary.closest("details")!;
  const recorded = within(history).getByTestId("assignment-read-disposition-attempt-one");
  expect(recorded).toBeVisible();
  expect(recorded).toHaveTextContent(
    "Review recorded · Decision: Separate charge outside purchase order",
  );
  expect(recorded).toHaveTextContent(reviewerNote);
  expect(recorded).toHaveTextContent("reviewer-11");
  expect(recorded).not.toHaveTextContent("charge_outside_po");
  expect(history).toHaveTextContent("Failed");
  expect(within(history).getByText(
    "Source totals (USD): bill 125.00, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.",
  )).toBeVisible();
});

test("keeps accept_failure and the original four-argument call shape unless the separate-charge checkbox is chosen", async () => {
  const failed = failedRegisteredReadDetail();
  const reviewed = JSON.parse(JSON.stringify(failed));
  const reviewerNote = "Freight charge outside the PO; accepted as a failed read.";
  reviewed.operations[0].disposition = {
    decision: "accept_failure",
    note: reviewerNote,
    reviewer_id: "reviewer-12",
    operation_id: "attempt-one",
    at: "2026-12-21T08:30:00Z",
  };
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  (recordAssignmentDisposition as jest.Mock).mockResolvedValue({
    ...reviewed,
    disposition: reviewed.operations[0].disposition,
    status: "recorded",
  });
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-supplier-review-focus");
  const checkbox = within(card).getByRole("checkbox", {
    name: /separate charge outside the purchase order/i,
  });
  const note = within(card).getByLabelText("Review note (required)");
  const submit = within(card).getByRole("button", { name: "Record reviewer decision" });
  const user = userEvent.setup();
  expect(checkbox).not.toBeChecked();
  await user.type(note, reviewerNote);
  expect(checkbox).not.toBeChecked();
  expect(submit).toBeEnabled();
  await user.click(submit);

  await waitFor(() => expect(recordAssignmentDisposition).toHaveBeenCalledTimes(1));
  expect(recordAssignmentDisposition).toHaveBeenCalledWith(
    "run-1",
    "review",
    "attempt-one",
    reviewerNote,
  );
  expect((recordAssignmentDisposition as jest.Mock).mock.calls[0]).toHaveLength(4);
  expect(recheckAssignmentRead).not.toHaveBeenCalled();
  expect(resumeAssignment).not.toHaveBeenCalled();
  expect(reconcileAssignmentStep).not.toHaveBeenCalled();
  await waitFor(() => expect(
    within(screen.getByTestId("assignment-supplier-review-focus")).queryByRole("checkbox"),
  ).not.toBeInTheDocument());
  const historySummary = await screen.findByText(/Read history \(1\)/);
  await user.click(historySummary);
  const history = historySummary.closest("details")!;
  const recorded = within(history).getByTestId("assignment-read-disposition-attempt-one");
  expect(recorded).toHaveTextContent("Review recorded · Decision: Failure accepted");
  expect(recorded).toHaveTextContent(reviewerNote);
});

test("does not carry the separate-charge opt-in to a new bill read operation", async () => {
  const first = failedRegisteredReadDetail();
  const second = JSON.parse(JSON.stringify(first));
  second.assignment.steps[0].operation_id = "attempt-two";
  second.operations = [{
    ...first.operations[0],
    operation_id: "attempt-two",
  }];
  let currentDetail = first;
  (getAssignment as jest.Mock).mockImplementation(async () => currentDetail);
  (recheckAssignmentRead as jest.Mock).mockImplementation(async () => {
    currentDetail = second;
    return second;
  });
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-supplier-review-focus");
  const user = userEvent.setup();
  const checkbox = within(card).getByRole("checkbox", {
    name: /separate charge outside the purchase order/i,
  });
  await user.click(checkbox);
  expect(checkbox).toBeChecked();
  await user.click(within(card).getByRole("button", { name: "Recheck records" }));

  await waitFor(() => expect(recheckAssignmentRead).toHaveBeenCalledWith(
    "run-1",
    "review",
    "attempt-one",
  ));
  await waitFor(() => {
    const nextCard = screen.getByTestId("assignment-supplier-review-focus");
    expect(within(nextCard).getByRole("checkbox", {
      name: /separate charge outside the purchase order/i,
    })).not.toBeChecked();
  });
  expect(recordAssignmentDisposition).not.toHaveBeenCalled();
});

test("shows no separate-charge opt-in on other failed reads", async () => {
  const other = failedRegisteredReadDetail();
  other.operations = [{
    step_id: "review",
    type: "retrieve",
    operation_id: "attempt-one",
    status: "failed",
    review_code: "bill_total_mismatch",
    review_arithmetic: other.operations[0].review_arithmetic,
  }];
  (getAssignment as jest.Mock).mockResolvedValue(other);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const submit = await screen.findByRole("button", { name: "Record review" });
  expect(submit).toBeVisible();
  expect(screen.queryByTestId("assignment-supplier-review-focus")).toBeNull();
  expect(screen.queryByRole("checkbox", {
    name: /separate charge outside the purchase order/i,
  })).toBeNull();
  expect(screen.queryByText(/Document as a separate charge outside the purchase order/i)).toBeNull();
  expect(screen.queryByText(/no future rule/i)).toBeNull();
  expect(screen.getByText("Check source records")).toBeVisible();
});

test("assignment review shows the workbook formula and inputs", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  reviewed.assignment.steps[0].formula_proof = {
    cell: "Rates!R4",
    formula: "=$B$2*M4",
    computation: "99.0",
    cached_value: "",
    workbook_revision: "revision-1",
    dependencies: [
      { sheet: "Rates", cell: "B2", role: "reference", value: "0.6" },
      { sheet: "Rates", cell: "M4", role: "input", value: "165" },
    ],
  };
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  const proof = within(result).getByTestId("assignment-result-formula-proof-doc");
  fireEvent.click(within(proof).getByText("Formula source"));
  expect(proof).toHaveTextContent("Rates!R4");
  expect(proof).toHaveTextContent("=$B$2*M4");
  expect(proof).toHaveTextContent("Computed value: 99.0");
  expect(proof).toHaveTextContent("Cell: B2 · Role: reference · Value: 0.6");
  expect(proof).toHaveTextContent("Cell: M4 · Role: input · Value: 165");
  expect(proof).toHaveTextContent("revision-1");
  expect(proof).not.toHaveTextContent("Stored workbook value");
});

test("assignment review displays a stored zero workbook value", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  reviewed.assignment.steps[0].formula_proof = {
    cell: "Rates!R4",
    formula: "=$B$2*M4",
    computation: "12.0",
    cached_value: "0",
    workbook_revision: "revision-1",
    dependencies: [],
  };
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  const proof = within(result).getByTestId("assignment-result-formula-proof-doc");
  fireEvent.click(within(proof).getByText("Formula source"));
  expect(proof).toHaveTextContent("Computed value: 12.0");
  expect(proof).toHaveTextContent("Stored workbook value: 0");
});

test("assignment review shows differing stored and recomputed strings verbatim", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  reviewed.assignment.steps[0].formula_proof = {
    cell: "Rates!R4",
    formula: "=$B$2*M4",
    computation: "0.30000000000000004",
    cached_value: "0.3",
    workbook_revision: "revision-1",
    dependencies: [],
  };
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  const proof = within(result).getByTestId("assignment-result-formula-proof-doc");
  fireEvent.click(within(proof).getByText("Formula source"));
  expect(proof).toHaveTextContent("Computed value: 0.30000000000000004");
  expect(proof).toHaveTextContent("Stored workbook value: 0.3");
  expect(proof).toHaveTextContent("Atom uses the computed value for calculations.");
});


test.each<[boolean, string]>([
  [false, "500"],
  [true, "500"],
  [false, "+500"],
  [true, "+500"],
])("a supervisor can approve only an explicitly scoped workbook formula (estimate label: %s, maximum: %s)", async (labelFreightEstimate, maximum) => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  reviewed.can_review_formula = true;
  reviewed.task_version = 7;
  reviewed.assignment.steps[0].formula_proof = {
    cell: "Rates!R4", formula: "=$B$2*M4", computation: "99.0",
    cached_value: "", workbook_revision: "revision-1",
    dependencies: [{ sheet: "Rates", cell: "M4", role: "input", value: "165" }],
  };
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  (approveFormulaGuidance as jest.Mock).mockResolvedValue({ status: "ok" });
  render(<AssignmentPanel linkedRunId="run-1" />);
  const form = await screen.findByTestId("assignment-formula-guidance-doc");
  fireEvent.click(within(form).getByText("Mentor formula approval"));
  const disclosure = within(form).getByText("Edit scope details").closest("details");
  if (!(disclosure instanceof HTMLDetailsElement)) {
    throw new Error("Expected rule scope to use a native details element");
  }
  expect(disclosure.open).toBe(true);
  const approve = within(form).getByRole("button", { name: "Approve formula guidance" });
  expect(approve).toBeDisabled();
  expect(within(form).queryByTestId("assignment-formula-guidance-scope-preview-doc")).toBeNull();
  const estimateCheckbox = within(form).getByLabelText(
    "Label freight as an estimate in quotes and replies"
  );
  expect(estimateCheckbox).not.toBeChecked();
  expect(within(form).getByLabelText("Measurement cell")).toHaveValue("M4");
  const fields = [
    ["Task label", "quote"], ["Item category", "machinery"], ["Measurement unit", "lb"],
    ["Exclusive maximum", maximum], ["Output currency", "CAD"],
  ];
  for (const [label, value] of fields) {
    fireEvent.change(within(form).getByLabelText(label), { target: { value } });
  }
  if (labelFreightEstimate) {
    fireEvent.click(estimateCheckbox);
    expect(estimateCheckbox).toBeChecked();
  }
  const previewText =
    `machinery quote · Under ${maximum} lb · Freight ${labelFreightEstimate ? "estimate" : "amount"} in CAD`;
  const preview = within(form).getByTestId("assignment-formula-guidance-scope-preview-doc");
  expect(preview).toHaveTextContent(previewText);
  disclosure.open = false;
  fireEvent(disclosure, new Event("toggle"));
  expect(disclosure.open).toBe(false);
  const closedPreview = within(form).getByTestId("assignment-formula-guidance-scope-preview-doc");
  expect(closedPreview).toHaveTextContent(previewText);
  expect(closedPreview).toBeVisible();
  expect(approve).toBeVisible();
  expect(disclosure).not.toContainElement(closedPreview);
  expect(disclosure).not.toContainElement(approve);
  disclosure.open = true;
  fireEvent(disclosure, new Event("toggle"));
  expect(disclosure.open).toBe(true);
  expect(within(form).getByLabelText("Measurement cell")).toHaveValue("M4");
  for (const [label, value] of fields) {
    expect(within(form).getByLabelText(label)).toHaveValue(value);
  }
  if (labelFreightEstimate) expect(estimateCheckbox).toBeChecked();
  else expect(estimateCheckbox).not.toBeChecked();
  expect(within(form).getByTestId("assignment-formula-guidance-scope-preview-doc")).toHaveTextContent(previewText);
  fireEvent.click(approve);
  await waitFor(() => expect(approveFormulaGuidance).toHaveBeenCalledWith("run-1", {
    source_step_id: "doc", task: "quote", category: "machinery",
    measurement_cell: "M4", unit: "lb", maximum,
    output_currency: "CAD", output_role: "freight_amount", expected_task_version: 7,
    ...(labelFreightEstimate ? { freight_status: "estimate" } : {}),
  }));
  const payload = (approveFormulaGuidance as jest.Mock).mock.calls[0][1];
  if (labelFreightEstimate) expect(payload).toHaveProperty("freight_status", "estimate");
  else expect(payload).not.toHaveProperty("freight_status");
  expect(await screen.findByText("Formula guidance saved.")).toBeInTheDocument();
});

test("mentor replenishment quantity sends output unit without freight currency and keeps freight unchanged", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  reviewed.can_review_formula = true;
  reviewed.task_version = 7;
  reviewed.assignment.steps[0].formula_proof = {
    cell: "Rates!R4", formula: "=$B$2*M4", computation: "99.0",
    cached_value: "", workbook_revision: "revision-1",
    dependencies: [{ sheet: "Rates", cell: "M4", role: "input", value: "165" }],
  };
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  (approveFormulaGuidance as jest.Mock).mockResolvedValue({ status: "ok" });
  render(<AssignmentPanel linkedRunId="run-1" />);
  const form = await screen.findByTestId("assignment-formula-guidance-doc");
  fireEvent.click(within(form).getByText("Mentor formula approval"));
  const approve = within(form).getByRole("button", { name: "Approve formula guidance" });
  expect(within(form).getByLabelText("Output role")).toHaveValue("freight_amount");
  expect(within(form).getByLabelText("Output currency")).toBeInTheDocument();
  expect(within(form).queryByLabelText("Output unit")).not.toBeInTheDocument();

  fireEvent.change(within(form).getByLabelText("Output role"), {
    target: { value: "replenishment_quantity" },
  });
  expect(within(form).queryByLabelText("Output currency")).not.toBeInTheDocument();
  expect(within(form).getByLabelText("Output unit")).toBeInTheDocument();
  expect(within(form).getByLabelText("Measurement unit")).toBeInTheDocument();
  expect(approve).toBeDisabled();

  for (const [label, value] of [
    ["Task label", "quote"], ["Item category", "machinery"],
    ["Measurement unit", "lb"], ["Exclusive maximum", "500"],
    ["Output unit", "ea"],
  ]) {
    fireEvent.change(within(form).getByLabelText(label), { target: { value } });
  }
  expect(within(form).getByLabelText("Measurement unit")).toHaveValue("lb");
  expect(approve).toBeEnabled();
  fireEvent.click(approve);

  await waitFor(() => expect(approveFormulaGuidance).toHaveBeenCalledTimes(1));
  expect(approveFormulaGuidance).toHaveBeenCalledWith("run-1", {
    source_step_id: "doc", task: "quote", category: "machinery",
    measurement_cell: "M4", unit: "lb", maximum: "500",
    output_role: "replenishment_quantity", output_unit: "ea",
    expected_task_version: 7,
  });
  expect((approveFormulaGuidance as jest.Mock).mock.calls[0][1])
    .not.toHaveProperty("output_currency");
  await screen.findByText("Formula guidance saved.");

  fireEvent.change(within(form).getByLabelText("Output role"), {
    target: { value: "freight_amount" },
  });
  expect(within(form).queryByLabelText("Output unit")).not.toBeInTheDocument();
  fireEvent.change(within(form).getByLabelText("Output currency"), {
    target: { value: "CAD" },
  });
  expect(approve).toBeEnabled();
  fireEvent.click(approve);

  await waitFor(() => expect(approveFormulaGuidance).toHaveBeenCalledTimes(2));
  expect(approveFormulaGuidance).toHaveBeenLastCalledWith("run-1", {
    source_step_id: "doc", task: "quote", category: "machinery",
    measurement_cell: "M4", unit: "lb", maximum: "500",
    output_currency: "CAD", output_role: "freight_amount",
    expected_task_version: 7,
  });
  expect((approveFormulaGuidance as jest.Mock).mock.calls[1][1])
    .not.toHaveProperty("output_unit");
});

function reviewedFormulaDetail() {
  const reviewed = JSON.parse(JSON.stringify(detail));
  reviewed.can_review_formula = true;
  reviewed.task_version = 7;
  reviewed.assignment.steps[0].formula_proof = {
    cell: "Rates!R4", formula: "=$B$2*M4", computation: "99.0",
    cached_value: "", workbook_revision: "revision-1",
    dependencies: [{ sheet: "Rates", cell: "M4", role: "input", value: "165" }],
  };
  return reviewed;
}

async function submitFormulaGuidanceResponse(response: Record<string, any>) {
  (getAssignment as jest.Mock).mockResolvedValue(reviewedFormulaDetail());
  (approveFormulaGuidance as jest.Mock).mockResolvedValue(response);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const form = await screen.findByTestId("assignment-formula-guidance-doc");
  fireEvent.click(within(form).getByText("Mentor formula approval"));
  for (const [label, value] of [
    ["Task label", "quote"], ["Item category", "machinery"],
    ["Measurement unit", "lb"], ["Exclusive maximum", "500"],
    ["Output currency", "CAD"],
  ]) {
    fireEvent.change(within(form).getByLabelText(label), { target: { value } });
  }
  const approve = within(form).getByRole("button", { name: "Approve formula guidance" });
  fireEvent.click(approve);
  await waitFor(() => expect(approveFormulaGuidance).toHaveBeenCalledTimes(1));
  await waitFor(() => expect(approve).toBeEnabled());
  return screen.findByTestId("assignment-notice");
}

async function expectNoticeSurvivesRefresh() {
  const notice = screen.getByTestId("assignment-notice");
  const text = notice.textContent;
  const before = (getAssignment as jest.Mock).mock.calls.length;
  fireEvent.click(screen.getByLabelText("Refresh assignments"));
  await waitFor(() =>
    expect((getAssignment as jest.Mock).mock.calls.length).toBeGreaterThan(before)
  );
  expect(screen.getByTestId("assignment-notice").textContent).toBe(text);
}

test("formula guidance refusal says saved but not applied without echoing server content", async () => {
  const notice = await submitFormulaGuidanceResponse({
    status: "ok",
    follow_through: {
      status: "refused",
      reason: "server_reason_secret",
      message: "server_message_secret",
    },
  });
  expect(notice).toHaveTextContent("Formula guidance saved. Atom could not apply it to this quote.");
  expect(notice).toHaveTextContent(/freight still needs review/i);
  expect(notice).toHaveTextContent(/lesson scope and approved currency/i);
  expect(notice.textContent).not.toMatch(/server_(reason|message)_secret/);
  await expectNoticeSurvivesRefresh();
});

test("formula guidance resolution says applied to freight and checks remaining questions", async () => {
  const notice = await submitFormulaGuidanceResponse({
    status: "ok",
    follow_through: {
      status: "resolved",
      message: "server_message_secret",
    },
  });
  expect(notice).toHaveTextContent(/applied to freight/i);
  expect(notice).toHaveTextContent(/remaining questions/i);
  expect(notice).not.toHaveTextContent(/could not apply/);
  expect(notice.textContent).not.toContain("server_message_secret");
  await expectNoticeSurvivesRefresh();
});

test.each(["top-level", "follow_through"] as const)(
  "formula guidance continuation_error asks to check assignment with no automatic retry (%s)",
  async (location) => {
    const raw = { message: "server_continuation_secret", retry: true };
    const notice = await submitFormulaGuidanceResponse({
      status: "ok",
      follow_through: {
        status: "resolved",
        ...(location === "follow_through" ? { continuation_error: raw } : {}),
      },
      ...(location === "top-level" ? { continuation_error: raw } : {}),
    });
    expect(notice).toHaveTextContent(/check the assignment before continuing/i);
    expect(notice).toHaveTextContent(/no automatic retry/i);
    expect(notice.textContent).not.toContain("server_continuation_secret");
    await expectNoticeSurvivesRefresh();
  }
);

test("formula guidance follow-through conflict refreshes the next question without resubmitting", async () => {
  const initial = reviewedFormulaDetail();
  const refreshed = JSON.parse(JSON.stringify(detail));
  refreshed.open_gaps = [{
    question_id: "q-next",
    question: "Which delivery term applies after the assignment changed?",
    reason: "missing delivery term",
    next_retrieval: "ask the owner",
    resolver: "owner",
  }];
  refreshed.employee_job = {
    ...refreshed.employee_job,
    business_outcome: {
      ...refreshed.employee_job.business_outcome,
      basis: "criteria_not_met",
    },
    open_obligations: [{
      question_id: "q-next",
      question: "Which delivery term applies after the assignment changed?",
      kind: "missing_evidence",
    }],
  };
  const initialSummaries = [{
    run_id: "run-1",
    status: "waiting",
    assignment: {
      assignment_id: "asg-1",
      objective: "Prepare the controlled response",
      state: "waiting",
      plan_revision: 1,
      current_action: "Send response",
    },
  }];
  const refreshedSummaries = [{
    ...initialSummaries[0],
    assignment: {
      ...initialSummaries[0].assignment,
      plan_revision: 2,
      current_action: "Answer the next question",
    },
  }];
  let currentDetail: any = initial;
  let currentSummaries = initialSummaries;
  (getAssignment as jest.Mock).mockImplementation(async () => currentDetail);
  (listAssignments as jest.Mock).mockImplementation(async () => currentSummaries);
  (approveFormulaGuidance as jest.Mock).mockImplementation(async () => {
    currentDetail = refreshed;
    currentSummaries = refreshedSummaries;
    throw {
      response: {
        status: 409,
        data: {
          detail: {
            error: "formula_followthrough_conflict",
            message:
              "Formula guidance was saved, but the assignment changed before it could be applied; retry is safe.",
            lesson_id: "mentor-lesson-1",
          },
        },
      },
    };
  });

  render(<AssignmentPanel linkedRunId="run-1" />);
  const form = await screen.findByTestId("assignment-formula-guidance-doc");
  fireEvent.click(within(form).getByText("Mentor formula approval"));
  for (const [label, value] of [
    ["Task label", "quote"], ["Item category", "machinery"],
    ["Measurement unit", "lb"], ["Exclusive maximum", "500"],
    ["Output currency", "CAD"],
  ]) {
    fireEvent.change(within(form).getByLabelText(label), { target: { value } });
  }
  const approve = within(form).getByRole("button", {
    name: "Approve formula guidance",
  });
  await waitFor(() => expect(approve).toBeEnabled());
  fireEvent.click(approve);

  await waitFor(() => expect(approveFormulaGuidance).toHaveBeenCalledTimes(1));
  const notice = await screen.findByTestId("assignment-notice");
  expect(notice).toHaveTextContent(/formula guidance saved/i);
  expect(notice).toHaveTextContent(/quote still needs review/i);
  expect(notice).toHaveTextContent(/refreshed next question/i);
  expect(notice).toHaveTextContent(/no automatic retry/i);
  expect(notice).not.toHaveTextContent(/action failed/i);

  expect(await screen.findByText(
    "Which delivery term applies after the assignment changed?",
  )).toBeInTheDocument();
  expect(screen.queryByText("What expiry applies?")).not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-formula-guidance-doc"))
    .not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-summary-run-1"))
    .toHaveTextContent("Current: Answer the next question");
  expect(approveFormulaGuidance).toHaveBeenCalledTimes(1);
  expect(resolveAssignmentGap).not.toHaveBeenCalled();
  expect(getAssignment).toHaveBeenCalledTimes(2);
  expect(listAssignments).toHaveBeenCalledTimes(2);
});

test("quote launch pins the exact WorkDrive formula cell and supplied scope", async () => {
  const source = {
    dataset_name: "rates", sheet: "Rates", kind: "workbook", file_name: "Rates.xlsx",
    source: "zoho_workdrive", external_id: "workbook-1", source_version: "v1",
    columns: ["Item", "Freight", "__sheet_row"],
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([source]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });

  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-source-select");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote the selected machine" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  const fields = await screen.findByTestId("assignment-formula-setup");
  fireEvent.click(within(fields).getByText("Workbook formula (optional)"));
  fireEvent.change(within(fields).getByLabelText("Formula column"), { target: { value: "Freight" } });
  fireEvent.change(within(fields).getByLabelText("Formula row"), { target: { value: "0" } });
  fireEvent.change(within(fields).getByLabelText("Formula category"), { target: { value: "machinery" } });
  fireEvent.change(within(fields).getByLabelText("Formula measurement unit"), { target: { value: "lb" } });
  expect(within(fields).getByTestId("assignment-formula-incomplete")).toBeInTheDocument();
  fireEvent.change(within(fields).getByLabelText("Formula row"), { target: { value: "180" } });
  fireEvent.click(screen.getByTestId("assignment-start-button"));

  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/from-objective",
    expect.objectContaining({
      sources: [expect.objectContaining({
        dataset_name: "rates", source_version: "v1", sheet: "Rates",
        formula_column: "Freight", formula_row: 180,
      })],
      task_context: {
        formula_scope: { task: "quote", category: "machinery", unit: "lb" },
      },
    }), { timeout: 300000, retry: false }
  ));
});

test("quote formula details can be reopened from Start after collapsing a partial column selection", async () => {
  const source = {
    dataset_name: "rates",
    sheet: "Rates",
    kind: "workbook",
    file_name: "Rates.xlsx",
    source: "zoho_workdrive",
    external_id: "workbook-1",
    source_version: "v1",
    columns: ["Item", "Freight", "__sheet_row"],
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([source]);
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  const sourceSelect = screen.getByTestId("assignment-source-select");
  await waitFor(() => expect(sourceSelect).toHaveValue(sourceOptionKey(
    "rates", "Rates", "zoho_workdrive", "workbook-1",
  )));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote with an optional formula column" },
  });
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());

  const setup = screen.getByTestId(
    "assignment-formula-setup",
  ) as HTMLDetailsElement;
  fireEvent.click(within(setup).getByText("Workbook formula (optional)"));
  fireEvent.change(within(setup).getByLabelText("Formula column"), {
    target: { value: "Freight" },
  });
  fireEvent.click(within(setup).getByText("Workbook formula (optional)"));
  expect(setup.open).toBe(false);
  expect(start).toBeDisabled();
  expect(screen.queryByTestId("assignment-formula-incomplete-action"))
    .toBeInTheDocument();

  const action = screen.getByRole("button", {
    name: "Complete or clear optional formula",
  });
  expect(action).toBeVisible();
  expect(action.parentElement).toBe(start.parentElement);
  fireEvent.click(action);

  expect(setup.open).toBe(true);
  expect(setup).toHaveFocus();
  fireEvent.change(within(setup).getByLabelText("Formula column"), {
    target: { value: "" },
  });
  expect(start).toBeEnabled();
  expect(screen.queryByTestId("assignment-formula-incomplete-action"))
    .not.toBeInTheDocument();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("employee catalog quote with one line derives a blank formula row from the item and omits formula_row", async () => {
  const source = {
    dataset_name: "catalog-formula",
    sheet: "Prices",
    kind: "workbook",
    file_name: "Catalog.xlsx",
    source: "zoho_workdrive",
    external_id: "catalog-formula-1",
    source_version: "v7",
    columns: ["Item", "Price", "Freight"],
    numeric_columns: ["Price"],
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([source]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });

  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        "catalog-formula", "Prices", "zoho_workdrive", "catalog-formula-1",
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote one item using the catalog freight formula" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });

  const setup = await screen.findByTestId("assignment-formula-setup");
  fireEvent.click(within(setup).getByText("Workbook formula (optional)"));
  fireEvent.change(within(setup).getByLabelText("Formula column"), {
    target: { value: "Freight" },
  });
  const row = within(setup).getByLabelText("Formula row") as HTMLInputElement;
  const start = screen.getByTestId("assignment-start-button");
  expect(within(setup).getByTestId("assignment-formula-row-derived-note"))
    .toHaveTextContent("leave Formula row blank");
  expect(row.value).toBe("");
  expect(row.placeholder).toBe("Optional Excel row override (blank uses Item ID)");
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2.5" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "contract" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));
  expect(start).toBeDisabled();
  expect(within(setup).getByTestId("assignment-formula-incomplete"))
    .toBeInTheDocument();
  fireEvent.change(within(setup).getByLabelText("Formula category"), {
    target: { value: "machinery" },
  });
  expect(start).toBeDisabled();
  fireEvent.change(within(setup).getByLabelText("Formula measurement unit"), {
    target: { value: "lb" },
  });
  await waitFor(() => expect(start).toBeEnabled());

  fireEvent.change(row, { target: { value: "0" } });
  expect(start).toBeDisabled();
  expect(within(setup).getByTestId("assignment-formula-incomplete"))
    .toBeInTheDocument();
  fireEvent.change(row, { target: { value: "" } });
  await waitFor(() => expect(start).toBeEnabled());

  fireEvent.click(screen.getByTestId("assignment-quote-add-item"));
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-1"), {
    target: { value: "WIDGET-2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-1"), {
    target: { value: "1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-1"), {
    target: { value: "box" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-1"), {
    target: { value: "list" },
  });
  expect(start).toBeDisabled();
  expect(within(setup).queryByTestId("assignment-formula-row-derived-note"))
    .not.toBeInTheDocument();
  expect(within(setup).getByTestId("assignment-formula-incomplete"))
    .toBeInTheDocument();

  fireEvent.click(screen.getByTestId("assignment-quote-remove-item-1"));
  await waitFor(() =>
    expect(within(setup).getByTestId("assignment-formula-row-derived-note"))
      .toBeInTheDocument());
  await waitFor(() => expect(start).toBeEnabled());

  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.quote_lines).toHaveLength(1);
  expect(body.sources).toEqual([
    expect.objectContaining({
      dataset_name: "catalog-formula",
      sheet: "Prices",
      source: "zoho_workdrive",
      external_id: "catalog-formula-1",
      formula_column: "Freight",
    }),
  ]);
  expect(body.sources[0]).not.toHaveProperty("formula_row");
  expect(body.task_context).toEqual({
    formula_scope: { task: "quote", category: "machinery", unit: "lb" },
  });
});

test("employee catalog quote sends scope-only freight guidance when formula column and row are blank", async () => {
  const source = {
    dataset_name: "catalog-scope-formula",
    sheet: "Prices",
    kind: "workbook",
    file_name: "Catalog.xlsx",
    source: "zoho_workdrive",
    external_id: "catalog-scope-formula-1",
    source_version: "v8",
    columns: ["Item", "Price", "Freight"],
    numeric_columns: ["Price"],
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([source]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });

  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        "catalog-scope-formula", "Prices", "zoho_workdrive",
        "catalog-scope-formula-1",
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote one catalog item using matching freight guidance" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "contract" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));

  const setup = await screen.findByTestId("assignment-formula-setup");
  fireEvent.click(within(setup).getByText("Workbook formula (optional)"));
  expect(within(setup).getByTestId("assignment-formula-reuse-help"))
    .toHaveTextContent(
      "Leave Formula column and Formula row blank so matching approved "
      + "guidance can be tried. Unresolved freight still needs review.",
    );
  const column = within(setup).getByLabelText("Formula column") as HTMLSelectElement;
  const row = within(setup).getByLabelText("Formula row") as HTMLInputElement;
  expect(column).toHaveValue("");
  expect(row.value).toBe("");
  const start = screen.getByTestId("assignment-start-button");

  fireEvent.change(within(setup).getByLabelText("Formula category"), {
    target: { value: "machinery" },
  });
  expect(start).toBeDisabled();
  expect(within(setup).getByTestId("assignment-formula-incomplete"))
    .toBeInTheDocument();
  fireEvent.change(within(setup).getByLabelText("Formula measurement unit"), {
    target: { value: "lb" },
  });
  await waitFor(() => expect(start).toBeEnabled());
  expect(within(setup).queryByTestId("assignment-formula-incomplete"))
    .not.toBeInTheDocument();

  fireEvent.change(row, { target: { value: "180" } });
  expect(start).toBeDisabled();
  expect(within(setup).getByTestId("assignment-formula-incomplete"))
    .toBeInTheDocument();
  fireEvent.change(row, { target: { value: "" } });
  await waitFor(() => expect(start).toBeEnabled());

  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.quote_lines).toHaveLength(1);
  expect(body.sources).toEqual([
    expect.objectContaining({
      dataset_name: "catalog-scope-formula",
      sheet: "Prices",
      source: "zoho_workdrive",
      external_id: "catalog-scope-formula-1",
      source_version: "v8",
    }),
  ]);
  expect(body.sources[0]).not.toHaveProperty("formula_column");
  expect(body.sources[0]).not.toHaveProperty("formula_row");
  expect(body.task_context).toEqual({
    formula_scope: { task: "quote", category: "machinery", unit: "lb" },
  });
});

test("employee catalog quote sends scope-only guidance for multiple lines and requires both scope fields", async () => {
  const source = {
    dataset_name: "multi-line-scope-formula",
    sheet: "Prices",
    kind: "workbook",
    file_name: "Catalog.xlsx",
    source: "zoho_workdrive",
    external_id: "multi-line-scope-formula-1",
    source_version: "v11",
    columns: ["Item", "Price", "Freight"],
    numeric_columns: ["Price"],
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([source]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });

  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        "multi-line-scope-formula", "Prices", "zoho_workdrive",
        "multi-line-scope-formula-1",
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote two catalog items using matching freight guidance" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "contract" },
  });
  fireEvent.click(screen.getByTestId("assignment-quote-add-item"));
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-1"), {
    target: { value: "WIDGET-2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-1"), {
    target: { value: "1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-1"), {
    target: { value: "box" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-1"), {
    target: { value: "list" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));

  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  expect(screen.getByTestId("assignment-formula-scope-hint"))
    .toHaveTextContent("Formula guidance may need scope");

  const setup = await screen.findByTestId(
    "assignment-formula-setup") as HTMLDetailsElement;
  fireEvent.click(screen.getByTestId("assignment-formula-scope-hint-action"));
  expect(setup.open).toBe(true);
  expect(setup).toHaveFocus();
  expect(setup).toHaveTextContent(
    "Enter the category and measurement unit to record explicit scope for "
    + "mentor review. Formulas must be verified per item.",
  );
  expect(setup).not.toHaveTextContent("matching approved guidance");
  expect(within(setup).queryByTestId("assignment-formula-reuse-help"))
    .not.toBeInTheDocument();

  const category = within(setup).getByLabelText("Formula category");
  const unit = within(setup).getByLabelText("Formula measurement unit");
  fireEvent.change(category, { target: { value: "machinery" } });
  expect(start).toBeDisabled();
  expect(within(setup).getByTestId("assignment-formula-incomplete"))
    .toHaveTextContent(
      "Enter both the formula category and measurement unit to record "
      + "explicit scope for mentor review. Formulas must be verified per "
      + "item.",
    );
  expect(within(setup).getByTestId("assignment-formula-incomplete"))
    .not.toHaveTextContent("approved guidance");
  expect(screen.queryByTestId("assignment-formula-scope-hint"))
    .not.toBeInTheDocument();

  fireEvent.change(category, { target: { value: "" } });
  fireEvent.change(unit, { target: { value: "lb" } });
  expect(start).toBeDisabled();
  expect(within(setup).getByTestId("assignment-formula-incomplete"))
    .toBeInTheDocument();

  fireEvent.change(category, { target: { value: "machinery" } });
  await waitFor(() => expect(start).toBeEnabled());
  expect(within(setup).queryByTestId("assignment-formula-incomplete"))
    .not.toBeInTheDocument();

  fireEvent.change(within(setup).getByLabelText("Formula row"), {
    target: { value: "180" },
  });
  expect(start).toBeDisabled();
  expect(within(setup).getByTestId("assignment-formula-incomplete"))
    .toBeInTheDocument();
  fireEvent.change(within(setup).getByLabelText("Formula row"), {
    target: { value: "" },
  });
  await waitFor(() => expect(start).toBeEnabled());

  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.quote_lines).toHaveLength(2);
  expect(body.sources).toEqual([
    expect.objectContaining({
      dataset_name: "multi-line-scope-formula",
      sheet: "Prices",
      source: "zoho_workdrive",
      external_id: "multi-line-scope-formula-1",
      source_version: "v11",
    }),
  ]);
  expect(body.sources[0]).not.toHaveProperty("formula_column");
  expect(body.sources[0]).not.toHaveProperty("formula_row");
  expect(body.task_context).toEqual({
    formula_scope: { task: "quote", category: "machinery", unit: "lb" },
  });
});

test("employee catalog quote allows no formula scope with a hint and sends no inferred scope", async () => {
  const source = {
    dataset_name: "catalog-no-scope",
    sheet: "Prices",
    kind: "workbook",
    file_name: "Catalog.xlsx",
    source: "zoho_workdrive",
    external_id: "catalog-no-scope-1",
    source_version: "v12",
    columns: ["Item", "Price", "Freight"],
    numeric_columns: ["Price"],
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([source]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });

  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        "catalog-no-scope", "Prices", "zoho_workdrive", "catalog-no-scope-1",
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote one catalog item without entering a formula scope" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "contract" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));

  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  const hint = screen.getByTestId("assignment-formula-scope-hint");
  expect(hint).toHaveTextContent("Formula guidance may need scope");
  expect(hint.textContent).toContain("you can still start without it");
  const hintAction = screen.getByTestId("assignment-formula-scope-hint-action");
  expect(hintAction).toHaveTextContent("Add formula scope");

  const setup = screen.getByTestId(
    "assignment-formula-setup") as HTMLDetailsElement;
  fireEvent.click(hintAction);
  expect(setup.open).toBe(true);
  expect(setup).toHaveFocus();
  const category = within(setup).getByLabelText("Formula category");
  fireEvent.change(category, { target: { value: "machinery" } });
  expect(start).toBeDisabled();
  expect(screen.queryByTestId("assignment-formula-scope-hint"))
    .not.toBeInTheDocument();
  fireEvent.change(category, { target: { value: "" } });
  await waitFor(() => expect(start).toBeEnabled());
  expect(screen.getByTestId("assignment-formula-scope-hint"))
    .toHaveTextContent("Formula guidance may need scope");

  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.quote_lines).toHaveLength(1);
  expect(body.sources).toEqual([
    expect.objectContaining({
      dataset_name: "catalog-no-scope",
      sheet: "Prices",
      source: "zoho_workdrive",
      external_id: "catalog-no-scope-1",
      source_version: "v12",
    }),
  ]);
  expect(body.sources[0]).not.toHaveProperty("formula_column");
  expect(body.sources[0]).not.toHaveProperty("formula_row");
  expect(body.task_context).toEqual({});
  expect(body.task_context).not.toHaveProperty("formula_scope");
});

test("employee catalog quote sends an uploaded XLSX formula cell and scope through the catalog quote payload", async () => {
  const source = {
    dataset_name: "uploaded-catalog",
    sheet: "Prices",
    kind: "workbook",
    file_name: "Catalog.xlsx",
    source: "upload",
    external_id: "upload-catalog-1",
    source_version: "v9",
    columns: ["Item", "Price", "Freight"],
    numeric_columns: ["Price"],
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([source]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });

  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        "uploaded-catalog", "Prices", "upload", "upload-catalog-1",
      ),
    ));
  expect(await screen.findByTestId("assignment-formula-setup"))
    .toBeInTheDocument();
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote one item using the uploaded catalog freight formula" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  const checklist = screen.getByTestId("assignment-source-checklist");
  expect(within(checklist).getByRole("checkbox", {
    name: /Catalog\.xlsx \/ Prices/,
  })).toBeChecked();
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });

  const setup = await screen.findByTestId("assignment-formula-setup");
  fireEvent.click(within(setup).getByText("Workbook formula (optional)"));
  expect(within(within(setup).getByLabelText("Formula column"))
    .getAllByRole("option").map((option) => option.textContent))
    .toEqual(["Choose a formula column", "Item", "Price", "Freight"]);
  fireEvent.change(within(setup).getByLabelText("Formula column"), {
    target: { value: "Freight" },
  });
  fireEvent.change(within(setup).getByLabelText("Formula row"), {
    target: { value: "180" },
  });
  fireEvent.change(within(setup).getByLabelText("Formula category"), {
    target: { value: "machinery" },
  });
  fireEvent.change(within(setup).getByLabelText("Formula measurement unit"), {
    target: { value: "lb" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2.5" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "contract" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);

  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const calls = (apiClient.post as jest.Mock).mock.calls;
  expect(calls.some(([path]) => path === "/api/assignments")).toBe(false);
  const body = calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.quote_lines).toEqual([{
    item_id: "WIDGET-1",
    quantity: "2.5",
    unit: "each",
    price_basis: "contract",
    pack_size: "1",
    currency: "USD",
  }]);
  expect(body.quote_lines[0]).not.toHaveProperty("unit_price");
  expect(body.confirmed_price_currency).toBe("USD");
  expect(body.sources).toEqual([
    expect.objectContaining({
      dataset_name: "uploaded-catalog",
      sheet: "Prices",
      source: "upload",
      external_id: "upload-catalog-1",
      source_version: "v9",
      formula_column: "Freight",
      formula_row: 180,
    }),
  ]);
  expect(body.task_context).toEqual({
    formula_scope: { task: "quote", category: "machinery", unit: "lb" },
  });
  expect(body.authorized_actions).toEqual(["retrieve", "calculate"]);
  expect(body).not.toHaveProperty("calculation");
  expect(body).not.toHaveProperty("outbound");
  expect(body).not.toHaveProperty("wait");
  expect(body).not.toHaveProperty("standing_authority");
  expect(body).not.toHaveProperty("transport");
});

test("employee catalog quote uploaded XLSX sends scope-only guidance when formula column and row are blank", async () => {
  const source = {
    dataset_name: "uploaded-scope-catalog",
    sheet: "Prices",
    kind: "workbook",
    file_name: "UploadedCatalog.xlsx",
    source: "upload",
    external_id: "upload-scope-catalog-1",
    source_version: "v10",
    columns: ["Item", "Price", "Freight"],
    numeric_columns: ["Price"],
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([source]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });

  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        "uploaded-scope-catalog", "Prices", "upload",
        "upload-scope-catalog-1",
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote one uploaded catalog item using approved freight guidance" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "contract" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));

  const setup = await screen.findByTestId("assignment-formula-setup");
  fireEvent.click(within(setup).getByText("Workbook formula (optional)"));
  expect(within(setup).getByTestId("assignment-formula-reuse-help"))
    .toHaveTextContent(
      "Leave Formula column and Formula row blank so matching approved "
      + "guidance can be tried. Unresolved freight still needs review.",
    );
  const column = within(setup).getByLabelText("Formula column");
  const row = within(setup).getByLabelText("Formula row");
  expect(column).toHaveValue("");
  expect(row).toHaveValue(null);
  const start = screen.getByTestId("assignment-start-button");

  fireEvent.change(within(setup).getByLabelText("Formula category"), {
    target: { value: "machinery" },
  });
  expect(start).toBeDisabled();
  expect(within(setup).getByTestId("assignment-formula-incomplete"))
    .toBeInTheDocument();
  fireEvent.change(within(setup).getByLabelText("Formula measurement unit"), {
    target: { value: "lb" },
  });
  await waitFor(() => expect(start).toBeEnabled());

  fireEvent.change(row, { target: { value: "180" } });
  expect(start).toBeDisabled();
  expect(within(setup).getByTestId("assignment-formula-incomplete"))
    .toBeInTheDocument();
  fireEvent.change(row, { target: { value: "" } });
  await waitFor(() => expect(start).toBeEnabled());

  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.quote_lines).toEqual([{
    item_id: "WIDGET-1",
    quantity: "2",
    unit: "each",
    price_basis: "contract",
    pack_size: "1",
    currency: "USD",
  }]);
  expect(body.confirmed_price_currency).toBe("USD");
  expect(body.sources).toEqual([
    expect.objectContaining({
      dataset_name: "uploaded-scope-catalog",
      sheet: "Prices",
      source: "upload",
      external_id: "upload-scope-catalog-1",
      source_version: "v10",
    }),
  ]);
  expect(body.sources[0]).not.toHaveProperty("formula_column");
  expect(body.sources[0]).not.toHaveProperty("formula_row");
  expect(body.task_context).toEqual({
    formula_scope: { task: "quote", category: "machinery", unit: "lb" },
  });
  expect(body.authorized_actions).toEqual(["retrieve", "calculate"]);
  expect(body).not.toHaveProperty("calculation");
  expect(body).not.toHaveProperty("outbound");
});

test.each([
  ["a CSV catalog sheet", {
    dataset_name: "uploaded-csv-catalog",
    sheet: "Prices",
    kind: "workbook",
    file_name: "Catalog.csv",
    source: "upload",
    external_id: "upload-csv-1",
    source_version: "v1",
    columns: ["Item", "Price", "Freight"],
    numeric_columns: ["Price"],
  }],
  ["a direct uploaded document-text binding", {
    dataset_name: "uploaded-notes",
    sheet: "Notes",
    kind: "document",
    file_name: "notes.txt",
    source: "upload",
    document_id: "upload-document-1",
    source_version: "v1",
    columns: ["Item", "Price", "Freight"],
    numeric_columns: ["Price"],
  }],
  ["an uploaded XLSX without a sheet", {
    dataset_name: "uploaded-without-sheet",
    sheet: "",
    kind: "workbook",
    file_name: "Catalog.xlsx",
    source: "upload",
    external_id: "upload-no-sheet-1",
    source_version: "v1",
    columns: ["Item", "Price", "Freight"],
    numeric_columns: ["Price"],
  }],
] as const)("employee catalog quote for %s gets no formula setup or formula scope", async (_label, source) => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([source]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });

  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  const sourceSelect = screen.getByTestId(
    "assignment-source-select") as HTMLSelectElement;
  await waitFor(() => expect(sourceSelect.value).not.toBe(""));
  expect(screen.queryByTestId("assignment-formula-setup"))
    .not.toBeInTheDocument();
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote without workbook formula scope" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  expect(screen.queryByTestId("assignment-formula-setup"))
    .not.toBeInTheDocument();
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  expect(screen.queryByTestId("assignment-formula-setup"))
    .not.toBeInTheDocument();
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);

  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.sources).toEqual([
    expect.objectContaining({ dataset_name: source.dataset_name }),
  ]);
  expect(body.sources[0]).not.toHaveProperty("formula_column");
  expect(body.sources[0]).not.toHaveProperty("formula_row");
  expect(body.task_context ?? {}).not.toHaveProperty("formula_scope");
  expect(body).not.toHaveProperty("calculation");
});

test("blank formula row stays invalid outside the one-line employee catalog quote", async () => {
  const source = {
    dataset_name: "manual-formula",
    sheet: "Prices",
    kind: "workbook",
    file_name: "Manual.xlsx",
    source: "zoho_workdrive",
    external_id: "manual-formula-1",
    source_version: "v3",
    columns: ["Item", "Price", "Freight"],
    numeric_columns: ["Price"],
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([source]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));

  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        "manual-formula", "Prices", "zoho_workdrive", "manual-formula-1",
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote with an explicit formula row outside catalog mode" },
  });

  const setup = await screen.findByTestId("assignment-formula-setup");
  const start = screen.getByTestId("assignment-start-button");
  fireEvent.click(within(setup).getByText("Workbook formula (optional)"));
  fireEvent.change(within(setup).getByLabelText("Formula column"), {
    target: { value: "Freight" },
  });
  fireEvent.change(within(setup).getByLabelText("Formula category"), {
    target: { value: "machinery" },
  });
  fireEvent.change(within(setup).getByLabelText("Formula measurement unit"), {
    target: { value: "lb" },
  });
  expect(within(setup).queryByTestId("assignment-formula-row-derived-note"))
    .not.toBeInTheDocument();
  expect(within(setup).getByTestId("assignment-formula-incomplete"))
    .toHaveTextContent("exact Excel row");
  expect(start).toBeDisabled();
  fireEvent.click(start);
  expect(apiClient.post).not.toHaveBeenCalled();

  fireEvent.change(within(setup).getByLabelText("Formula row"), {
    target: { value: "180" },
  });
  expect(within(setup).queryByTestId("assignment-formula-incomplete"))
    .not.toBeInTheDocument();
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body.sources).toEqual([
    expect.objectContaining({
      dataset_name: "manual-formula",
      formula_column: "Freight",
      formula_row: 180,
    }),
  ]);
  expect(body.task_context).toEqual({
    formula_scope: { task: "quote", category: "machinery", unit: "lb" },
  });
});

test("the resulting quote identifies the saved mentor guidance", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  const step = reviewed.assignment.steps[0];
  step.result_value = "159.00";
  step.result_unit = "USD";
  step.reviewed_freight = {
    amount: "99.00",
    currency: "USD",
    lesson_id: "mentor-lesson-1",
    lesson_revision: "1",
    source_step_id: "source-1",
    resource_id: "workbook-1",
    workbook_revision: "revision-1",
  };
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  const guidance = within(result).getByText(/freight guidance/i);
  expect(guidance).toHaveTextContent("99.00 USD");
  fireEvent.click(guidance);
  expect(within(result).getByText(/mentor-lesson-1/)).toBeVisible();
  expect(within(result).getByText(/revision-1/)).toBeVisible();
});

test("freight receipt shows overlap guidance including a zero extra charge", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  const step = reviewed.assignment.steps[0];
  step.status = "applied";
  step.result_value = "159.00";
  step.result_unit = "USD";
  step.reviewed_freight = {
    amount: "99.00",
    currency: "USD",
    lesson_id: "mentor-lesson-1",
    lesson_revision: "1",
    source_step_id: "source-1",
    resource_id: "workbook-1",
    workbook_revision: "revision-1",
    freight_status: "estimate",
    decision: "included",
    actor: "reviewer-1",
    question_id: "q-overlap",
    price_cell: "Prices!B7",
    freight_cell: "Shipping!C2",
    original_amount: "99.00",
    amount_added: "0.00",
  };
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  const audit = within(result).getByTestId(
    "assignment-freight-guidance-doc");
  const summary = within(audit).getByText(/freight guidance/i);
  expect(summary).toHaveTextContent("99.00 USD");
  expect(summary).toHaveTextContent("Estimated freight");
  expect(summary).toHaveTextContent("Extra charged");
  expect(summary).toHaveTextContent("0.00 USD");
  fireEvent.click(summary);
  expect(within(audit).getByText("Decision")).toBeVisible();
  expect(within(audit).getByText("included")).toBeVisible();
  expect(within(audit).getByText("Actor")).toBeVisible();
  expect(within(audit).getByText("reviewer-1")).toBeVisible();
  expect(within(audit).getByText("q-overlap")).toBeVisible();
  expect(within(audit).getByText("Price cell")).toBeVisible();
  expect(within(audit).getByText("Prices!B7")).toBeVisible();
  expect(within(audit).getByText("Freight cell")).toBeVisible();
  expect(within(audit).getByText("Shipping!C2")).toBeVisible();
  expect(within(audit).getByText("Original amount")).toBeVisible();
  expect(within(audit).getByText("Extra charged", {
    selector: "dt",
  })).toBeVisible();
  expect(within(audit).getByText("0.00")).toBeVisible();
});

test("legacy freight receipt keeps its compact summary without overlap fields", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  const step = reviewed.assignment.steps[0];
  step.status = "applied";
  step.result_value = "159.00";
  step.result_unit = "USD";
  step.reviewed_freight = {
    amount: "99.00",
    currency: "USD",
    lesson_id: "mentor-lesson-1",
    lesson_revision: "1",
    source_step_id: "source-1",
    resource_id: "workbook-1",
    workbook_revision: "revision-1",
  };
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  const audit = within(result).getByTestId(
    "assignment-freight-guidance-doc");
  const summary = within(audit).getByText(/freight guidance/i);
  expect(summary).toHaveTextContent("99.00 USD");
  expect(summary).not.toHaveTextContent("Extra charged");
  fireEvent.click(summary);
  expect(within(audit).queryByText("Decision")).not.toBeInTheDocument();
  expect(within(audit).queryByText("Actor")).not.toBeInTheDocument();
  expect(within(audit).getByText(/mentor-lesson-1/)).toBeVisible();
});

test("completed quote review evidence separates run-level lessons from a current quote-specific freight receipt", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  reviewed.run_id = "run-freight-lesson";
  reviewed.assignment.status = "completed";
  reviewed.assignment.effective_lesson_ids = [];
  const step = reviewed.assignment.steps[0];
  step.status = "applied";
  step.result_value = "159.00";
  step.result_unit = "USD";
  step.reviewed_freight = {
    amount: "99.00",
    currency: "USD",
    lesson_id: "freight-lesson-9",
    lesson_revision: "4",
    source_step_id: "source-1",
    resource_id: "workbook-1",
    workbook_revision: "revision-1",
  };
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-freight-lesson" />);

  const review = await screen.findByTestId("assignment-review-evidence");
  const content = within(review);
  expect(content.getByText("Run-level effective lessons")).toBeInTheDocument();
  expect(content.getByText("No run-level effective lessons recorded."))
    .toBeInTheDocument();
  expect(content.getByText(
    "See Applied freight guidance for quote-specific lesson evidence.",
  )).toBeInTheDocument();
  expect(content.queryByText("No effective lessons recorded."))
    .not.toBeInTheDocument();

  const result = within(screen.getByTestId("assignment-detail"))
    .getByTestId("assignment-result-doc");
  const freightAudit = within(result).getByTestId(
    "assignment-freight-guidance-doc",
  );
  expect(freightAudit).toHaveAttribute(
    "aria-label", "Applied freight guidance",
  );
  expect(freightAudit).toHaveTextContent("freight-lesson-9");
  expect(freightAudit).toHaveTextContent("revision 4");
});

test("manual freight decision history shows zero added amount, actor, cells, and source evidence without lessons", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  const step = reviewed.assignment.steps[0];
  step.status = "applied";
  step.result_value = "159.00";
  step.result_unit = "CAD";
  step.manual_freight = {
    manual: true,
    amount: "15.60",
    currency: "CAD",
    source_step_id: "source-manual-1",
    resource_id: "workbook-manual-1",
    workbook_revision: "revision-manual-1",
    actor: "reviewer-manual-1",
    question_id: "q-manual-1",
    price_cell: "Prices!B7",
    freight_cell: "Shipping!C2",
    original_amount: "15.60",
    amount_added: "0.00",
    decision: "included",
  };
  reviewed.assignment.steps.push({
    step_id: "source-manual-1",
    title: "Read freight formula",
    operation_type: "read",
    adapter: "workbook.read",
    status: "applied",
    formula_proof: {
      cell: "Rates!R4",
      formula: "=B2*0.15",
      computation: "15.6",
      workbook_revision: "revision-manual-1",
      cached_value: "15.6",
      dependencies: [],
    },
  });
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  expect(within(result).queryByTestId("assignment-freight-guidance-doc"))
    .not.toBeInTheDocument();
  const audit = within(result).getByTestId("assignment-manual-freight-doc");
  expect(audit).toHaveClass("block", "min-w-0", "max-w-full", "text-sm");
  expect(audit).toHaveClass("text-muted-foreground");
  expect(audit).not.toHaveClass("text-[10px]");
  expect(audit).not.toHaveTextContent(/lesson/i);
  expect(audit).not.toHaveTextContent(/approved|approval/i);
  const summary = within(audit).getByText(/manual freight decision/i);
  expect(summary).toHaveTextContent("15.60 CAD");
  expect(summary).toHaveTextContent("Added 0.00 CAD");
  expect(summary).toHaveClass(
    "text-sm",
    "break-words",
    "[overflow-wrap:anywhere]",
  );
  fireEvent.click(summary);
  const decision = within(audit).getByText("Decision");
  expect(decision).toBeVisible();
  expect(decision).toHaveClass("text-sm", "text-muted-foreground");
  expect(within(audit).getByText("included")).toBeVisible();
  expect(within(audit).getByText("Entered amount")).toBeVisible();
  const entered = within(audit).getByText("15.60");
  expect(entered).toBeVisible();
  expect(entered).toHaveClass(
    "text-sm",
    "font-mono",
    "min-w-0",
    "break-all",
    "[overflow-wrap:anywhere]",
  );
  expect(within(audit).getByText("Amount added")).toBeVisible();
  expect(within(audit).getByText("0.00")).toBeVisible();
  expect(within(audit).getByText("reviewer-manual-1")).toBeVisible();
  const actor = within(audit).getByText("reviewer-manual-1");
  expect(actor).toHaveClass("text-sm", "break-all", "[overflow-wrap:anywhere]");
  expect(within(audit).getByText("q-manual-1")).toBeVisible();
  expect(within(audit).getByText("Prices!B7")).toBeVisible();
  expect(within(audit).getByText("Shipping!C2")).toBeVisible();
  expect(within(audit).getByText("source-manual-1")).toBeVisible();
  expect(within(audit).getByText("workbook-manual-1")).toBeVisible();
  expect(within(audit).getByText("revision-manual-1")).toBeVisible();
  const sourceCell = within(audit).getByText("Source cell");
  expect(sourceCell).toBeVisible();
  expect(sourceCell).toHaveClass("text-sm");
  expect(within(audit).getByText("Rates!R4")).toBeVisible();
  expect(within(audit).getByText("=B2*0.15")).toBeVisible();
  const facts = audit.querySelector("dl") as HTMLElement;
  expect(facts).not.toBeNull();
  expect(facts).toHaveClass(
    "grid",
    "min-w-0",
    "grid-cols-1",
    "sm:grid-cols-[auto,minmax(0,1fr)]",
    "text-sm",
  );
});

test("manual freight decision history keeps long references contained at 14px across themes", async () => {
  const longRef = `'Very Long Workbook Name With Spaces'!${"A".repeat(120)}`;
  const reviewed = JSON.parse(JSON.stringify(detail));
  const step = reviewed.assignment.steps[0];
  step.status = "applied";
  step.result_value = "159.00";
  step.result_unit = "CAD";
  step.manual_freight = {
    manual: true,
    amount: "15.60",
    currency: "CAD",
    source_step_id: `source-${"1".repeat(120)}`,
    resource_id: `workbook-${"2".repeat(120)}`,
    workbook_revision: `revision-${"3".repeat(120)}`,
    actor: `reviewer-${"4".repeat(120)}`,
    question_id: `question-${"5".repeat(120)}`,
    price_cell: longRef,
    freight_cell: `${longRef}B`,
    original_amount: "15.60",
    amount_added: "15.60",
    decision: "separate",
  };
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  const audit = within(result).getByTestId("assignment-manual-freight-doc");
  expect(audit).toHaveClass(
    "block",
    "min-w-0",
    "max-w-full",
    "text-sm",
    "text-muted-foreground",
  );
  expect(audit).not.toHaveClass("text-[10px]");
  const summary = within(audit).getByText(/manual freight decision/i);
  expect(summary).toHaveClass(
    "text-sm",
    "break-words",
    "[overflow-wrap:anywhere]",
  );
  fireEvent.click(summary);
  for (const longValue of [
    longRef,
    `${longRef}B`,
    step.manual_freight.actor,
    step.manual_freight.question_id,
    step.manual_freight.source_step_id,
    step.manual_freight.resource_id,
    step.manual_freight.workbook_revision,
  ]) {
    const field = within(audit).getByText(longValue);
    expect(field).toBeVisible();
    expect(field).toHaveClass(
      "text-sm",
      "min-w-0",
      "break-all",
      "[overflow-wrap:anywhere]",
    );
  }
  const facts = audit.querySelector("dl") as HTMLElement;
  expect(facts).toHaveClass(
    "mt-0.5",
    "grid",
    "min-w-0",
    "max-w-full",
    "grid-cols-1",
    "sm:grid-cols-[auto,minmax(0,1fr)]",
    "text-sm",
  );
});

test("reviewed and manual freight histories stay separate on the same step", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  const step = reviewed.assignment.steps[0];
  step.status = "applied";
  step.result_value = "159.00";
  step.result_unit = "USD";
  step.reviewed_freight = {
    amount: "99.00",
    currency: "USD",
    lesson_id: "mentor-lesson-1",
    lesson_revision: "1",
    source_step_id: "source-1",
    resource_id: "workbook-1",
    workbook_revision: "revision-1",
  };
  step.manual_freight = {
    manual: true,
    amount: "15.60",
    currency: "USD",
    source_step_id: "source-manual-1",
    resource_id: "workbook-manual-1",
    workbook_revision: "revision-manual-1",
    actor: "reviewer-manual-1",
    question_id: "q-manual-1",
    price_cell: "Prices!B7",
    freight_cell: "Shipping!C2",
    original_amount: "15.60",
    amount_added: "15.60",
    decision: "separate",
  };
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  const reviewedAudit = within(result).getByTestId(
    "assignment-freight-guidance-doc");
  const manualAudit = within(result).getByTestId(
    "assignment-manual-freight-doc");
  expect(reviewedAudit).toHaveTextContent("99.00 USD");
  expect(manualAudit).toHaveTextContent("15.60 USD");
  expect(manualAudit).not.toHaveTextContent(/lesson|mentor-lesson-1/i);
  fireEvent.click(within(reviewedAudit).getByText(/freight guidance/i));
  expect(within(reviewedAudit).getByText(/mentor-lesson-1/)).toBeVisible();
  fireEvent.click(within(manualAudit).getByText(/manual freight decision/i));
  expect(within(manualAudit).getByText("separate")).toBeVisible();
});

test.each([
  ["manual is not true", { manual: false }],
  ["a required actor is blank", { actor: "   " }],
  ["decision is not included or separate", { decision: "approved" }],
] as const)(
  "manual freight history is not invented when %s",
  async (_label, override) => {
    const malformed = JSON.parse(JSON.stringify(detail));
    const step = malformed.assignment.steps[0];
    step.status = "applied";
    step.result_value = "159.00";
    step.result_unit = "CAD";
    step.manual_freight = {
      manual: true,
      amount: "15.60",
      currency: "CAD",
      source_step_id: "source-manual-1",
      resource_id: "workbook-manual-1",
      workbook_revision: "revision-manual-1",
      actor: "reviewer-manual-1",
      question_id: "q-manual-1",
      price_cell: "Prices!B7",
      freight_cell: "Shipping!C2",
      original_amount: "15.60",
      amount_added: "0.00",
      decision: "included",
      ...override,
    };
    (getAssignment as jest.Mock).mockResolvedValue(malformed);
    render(<AssignmentPanel linkedRunId="run-1" />);
    const result = await screen.findByTestId("assignment-result-doc");
    expect(within(result).queryByTestId("assignment-manual-freight-doc"))
      .not.toBeInTheDocument();
    expect(within(result).queryByTestId("assignment-freight-guidance-doc"))
      .not.toBeInTheDocument();
    expect(result).not.toHaveTextContent(/manual freight decision/i);
    expect(result).not.toHaveTextContent(/lesson/i);
  },
);

const manualOverlapGapDetail = (manualAmount = "15.60") => {
  const gapped = JSON.parse(JSON.stringify(detail));
  gapped.open_gaps = [{
    question_id: "q-manual-overlap",
    question: OVERLAP_RAW_QUESTION,
    reason: "quote_component_overlap technical reason",
    inputs: {
      answer_contract: "guided_quote_component_overlap_choice_v1",
      quote_component_overlap: {
        manual: true,
        item_id: overlapRealExample.item_id,
        price_cell: overlapRealExample.price_cell,
        freight_cell: overlapRealExample.freight_cell,
        currency: overlapRealExample.currency,
        amount: manualAmount,
        price_status: overlapRealExample.price_status,
      },
    },
  }];
  return gapped;
};

test("open overlap manual details show the selected cell and manually entered amount without duplicating it as a worksheet value", async () => {
  (getAssignment as jest.Mock).mockResolvedValue(manualOverlapGapDetail());
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-overlap-choice-card");
  const gap = document.getElementById(
    "assignment-question-q-manual-overlap") as HTMLElement;
  expect(gap).not.toBeNull();
  expect(gap).toContainElement(card);
  expect(card).toHaveClass("text-base", "leading-7", "sm:p-4");
  const heading = within(card).getByRole("heading", {
    level: 3,
    name: "Is the manually entered amount an additional charge?",
  });
  expect(heading).toBeVisible();
  expect(card).toHaveTextContent(OVERLAP_REASONS.dependent);
  const facts = card.querySelector("dl") as HTMLElement;
  expect(Array.from(facts.querySelectorAll("dt")).map((node) => node.textContent))
    .toEqual([
      "Item",
      "Price cell",
      "Freight cell",
      "Manually entered amount",
    ]);
  const values = Array.from(facts.querySelectorAll("dd"))
    .map((node) => node.textContent);
  expect(values).toEqual([
    "HL-M145",
    "Machine Quotes!O13",
    "Machine Quotes!R13",
    "CAD 15.60",
  ]);
  expect(values.filter((value) => value?.includes("CAD 15.60"))).toHaveLength(1);
  expect(card).not.toHaveTextContent("CAD 104.40");
  expect(within(facts).queryByText("Selected worksheet component"))
    .not.toBeInTheDocument();
  expect(within(facts).queryByText("worksheet_amount"))
    .not.toBeInTheDocument();
  expect(within(card).getByText(
    "The selected worksheet component may already be included in the price. " +
    "Confirm whether the manual amount is an additional charge.",
  )).toBeVisible();
  expect(within(card).getByText("Included adds nothing.")).toBeVisible();
  expect(within(card).getByText("Separate adds CAD 15.60.")).toBeVisible();
  expect(card).not.toHaveTextContent("Separate adds CAD 104.40.");
  expect(card).toHaveTextContent(
    "Separate uses the manually entered amount, not the selected worksheet component.",
  );
  for (const forbidden of [
    "manual_amount",
    "worksheet_amount",
    "quote_component_overlap",
    OVERLAP_RAW_QUESTION,
  ]) {
    expect(card).not.toHaveTextContent(forbidden);
  }
  expect(within(gap).queryByLabelText("Gap answer")).not.toBeInTheDocument();

  const group = within(card).getByRole("group", {
    name: /freight treatment choice/i,
  });
  const included = within(group).getByRole("button", { name: "Included" });
  const separate = within(group).getByRole("button", { name: "Separate" });
  expect(included).toHaveAttribute(
    "data-testid",
    "assignment-overlap-choice-included",
  );
  expect(separate).toHaveAttribute(
    "data-testid",
    "assignment-overlap-choice-separate",
  );
  expect(included).toHaveClass("min-h-[44px]");
  expect(separate).toHaveClass("min-h-[44px]");
  expect(included).not.toHaveAttribute("aria-pressed");
  expect(separate).not.toHaveAttribute("aria-pressed");
  expect(included).toBeEnabled();
  expect(separate).toBeEnabled();
  expect(resolveAssignmentGap).not.toHaveBeenCalled();

  fireEvent.click(separate);
  await waitFor(() => expect(resolveAssignmentGap).toHaveBeenCalledWith(
    "run-1", "q-manual-overlap", "separate",
  ));
  expect(resolveAssignmentGap).toHaveBeenCalledTimes(1);
});

test("open overlap manual details keep both buttons and send included unchanged", async () => {
  (getAssignment as jest.Mock).mockResolvedValue(
    manualOverlapGapDetail("25.00"),
  );
  render(<AssignmentPanel linkedRunId="run-1" />);
  const card = await screen.findByTestId("assignment-overlap-choice-card");
  expect(within(card).getByText("CAD 25.00")).toBeVisible();
  expect(card).not.toHaveTextContent("CAD 104.40");
  expect(card).not.toHaveTextContent("CAD 15.60");
  expect(within(card).getByText("Separate adds CAD 25.00.")).toBeVisible();
  const included = within(card).getByRole("button", { name: "Included" });
  expect(included).not.toHaveAttribute("aria-pressed");
  fireEvent.click(included);
  await waitFor(() => expect(resolveAssignmentGap).toHaveBeenCalledWith(
    "run-1", "q-manual-overlap", "included",
  ));
  expect(resolveAssignmentGap).toHaveBeenCalledTimes(1);
});

function manualOverlapProofDetail({
  overlap = {},
  step = {},
  proof = {},
}: {
  overlap?: Record<string, unknown>;
  step?: Record<string, unknown>;
  proof?: Record<string, unknown>;
} = {}) {
  const gapped = manualOverlapGapDetail("55.00");
  Object.assign(
    gapped.open_gaps[0].inputs.quote_component_overlap,
    {
      source_step_id: "source-manual-overlap",
      workbook_revision: "revision-overlap-1",
    },
    overlap,
  );
  gapped.assignment.steps.push({
    step_id: "source-manual-overlap",
    title: "Read freight formula",
    operation_type: "read",
    adapter: "workbook.read",
    status: "applied",
    ...step,
    formula_proof: {
      cell: "Machine Quotes!R13",
      formula: "=SUM($AD$16*M2)",
      computation: "40",
      workbook_revision: "revision-overlap-1",
      ...proof,
    },
  });
  return gapped;
}

test("open manual overlap card shows matching worksheet formula and calculated value before choices", async () => {
  (getAssignment as jest.Mock).mockResolvedValue(manualOverlapProofDetail());
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-overlap-choice-card");
  const proof = within(card).getByTestId("assignment-overlap-source-proof");
  expect(proof).toHaveClass(
    "grid",
    "min-w-0",
    "grid-cols-[auto,minmax(0,1fr)]",
  );
  expect(Array.from(proof.querySelectorAll("dt")).map((node) => node.textContent))
    .toEqual(["Source cell", "Workbook formula", "Calculated value"]);
  expect(Array.from(proof.querySelectorAll("dd")).map((node) => node.textContent))
    .toEqual(["Machine Quotes!R13", "=SUM($AD$16*M2)", "40"]);
  expect(within(proof).getByText("=SUM($AD$16*M2)")).toHaveClass(
    "text-sm",
    "min-w-0",
    "break-all",
    "[overflow-wrap:anywhere]",
  );
  expect(proof).not.toHaveTextContent(/CAD|55\.00/);
  expect(card).not.toHaveTextContent("CAD 40");
  expect(card).not.toHaveTextContent("40 CAD");
  const facts = card.querySelector("dl") as HTMLElement;
  const values = Array.from(facts.querySelectorAll("dd"))
    .map((node) => node.textContent);
  expect(values.filter((value) => value?.includes("CAD 55.00"))).toHaveLength(1);
  const group = within(card).getByRole("group", {
    name: /freight treatment choice/i,
  });
  expect(
    proof.compareDocumentPosition(group) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(within(group).getByRole("button", { name: "Included" })).toBeEnabled();
  expect(within(group).getByRole("button", { name: "Separate" })).toBeEnabled();
  expect(resolveAssignmentGap).not.toHaveBeenCalled();
});

test.each([
  ["a stale source step id", { overlap: { source_step_id: "source-old" } }],
  ["a missing source step id", { overlap: { source_step_id: "   " } }],
  ["a missing workbook revision", { overlap: { workbook_revision: null } }],
  ["a workbook revision mismatch", {
    overlap: { workbook_revision: "revision-old" },
  }],
  ["a freight cell mismatch", {
    proof: { cell: "Machine Quotes!R14" },
  }],
  ["a historical source step", { step: { historical_result: true } }],
  ["a source step that is not applied", {
    step: { status: "awaiting_approval" },
  }],
] as const)(
  "open manual overlap card hides worksheet proof with %s",
  async (_label, overrides) => {
    (getAssignment as jest.Mock).mockResolvedValue(
      manualOverlapProofDetail(overrides),
    );
    render(<AssignmentPanel linkedRunId="run-1" />);

    const card = await screen.findByTestId("assignment-overlap-choice-card");
    expect(within(card).getByText("CAD 55.00")).toBeVisible();
    expect(within(card).queryByTestId("assignment-overlap-source-proof"))
      .not.toBeInTheDocument();
    for (const hidden of [
      "Source cell",
      "Workbook formula",
      "Calculated value",
      "=SUM($AD$16*M2)",
      "40",
    ]) {
      expect(card).not.toHaveTextContent(hidden);
    }
    const group = within(card).getByRole("group", {
      name: /freight treatment choice/i,
    });
    expect(within(group).getByRole("button", { name: "Included" }))
      .toBeEnabled();
    expect(within(group).getByRole("button", { name: "Separate" }))
      .toBeEnabled();
    expect(resolveAssignmentGap).not.toHaveBeenCalled();
  },
);

test.each([
  ["included", "Included"],
  ["separate", "Separate"],
] as const)(
  "overlap choice sends exact %s without preselecting or autosubmitting",
  async (answer, label) => {
    const gapped = JSON.parse(JSON.stringify(detail));
    gapped.open_gaps = [{
      question_id: "q-1",
      question: "Is freight included in the item price or charged separately?",
      reason: "quote component overlap",
      inputs: {
        answer_contract: "guided_quote_component_overlap_choice_v1",
      },
    }];
    (getAssignment as jest.Mock).mockResolvedValue(gapped);
    render(<AssignmentPanel linkedRunId="run-1" />);
    await screen.findByText(
      "Is freight included in the item price or charged separately?");
    const gap = document.getElementById(
      "assignment-question-q-1") as HTMLElement;
    expect(gap).not.toBeNull();
    expect(within(gap).queryByLabelText("Gap answer"))
      .not.toBeInTheDocument();
    const group = within(gap).getByRole("group", {
      name: /freight treatment choice/i,
    });
    const included = within(group).getByRole("button", {
      name: "Included",
    });
    const separate = within(group).getByRole("button", {
      name: "Separate",
    });
    expect(included).not.toHaveAttribute("aria-pressed", "true");
    expect(separate).not.toHaveAttribute("aria-pressed", "true");
    expect(resolveAssignmentGap).not.toHaveBeenCalled();
    fireEvent.click(label === "Included" ? included : separate);
    await waitFor(() => expect(resolveAssignmentGap).toHaveBeenCalledWith(
      "run-1", "q-1", answer,
    ));
    expect(resolveAssignmentGap).toHaveBeenCalledTimes(1);
  },
);

const overlapRealExample = {
  item_id: "HL-M145",
  price_cell: "Machine Quotes!O13",
  freight_cell: "Machine Quotes!R13",
  currency: "CAD",
  amount: "104.40",
  price_status: "dependent",
} as const;
const MISSING_OVERLAP = Symbol("missing-overlap");
const OVERLAP_RAW_QUESTION =
  "Synthetic overlap question: reply with the internal token INCLUDED or SEPARATE.";
const OVERLAP_REASONS = {
  dependent:
    "The price formula already uses this freight estimate. Adding it again could count freight twice.",
  same_cell:
    "The price and freight point to the same cell. Check the source before choosing.",
  unresolved:
    "Atom could not verify whether the price includes freight. Check the source before choosing.",
} as const;

function overlapGapDetail(quoteComponentOverlap: unknown = MISSING_OVERLAP) {
  const gapped = JSON.parse(JSON.stringify(detail));
  const inputs: Record<string, unknown> = {
    answer_contract: "guided_quote_component_overlap_choice_v1",
  };
  if (quoteComponentOverlap !== MISSING_OVERLAP) {
    inputs.quote_component_overlap = quoteComponentOverlap;
  }
  gapped.open_gaps = [{
    question_id: "q-1",
    question: OVERLAP_RAW_QUESTION,
    reason: "quote_component_overlap technical reason",
    next_retrieval: "Ask the machine for the next reply token",
    resolver: "machine-resolver",
    inputs,
  }];
  return gapped;
}

test("valid overlap details render one 14px card with exact quote facts and consequences", async () => {
  (getAssignment as jest.Mock).mockResolvedValue(
    overlapGapDetail(overlapRealExample),
  );
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-overlap-choice-card");
  const gap = document.getElementById("assignment-question-q-1") as HTMLElement;
  expect(gap).not.toBeNull();
  expect(gap).toContainElement(card);
  expect(card).toHaveClass("text-base", "leading-7", "sm:p-4");
  const heading = within(card).getByRole("heading", {
    level: 3,
    name: "Does the price include freight?",
  });
  expect(heading).toBeVisible();
  expect(card).not.toHaveTextContent(
    "Is freight already included in the item price or charged separately?",
  );
  const reason = within(card).getByText(OVERLAP_REASONS.dependent);
  expect(reason).toBeVisible();
  expect(heading.nextElementSibling).toBe(reason);

  const facts = card.querySelector("dl") as HTMLElement;
  expect(facts).not.toBeNull();
  expect(facts).toHaveClass(
    "grid",
    "min-w-0",
    "grid-cols-[auto,minmax(0,1fr)]",
  );
  expect(facts).not.toHaveClass("grid-cols-1");
  expect(Array.from(facts.querySelectorAll("dt")).map((node) => node.textContent))
    .toEqual(["Item", "Price cell", "Freight cell", "Freight"]);
  expect(Array.from(facts.querySelectorAll("dd")).map((node) => node.textContent))
    .toEqual([
      "HL-M145",
      "Machine Quotes!O13",
      "Machine Quotes!R13",
      "CAD 104.40",
    ]);
  expect(within(facts).getByText("CAD 104.40")).toHaveClass(
    "min-w-0",
    "break-all",
    "[overflow-wrap:anywhere]",
  );
  expect(within(facts).queryByText("Amount")).not.toBeInTheDocument();
  expect(within(facts).queryByText("Currency")).not.toBeInTheDocument();

  for (const forbidden of [
    "Why flagged",
    "price_status",
    "same_cell",
    "dependent",
    "item_id",
    "price_cell",
    "freight_cell",
    "quote_component_overlap",
  ]) {
    expect(card).not.toHaveTextContent(forbidden);
  }
  expect(within(card).getByText("Included adds nothing.")).toBeVisible();
  expect(within(card).getByText("Separate adds CAD 104.40.")).toBeVisible();
  expect(
    within(card).getByText(
      "This applies only to this quote. Leave it unanswered to keep the quote on hold.",
    ),
  ).toBeVisible();
  expect(card).not.toHaveTextContent("Leaving it unanswered keeps it waiting.");
  expect(gap).not.toHaveTextContent("Synthetic overlap question");
  expect(gap).not.toHaveTextContent("internal token");
  expect(gap).not.toHaveTextContent("quote_component_overlap technical reason");
  expect(gap).not.toHaveTextContent("next reply token");
  expect(gap).not.toHaveTextContent("machine-resolver");
  expect(within(gap).queryByLabelText("Gap answer")).not.toBeInTheDocument();

  const group = within(card).getByRole("group", {
    name: /freight treatment choice/i,
  });
  const included = within(group).getByRole("button", { name: "Included" });
  const separate = within(group).getByRole("button", { name: "Separate" });
  expect(included).toHaveAttribute(
    "data-testid",
    "assignment-overlap-choice-included",
  );
  expect(separate).toHaveAttribute(
    "data-testid",
    "assignment-overlap-choice-separate",
  );
  expect(included).toHaveClass("min-h-[44px]");
  expect(separate).toHaveClass("min-h-[44px]");
  expect(included).not.toHaveAttribute("aria-pressed");
  expect(separate).not.toHaveAttribute("aria-pressed");
  expect(included).toBeEnabled();
  expect(separate).toBeEnabled();
  expect(resolveAssignmentGap).not.toHaveBeenCalled();
});

test.each([
  ["included", "Included"],
  ["separate", "Separate"],
] as const)(
  "valid overlap card sends exact %s without preselecting or autosubmitting",
  async (answer, label) => {
    (getAssignment as jest.Mock).mockResolvedValue(
      overlapGapDetail(overlapRealExample),
    );
    render(<AssignmentPanel linkedRunId="run-1" />);

    const card = await screen.findByTestId("assignment-overlap-choice-card");
    const group = within(card).getByRole("group", {
      name: /freight treatment choice/i,
    });
    const included = within(group).getByRole("button", { name: "Included" });
    const separate = within(group).getByRole("button", { name: "Separate" });
    expect(included).not.toHaveAttribute("aria-pressed", "true");
    expect(separate).not.toHaveAttribute("aria-pressed", "true");
    expect(resolveAssignmentGap).not.toHaveBeenCalled();

    fireEvent.click(label === "Included" ? included : separate);
    await waitFor(() => expect(resolveAssignmentGap).toHaveBeenCalledWith(
      "run-1", "q-1", answer,
    ));
    expect(resolveAssignmentGap).toHaveBeenCalledTimes(1);
  },
);

test.each([
  ["dependent", OVERLAP_REASONS.dependent],
  ["same_cell", OVERLAP_REASONS.same_cell],
  ["unresolved", OVERLAP_REASONS.unresolved],
] as const)(
  "valid overlap card explains the %s price status without leaking internals or inferring totals",
  async (priceStatus, explanation) => {
    (getAssignment as jest.Mock).mockResolvedValue(
      overlapGapDetail({ ...overlapRealExample, price_status: priceStatus }),
    );
    render(<AssignmentPanel linkedRunId="run-1" />);

    const card = await screen.findByTestId("assignment-overlap-choice-card");
    const heading = within(card).getByRole("heading", {
      level: 3,
      name: "Does the price include freight?",
    });
    const reason = within(card).getByText(explanation);
    expect(reason).toBeVisible();
    expect(heading.nextElementSibling).toBe(reason);
    expect(card).not.toHaveTextContent("Why flagged");
    for (const internal of [
      "price_status",
      "same_cell",
      "dependent",
      "unresolved",
    ]) {
      expect(card).not.toHaveTextContent(internal);
    }
    expect(card).toHaveTextContent("Separate adds CAD 104.40.");
    expect(card).not.toHaveTextContent("104.40 CAD");
    expect(card).not.toHaveTextContent("Synthetic overlap question");
    expect(resolveAssignmentGap).not.toHaveBeenCalled();
  },
);

test("valid overlap card wraps long references and keeps theme-aware horizontal containment", async () => {
  const longRef = `'Very Long Workbook Name With Spaces'!${"A".repeat(120)}`;
  const overlap = {
    ...overlapRealExample,
    item_id: `ITEM-${"9".repeat(120)}`,
    price_cell: longRef,
    freight_cell: `${longRef}B`,
  };
  (getAssignment as jest.Mock).mockResolvedValue(overlapGapDetail(overlap));
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-overlap-choice-card");
  expect(card).toHaveClass(
    "min-w-0",
    "max-w-full",
    "overflow-hidden",
    "bg-amber-50",
    "dark:bg-amber-950/40",
  );
  const facts = card.querySelector("dl") as HTMLElement;
  expect(facts).not.toBeNull();
  expect(facts).toHaveClass(
    "grid",
    "min-w-0",
    "grid-cols-[auto,minmax(0,1fr)]",
  );
  expect(facts).not.toHaveClass("grid-cols-1");
  expect(within(card).getByText(overlap.item_id)).toHaveClass(
    "break-all",
    "[overflow-wrap:anywhere]",
  );
  expect(within(card).getByText(longRef)).toHaveClass(
    "break-all",
    "[overflow-wrap:anywhere]",
  );
  expect(within(facts).getByText("CAD 104.40")).toHaveClass(
    "min-w-0",
    "break-all",
    "[overflow-wrap:anywhere]",
  );
  const group = within(card).getByRole("group", {
    name: /freight treatment choice/i,
  });
  expect(group).toHaveClass("flex-wrap", "min-w-0", "max-w-full");
});

test.each([
  ["missing", MISSING_OVERLAP],
  ["null", null],
  ["a string", "not an object"],
  ["an array", []],
  ["a blank item", { ...overlapRealExample, item_id: "   " }],
  ["a missing price cell", { ...overlapRealExample, price_cell: "" }],
  ["a missing freight cell", { ...overlapRealExample, freight_cell: null }],
  ["an invalid currency", { ...overlapRealExample, currency: "C$" }],
  ["an invalid amount", { ...overlapRealExample, amount: "104.40 + tax" }],
  ["an unknown price status", { ...overlapRealExample, price_status: "guessed" }],
] as const)(
  "overlap choice preserves the original question and fallback when quote details are %s",
  async (_label, overlap) => {
    (getAssignment as jest.Mock).mockResolvedValue(overlapGapDetail(overlap));
    render(<AssignmentPanel linkedRunId="run-1" />);

    expect(await screen.findByText(OVERLAP_RAW_QUESTION)).toBeInTheDocument();
    expect(screen.queryByTestId("assignment-overlap-choice-card"))
      .not.toBeInTheDocument();
    const gap = document.getElementById("assignment-question-q-1") as HTMLElement;
    expect(gap).toHaveTextContent("quote_component_overlap technical reason");
    expect(within(gap).queryByLabelText("Gap answer")).not.toBeInTheDocument();
    const group = within(gap).getByRole("group", {
      name: /freight treatment choice/i,
    });
    expect(within(group).getByRole("button", { name: "Included" }))
      .toBeInTheDocument();
    expect(within(group).getByRole("button", { name: "Separate" }))
      .toBeInTheDocument();
  },
);

type GuidanceTestProofStep = {
  step_id: string;
  status?: string;
  adapter?: string;
  historical_result?: boolean;
  formula_proof?: {
    cell?: string;
    formula?: string;
    computation?: string;
    workbook_revision?: string;
  };
};

function guidanceDetail({
  freightSourceId = "source-1",
  quantitySourceId = freightSourceId,
  freightRevision = "revision-1",
  quantityRevision = freightRevision,
  sourceSteps = [] as GuidanceTestProofStep[],
  historicalTarget = false,
}: {
  freightSourceId?: string | null;
  quantitySourceId?: string | null;
  freightRevision?: string | null;
  quantityRevision?: string | null;
  sourceSteps?: GuidanceTestProofStep[];
  historicalTarget?: boolean;
} = {}) {
  const reviewed = JSON.parse(JSON.stringify(detail));
  const target = reviewed.assignment.steps[0];
  target.reviewed_freight = {
    amount: "99.00",
    currency: "USD",
    lesson_id: "mentor-lesson-1",
    lesson_revision: "1",
    source_step_id: freightSourceId,
    resource_id: "workbook-1",
    workbook_revision: freightRevision,
  };
  target.reviewed_quantity = {
    quantity: "12",
    unit: "cases",
    lesson_id: "inventory-lesson-1",
    lesson_revision: "2",
    workbook_revision: quantityRevision,
    source_step_id: quantitySourceId,
    resource_id: "workbook-1",
    output_role: "reviewed_quantity",
  };
  if (historicalTarget) target.historical_result = true;
  else delete target.historical_result;
  const defaultProof = {
    cell: "B7",
    formula: "=SUM(B2:B6)",
    computation: "42",
    workbook_revision: "revision-1",
  };
  reviewed.assignment.steps = [
    target,
    ...sourceSteps.map((step) => ({
      status: "applied",
      adapter: "workbook.read",
      ...step,
      formula_proof: { ...defaultProof, ...(step.formula_proof || {}) },
    })),
  ];
  return reviewed;
}

async function renderGuidanceAudits(reviewed: ReturnType<typeof guidanceDetail>) {
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const result = await screen.findByTestId("assignment-result-doc");
  const targetStepId = reviewed.assignment.steps[0].step_id;
  const freightAudit = within(result).getByTestId(
    `assignment-freight-guidance-${targetStepId}`
  );
  const quantityAudit = within(result).getByTestId(
    `assignment-quantity-guidance-${targetStepId}`
  );
  fireEvent.click(within(freightAudit).getByText(/freight guidance/i));
  fireEvent.click(within(quantityAudit).getByText(/reviewed quantity guidance/i));
  return {
    freight: within(freightAudit),
    quantity: within(quantityAudit),
  };
}

function expectNoSourceFormulaEvidence(audit: ReturnType<typeof within>) {
  expect(audit.queryByText("Source cell")).not.toBeInTheDocument();
  expect(audit.queryByText("Workbook formula")).not.toBeInTheDocument();
  expect(audit.queryByText("Calculated value")).not.toBeInTheDocument();
  expect(audit.queryByText("=SUM(B2:B6)")).not.toBeInTheDocument();
}

test("source formula evidence appears in both mentor audits for matching synthetic sources", async () => {
  const reviewed = guidanceDetail({
    freightSourceId: "source-workbook",
    quantitySourceId: "source-dataset",
    freightRevision: "revision-1",
    quantityRevision: "revision-2",
    sourceSteps: [
      { step_id: "source-workbook", adapter: "workbook.read" },
      {
        step_id: "source-dataset",
        adapter: "dataset.read",
        formula_proof: { workbook_revision: "revision-2" },
      },
    ],
  });
  const { freight, quantity } = await renderGuidanceAudits(reviewed);
  for (const audit of [freight, quantity]) {
    expect(audit.getByText("Source cell")).toBeVisible();
    expect(audit.getByText("Workbook formula")).toBeVisible();
    expect(audit.getByText("Calculated value")).toBeVisible();
    expect(audit.getByText("B7")).toBeVisible();
    expect(audit.getByText("=SUM(B2:B6)")).toBeVisible();
    expect(audit.getByText("42")).toBeVisible();
  }
});

test("source formula evidence is hidden when the workbook revision mismatches", async () => {
  const reviewed = guidanceDetail({
    sourceSteps: [
      {
        step_id: "source-1",
        formula_proof: { workbook_revision: "revision-old" },
      },
    ],
  });
  const { freight, quantity } = await renderGuidanceAudits(reviewed);
  expect(freight.getByText(/mentor-lesson-1/)).toBeVisible();
  expect(quantity.getByText(/inventory-lesson-1/)).toBeVisible();
  expectNoSourceFormulaEvidence(freight);
  expectNoSourceFormulaEvidence(quantity);
});

test("source formula evidence is hidden for duplicate matching step ids", async () => {
  const reviewed = guidanceDetail({
    sourceSteps: [
      { step_id: "source-1" },
      { step_id: "source-1" },
    ],
  });
  const { freight, quantity } = await renderGuidanceAudits(reviewed);
  expectNoSourceFormulaEvidence(freight);
  expectNoSourceFormulaEvidence(quantity);
});

test("source formula evidence is hidden when the source step is stale", async () => {
  const reviewed = guidanceDetail({
    freightSourceId: "source-missing",
    quantitySourceId: "source-missing",
    sourceSteps: [{ step_id: "source-old" }],
  });
  const { freight, quantity } = await renderGuidanceAudits(reviewed);
  expectNoSourceFormulaEvidence(freight);
  expectNoSourceFormulaEvidence(quantity);
});

test("historical target steps prevent source formula evidence", async () => {
  const reviewed = guidanceDetail({
    historicalTarget: true,
    sourceSteps: [{ step_id: "source-1" }],
  });
  const { freight, quantity } = await renderGuidanceAudits(reviewed);
  expectNoSourceFormulaEvidence(freight);
  expectNoSourceFormulaEvidence(quantity);
});

test("inventory quantity choice launches the structured reviewed quantity path", async () => {
  const source = {
    dataset_name: "replenishment",
    sheet: "Stock",
    kind: "workbook",
    file_name: "Replenishment.xlsx",
    source: "zoho_workdrive",
    external_id: "workbook-1",
    source_version: "v7",
    columns: ["Item", "Quantity", "__sheet_row"],
    numeric_columns: ["Quantity"],
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([source]);
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-approved",
    name: "Approved inventory employee",
    category: "inventory",
  }]);
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request));

  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Review the replenishment quantity for the selected item" },
  });
  await screen.findByRole("option", { name: /Approved inventory employee/ });
  fireEvent.change(screen.getByTestId("assignment-agent-select"), {
    target: { value: "agent-approved" },
  });

  const setup = await screen.findByTestId("assignment-formula-setup");
  fireEvent.click(within(setup).getByText("Workbook formula (optional)"));
  fireEvent.change(within(setup).getByLabelText("Formula column"), {
    target: { value: "Quantity" },
  });
  fireEvent.change(within(setup).getByLabelText("Formula row"), {
    target: { value: "42" },
  });
  fireEvent.change(within(setup).getByLabelText("Formula category"), {
    target: { value: "fasteners" },
  });
  fireEvent.change(within(setup).getByLabelText("Formula measurement unit"), {
    target: { value: "kg" },
  });
  fireEvent.click(within(setup).getByTestId(
    "assignment-formula-inventory-quantity"));
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  expect(within(setup).getByLabelText("Reviewed output unit"))
    .toBeInTheDocument();
  expect(within(setup).queryByTestId("assignment-formula-output-unit-derived"))
    .not.toBeInTheDocument();
  fireEvent.change(within(setup).getByTestId(
    "assignment-formula-output-unit"), { target: { value: "ea" } });

  await waitFor(() =>
    expect(screen.getByTestId("assignment-start-button")).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments")).toBe(true));

  expect((apiClient.post as jest.Mock).mock.calls.some(
    ([path]) => path === "/api/assignments/from-objective")).toBe(false);
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments")![1];
  expect(body).toEqual(expect.objectContaining({
    objective: "Review the replenishment quantity for the selected item",
    agent_id: "agent-approved",
    authorized_actions: ["retrieve", "calculate"],
    sources: [expect.objectContaining({
      dataset_name: "replenishment",
      sheet: "Stock",
      source_version: "v7",
      formula_column: "Quantity",
      formula_row: 42,
    })],
    task_context: {
      formula_scope: {
        task: "inventory_replenishment",
        category: "fasteners",
        unit: "kg",
      },
    },
    calculation: {
      reviewed_quantity: {
        source_step_id: "source-1",
        output_role: "replenishment_quantity",
        output_unit: "ea",
      },
    },
  }));
  expect(body.sources).toHaveLength(1);
  expect(body).not.toHaveProperty("outbound");
  expect(body).not.toHaveProperty("wait");
  expect(body).not.toHaveProperty("standing_authority");
  expect(body).not.toHaveProperty("transport");
  expect(body.deliverables).toEqual([{
    kind: "document",
    description: "Review the replenishment quantity for the selected item",
  }]);
});

test("employee-decides inventory formula launches from objective without an output unit", async () => {
  const source = {
    dataset_name: "replenishment",
    sheet: "Stock",
    kind: "workbook",
    file_name: "Replenishment.xlsx",
    source: "zoho_workdrive",
    external_id: "workbook-1",
    source_version: "v7",
    columns: ["Item", "Quantity", "__sheet_row"],
    numeric_columns: ["Quantity"],
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([source]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });

  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Replenish the selected inventory item" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));

  const setup = await screen.findByTestId("assignment-formula-setup");
  fireEvent.click(within(setup).getByText("Workbook formula (optional)"));
  fireEvent.change(within(setup).getByLabelText("Formula column"), {
    target: { value: "Quantity" },
  });
  fireEvent.change(within(setup).getByLabelText("Formula row"), {
    target: { value: "42" },
  });
  fireEvent.change(within(setup).getByLabelText("Formula category"), {
    target: { value: "fasteners" },
  });
  fireEvent.change(within(setup).getByLabelText("Formula measurement unit"), {
    target: { value: "kg" },
  });
  fireEvent.click(within(setup).getByTestId(
    "assignment-formula-inventory-quantity"));

  expect(within(setup).queryByLabelText("Reviewed output unit"))
    .not.toBeInTheDocument();
  expect(within(setup).queryByTestId("assignment-formula-output-unit"))
    .not.toBeInTheDocument();
  expect(within(setup).getByTestId("assignment-formula-output-unit-derived"))
    .toHaveTextContent(/approved mentor lesson supplies the output unit/i);

  const output = screen.getByLabelText("Deliverable kind");
  expect(output).toBeDisabled();
  expect(output).toHaveDisplayValue("Answer only (no document)");
  fireEvent.click(within(setup).getByTestId(
    "assignment-formula-inventory-quantity"));
  expect(output).toBeEnabled();
  expect(output).toHaveDisplayValue("Document");
  fireEvent.click(within(setup).getByTestId(
    "assignment-formula-inventory-quantity"));

  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/from-objective",
    expect.objectContaining({
      objective: "Replenish the selected inventory item",
      authorized_actions: ["retrieve", "calculate"],
      sources: [expect.objectContaining({
        dataset_name: "replenishment",
        sheet: "Stock",
        source_version: "v7",
        formula_column: "Quantity",
        formula_row: 42,
      })],
      task_context: {
        formula_scope: {
          task: "inventory_replenishment",
          category: "fasteners",
          unit: "kg",
        },
      },
      use_model: true,
    }), { timeout: 300000, retry: false }
  ));
  const calls = (apiClient.post as jest.Mock).mock.calls;
  expect(calls.some(([path]) => path === "/api/assignments")).toBe(false);
  const body = calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.sources).toHaveLength(1);
  expect(body).not.toHaveProperty("requested_output");
  expect(body).not.toHaveProperty("calculation");
  expect(JSON.stringify(body)).not.toContain("output_unit");
  expect(body).not.toHaveProperty("outbound");
  expect(body).not.toHaveProperty("wait");
  expect(body).not.toHaveProperty("standing_authority");
  expect(body).not.toHaveProperty("transport");
});

test("employee-decides inventory formula is available only for exactly one selected WorkDrive XLSX", async () => {
  const first = {
    dataset_name: "replenishment-a",
    sheet: "Stock",
    kind: "workbook",
    file_name: "ReplenishmentA.xlsx",
    source: "zoho_workdrive",
    external_id: "workbook-1",
    source_version: "v7",
    columns: ["Item", "Quantity", "__sheet_row"],
    numeric_columns: ["Quantity"],
  };
  const second = {
    ...first,
    dataset_name: "replenishment-b",
    file_name: "ReplenishmentB.xlsx",
    external_id: "workbook-2",
  };
  (listAssignmentSources as jest.Mock).mockResolvedValue([first, second]);

  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));

  expect(await screen.findByTestId("assignment-formula-setup"))
    .toBeInTheDocument();
  const checklist = await screen.findByTestId("assignment-source-checklist");
  const checkboxes = within(checklist).getAllByRole("checkbox");
  expect(checkboxes).toHaveLength(2);
  expect(checkboxes[0]).toBeChecked();
  expect(checkboxes[1]).not.toBeChecked();

  fireEvent.click(checkboxes[1]);
  expect(screen.queryByTestId("assignment-formula-setup"))
    .not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-formula-inventory-quantity-choice"))
    .not.toBeInTheDocument();

  fireEvent.click(checkboxes[1]);
  expect(await screen.findByTestId("assignment-formula-setup"))
    .toBeInTheDocument();
});

test("result shows reviewed inventory quantity audit beside the freight receipt", async () => {
  const reviewed = JSON.parse(JSON.stringify(detail));
  const step = reviewed.assignment.steps[0];
  step.status = "applied";
  step.result_value = "12";
  step.result_unit = "ea";
  step.reviewed_freight = {
    amount: "99.00",
    currency: "USD",
    lesson_id: "mentor-lesson-1",
    lesson_revision: "1",
    source_step_id: "source-1",
    resource_id: "workbook-1",
    workbook_revision: "revision-7",
  };
  step.reviewed_quantity = {
    quantity: "12",
    unit: "ea",
    lesson_id: "mentor-lesson-2",
    lesson_revision: 3,
    source_step_id: "source-1",
    resource_id: "workbook-1",
    workbook_revision: "revision-7",
  };
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const result = await screen.findByTestId("assignment-result-doc");
  const freight = within(result).getByTestId(
    "assignment-freight-guidance-doc");
  const quantity = within(result).getByTestId(
    "assignment-quantity-guidance-doc");
  expect(freight).toHaveTextContent("99.00 USD");
  expect(quantity).toHaveTextContent("Reviewed quantity");
  expect(quantity).toHaveTextContent("12 ea");
  fireEvent.click(within(quantity).getByText(/Reviewed quantity/i));
  expect(quantity).toHaveTextContent("mentor-lesson-2");
  expect(quantity).toHaveTextContent("revision 3");
  expect(quantity).toHaveTextContent("revision-7");
  expect(quantity).toHaveTextContent("source-1");
  expect(quantity).toHaveTextContent("no external effect");
  expect(quantity.textContent).not.toMatch(
    /purchase|place an order|order now/i);
});

test("employee catalog quote guided freight and before-tax checkbox build teaching terms and reset after launch", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "guided-prices",
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: "guided-1",
    source_version: "v1",
    columns: ["Item", "Price"],
    numeric_columns: ["Price"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey("guided-prices", "Prices", "onedrive", "guided-1"),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote with guided freight and before-tax confirmation" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));

  const freight = screen.getByTestId("assignment-catalog-quote-freight");
  const beforeTax = screen.getByTestId(
    "assignment-catalog-quote-before-tax");
  expect(freight).toHaveValue("");
  expect(beforeTax).not.toBeChecked();
  fireEvent.change(freight, { target: { value: "20.50" } });
  fireEvent.click(beforeTax);

  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const calls = (apiClient.post as jest.Mock).mock.calls;
  const body = calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.teaching_terms).toEqual({
    currency: "USD",
    freight: "20.50",
    tax_basis: "none",
  });
  expect(body.confirmed_price_currency).toBe("USD");
  expect(body.quote_lines).toEqual([{
    item_id: "WIDGET-1",
    quantity: "2",
    unit: "each",
    price_basis: "selling",
    pack_size: "1",
    currency: "USD",
  }]);
  expect(body.quote_lines[0]).not.toHaveProperty("unit_price");

  const employeeDecides = screen.getByTestId(
    "assignment-employee-decides-checkbox");
  await waitFor(() => expect(employeeDecides).not.toBeChecked());
  fireEvent.click(employeeDecides);

  const catalogToggle = await screen.findByTestId(
    "assignment-employee-catalog-quote");
  await waitFor(() => expect(catalogToggle).not.toBeChecked());
  fireEvent.click(catalogToggle);
  await waitFor(() => expect(
    screen.getByTestId("assignment-catalog-quote-freight")).toHaveValue(""));
  expect(screen.getByTestId("assignment-catalog-quote-before-tax"))
    .not.toBeChecked();
  expect(screen.getByTestId("assignment-catalog-quote-item-column"))
    .toHaveValue("");
});

test("reviewed service rate sends its service line ID as qualification with zero freight and before-tax, without a source or unit price", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(listAssignmentSources).toHaveBeenCalled());
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote one reviewed service rate" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(
    await screen.findByTestId("assignment-reviewed-service-rate"));

  expect(screen.queryByTestId("assignment-qualification-input"))
    .not.toBeInTheDocument();
  fireEvent.change(screen.getByTestId("assignment-reviewed-service-customer"), {
    target: { value: " Customer A " },
  });
  fireEvent.change(screen.getByTestId("assignment-email-audience-input"), {
    target: { value: "customer" },
  });
  expect(screen.getByTestId("assignment-task-scope-input"))
    .toBeInTheDocument();

  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "SERVICE-42" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "3" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "hour" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "rate" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-freight"), {
    target: { value: "0" },
  });
  fireEvent.click(screen.getByTestId("assignment-catalog-quote-before-tax"));

  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];

  expect(body.use_reviewed_service_price).toBe(true);
  expect(body).not.toHaveProperty("sources");
  expect(body).not.toHaveProperty("source_scope");
  expect(body).not.toHaveProperty("authorized_actions");
  expect(body.task_context).toEqual({ qualification: "SERVICE-42", customer: "Customer A", audience: "customer" });
  expect(body.quote_lines).toEqual([{
    item_id: "SERVICE-42",
    quantity: "3",
    unit: "hour",
    pack_size: "1",
    price_basis: "rate",
    currency: "USD",
  }]);
  expect(body.quote_lines[0]).not.toHaveProperty("unit_price");
  expect(body).not.toHaveProperty("unit_price");
  expect(body.teaching_terms).toEqual({
    currency: "USD",
    freight: "0",
    tax_basis: "none",
  });
});

test("employee catalog quote freight validation accepts zero and omits tax basis when unchecked", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "validated-prices",
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: "validated-1",
    source_version: "v1",
    columns: ["Item", "Price"],
    numeric_columns: ["Price"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        "validated-prices", "Prices", "onedrive", "validated-1",
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote with a validated freight amount" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));

  const start = screen.getByTestId("assignment-start-button");
  const freight = screen.getByTestId("assignment-catalog-quote-freight");
  await waitFor(() => expect(start).toBeEnabled());
  for (const invalid of ["-1", "1.234", "abc", "1.", ".5", "1e2"]) {
    fireEvent.change(freight, { target: { value: invalid } });
    expect(start).toBeDisabled();
    expect(screen.getByTestId("assignment-catalog-quote-freight-error"))
      .toHaveTextContent("nonnegative amount");
  }

  fireEvent.change(freight, { target: { value: "0" } });
  expect(screen.queryByTestId("assignment-catalog-quote-freight-error"))
    .not.toBeInTheDocument();
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const calls = (apiClient.post as jest.Mock).mock.calls;
  const body = calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.teaching_terms).toEqual({
    currency: "USD",
    freight: "0",
  });
  expect(body.teaching_terms).not.toHaveProperty("tax_basis");
});

test("employee catalog quote blank guided terms omit freight and tax assumptions", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "blank-prices",
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: "blank-1",
    source_version: "v1",
    columns: ["Item", "Price"],
    numeric_columns: ["Price"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey("blank-prices", "Prices", "onedrive", "blank-1"),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote leaving freight and tax terms blank" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));

  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  expect(screen.getByTestId("assignment-catalog-quote-freight"))
    .toHaveValue("");
  expect(screen.getByTestId("assignment-catalog-quote-before-tax"))
    .not.toBeChecked();
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const calls = (apiClient.post as jest.Mock).mock.calls;
  const body = calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.teaching_terms).toBeUndefined();
});

test("employee catalog quote freight currency authorization is optional, unchecked, and sends currency alone", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "freight-auth-prices",
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: "freight-auth-1",
    source_version: "v1",
    columns: ["Item", "Price", "Currency", "Freight"],
    numeric_columns: ["Price"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        "freight-auth-prices", "Prices", "onedrive", "freight-auth-1",
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: {
      value: "Quote authorizing this currency for freight calculations",
    },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });

  const authorization = screen.getByTestId(
    "assignment-catalog-quote-freight-currency");
  const start = screen.getByTestId("assignment-start-button");
  expect(authorization).not.toBeChecked();
  expect(authorization.closest("label")?.textContent)
    .toContain("freight calculations in this quote only");
  expect(screen.queryByTestId(
    "assignment-catalog-quote-confirmed-currency"))
    .not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-catalog-quote-freight"))
    .toHaveValue("");
  expect(screen.getByTestId("assignment-catalog-quote-before-tax"))
    .not.toBeChecked();
  await waitFor(() => expect(start).toBeEnabled());

  fireEvent.click(authorization);
  expect(authorization).toBeChecked();
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.teaching_terms).toEqual({ currency: "USD" });
  expect(body.teaching_terms).not.toHaveProperty("freight");
  expect(body.teaching_terms).not.toHaveProperty("tax_basis");
  expect(body).not.toHaveProperty("confirmed_price_currency");
  expect(body.quote_lines).toEqual([{
    item_id: "WIDGET-1",
    quantity: "2",
    unit: "each",
    price_basis: "selling",
    pack_size: "1",
    currency: "USD",
  }]);
  expect(body.quote_lines[0])
    .not.toHaveProperty("freight_currency_authorized");

  const employeeDecides = screen.getByTestId(
    "assignment-employee-decides-checkbox");
  await waitFor(() => expect(employeeDecides).not.toBeChecked());
  fireEvent.click(employeeDecides);
  const catalogToggle = await screen.findByTestId(
    "assignment-employee-catalog-quote");
  await waitFor(() => expect(catalogToggle).not.toBeChecked());
  fireEvent.click(catalogToggle);
  await waitFor(() => expect(screen.getByTestId(
    "assignment-catalog-quote-freight-currency")).not.toBeChecked());
  expect(screen.getByTestId("assignment-catalog-quote-item-column"))
    .toHaveValue("");
});

test("employee catalog quote freight currency authorization stays independent from price-list confirmation", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "no-currency-freight-auth",
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: "no-currency-freight-auth-1",
    source_version: "v1",
    columns: ["Item", "Price"],
    numeric_columns: ["Price"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        "no-currency-freight-auth",
        "Prices",
        "onedrive",
        "no-currency-freight-auth-1",
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote with separate price-list and freight currency checks" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });

  const authorization = screen.getByTestId(
    "assignment-catalog-quote-freight-currency");
  const priceConfirmation = screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency");
  const start = screen.getByTestId("assignment-start-button");
  expect(authorization).not.toBeChecked();
  expect(priceConfirmation).not.toBeChecked();
  expect(start).toBeDisabled();

  fireEvent.click(authorization);
  expect(authorization).toBeChecked();
  expect(priceConfirmation).not.toBeChecked();
  expect(start).toBeDisabled();

  fireEvent.click(priceConfirmation);
  expect(priceConfirmation).toBeChecked();
  expect(authorization).toBeChecked();
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.teaching_terms).toEqual({ currency: "USD" });
  expect(body.teaching_terms).not.toHaveProperty("freight");
  expect(body.teaching_terms).not.toHaveProperty("tax_basis");
  expect(body.confirmed_price_currency).toBe("USD");
});

test("employee catalog quote freight currency authorization resets and conflicts with Advanced terms", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "auth-reset-a",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "auth-reset-a-1",
      source_version: "v1",
      columns: ["Item", "Price", "Currency"],
      numeric_columns: ["Price"],
    },
    {
      dataset_name: "auth-reset-b",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "auth-reset-b-1",
      source_version: "v1",
      columns: ["Item", "Price", "Currency"],
      numeric_columns: ["Price"],
    },
  ]);
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey("auth-reset-a", "Prices", "onedrive", "auth-reset-a-1"),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote resetting freight currency authorization" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  const authorization = () => screen.getByTestId(
    "assignment-catalog-quote-freight-currency");
  const start = screen.getByTestId("assignment-start-button");

  fireEvent.click(authorization());
  expect(authorization()).toBeChecked();
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "eur" },
  });
  await waitFor(() => expect(authorization()).not.toBeChecked());

  fireEvent.click(authorization());
  expect(authorization()).toBeChecked();
  const firstSource = screen.getByTestId(
    "assignment-source-checkbox-auth-reset-a");
  const secondSource = screen.getByTestId(
    "assignment-source-checkbox-auth-reset-b");
  fireEvent.click(secondSource);
  await waitFor(() => expect(authorization()).not.toBeChecked());
  fireEvent.click(firstSource);
  await waitFor(() => expect(
    screen.getByTestId("assignment-catalog-quote-item-column")).toHaveValue(""));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });

  fireEvent.click(authorization());
  expect(authorization()).toBeChecked();
  const catalogToggle = screen.getByTestId(
    "assignment-employee-catalog-quote");
  fireEvent.click(catalogToggle);
  await waitFor(() => expect(catalogToggle).not.toBeChecked());
  fireEvent.click(catalogToggle);
  await waitFor(() => expect(authorization()).not.toBeChecked());

  fireEvent.click(authorization());
  expect(authorization()).toBeChecked();
  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });
  await waitFor(() => expect(authorization()).not.toBeChecked());

  fireEvent.click(authorization());
  expect(authorization()).toBeChecked();
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-2" },
  });
  await waitFor(() => expect(authorization()).not.toBeChecked());

  fireEvent.click(authorization());
  expect(authorization()).toBeChecked();
  const employeeDecides = screen.getByTestId(
    "assignment-employee-decides-checkbox");
  fireEvent.click(employeeDecides);
  await waitFor(() => expect(employeeDecides).not.toBeChecked());
  fireEvent.click(employeeDecides);
  await waitFor(() => expect(employeeDecides).toBeChecked());
  const catalogToggleAfterEmployee = await screen.findByTestId(
    "assignment-employee-catalog-quote");
  await waitFor(() => expect(catalogToggleAfterEmployee).not.toBeChecked());
  fireEvent.click(catalogToggleAfterEmployee);
  await waitFor(() => expect(authorization()).not.toBeChecked());

  fireEvent.click(authorization());
  expect(authorization()).toBeChecked();
  fireEvent.change(screen.getByTestId("assignment-teaching-terms-input"), {
    target: { value: '{"currency":"EUR","custom":["keep"]}' },
  });
  expect(screen.getByTestId("assignment-guided-terms-mix-error"))
    .toHaveTextContent("cannot be combined");
  expect(start).toBeDisabled();
  fireEvent.click(start);
  expect(apiClient.post).not.toHaveBeenCalled();

  fireEvent.click(authorization());
  expect(authorization()).not.toBeChecked();
  expect(screen.queryByTestId("assignment-guided-terms-mix-error"))
    .not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-catalog-quote-item-column"))
    .toHaveValue("Item");
  await waitFor(() => expect(start).toBeEnabled());
});

test("employee catalog quote blocks mixing guided terms with Advanced JSON and preserves arbitrary JSON", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "json-prices",
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: "json-1",
    source_version: "v1",
    columns: ["Item", "Price"],
    numeric_columns: ["Price"],
  }]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey("json-prices", "Prices", "onedrive", "json-1"),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote using custom Advanced teaching terms JSON" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));

  const advancedSummary = screen.getByText("Advanced terms (optional)");
  expect(advancedSummary.closest("details")).not.toBeNull();
  fireEvent.click(advancedSummary);
  const jsonInput = screen.getByTestId("assignment-teaching-terms-input");
  fireEvent.change(jsonInput, {
    target: { value: '{"currency":"EUR","custom":["keep"]}' },
  });

  const start = screen.getByTestId("assignment-start-button");
  const freight = screen.getByTestId("assignment-catalog-quote-freight");
  const beforeTax = screen.getByTestId(
    "assignment-catalog-quote-before-tax");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.change(freight, { target: { value: "5" } });
  expect(screen.getByTestId("assignment-guided-terms-mix-error"))
    .toHaveTextContent("cannot be combined");
  expect(start).toBeDisabled();
  fireEvent.click(start);
  expect(apiClient.post).not.toHaveBeenCalled();

  fireEvent.change(freight, { target: { value: "" } });
  fireEvent.click(beforeTax);
  expect(screen.getByTestId("assignment-guided-terms-mix-error"))
    .toHaveTextContent("cannot be combined");
  expect(start).toBeDisabled();
  fireEvent.click(start);
  expect(apiClient.post).not.toHaveBeenCalled();

  fireEvent.click(beforeTax);
  expect(screen.queryByTestId("assignment-guided-terms-mix-error"))
    .not.toBeInTheDocument();
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const calls = (apiClient.post as jest.Mock).mock.calls;
  const body = calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.teaching_terms).toEqual({
    currency: "EUR",
    custom: ["keep"],
  });
  expect(body.confirmed_price_currency).toBe("USD");
});

test("employee catalog quote clears guided freight and before-tax fields on source, currency, catalog mode, and employee mode changes", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "reset-a",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "reset-a",
      source_version: "v1",
      columns: ["Item", "Price"],
      numeric_columns: ["Price"],
    },
    {
      dataset_name: "reset-b",
      sheet: "Prices",
      kind: "workbook",
      source: "onedrive",
      external_id: "reset-b",
      source_version: "v1",
      columns: ["Item", "Price"],
      numeric_columns: ["Price"],
    },
  ]);
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey("reset-a", "Prices", "onedrive", "reset-a"),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Quote that must clear guided terms on input changes" },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  const itemColumn = () => screen.getByTestId(
    "assignment-catalog-quote-item-column") as HTMLSelectElement;
  fireEvent.change(itemColumn(), { target: { value: "Item" } });

  fireEvent.change(screen.getByTestId("assignment-catalog-quote-freight"), {
    target: { value: "12.50" },
  });
  fireEvent.click(screen.getByTestId("assignment-catalog-quote-before-tax"));
  expect(screen.getByTestId("assignment-catalog-quote-before-tax"))
    .toBeChecked();
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "eur" },
  });
  await waitFor(() => expect(
    screen.getByTestId("assignment-catalog-quote-freight")).toHaveValue(""));
  expect(screen.getByTestId("assignment-catalog-quote-before-tax"))
    .not.toBeChecked();
  expect(itemColumn()).toHaveValue("Item");

  fireEvent.change(screen.getByTestId("assignment-catalog-quote-freight"), {
    target: { value: "7" },
  });
  fireEvent.click(screen.getByTestId("assignment-catalog-quote-before-tax"));
  fireEvent.click(screen.getByTestId("assignment-source-checkbox-reset-b"));
  await waitFor(() => expect(
    screen.getByTestId("assignment-catalog-quote-freight")).toHaveValue(""));
  expect(screen.getByTestId("assignment-catalog-quote-before-tax"))
    .not.toBeChecked();
  expect(itemColumn()).toHaveValue("");

  fireEvent.change(screen.getByTestId("assignment-catalog-quote-freight"), {
    target: { value: "7" },
  });
  fireEvent.click(screen.getByTestId("assignment-catalog-quote-before-tax"));
  const catalogToggle = screen.getByTestId(
    "assignment-employee-catalog-quote");
  fireEvent.click(catalogToggle);
  await waitFor(() => expect(catalogToggle).not.toBeChecked());
  fireEvent.click(catalogToggle);
  await waitFor(() => expect(
    screen.getByTestId("assignment-catalog-quote-freight")).toHaveValue(""));
  expect(screen.getByTestId("assignment-catalog-quote-before-tax"))
    .not.toBeChecked();

  fireEvent.change(screen.getByTestId("assignment-catalog-quote-freight"), {
    target: { value: "9" },
  });
  fireEvent.click(screen.getByTestId("assignment-catalog-quote-before-tax"));
  const employeeToggle = screen.getByTestId(
    "assignment-employee-decides-checkbox");
  fireEvent.click(employeeToggle);
  fireEvent.click(employeeToggle);
  const catalogToggleAfterEmployee = screen.getByTestId(
    "assignment-employee-catalog-quote") as HTMLInputElement;
  if (!catalogToggleAfterEmployee.checked) {
    fireEvent.click(catalogToggleAfterEmployee);
  }
  await waitFor(() => expect(
    screen.getByTestId("assignment-catalog-quote-freight")).toHaveValue(""));
  expect(screen.getByTestId("assignment-catalog-quote-before-tax"))
    .not.toBeChecked();
});

function guidedTaxSource(
  datasetName: string,
  externalId: string,
) {
  return {
    dataset_name: datasetName,
    sheet: "Prices",
    kind: "workbook",
    source: "onedrive",
    external_id: externalId,
    source_version: "v1",
    columns: ["Item", "Price"],
    numeric_columns: ["Price"],
  };
}

async function openReadyCatalogQuote(
  objective: string,
  sources: any[] = [guidedTaxSource("guided-tax-prices", "guided-tax-1")],
) {
  (listAssignmentSources as jest.Mock).mockResolvedValue(sources);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  const firstSource = sources[0];
  await waitFor(() =>
    expect(screen.getByTestId("assignment-source-select")).toHaveValue(
      sourceOptionKey(
        firstSource.dataset_name,
        firstSource.sheet,
        firstSource.source,
        firstSource.external_id,
      ),
    ));
  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: objective },
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  fireEvent.click(screen.getByTestId("assignment-employee-catalog-quote"));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-1" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-quantity-0"), {
    target: { value: "2" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-unit-0"), {
    target: { value: "each" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-price-basis-0"), {
    target: { value: "selling" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "usd" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  return start;
}

test("employee catalog quote guided tax rate sends exact decimal tax_rate without amount or jurisdiction", async () => {
  const start = await openReadyCatalogQuote("Quote with a mentor-approved tax rate");
  const mode = screen.getByTestId("assignment-catalog-quote-tax-mode");
  expect(mode).toHaveValue("");
  expect(within(mode).getAllByRole("option").map((option) => option.textContent))
    .toEqual([
      "No guided tax terms — confirm during review",
      "Mentor-approved tax rate (%)",
      "Confirmed total tax amount",
    ]);
  expect(screen.getByTestId("assignment-catalog-quote-tax-help"))
    .toHaveTextContent("never infers a tax jurisdiction");
  expect(screen.getByTestId("assignment-catalog-quote-tax-help"))
    .toHaveTextContent("applies to items and labour but excludes freight");
  expect(screen.getByTestId("assignment-catalog-quote-tax-help"))
    .toHaveTextContent("can include tax on freight");
  expect(screen.queryByTestId("assignment-catalog-quote-tax-rate"))
    .not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-catalog-quote-tax-error"))
    .not.toBeInTheDocument();

  fireEvent.change(mode, { target: { value: "rate" } });
  const rate = screen.getByTestId("assignment-catalog-quote-tax-rate");
  expect(screen.getByLabelText("Mentor-approved tax rate (%)"))
    .toBe(rate);
  expect(rate).toHaveClass(
    "dark:border-slate-600",
    "dark:bg-slate-950",
    "dark:text-slate-100",
  );
  expect(start).toBeDisabled();
  expect(screen.getByTestId("assignment-catalog-quote-tax-error"))
    .toHaveTextContent("greater than 0 and at most 100");
  expect(screen.getByTestId("assignment-catalog-quote-tax-error"))
    .toHaveAttribute("role", "alert");
  expect(rate).toHaveAttribute("aria-invalid", "true");

  fireEvent.change(rate, { target: { value: "13" } });
  expect(screen.queryByTestId("assignment-catalog-quote-tax-error"))
    .not.toBeInTheDocument();
  expect(rate).toHaveAttribute("aria-invalid", "false");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.teaching_terms).toEqual({
    currency: "USD",
    tax_basis: "rate",
    tax_rate: "0.13",
  });
  expect(body.teaching_terms).not.toHaveProperty("tax_amount");
  expect(body.teaching_terms).not.toHaveProperty("jurisdiction");
  expect(body.teaching_terms).not.toHaveProperty("freight");
});

test("employee catalog quote guided tax rate keeps 8.875 percent exact", async () => {
  const start = await openReadyCatalogQuote(
    "Quote with a fractional mentor-approved tax rate",
  );
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-tax-mode"), {
    target: { value: "rate" },
  });
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-tax-rate"), {
    target: { value: "8.875" },
  });
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.teaching_terms).toEqual({
    currency: "USD",
    tax_basis: "rate",
    tax_rate: "0.08875",
  });
});

test("employee catalog quote guided tax amount sends confirmed total alongside freight", async () => {
  const start = await openReadyCatalogQuote(
    "Quote with confirmed total tax that includes freight tax",
  );
  const freight = screen.getByTestId("assignment-catalog-quote-freight");
  fireEvent.change(freight, { target: { value: "20.00" } });
  const mode = screen.getByTestId("assignment-catalog-quote-tax-mode");
  fireEvent.change(mode, { target: { value: "amount" } });
  const amount = screen.getByTestId("assignment-catalog-quote-tax-amount");
  expect(screen.getByLabelText("Confirmed total tax amount")).toBe(amount);
  expect(amount).toHaveClass(
    "dark:border-slate-600",
    "dark:bg-slate-950",
    "dark:text-slate-100",
  );
  expect(start).toBeDisabled();
  expect(screen.getByTestId("assignment-catalog-quote-tax-error"))
    .toHaveTextContent("confirmed total tax amount");
  fireEvent.change(amount, { target: { value: "130.00" } });
  expect(screen.queryByTestId("assignment-catalog-quote-tax-error"))
    .not.toBeInTheDocument();
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.teaching_terms).toEqual({
    currency: "USD",
    freight: "20.00",
    tax_basis: "amount",
    tax_amount: "130.00",
  });
  expect(body.teaching_terms).not.toHaveProperty("tax_rate");
  expect(body.teaching_terms).not.toHaveProperty("tax_basis", "none");
});

test("employee catalog quote guided tax validation blocks malformed values and incomplete selections", async () => {
  const start = await openReadyCatalogQuote("Quote with invalid guided tax");
  const mode = screen.getByTestId("assignment-catalog-quote-tax-mode");
  expect(screen.queryByTestId("assignment-catalog-quote-tax-rate"))
    .not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-catalog-quote-tax-amount"))
    .not.toBeInTheDocument();
  expect(mode).toHaveAccessibleName("Guided tax selection");

  fireEvent.change(mode, { target: { value: "rate" } });
  const rate = screen.getByTestId("assignment-catalog-quote-tax-rate");
  for (const invalid of [
    "", "0", "0.000", "-1", "+13", "101", "100.01", "1e2", "13%",
    ".5", "1.", "abc", "1,5",
  ]) {
    fireEvent.change(rate, { target: { value: invalid } });
    expect(start).toBeDisabled();
    expect(screen.getByTestId("assignment-catalog-quote-tax-error"))
      .toHaveTextContent("greater than 0 and at most 100");
  }
  fireEvent.change(rate, { target: { value: "100" } });
  expect(screen.queryByTestId("assignment-catalog-quote-tax-error"))
    .not.toBeInTheDocument();
  expect(start).toBeEnabled();

  fireEvent.change(mode, { target: { value: "amount" } });
  expect(screen.queryByTestId("assignment-catalog-quote-tax-rate"))
    .not.toBeInTheDocument();
  const amount = screen.getByTestId("assignment-catalog-quote-tax-amount");
  expect(amount).toHaveValue("");
  expect(start).toBeDisabled();
  expect(screen.getByTestId("assignment-catalog-quote-tax-error"))
    .toHaveTextContent("confirmed total tax amount");
  for (const invalid of [
    "-1", "1.234", "abc", "1.", ".5", "1e2", "1,000", " ",
  ]) {
    fireEvent.change(amount, { target: { value: invalid } });
    expect(start).toBeDisabled();
    expect(screen.getByTestId("assignment-catalog-quote-tax-error"))
      .toHaveTextContent("nonnegative amount");
  }
  fireEvent.change(amount, { target: { value: "0" } });
  expect(screen.queryByTestId("assignment-catalog-quote-tax-error"))
    .not.toBeInTheDocument();
  expect(start).toBeEnabled();

  fireEvent.change(mode, { target: { value: "" } });
  expect(screen.queryByTestId("assignment-catalog-quote-tax-amount"))
    .not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-catalog-quote-tax-error"))
    .not.toBeInTheDocument();
  expect(start).toBeEnabled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("employee catalog quote guided tax is mutually exclusive with Quote before tax and raw JSON", async () => {
  const start = await openReadyCatalogQuote(
    "Quote with mutually exclusive guided tax terms",
  );
  const mode = screen.getByTestId("assignment-catalog-quote-tax-mode");
  const beforeTax = screen.getByTestId(
    "assignment-catalog-quote-before-tax");
  fireEvent.change(mode, { target: { value: "rate" } });
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-tax-rate"), {
    target: { value: "13" },
  });

  fireEvent.click(beforeTax);
  expect(beforeTax).toBeChecked();
  expect(mode).toHaveValue("");
  expect(screen.queryByTestId("assignment-catalog-quote-tax-rate"))
    .not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-catalog-quote-tax-error"))
    .not.toBeInTheDocument();

  fireEvent.change(mode, { target: { value: "amount" } });
  expect(beforeTax).not.toBeChecked();
  expect(screen.getByTestId("assignment-catalog-quote-tax-amount"))
    .toHaveValue("");
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-tax-amount"), {
    target: { value: "10.00" },
  });
  fireEvent.click(beforeTax);
  expect(beforeTax).toBeChecked();
  expect(mode).toHaveValue("");
  expect(screen.queryByTestId("assignment-catalog-quote-tax-amount"))
    .not.toBeInTheDocument();

  fireEvent.change(mode, { target: { value: "rate" } });
  expect(beforeTax).not.toBeChecked();
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-tax-rate"), {
    target: { value: "8.875" },
  });
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(screen.getByText("Advanced terms (optional)"));
  fireEvent.change(screen.getByTestId("assignment-teaching-terms-input"), {
    target: { value: '{"currency":"EUR","tax_basis":"none"}' },
  });
  expect(screen.getByTestId("assignment-guided-terms-mix-error"))
    .toHaveTextContent("cannot be combined");
  expect(start).toBeDisabled();
  fireEvent.click(start);
  expect(apiClient.post).not.toHaveBeenCalled();

  fireEvent.change(screen.getByTestId("assignment-teaching-terms-input"), {
    target: { value: "" },
  });
  expect(screen.queryByTestId("assignment-guided-terms-mix-error"))
    .not.toBeInTheDocument();
  await waitFor(() => expect(start).toBeEnabled());
});

test("employee catalog quote guided fixed tax amount clears after item or freight changes", async () => {
  const start = await openReadyCatalogQuote(
    "Quote that must clear a stale fixed tax amount",
  );
  const mode = screen.getByTestId("assignment-catalog-quote-tax-mode");
  const freight = screen.getByTestId("assignment-catalog-quote-freight");
  fireEvent.change(freight, { target: { value: "5.00" } });
  fireEvent.change(mode, { target: { value: "amount" } });
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-tax-amount"), {
    target: { value: "130.00" },
  });
  await waitFor(() => expect(start).toBeEnabled());

  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-2" },
  });
  await waitFor(() => expect(
    screen.getByTestId("assignment-catalog-quote-tax-amount")).toHaveValue(""));
  expect(mode).toHaveValue("amount");
  expect(screen.getByTestId("assignment-catalog-quote-tax-error"))
    .toHaveTextContent("confirmed total tax amount");
  expect(start).toBeDisabled();

  fireEvent.change(screen.getByTestId("assignment-catalog-quote-tax-amount"), {
    target: { value: "130.00" },
  });
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.change(freight, { target: { value: "6.00" } });
  await waitFor(() => expect(
    screen.getByTestId("assignment-catalog-quote-tax-amount")).toHaveValue(""));
  expect(mode).toHaveValue("amount");
  expect(screen.getByTestId("assignment-catalog-quote-tax-error"))
    .toHaveTextContent("confirmed total tax amount");
  expect(start).toBeDisabled();

  fireEvent.change(mode, { target: { value: "rate" } });
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-tax-rate"), {
    target: { value: "13" },
  });
  fireEvent.change(screen.getByTestId("assignment-quote-item-id-0"), {
    target: { value: "WIDGET-3" },
  });
  expect(mode).toHaveValue("rate");
  expect(screen.getByTestId("assignment-catalog-quote-tax-rate"))
    .toHaveValue("13");
  fireEvent.change(freight, { target: { value: "7.00" } });
  expect(mode).toHaveValue("rate");
  expect(screen.getByTestId("assignment-catalog-quote-tax-rate"))
    .toHaveValue("13");
  expect(start).toBeEnabled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("employee catalog quote guided tax resets on source scope, currency, and successful launch", async () => {
  const start = await openReadyCatalogQuote(
    "Quote that must reset guided tax on scope changes",
    [
      guidedTaxSource("tax-reset-a", "tax-reset-a-1"),
      guidedTaxSource("tax-reset-b", "tax-reset-b-1"),
    ],
  );
  const mode = screen.getByTestId("assignment-catalog-quote-tax-mode");
  const selectRate = (value: string) => {
    fireEvent.change(mode, { target: { value: "rate" } });
    fireEvent.change(screen.getByTestId("assignment-catalog-quote-tax-rate"), {
      target: { value },
    });
  };
  selectRate("13");
  fireEvent.change(screen.getByTestId("assignment-quote-currency"), {
    target: { value: "eur" },
  });
  await waitFor(() => expect(mode).toHaveValue(""));
  expect(screen.queryByTestId("assignment-catalog-quote-tax-rate"))
    .not.toBeInTheDocument();

  selectRate("8.875");
  fireEvent.click(screen.getByTestId("assignment-source-checkbox-tax-reset-b"));
  await waitFor(() => expect(mode).toHaveValue(""));
  expect(screen.queryByTestId("assignment-catalog-quote-tax-rate"))
    .not.toBeInTheDocument();
  fireEvent.click(screen.getByTestId("assignment-source-checkbox-tax-reset-a"));
  await waitFor(() =>
    expect(screen.queryByTestId("assignment-catalog-quote-source-error"))
      .not.toBeInTheDocument());
  await waitFor(() => expect(
    screen.getByTestId("assignment-catalog-quote-item-column")).toHaveValue(""));
  fireEvent.change(screen.getByTestId("assignment-catalog-quote-item-column"), {
    target: { value: "Item" },
  });
  fireEvent.click(screen.getByTestId(
    "assignment-catalog-quote-confirmed-currency"));

  selectRate("13");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(
    (apiClient.post as jest.Mock).mock.calls.some(
      ([path]) => path === "/api/assignments/from-objective")).toBe(true));
  const body = (apiClient.post as jest.Mock).mock.calls.find(
    ([path]) => path === "/api/assignments/from-objective")![1];
  expect(body.quote_item_column).toBe("Item");
  expect(body.teaching_terms).toEqual({
    currency: "EUR",
    tax_basis: "rate",
    tax_rate: "0.13",
  });

  const employeeDecides = screen.getByTestId(
    "assignment-employee-decides-checkbox");
  await waitFor(() => expect(employeeDecides).not.toBeChecked());
  fireEvent.click(employeeDecides);
  const catalogToggle = await screen.findByTestId(
    "assignment-employee-catalog-quote");
  await waitFor(() => expect(catalogToggle).not.toBeChecked());
  fireEvent.click(catalogToggle);
  await waitFor(() => expect(
    screen.getByTestId("assignment-catalog-quote-tax-mode")).toHaveValue(""));
  expect(screen.queryByTestId("assignment-catalog-quote-tax-rate"))
    .not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-catalog-quote-tax-amount"))
    .not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-catalog-quote-freight")).toHaveValue("");
  expect(screen.getByTestId("assignment-catalog-quote-before-tax"))
    .not.toBeChecked();
  expect(screen.getByTestId("assignment-catalog-quote-item-column"))
    .toHaveValue("");
});

test("assignment summary selection and start surfaces keep dark theme contrast", async () => {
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
        progress: {
          completed_steps: 1,
          required_steps: 2,
          waiting_steps: 1,
        },
      },
    },
    {
      run_id: "run-2",
      status: "completed",
      assignment: {
        assignment_id: "asg-2",
        objective: "Completed audit",
        state: "completed",
        plan_revision: 1,
        current_action: null,
      },
    },
  ]);

  render(<AssignmentPanel />);

  const selected = await screen.findByTestId("assignment-summary-run-1");
  const other = screen.getByTestId("assignment-summary-run-2");
  await waitFor(() => expect(selected).toHaveClass("bg-indigo-50"));
  expect(selected).toHaveClass(
    "border-indigo-400",
    "bg-indigo-50",
    "text-slate-900",
    "dark:border-indigo-500",
    "dark:bg-indigo-950/60",
    "dark:text-indigo-50",
  );
  expect(other).toHaveClass(
    "text-slate-900",
    "dark:border-slate-700",
    "dark:bg-slate-900/60",
    "dark:text-slate-100",
  );
  expect(within(selected).getByText("waiting")).toHaveClass(
    "bg-amber-100",
    "text-amber-800",
    "dark:bg-amber-950/60",
    "dark:text-amber-200",
  );
  expect(within(other).getByText("completed")).toHaveClass(
    "bg-emerald-100",
    "text-emerald-800",
    "dark:bg-emerald-950/60",
    "dark:text-emerald-200",
  );
  expect(within(selected).getByText("Current: Send response")).toHaveClass(
    "text-slate-600",
    "dark:text-slate-300",
  );
  expect(within(selected).getByTestId("assignment-list-progress")).toHaveClass(
    "text-slate-600",
    "dark:text-slate-300",
  );

  const start = screen.getByTestId("assignment-start");
  expect(start).toHaveClass(
    "bg-slate-50",
    "text-slate-900",
    "dark:border-slate-700",
    "dark:bg-slate-900/60",
    "dark:text-slate-100",
  );
  expect(screen.getByTestId("assignment-panel")).toHaveClass(
    "text-foreground",
    "dark:[color-scheme:dark]",
  );
  for (const testId of [
    "assignment-objective-input",
    "assignment-agent-select",
    "assignment-source-select",
    "assignment-deliverable-kind",
    "assignment-teaching-terms-input",
  ]) {
    expect(screen.getByTestId(testId)).toHaveClass(
      "dark:border-slate-600",
      "dark:bg-slate-950",
      "dark:text-slate-100",
    );
  }
});

test("document reply start panels and controls keep dark theme contrast", async () => {
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");

  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "document_reply" },
  });

  expect(screen.getByTestId("assignment-document-reply-note")).toHaveClass(
    "border-indigo-200",
    "bg-indigo-50",
    "text-indigo-800",
    "dark:border-indigo-800",
    "dark:bg-indigo-950/40",
    "dark:text-indigo-100",
  );
  expect(screen.getByTestId("assignment-quote-line-0")).toHaveClass(
    "bg-white",
    "text-slate-900",
    "dark:border-indigo-800",
    "dark:bg-slate-900",
    "dark:text-slate-100",
  );
  expect(screen.getByTestId("assignment-quote-item-id-0")).toHaveClass(
    "dark:border-slate-600",
    "dark:bg-slate-950",
    "dark:text-slate-100",
  );
  expect(screen.getByTestId("assignment-quote-currency")).toHaveClass(
    "dark:border-slate-600",
    "dark:bg-slate-950",
    "dark:text-slate-100",
  );

  fireEvent.click(screen.getByTestId("assignment-quote-price-lookup-enabled"));
  expect(screen.getByTestId("assignment-quote-price-lookup")).toHaveClass(
    "bg-white",
    "text-slate-900",
    "dark:border-indigo-800",
    "dark:bg-slate-900",
    "dark:text-slate-100",
  );
  expect(
    screen.getByTestId("assignment-quote-price-lookup-item-column"),
  ).toHaveClass(
    "dark:border-slate-600",
    "dark:bg-slate-950",
    "dark:text-slate-100",
  );
});

test("expanded review evidence, source cards and results expose dark surfaces and wrapping hashes", async () => {
  const fingerprint = `fp-${"a".repeat(128)}`;
  const sourceVersion = `version-${"b".repeat(96)}`;
  const artifactId = `artifact-${"c".repeat(64)}`;
  const artifactRevision = `revision-${"d".repeat(64)}`;
  const sha256 = "e".repeat(64);
  const workbookRevision = `workbook-${"f".repeat(96)}`;
  const audited = JSON.parse(JSON.stringify(detail));
  audited.assignment.teaching_fingerprint = fingerprint;
  audited.assignment.sources = [{
    kind: "workbook",
    binding: {
      original_file_name: "supplier-invoices.xlsx",
      dataset_name: "supplier-invoices",
      sheet: "Invoices",
      source: "onedrive",
      external_id: "invoice-drive-1",
      source_version: sourceVersion,
      row_count: 12,
    },
  }];
  audited.assignment.deliverables = [{
    deliverable_id: artifactId,
    kind: "document",
    artifact_revision: artifactRevision,
    sha256,
  }];
  audited.assignment.steps[0].result_value = "42";
  audited.assignment.steps[0].result_unit = "USD";
  audited.assignment.steps[0].result_measure = "Total";
  audited.assignment.steps[0].reviewed_freight = {
    amount: "99.00",
    currency: "USD",
    lesson_id: "mentor-lesson-1",
    lesson_revision: "1",
    source_step_id: "source-1",
    resource_id: "workbook-1",
    workbook_revision: workbookRevision,
  };
  (getAssignment as jest.Mock).mockResolvedValue(audited);

  render(<AssignmentPanel linkedRunId="run-1" />);

  const detailSurface = await screen.findByTestId("assignment-detail");
  expect(detailSurface).toHaveClass(
    "border-border",
    "bg-card",
    "text-card-foreground",
  );

  const evidence = screen.getByTestId("assignment-review-evidence");
  expect(evidence).toHaveClass(
    "bg-white",
    "text-slate-900",
    "dark:border-slate-700",
    "dark:bg-slate-900",
    "dark:text-slate-100",
  );
  fireEvent.click(within(evidence).getByText("Review evidence"));

  const sourceCard = within(evidence).getByText("Original file").closest("li");
  expect(sourceCard).toHaveClass(
    "bg-slate-50",
    "text-slate-900",
    "dark:bg-slate-950/60",
    "dark:text-slate-100",
  );
  const fingerprintValue = within(evidence).getByText(fingerprint);
  expect(fingerprintValue).toHaveClass(
    "max-w-full",
    "break-all",
    "text-foreground",
    "[overflow-wrap:anywhere]",
  );
  const sourceVersionValue = within(evidence).getByText(sourceVersion);
  expect(sourceVersionValue).toHaveClass("break-all", "text-foreground");
  const artifactCard = within(evidence).getByText(sha256).closest("li");
  expect(artifactCard).toHaveClass(
    "bg-slate-50",
    "text-slate-900",
    "dark:bg-slate-950/60",
    "dark:text-slate-100",
  );
  expect(within(evidence).getByText(sha256)).toHaveClass(
    "break-all",
    "text-foreground",
  );
  expect(within(evidence).getByText(artifactId)).toHaveClass(
    "break-all",
    "text-foreground",
  );

  const result = screen.getByTestId("assignment-result-doc");
  expect(result).toHaveClass(
    "min-w-0",
    "break-words",
    "text-foreground",
    "[overflow-wrap:anywhere]",
  );
  const freightAudit = within(result).getByTestId(
    "assignment-freight-guidance-doc",
  );
  expect(freightAudit).toHaveClass("text-muted-foreground");
  fireEvent.click(within(freightAudit).getByText(/freight guidance/i));
  expect(within(freightAudit).getByText(/mentor-lesson-1/)).toHaveClass(
    "break-all",
    "text-foreground",
  );
  expect(within(freightAudit).getByText(workbookRevision)).toHaveClass(
    "break-all",
    "text-foreground",
  );
});

test("detail overview shows a human status and one next action while original task and timing stay disclosed", async () => {
  const timed = JSON.parse(JSON.stringify(detail));
  timed.assignment.progress = {
    completed_steps: 1,
    required_steps: 2,
    waiting_steps: 1,
    open_gap_count: 1,
  };
  timed.assignment.budget = {
    working_seconds: 125,
    paused_seconds: 15,
    cost_usd: 1.25,
    max_cost_usd: 10,
    cost_mode: "soft",
    soft_limit_authorized_by: "owner-1",
  };
  (getAssignment as jest.Mock).mockResolvedValue(timed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const detailSurface = await screen.findByTestId("assignment-detail");
  const overview = within(detailSurface).getByTestId("assignment-overview");
  expect(overview).toHaveClass("rounded-lg", "border", "border-border", "bg-muted/40");
  expect(within(overview).getByTestId("assignment-overview-status"))
    .toHaveTextContent(/^Waiting$/);
  const nextAction = within(overview).getByTestId("assignment-overview-next-action");
  expect(nextAction).toHaveTextContent("Next action:");
  expect(nextAction).toHaveTextContent("Answer the open question to continue.");
  expect(within(overview).getAllByText(/Next action:/)).toHaveLength(1);
  expect(overview).not.toHaveTextContent("Prepare the controlled response");
  expect(overview).not.toHaveTextContent("What expiry applies?");

  const original = within(detailSurface).getByTestId("assignment-original-task") as HTMLDetailsElement;
  expect(original.tagName).toBe("DETAILS");
  expect(original.open).toBe(false);
  expect(within(original).getByText("Original task").tagName).toBe("SUMMARY");
  expect(within(original).getByTestId("assignment-detail-objective"))
    .toHaveTextContent("Prepare the controlled response");
  expect(within(original).queryByText("What expiry applies?")).not.toBeInTheDocument();

  const operational = within(detailSurface).getByTestId("assignment-operational-details") as HTMLDetailsElement;
  expect(operational.tagName).toBe("DETAILS");
  expect(operational.open).toBe(false);
  expect(within(operational).getByText("Timing & operational details").tagName)
    .toBe("SUMMARY");
  expect(within(operational).getByTestId("assignment-detail-status"))
    .toHaveTextContent(/^waiting$/);
  expect(operational).toHaveTextContent("Plan revision 1");
  expect(operational).toHaveTextContent("1/2 required steps");
  expect(operational).toHaveTextContent("125s work · 15s paused");
  expect(operational).toHaveTextContent("Cost budget: $1.25 used · $10.00 limit (soft · authorized by owner-1)");
  expect(within(detailSurface).getByText("What expiry applies?"))
    .toBeInTheDocument();
  expect(detailSurface).toHaveClass(
    "text-base",
    "leading-7",
    "sm:p-5",
  );
});

function retrievalOnlyBlockedDetail() {
  const blocked = JSON.parse(JSON.stringify(detail));
  blocked.model_planning_enabled = false;
  blocked.assignment.status = "blocked";
  blocked.assignment.deliverables = [];
  blocked.assignment.progress = {
    completed_steps: 1,
    total_steps: 1,
  };
  blocked.assignment.steps = [{
    ...blocked.assignment.steps[0],
    step_id: "read",
    title: "Read source rows",
    operation_type: "retrieve",
    adapter: "action.registry",
    effect: "read_only",
    status: "applied",
    operation_id: "op-read",
    result_summary: "Read source rows",
    result_value: null,
    failure: {},
  }];
  blocked.open_gaps = [];
  blocked.employee_job = {
    ...blocked.employee_job,
    steps: [{
      step_id: "read",
      title: "Read source rows",
      status: "applied",
      readiness: null,
    }],
    open_obligations: [],
  };
  return blocked;
}

test("blocked retrieval-only assignment explains only data was read and suppresses Resume", async () => {
  const blocked = retrievalOnlyBlockedDetail();
  (getAssignment as jest.Mock).mockResolvedValue(blocked);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const overview = await screen.findByTestId("assignment-overview");
  expect(within(overview).getByTestId("assignment-overview-status"))
    .toHaveTextContent(/^Blocked$/);
  const nextAction = within(overview).getByTestId(
    "assignment-overview-next-action",
  );
  expect(nextAction).toHaveTextContent(
    "This assignment only read data. No calculation or output was produced.",
  );
  expect(nextAction).toHaveTextContent(
    "Start a new assignment that specifies a calculation or output.",
  );
  expect(nextAction).not.toHaveTextContent("Continue with the current step.");
  expect(screen.queryAllByRole("button", { name: /resume/i })).toHaveLength(0);
  expect(resumeAssignment).not.toHaveBeenCalled();
  expect(screen.getByTestId("assignment-reassess")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
});

test("blocked retrieval-only guidance recognizes multiple completed reads", async () => {
  const blocked = retrievalOnlyBlockedDetail();
  const secondRead = {
    ...blocked.assignment.steps[0],
    step_id: "read-2",
    title: "Read related rows",
    operation_id: "op-read-2",
    result_summary: "Read related rows",
  };
  blocked.assignment.steps.push(secondRead);
  blocked.employee_job.steps.push({
    ...blocked.employee_job.steps[0],
    step_id: "read-2",
    title: "Read related rows",
  });
  blocked.assignment.progress = {
    completed_steps: 2,
    total_steps: 2,
    required_steps: 2,
  };
  (getAssignment as jest.Mock).mockResolvedValue(blocked);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const overview = await screen.findByTestId("assignment-overview");
  const nextAction = within(overview).getByTestId(
    "assignment-overview-next-action",
  );
  expect(nextAction).toHaveTextContent(
    "This assignment only read data. No calculation or output was produced.",
  );
  expect(nextAction).toHaveTextContent(
    "Start a new assignment that specifies a calculation or output.",
  );
  expect(screen.queryAllByRole("button", { name: /resume/i })).toHaveLength(0);
  expect(resumeAssignment).not.toHaveBeenCalled();
});

test("blocked retrieval-only guidance also recognizes required step progress", async () => {
  const blocked = retrievalOnlyBlockedDetail();
  blocked.assignment.progress = {
    completed_steps: 1,
    required_steps: 1,
  };
  (getAssignment as jest.Mock).mockResolvedValue(blocked);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const overview = await screen.findByTestId("assignment-overview");
  expect(within(overview).getByTestId("assignment-overview-next-action"))
    .toHaveTextContent(
      "Start a new assignment that specifies a calculation or output.",
    );
  expect(screen.queryAllByRole("button", { name: /resume/i })).toHaveLength(0);
});

test.each<[string, (blocked: any) => void, string]>([
  ["model planning enabled", (blocked) => {
    blocked.model_planning_enabled = true;
  }, "Continue with the current step."],
  ["model planning unset", (blocked) => {
    delete blocked.model_planning_enabled;
  }, "Continue with the current step."],
  ["assignment not blocked", (blocked) => {
    blocked.assignment.status = "waiting";
  }, "Continue with the current step."],
  ["a step is not a retrieve", (blocked) => {
    blocked.assignment.steps[0].operation_type = "calculate";
  }, "Continue with the current step."],
  ["progress total is not one", (blocked) => {
    blocked.assignment.progress = { completed_steps: 1, total_steps: 2 };
  }, "Continue with the current step."],
  ["progress is incomplete", (blocked) => {
    blocked.assignment.progress = { completed_steps: 0, total_steps: 1 };
  }, "Continue with the current step."],
  ["a deliverable exists", (blocked) => {
    blocked.assignment.deliverables = [
      JSON.parse(JSON.stringify(detail)).assignment.deliverables[0],
    ];
  }, "Continue with the current step."],
  ["a step failure exists", (blocked) => {
    blocked.assignment.steps[0].failure = { message: "read failed" };
  }, "Continue with the current step."],
  ["an assignment failure exists", (blocked) => {
    blocked.assignment.failure = { message: "read failed" };
  }, "Continue with the current step."],
  ["an open question exists", (blocked) => {
    blocked.open_gaps = [JSON.parse(JSON.stringify(detail)).open_gaps[0]];
  }, "Answer the open question to continue."],
  ["a model setup notice exists", (blocked) => {
    blocked.employee_job.routing_notice = {
      state: "configuration_required",
      code: "no_suitable_configured_model",
      message:
        "No configured model currently meets this work's requirements. "
        + "The employee's job, completed work and questions are preserved.",
      next_action:
        "Add or enable an eligible model in settings, then resume the same job.",
    };
  }, "Open AI Settings to add or enable a model, then resume this job."],
])(
  "retrieval-only guidance and Resume stay unchanged when %s",
  async (_name, mutate, expectedNextAction) => {
    const blocked = retrievalOnlyBlockedDetail();
    mutate(blocked);
    (getAssignment as jest.Mock).mockResolvedValue(blocked);
    render(<AssignmentPanel linkedRunId="run-1" />);

    const overview = await screen.findByTestId("assignment-overview");
    const nextAction = within(overview).getByTestId(
      "assignment-overview-next-action",
    );
    expect(nextAction).toHaveTextContent(expectedNextAction);
    expect(nextAction).not.toHaveTextContent("only read data");
    expect(screen.queryByText(/calculation or output/)).not.toBeInTheDocument();

    const [resume] = screen.getAllByRole("button", { name: /resume/i });
    expect(resume).toBeEnabled();
    expect(resumeAssignment).not.toHaveBeenCalled();
    fireEvent.click(resume);
    await waitFor(() => {
      expect(resumeAssignment).toHaveBeenCalledWith(detail.run_id);
    });
    expect(resumeAssignment).toHaveBeenCalledTimes(1);
  },
);

test("bill specialist review keeps its focused card while the overview names the bill next action", async () => {
  const failed = failedRegisteredReadDetail();
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const overview = await screen.findByTestId("assignment-overview");
  expect(within(overview).getByTestId("assignment-overview-status"))
    .toHaveTextContent("Failed");
  const nextAction = within(overview).getByTestId("assignment-overview-next-action");
  expect(nextAction).toHaveTextContent(
    "Review the supplier bill and record a reviewer decision.",
  );
  expect(nextAction).not.toHaveTextContent("Review the failed read");
  expect(nextAction).not.toHaveTextContent("bill total does not reconcile");

  const card = screen.getByTestId("assignment-supplier-review-focus");
  expect(within(card).getByRole("heading", {
    name: "Bill line 2 needs review",
  })).toBeVisible();
  expect(within(card).getByText(
    "A bill line is missing an item link. Check the original bill before retrying.",
  )).toBeVisible();
  const details = within(card).getByText("Details").closest("details")!;
  expect(details).not.toHaveAttribute("open");
  fireEvent.click(within(card).getByText("Details"));
  expect(details).toHaveAttribute("open");
  expect(within(details).getByText("bill total does not reconcile")).toBeVisible();
});

test("formula review names the mentor action, clarifies estimate labeling, and nests raw source inputs", async () => {
  const reviewed = reviewedFormulaDetail();
  reviewed.open_gaps = [];
  reviewed.assignment.steps = [reviewed.assignment.steps[0]];
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const overview = await screen.findByTestId("assignment-overview");
  expect(within(overview).getByTestId("assignment-overview-next-action"))
    .toHaveTextContent("Review the formula and approve mentor guidance.");

  const result = within(screen.getByTestId("assignment-detail"))
    .getByTestId("assignment-result-doc");
  const proof = within(result).getByTestId("assignment-result-formula-proof-doc") as HTMLDetailsElement;
  expect(proof.open).toBe(false);
  expect(within(proof).getByText("Formula source")).toBeInTheDocument();
  expect(within(proof).getByText("Raw cell trace")).toBeInTheDocument();
  fireEvent.click(within(proof).getByText("Formula source"));
  expect(proof.open).toBe(true);
  const dependencies = within(proof).getByTestId(
    "assignment-result-formula-proof-dependencies-doc",
  ) as HTMLDetailsElement;
  expect(dependencies.tagName).toBe("DETAILS");
  expect(dependencies.open).toBe(false);
  expect(dependencies).toHaveTextContent("Source inputs (1)");
  expect(dependencies).toHaveTextContent("Cell: M4 · Role: input · Value: 165");
  fireEvent.click(within(dependencies).getByText("Source inputs (1)"));
  expect(dependencies.open).toBe(true);
  expect(within(dependencies).getByText(/Cell: M4 · Role: input · Value: 165/))
    .toBeVisible();

  const form = within(result).getByTestId(
    "assignment-formula-guidance-doc",
  ) as HTMLDetailsElement;
  expect(form.open).toBe(false);
  fireEvent.click(within(form).getByText("Mentor formula approval"));
  expect(form.open).toBe(true);
  expect(within(form).getByTestId("assignment-formula-evidence"))
    .toHaveTextContent("Approval saves this rule for matching tasks.");
  expect(within(form).getByTestId("assignment-formula-evidence"))
    .toHaveTextContent("No reply is sent.");
  expect(within(form).getByTestId("assignment-formula-estimate-help"))
    .toHaveTextContent("Checked shows freight as an estimate. Unchecked reports the calculated measurement amount.");
  const taskLabel = within(form).getByLabelText("Task label");
  expect(taskLabel).not.toHaveAttribute("placeholder");
  expect(form).toHaveClass("text-base", "leading-6");
  expect(within(form).getByLabelText("Label freight as an estimate in quotes and replies"))
    .toHaveAttribute("aria-describedby", "formula-guidance-doc-estimate-help");
});

test("completed quote with applied reviewed freight shows the download next action and keeps guidance teaching", async () => {
  const reviewed = reviewedFormulaDetail();
  reviewed.assignment.status = "completed";
  reviewed.open_gaps = [];
  const step = reviewed.assignment.steps[0];
  reviewed.assignment.steps = [step];
  step.result_value = "159.00";
  step.result_unit = "USD";
  step.reviewed_freight = {
    amount: "99.00",
    currency: "USD",
    lesson_id: "mentor-lesson-1",
    lesson_revision: "1",
    source_step_id: "source-1",
    resource_id: "workbook-1",
    workbook_revision: "revision-1",
  };
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const overview = await screen.findByTestId("assignment-overview");
  const nextAction = within(overview).getByTestId(
    "assignment-overview-next-action",
  );
  expect(nextAction).toHaveTextContent(
    "Review completed work and download any available artifacts.",
  );
  expect(nextAction).not.toHaveTextContent(
    "Review the formula and approve mentor guidance.",
  );

  const result = within(screen.getByTestId("assignment-detail"))
    .getByTestId("assignment-result-doc");
  const form = within(result).getByTestId("assignment-formula-guidance-doc");
  expect(within(form).getByText("Teach formula guidance")).toBeInTheDocument();
  const audit = within(result).getByTestId("assignment-freight-guidance-doc");
  expect(audit).toHaveTextContent("Applied freight guidance");
  expect(audit).toHaveTextContent("99.00 USD");
  expect(audit).toHaveTextContent(/mentor-lesson-1/);
  expect(screen.getByTestId("assignment-download-doc-1")).toBeInTheDocument();
});

test.each([
  ["no applied guidance", "none"],
  ["historical applied guidance", "historical"],
  ["incomplete applied guidance", "incomplete"],
] as const)(
  "completed formula review keeps the mentor next action with %s",
  async (_label, variant) => {
    const reviewed = reviewedFormulaDetail();
    reviewed.assignment.status = "completed";
    reviewed.open_gaps = [];
    const step = reviewed.assignment.steps[0];
    const completeFreight = {
      amount: "99.00",
      currency: "USD",
      lesson_id: "mentor-lesson-1",
      lesson_revision: "1",
      source_step_id: "source-1",
      resource_id: "workbook-1",
      workbook_revision: "revision-1",
    };
    if (variant === "historical") {
      reviewed.assignment.steps = [
        step,
        {
          ...step,
          step_id: "previous-doc",
          historical_result: true,
          reviewed_freight: completeFreight,
        },
      ];
    } else if (variant === "incomplete") {
      step.reviewed_freight = {
        ...completeFreight,
        workbook_revision: "   ",
      };
      reviewed.assignment.steps = [step];
    } else {
      reviewed.assignment.steps = [step];
    }
    (getAssignment as jest.Mock).mockResolvedValue(reviewed);
    render(<AssignmentPanel linkedRunId="run-1" />);

    const overview = await screen.findByTestId("assignment-overview");
    expect(within(overview).getByTestId("assignment-overview-next-action"))
      .toHaveTextContent("Review the formula and approve mentor guidance.");
  },
);

function completedQuoteDetail(canDownloadEmailDrafts: boolean) {
  const longObjective =
    "Prepare a detailed customer quote with every requested line item, "
    + "delivery term, freight assumption, and review note kept together.";
  const quote = JSON.parse(JSON.stringify(detail));
  quote.can_download_email_drafts = canDownloadEmailDrafts;
  quote.open_gaps = [];
  quote.assignment.status = "completed";
  quote.assignment.teaching_revision = "untrained";
  quote.assignment.objective = longObjective;
  quote.assignment.steps = [{
    ...quote.assignment.steps[0],
    step_id: "quote",
    title: "Render quote",
    operation_type: "present",
    adapter: "artifact.document",
    status: "applied",
    result_summary: "rendered",
    result_value: "159.00",
    result_unit: "USD",
    result_measure: "Total",
  }];
  quote.assignment.deliverables = [
    {
      deliverable_id: "quote-doc",
      kind: "document",
      description: longObjective,
      required: true,
      step_id: "quote",
      status: "applied",
      artifact_revision: "rev-quote",
      artifact_path: "/tmp/quote.docx",
      sha256: "sha-quote",
    },
    {
      deliverable_id: "quote-draft",
      kind: "email_draft",
      description: longObjective,
      required: false,
      step_id: "draft",
      status: "applied",
      artifact_revision: "rev-draft",
      artifact_path: null,
      sha256: "sha-draft",
    },
    {
      deliverable_id: "quote-old",
      kind: "document",
      description: "Superseded quote draft",
      required: false,
      step_id: "old",
      status: "outdated",
      artifact_revision: "rev-old",
      artifact_path: "/tmp/old.docx",
      sha256: "sha-old",
    },
    {
      deliverable_id: "quote-pending",
      kind: "spreadsheet",
      description: "Pending worksheet",
      required: false,
      step_id: "pending",
      status: "pending",
      artifact_revision: null,
      artifact_path: null,
      sha256: null,
    },
  ];
  return { quote, longObjective };
}

type CompletedQuoteDetail = ReturnType<typeof completedQuoteDetail>["quote"];

function prepareVerifiedAggregateStep(
  detail: CompletedQuoteDetail,
): CompletedQuoteDetail["assignment"]["steps"][number] {
  const step = detail.assignment.steps[0]!;
  step.status = "applied";
  step.adapter = "dataset.aggregate";
  step.historical_result = false;
  step.aggregate_proof = {
    operation: "sum",
    sources: [{ sheet: "Quote items", version: "v1", selected_count: 2 }],
  };
  step.result_value = "42.5";
  step.result_unit = "kg";
  return step;
}

test.each<[string, (detail: CompletedQuoteDetail) => void]>([
  ["historical result", (detail) => {
    prepareVerifiedAggregateStep(detail).historical_result = true;
  }],
  ["not applied", (detail) => {
    prepareVerifiedAggregateStep(detail).status = "awaiting_approval";
  }],
  ["missing aggregate proof", (detail) => {
    Reflect.deleteProperty(prepareVerifiedAggregateStep(detail), "aggregate_proof");
  }],
  ["invalid decimal string", (detail) => {
    prepareVerifiedAggregateStep(detail).result_value = "12.5.6";
  }],
  ["unsafe integer", (detail) => {
    prepareVerifiedAggregateStep(detail).result_value = Number.MAX_SAFE_INTEGER + 1;
  }],
  ["multiple aggregate proofs", (detail) => {
    detail.assignment.steps.push({
      ...prepareVerifiedAggregateStep(detail),
      result_value: 7,
    });
  }],
])("completed overview omits a verified result for %s", async (_name, mutate) => {
  const { quote } = completedQuoteDetail(true);
  mutate(quote);
  (getAssignment as jest.Mock).mockResolvedValue(quote);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const overview = await screen.findByTestId("assignment-overview");
  expect(within(overview).queryByTestId("assignment-verified-result"))
    .not.toBeInTheDocument();
});

test("completed overview renders one verified aggregate result and moves review evidence after actions", async () => {
  const { quote } = completedQuoteDetail(true);
  const step = prepareVerifiedAggregateStep(quote);
  step.aggregate_proof = {
    operation: "sum",
    sources: [{ sheet: "Quote lines", version: "v2", selected_count: 3 }],
  };
  step.result_value = "420.5";
  step.result_unit = "kg";
  (getAssignment as jest.Mock).mockResolvedValue(quote);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const overview = await screen.findByTestId("assignment-overview");
  const result = within(overview).getByTestId("assignment-verified-result");
  expect(result).toHaveTextContent("Verified result: 420.5 kg");
  const nextAction = within(overview).getByTestId("assignment-overview-next-action");
  expect(result.compareDocumentPosition(nextAction) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  const actions = within(overview).getByTestId("assignment-overview-actions");
  const evidence = within(overview).getByTestId("assignment-overview-review-evidence");
  expect(actions.compareDocumentPosition(evidence) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(screen.getAllByTestId("assignment-review-evidence")).toHaveLength(1);
});

test("completed quote surfaces permitted ready downloads once in overview and keeps artifact evidence", async () => {
  const { quote, longObjective } = completedQuoteDetail(true);
  (getAssignment as jest.Mock).mockResolvedValue(quote);
  (downloadAssignmentDeliverable as jest.Mock).mockResolvedValue({
    blob: new Blob(["draft"]),
    filename: "quote-draft.txt",
  });
  const createObjectURL = jest.fn(() => "blob:quote-draft");
  const revokeObjectURL = jest.fn();
  const originalCreateObjectURL = URL.createObjectURL;
  const originalRevokeObjectURL = URL.revokeObjectURL;
  const clickSpy = jest.spyOn(HTMLAnchorElement.prototype, "click")
    .mockImplementation(() => {});
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    writable: true,
    value: createObjectURL,
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    writable: true,
    value: revokeObjectURL,
  });
  try {
    render(<AssignmentPanel linkedRunId="run-1" />);
    const overview = await screen.findByTestId("assignment-overview");
    const actions = within(overview).getByTestId("assignment-overview-actions");
    expect(within(actions).getByText("Document")).toBeVisible();
    expect(within(actions).getByText("Email draft")).toBeVisible();
    const quoteDownload = within(actions).getByTestId("assignment-download-quote-doc");
    const draftDownload = within(actions).getByTestId("assignment-download-quote-draft");
    expect(quoteDownload).toHaveAccessibleName("Download");
    expect(draftDownload).toHaveAccessibleName("Download draft");
    expect(within(overview).queryByText(longObjective)).not.toBeInTheDocument();
    expect(screen.getAllByTestId("assignment-download-quote-doc")).toHaveLength(1);
    expect(screen.getAllByTestId("assignment-download-quote-draft")).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Download draft" })).toHaveLength(1);

    const artifacts = screen.getByTestId("assignment-deliverables");
    expect(within(artifacts).getAllByText(longObjective)).toHaveLength(2);
    expect(within(artifacts).queryByTestId("assignment-download-quote-doc"))
      .not.toBeInTheDocument();
    expect(within(artifacts).queryByTestId("assignment-download-quote-draft"))
      .not.toBeInTheDocument();
    expect(within(artifacts).getByText("Superseded quote draft")).toBeVisible();
    expect(within(artifacts).getByTestId("assignment-outdated-guidance-quote-old"))
      .toHaveTextContent("Source changed. Review the updated result before downloading.");
    expect(within(artifacts).getByText("Pending worksheet")).toBeVisible();
    expect(within(artifacts).queryByTestId("assignment-download-quote-old"))
      .not.toBeInTheDocument();

    fireEvent.click(draftDownload);
    await waitFor(() => expect(downloadAssignmentDeliverable).toHaveBeenCalledTimes(1));
    expect(downloadAssignmentDeliverable).toHaveBeenCalledWith("run-1", "quote-draft");
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:quote-draft");
  } finally {
    clickSpy.mockRestore();
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      writable: true,
      value: originalCreateObjectURL,
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      writable: true,
      value: originalRevokeObjectURL,
    });
  }
});

test("completed quote omits unauthorized draft download while keeping metadata and ready quote action", async () => {
  const { quote, longObjective } = completedQuoteDetail(false);
  (getAssignment as jest.Mock).mockResolvedValue(quote);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const overview = await screen.findByTestId("assignment-overview");
  const actions = within(overview).getByTestId("assignment-overview-actions");
  expect(within(actions).getByTestId("assignment-download-quote-doc")).toBeVisible();
  expect(within(actions).queryByTestId("assignment-download-quote-draft"))
    .not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Download draft" }))
    .not.toBeInTheDocument();
  expect(screen.getAllByTestId("assignment-download-quote-doc")).toHaveLength(1);
  expect(within(overview).queryByText(longObjective)).not.toBeInTheDocument();

  const artifacts = screen.getByTestId("assignment-deliverables");
  expect(within(artifacts).getAllByText(longObjective)).toHaveLength(2);
  expect(within(artifacts).getByText("Superseded quote draft")).toBeVisible();
  expect(within(artifacts).getByTestId("assignment-outdated-guidance-quote-old"))
    .toHaveTextContent("Source changed. Review the updated result before downloading.");
  expect(within(artifacts).getByText("Pending worksheet")).toBeVisible();
  expect(within(artifacts).queryByRole("button", { name: "Download draft" }))
    .not.toBeInTheDocument();
});

test("completed same-kind documents use concise descriptions to distinguish overview downloads", async () => {
  const { quote } = completedQuoteDetail(true);
  quote.assignment.deliverables = [
    {
      ...quote.assignment.deliverables[0],
      deliverable_id: "doc-summary",
      description: "Quote summary",
      artifact_path: "/tmp/doc-summary.docx",
    },
    {
      ...quote.assignment.deliverables[0],
      deliverable_id: "doc-terms",
      description: "Terms appendix",
      artifact_path: "/tmp/doc-terms.docx",
    },
  ];
  (getAssignment as jest.Mock).mockResolvedValue(quote);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const actions = await screen.findByTestId("assignment-overview-actions");
  expect(within(actions).getAllByText("Document", { exact: true }))
    .toHaveLength(2);
  expect(within(actions).getByText("Quote summary")).toBeVisible();
  expect(within(actions).getByText("Terms appendix")).toBeVisible();
  const summary = within(actions).getByTestId("assignment-download-doc-summary");
  const terms = within(actions).getByTestId("assignment-download-doc-terms");
  expect(summary).toHaveAccessibleName("Download Quote summary");
  expect(terms).toHaveAccessibleName("Download Terms appendix");
  expect(summary).not.toBe(terms);
});

test("completed same-kind documents with indistinguishable metadata get deterministic fallbacks", async () => {
  const { quote, longObjective } = completedQuoteDetail(true);
  quote.assignment.deliverables = [
    {
      ...quote.assignment.deliverables[0],
      deliverable_id: "doc-first",
      description: longObjective,
      artifact_path: "/tmp/doc-first.docx",
    },
    {
      ...quote.assignment.deliverables[0],
      deliverable_id: "doc-second",
      description: longObjective,
      artifact_path: "/tmp/doc-second.docx",
    },
  ];
  (getAssignment as jest.Mock).mockResolvedValue(quote);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const actions = await screen.findByTestId("assignment-overview-actions");
  expect(within(actions).getByText("Document 1")).toBeVisible();
  expect(within(actions).getByText("Document 2")).toBeVisible();
  expect(within(actions).queryByText(longObjective)).not.toBeInTheDocument();
  expect(actions.textContent).not.toContain(longObjective);
  expect(within(actions).getByTestId("assignment-download-doc-first"))
    .toHaveAccessibleName("Download Document 1");
  expect(within(actions).getByTestId("assignment-download-doc-second"))
    .toHaveAccessibleName("Download Document 2");
});

test("completed different-kind downloads with one action label stay distinguishable", async () => {
  const { quote, longObjective } = completedQuoteDetail(true);
  quote.assignment.deliverables = [
    {
      ...quote.assignment.deliverables[0],
      deliverable_id: "doc-summary",
      kind: "document",
      description: longObjective,
      artifact_path: "/tmp/doc-summary.docx",
    },
    {
      ...quote.assignment.deliverables[0],
      deliverable_id: "sheet-summary",
      kind: "spreadsheet",
      description: longObjective,
      artifact_path: "/tmp/sheet-summary.xlsx",
    },
  ];
  (getAssignment as jest.Mock).mockResolvedValue(quote);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const actions = await screen.findByTestId("assignment-overview-actions");
  expect(within(actions).getByText("Document")).toBeVisible();
  expect(within(actions).getByText("Spreadsheet")).toBeVisible();
  const documentDownload = within(actions).getByTestId("assignment-download-doc-summary");
  const sheetDownload = within(actions).getByTestId("assignment-download-sheet-summary");
  expect(documentDownload).toHaveAccessibleName("Download Document");
  expect(sheetDownload).toHaveAccessibleName("Download Spreadsheet");
  expect(documentDownload).not.toBe(sheetDownload);
});

test("completed overview download label collisions use deterministic ordinals", async () => {
  const { quote } = completedQuoteDetail(true);
  quote.assignment.deliverables = [
    {
      ...quote.assignment.deliverables[0],
      deliverable_id: "doc-shared",
      kind: "document",
      description: "Shared report",
      artifact_path: "/tmp/doc-shared.docx",
    },
    {
      ...quote.assignment.deliverables[0],
      deliverable_id: "sheet-shared",
      kind: "spreadsheet",
      description: "Shared report",
      artifact_path: "/tmp/sheet-shared.xlsx",
    },
  ];
  (getAssignment as jest.Mock).mockResolvedValue(quote);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const actions = await screen.findByTestId("assignment-overview-actions");
  expect(within(actions).getAllByText("Shared report")).toHaveLength(2);
  expect(within(actions).getByTestId("assignment-download-doc-shared"))
    .toHaveAccessibleName("Download Shared report 1");
  expect(within(actions).getByTestId("assignment-download-sheet-shared"))
    .toHaveAccessibleName("Download Shared report 2");
});

test("single completed document does not repeat the full objective in the overview", async () => {
  const { quote, longObjective } = completedQuoteDetail(true);
  quote.assignment.deliverables = [quote.assignment.deliverables[0]];
  (getAssignment as jest.Mock).mockResolvedValue(quote);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const actions = await screen.findByTestId("assignment-overview-actions");
  expect(within(actions).getByText("Document")).toBeVisible();
  expect(within(actions).queryByText(longObjective)).not.toBeInTheDocument();
  expect(actions.textContent).not.toContain(longObjective);
  expect(within(actions).getByTestId("assignment-download-quote-doc"))
    .toHaveAccessibleName("Download");
});

test("failed bill keeps reviewer decision with discrepancy evidence ahead of secondary recheck", async () => {
  const failed = failedRegisteredReadDetail();
  failed.operations[0].review_sources = [
    { kind: "bill", resource_id: "900001", version: "2026-12-15" },
    { kind: "purchase_order", resource_id: "900002", version: "PO-44" },
    { kind: "purchase_receive", resource_id: "900003", version: "RCPT-7" },
  ];
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-supplier-review-focus");
  const summary = within(card).getByText(
    "A bill line is missing an item link. Check the original bill before retrying.",
  );
  const arithmetic = within(card).getByText("Unresolved line amount");
  const discrepancy = within(card).getByTestId("assignment-supplier-review-discrepancy");
  const decision = within(card).getByTestId("assignment-record-review-review");
  const decisionButton = within(card).getByRole("button", { name: "Record reviewer decision" });
  const sourceRecords = within(card).getByText("Source records");
  const arithmeticDetails = within(card).getByText("Arithmetic details").closest("details")!;
  const details = within(card).getByText("Details").closest("details")!;
  const recheckButton = within(card).getByRole("button", { name: "Recheck records" });
  const correctionNote = within(card).getByLabelText("Correction note (optional)");

  expect(discrepancy).toHaveTextContent("Difference");
  expect(discrepancy).toHaveTextContent("USD +25.00");
  expect(summary.compareDocumentPosition(arithmetic) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(arithmetic.compareDocumentPosition(decision) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(discrepancy.compareDocumentPosition(arithmeticDetails) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(arithmeticDetails.compareDocumentPosition(decision) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(arithmeticDetails).not.toHaveAttribute("open");
  expect(decisionButton).toHaveClass("min-h-[44px]");
  expect(decision.compareDocumentPosition(sourceRecords) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(decision.compareDocumentPosition(details) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(decision.compareDocumentPosition(recheckButton) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(details.compareDocumentPosition(recheckButton) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(decisionButton).toBeVisible();
  expect(correctionNote).toBeVisible();
  expect(within(card).getByLabelText("Review note (required)")).toBeVisible();
  expect(sourceRecords).toBeVisible();
  expect(within(card).getByText("900001")).toBeVisible();
  expect(details).not.toHaveAttribute("open");
  fireEvent.click(within(card).getByText("Details"));
  expect(details).toHaveAttribute("open");
  expect(within(details).getByText("bill total does not reconcile")).toBeVisible();
  const summaryHistory = await screen.findByText(/Read history \(1\)/);
  const history = summaryHistory.closest("details")!;
  expect(history).toHaveAttribute("open");
  expect(within(history).getByText(
    "Source totals (USD): bill 125.00, PO 100.00, difference +25.00. Line 2 amount 25.00. Unreconciled.",
  )).toBeVisible();
  expect(within(history).queryByText(/Review recorded/)).toBeNull();
});

test("historical failed bill shows the recorded review without duplicate controls ahead of recheck", async () => {
  const failed = failedRegisteredReadDetail({ rechecks_remaining: 0 });
  failed.operations[0].review_sources = [
    { kind: "bill", resource_id: "900001", version: "2026-12-15" },
    { kind: "purchase_order", resource_id: "900002", version: "PO-44" },
    { kind: "purchase_receive", resource_id: "900003", version: "RCPT-7" },
  ];
  failed.operations[0].disposition = {
    decision: "accept_failure",
    note: "Reviewed: the original bill remains unmatched.",
    reviewer_id: "reviewer-9",
    operation_id: "attempt-one",
    at: "2026-12-14T10:00:00Z",
  };
  (getAssignment as jest.Mock).mockResolvedValue(failed);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const card = await screen.findByTestId("assignment-supplier-review-focus");
  const arithmetic = within(card).getByText("Unresolved line amount");
  const recorded = within(card).getByTestId("assignment-review-recorded-review");
  const recheckNotice = within(card).getByText(
    "Recheck limit reached. Correct the records, then start a new review. This assignment is kept for history.",
  );
  expect(arithmetic.compareDocumentPosition(recorded) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(recorded.compareDocumentPosition(recheckNotice) & Node.DOCUMENT_POSITION_FOLLOWING)
    .toBeTruthy();
  expect(within(card).queryByTestId("assignment-record-review-review"))
    .not.toBeInTheDocument();
  expect(within(card).queryByRole("button", { name: "Record reviewer decision" }))
    .not.toBeInTheDocument();
  expect(within(card).queryByLabelText("Review note (required)")).not.toBeInTheDocument();
  expect(within(card).getByText("Details")).toBeVisible();
  expect(within(card).getByText("Source records")).toBeVisible();

  const summary = screen.getByText(/Read history \(1\)/);
  await userEvent.setup().click(summary);
  const history = summary.closest("details")!;
  const disposition = within(history).getByTestId("assignment-read-disposition-attempt-one");
  expect(disposition).toHaveTextContent("Review recorded · Decision: Failure accepted");
  expect(disposition).toHaveTextContent("reviewer-9");
  expect(disposition).toHaveTextContent("2026-12-14T10:00:00Z");
  expect(recordAssignmentDisposition).not.toHaveBeenCalled();
  expect(recheckAssignmentRead).not.toHaveBeenCalled();
});

test("quote freight formula candidate review sends the selected cell and keeps manual freight available", async () => {
  const gapped = JSON.parse(JSON.stringify(detail));
  gapped.can_review_formula = true;
  gapped.task_version = 7;
  gapped.open_gaps = [{
    question_id: "q-freight",
    question: "Which workbook formula supplies freight?",
    reason: "quote_freight formula candidates",
    concept: "quote_freight",
    inputs: {
      source_step_id: "source-1",
      source_version: "revision-1",
      formula_candidates: [
        {
          header: "Freight",
          sheet: "Rates",
          cell: "R4",
          relationship: "input",
          formula: "=B2*M4",
          amount: "99.00",
        },
        {
          header: "Handling",
          sheet: "Rates",
          cell: "R5",
          relationship: "",
        },
      ],
    },
  }];
  const reviewed = reviewedFormulaDetail();
  reviewed.open_gaps = [];
  let resolveSelection!: (value: any) => void;
  (getAssignment as jest.Mock)
    .mockResolvedValueOnce(gapped)
    .mockResolvedValue(reviewed);
  (selectFormulaCandidate as jest.Mock).mockReturnValue(
    new Promise((resolve) => { resolveSelection = resolve; }),
  );

  render(<AssignmentPanel linkedRunId="run-1" />);
  const candidates = await screen.findByTestId(
    "assignment-formula-candidates-q-freight",
  );
  expect(candidates).toHaveTextContent("Freight");
  expect(candidates).toHaveTextContent("Rates!R4");
  expect(candidates).toHaveTextContent("input");
  expect(candidates).not.toHaveTextContent("=B2*M4");
  expect(candidates).not.toHaveTextContent("99.00");
  expect(candidates).toHaveTextContent("Handling");
  expect(candidates).toHaveTextContent("Rates!R5");

  const gap = document.getElementById(
    "assignment-question-q-freight",
  ) as HTMLElement;
  const manualAnswer = within(gap).getByLabelText("Gap answer");
  expect(manualAnswer).toBeVisible();
  fireEvent.change(manualAnswer, { target: { value: "15.00" } });
  expect(within(gap).getByRole("button", {
    name: "Resolve gap: Which workbook formula supplies freight?",
  })).toBeEnabled();

  const reviews = within(candidates).getAllByRole("button", {
    name: "Review formula",
  });
  expect(reviews).toHaveLength(2);
  fireEvent.click(reviews[0]);
  await waitFor(() => expect(selectFormulaCandidate).toHaveBeenCalledWith(
    "run-1",
    {
      question_id: "q-freight",
      source_step_id: "source-1",
      cell: "R4",
      expected_task_version: 7,
    },
  ));
  expect(selectFormulaCandidate).toHaveBeenCalledTimes(1);
  expect(reviews[0]).toBeDisabled();
  expect(within(candidates).getByRole("status")).toHaveTextContent(
    "Reviewing formula",
  );
  expect(approveFormulaGuidance).not.toHaveBeenCalled();
  expect(resolveAssignmentGap).not.toHaveBeenCalled();

  await act(async () => { resolveSelection({ status: "selected" }); });
  expect(await screen.findByTestId("assignment-formula-guidance-doc"))
    .toBeInTheDocument();
  expect(approveFormulaGuidance).not.toHaveBeenCalled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test.each([
  ["q-freight", true],
  ["another-question", false],
])("a selected formula prioritizes only its own question (%s)", async (questionId, matches) => {
  const reviewed = reviewedFormulaDetail();
  reviewed.assignment.steps[0].formula_proof.selected_for_question_id = questionId;
  reviewed.open_gaps = [{
    question_id: "q-freight",
    question: "What freight amount applies?",
    kind: "business_decision",
    concept: "quote_freight",
    inputs: { answer_contract: "quote_freight_amount_v1" },
  }];
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);

  render(<AssignmentPanel linkedRunId="run-1" />);
  await screen.findByTestId("assignment-formula-guidance-doc");
  const question = document.getElementById("assignment-question-q-freight");
  expect(question).not.toBeNull();
  const answer = within(question!).getByLabelText("Gap answer");
  if (matches) {
    expect(answer).not.toBeVisible();
    const fallback = answer.closest("details");
    expect(fallback?.querySelector("summary")).toBeVisible();
    fallback!.open = true;
    expect(answer).toBeVisible();
  } else {
    expect(answer).toBeVisible();
  }
  expect(approveFormulaGuidance).not.toHaveBeenCalled();
  expect(resolveAssignmentGap).not.toHaveBeenCalled();
});

function quoteFreightPriceChoiceDetail(eligiblePriceCells?: unknown) {
  const reviewed = reviewedFormulaDetail();
  reviewed.assignment.steps[0].formula_proof.selected_for_question_id = "q-freight";
  reviewed.open_gaps = [{
    question_id: "q-freight",
    question: "Which price cells should include freight?",
    concept: "quote_freight",
    inputs: {
      answer_contract: "quote_freight_amount_v1",
      ...(eligiblePriceCells === undefined
        ? {}
        : { proof: { eligible_price_cells: eligiblePriceCells } }),
    },
  }];
  return reviewed;
}

function fillQuoteFreightGuidance(form: HTMLElement) {
  fireEvent.click(within(form).getByText("Mentor formula approval"));
  for (const [label, value] of [
    ["Task label", "quote"], ["Item category", "machinery"],
    ["Measurement unit", "lb"], ["Exclusive maximum", "500"],
    ["Output currency", "CAD"],
  ]) {
    fireEvent.change(within(form).getByLabelText(label), { target: { value } });
  }
}

test.each([
  ["a missing proof", undefined],
  ["an empty eligible list", []],
  ["only invalid local cell references", ["Prices!F2", "F2:F4", "A0", "XFE2", 7]],
])(
  "quote freight guidance hides the optional price choice with %s",
  async (_label, eligiblePriceCells) => {
    const reviewed = quoteFreightPriceChoiceDetail(eligiblePriceCells);
    (getAssignment as jest.Mock).mockResolvedValue(reviewed);
    (approveFormulaGuidance as jest.Mock).mockResolvedValue({ status: "ok" });
    render(<AssignmentPanel linkedRunId="run-1" />);

    const form = await screen.findByTestId("assignment-formula-guidance-doc");
    fillQuoteFreightGuidance(form);
    expect(within(form).queryByLabelText("Price cell")).not.toBeInTheDocument();
    expect(within(form).queryByLabelText("Price treatment")).not.toBeInTheDocument();
    expect(within(form).queryByTestId("assignment-formula-price-choice-doc"))
      .not.toBeInTheDocument();
    const approve = within(form).getByRole("button", {
      name: "Approve formula guidance",
    });
    await waitFor(() => expect(approve).toBeEnabled());
    fireEvent.click(approve);
    await waitFor(() => expect(approveFormulaGuidance).toHaveBeenCalledTimes(1));
    const payload = (approveFormulaGuidance as jest.Mock).mock.calls[0][1];
    expect(payload).not.toHaveProperty("price_cell");
    expect(payload).not.toHaveProperty("price_treatment");
  },
);

test.each([
  ["a present gap proof missing eligible_price_cells", {}, true],
  ["an explicit empty gap eligible price cell list", { eligible_price_cells: [] }, false],
])(
  "quote freight guidance uses the eligible step proof unless the gap owns eligible_price_cells with %s",
  async (_label, gapProof, usesStepProof) => {
    const reviewed = quoteFreightPriceChoiceDetail();
    reviewed.open_gaps[0].inputs.proof = gapProof;
    reviewed.assignment.steps[0].formula_proof.proof = {
      ...reviewed.assignment.steps[0].formula_proof.proof,
      eligible_price_cells: ["F2", "F4"],
    };
    (getAssignment as jest.Mock).mockResolvedValue(reviewed);
    (approveFormulaGuidance as jest.Mock).mockResolvedValue({ status: "ok" });
    render(<AssignmentPanel linkedRunId="run-1" />);

    const form = await screen.findByTestId("assignment-formula-guidance-doc");
    fillQuoteFreightGuidance(form);
    const priceCell = within(form).queryByLabelText("Price cell");
    const priceTreatment = within(form).queryByLabelText("Price treatment");
    if (usesStepProof) {
      expect(priceCell).toBeInTheDocument();
      expect(priceTreatment).toBeInTheDocument();
    } else {
      expect(priceCell).not.toBeInTheDocument();
      expect(priceTreatment).not.toBeInTheDocument();
    }
    const approve = within(form).getByRole("button", {
      name: "Approve formula guidance",
    });
    await waitFor(() => expect(approve).toBeEnabled());
    fireEvent.click(approve);
    await waitFor(() => expect(approveFormulaGuidance).toHaveBeenCalledTimes(1));
    const payload = (approveFormulaGuidance as jest.Mock).mock.calls[0][1];
    expect(payload).not.toHaveProperty("price_cell");
    expect(payload).not.toHaveProperty("price_treatment");
  },
);

test("quote freight guidance hides the price choice on a non-freight gap even when proof lists cells", async () => {
  const reviewed = quoteFreightPriceChoiceDetail(["F2", "F4"]);
  reviewed.open_gaps[0].concept = "quote_tax";
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  (approveFormulaGuidance as jest.Mock).mockResolvedValue({ status: "ok" });
  render(<AssignmentPanel linkedRunId="run-1" />);

  const form = await screen.findByTestId("assignment-formula-guidance-doc");
  fillQuoteFreightGuidance(form);
  expect(within(form).queryByLabelText("Price cell")).not.toBeInTheDocument();
  expect(within(form).queryByLabelText("Price treatment")).not.toBeInTheDocument();
  const approve = within(form).getByRole("button", {
    name: "Approve formula guidance",
  });
  await waitFor(() => expect(approve).toBeEnabled());
  fireEvent.click(approve);
  await waitFor(() => expect(approveFormulaGuidance).toHaveBeenCalledTimes(1));
  const payload = (approveFormulaGuidance as jest.Mock).mock.calls[0][1];
  expect(payload).not.toHaveProperty("price_cell");
  expect(payload).not.toHaveProperty("price_treatment");
});

test("quote freight guidance defaults to ask each time and omits both price fields", async () => {
  const reviewed = quoteFreightPriceChoiceDetail(["F2", "F4"]);
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  (approveFormulaGuidance as jest.Mock).mockResolvedValue({ status: "ok" });
  render(<AssignmentPanel linkedRunId="run-1" />);

  const form = await screen.findByTestId("assignment-formula-guidance-doc");
  fillQuoteFreightGuidance(form);
  const priceCell = within(form).getByLabelText("Price cell");
  const priceTreatment = within(form).getByLabelText("Price treatment");
  expect(priceCell).toHaveValue("");
  expect(priceTreatment).toHaveValue("");
  expect(within(priceCell).getAllByRole("option").map((option) => option.textContent))
    .toEqual(["Ask each time (default)", "F2", "F4"]);
  expect(within(priceTreatment).getAllByRole("option").map((option) => option.textContent))
    .toEqual(["Ask each time (default)", "Included", "Separate"]);
  const help = within(form).getByTestId("assignment-formula-price-treatment-help");
  expect(help).toHaveTextContent(/future matching prices/i);
  expect(help).toHaveTextContent(/independent of the estimate/i);
  expect(within(form).queryByTestId("assignment-formula-price-treatment-error"))
    .not.toBeInTheDocument();
  const approve = within(form).getByRole("button", {
    name: "Approve formula guidance",
  });
  await waitFor(() => expect(approve).toBeEnabled());
  fireEvent.click(approve);
  await waitFor(() => expect(approveFormulaGuidance).toHaveBeenCalledTimes(1));
  const payload = (approveFormulaGuidance as jest.Mock).mock.calls[0][1];
  expect(payload).not.toHaveProperty("price_cell");
  expect(payload).not.toHaveProperty("price_treatment");
});

test.each([
  ["included", false],
  ["separate", true],
] as const)(
  "quote freight guidance submits explicit paired %s treatment independently of the estimate label",
  async (treatment, labelEstimate) => {
    const reviewed = quoteFreightPriceChoiceDetail([
      "F2", "F4", "F2", "Prices!F9", "A0", "F4",
    ]);
    (getAssignment as jest.Mock).mockResolvedValue(reviewed);
    (approveFormulaGuidance as jest.Mock).mockResolvedValue({ status: "ok" });
    render(<AssignmentPanel linkedRunId="run-1" />);

    const form = await screen.findByTestId("assignment-formula-guidance-doc");
    fillQuoteFreightGuidance(form);
    const priceCell = within(form).getByLabelText("Price cell");
    const priceTreatment = within(form).getByLabelText("Price treatment");
    const approve = within(form).getByRole("button", {
      name: "Approve formula guidance",
    });
    await waitFor(() => expect(approve).toBeEnabled());

    fireEvent.change(priceCell, { target: { value: "F4" } });
    expect(approve).toBeDisabled();
    const error = within(form).getByTestId("assignment-formula-price-treatment-error");
    expect(error).toHaveTextContent(/Choose both/i);
    expect(priceTreatment).toHaveAccessibleDescription(/future matching prices/i);
    expect(priceTreatment).toHaveAccessibleDescription(/Choose both/i);
    fireEvent.change(priceCell, { target: { value: "" } });
    expect(within(form).queryByTestId("assignment-formula-price-treatment-error"))
      .not.toBeInTheDocument();
    fireEvent.change(priceTreatment, { target: { value: treatment } });
    expect(approve).toBeDisabled();
    expect(within(form).getByTestId("assignment-formula-price-treatment-error"))
      .toBeVisible();
    fireEvent.change(priceCell, { target: { value: "F4" } });
    expect(approve).toBeEnabled();
    expect(within(form).queryByTestId("assignment-formula-price-treatment-error"))
      .not.toBeInTheDocument();
    expect(priceCell).toHaveValue("F4");
    expect(priceTreatment).toHaveValue(treatment);

    if (labelEstimate) {
      fireEvent.click(within(form).getByLabelText(
        "Label freight as an estimate in quotes and replies",
      ));
      expect(priceCell).toHaveValue("F4");
      expect(priceTreatment).toHaveValue(treatment);
      expect(approve).toBeEnabled();
    }
    fireEvent.click(approve);
    await waitFor(() => expect(approveFormulaGuidance).toHaveBeenCalledTimes(1));
    expect(approveFormulaGuidance).toHaveBeenCalledWith("run-1", {
      source_step_id: "doc", task: "quote", category: "machinery",
      measurement_cell: "M4", unit: "lb", maximum: "500",
      output_currency: "CAD", output_role: "freight_amount",
      expected_task_version: 7,
      ...(labelEstimate ? { freight_status: "estimate" } : {}),
      price_cell: "F4",
      price_treatment: treatment,
    });
    const payload = (approveFormulaGuidance as jest.Mock).mock.calls[0][1];
    expect(payload.price_cell).toBe("F4");
    expect(payload.price_treatment).toBe(treatment);
  },
);

test("quote freight price treatment clears on scope and evidence changes, and is hidden for unsupported task or replenishment", async () => {
  let current: any = quoteFreightPriceChoiceDetail(["F2", "F4"]);
  (getAssignment as jest.Mock).mockImplementation(async () => current);
  render(<AssignmentPanel linkedRunId="run-1" />);

  const form = await screen.findByTestId("assignment-formula-guidance-doc");
  fillQuoteFreightGuidance(form);
  const priceCell = () => within(form).getByLabelText("Price cell");
  const priceTreatment = () => within(form).getByLabelText("Price treatment");
  fireEvent.change(priceCell(), { target: { value: "F4" } });
  fireEvent.change(priceTreatment(), { target: { value: "separate" } });
  expect(priceCell()).toHaveValue("F4");
  expect(priceTreatment()).toHaveValue("separate");

  fireEvent.click(within(form).getByLabelText(
    "Label freight as an estimate in quotes and replies",
  ));
  expect(priceCell()).toHaveValue("F4");
  expect(priceTreatment()).toHaveValue("separate");

  fireEvent.change(within(form).getByLabelText("Task label"), {
    target: { value: "quote updated" },
  });
  await waitFor(() => expect(within(form).queryByTestId(
    "assignment-formula-price-choice-doc",
  )).not.toBeInTheDocument());
  expect(within(form).queryByLabelText("Price cell")).not.toBeInTheDocument();
  expect(within(form).queryByLabelText("Price treatment")).not.toBeInTheDocument();
  expect(within(form).getByRole("button", { name: "Approve formula guidance" }))
    .toBeEnabled();

  fireEvent.change(within(form).getByLabelText("Task label"), {
    target: { value: "quote" },
  });
  expect(priceCell()).toHaveValue("");
  expect(priceTreatment()).toHaveValue("");
  fireEvent.change(priceCell(), { target: { value: "F4" } });
  fireEvent.change(priceTreatment(), { target: { value: "included" } });
  expect(priceCell()).toHaveValue("F4");
  expect(priceTreatment()).toHaveValue("included");

  current = quoteFreightPriceChoiceDetail(["F2"]);
  current.assignment.steps[0].formula_proof.cell = "Rates!R5";
  current.assignment.steps[0].formula_proof.computation = "101.0";
  fireEvent.click(screen.getByLabelText("Refresh assignments"));
  await waitFor(() => expect(
    within(form).getByTestId("assignment-formula-evidence"),
  ).toHaveTextContent("Rates!R5"));
  await waitFor(() => expect(priceCell()).toHaveValue(""));
  expect(priceTreatment()).toHaveValue("");
  expect(within(priceCell()).getAllByRole("option").map((option) => option.textContent))
    .toEqual(["Ask each time (default)", "F2"]);

  fireEvent.change(within(form).getByLabelText("Output role"), {
    target: { value: "replenishment_quantity" },
  });
  expect(within(form).queryByLabelText("Price cell")).not.toBeInTheDocument();
  expect(within(form).queryByLabelText("Price treatment")).not.toBeInTheDocument();
  fireEvent.change(within(form).getByLabelText("Output role"), {
    target: { value: "freight_amount" },
  });
  expect(priceCell()).toHaveValue("");
  expect(priceTreatment()).toHaveValue("");
  expect(within(form).queryByTestId("assignment-formula-price-choice-doc"))
    .toBeInTheDocument();
});

test.each(["  QUOTE  ", "\tQuote\t"])(
  "quote freight price choice recognizes normalized quote task %p",
  async (task) => {
    const reviewed = quoteFreightPriceChoiceDetail(["F2", "F4"]);
    (getAssignment as jest.Mock).mockResolvedValue(reviewed);
    (approveFormulaGuidance as jest.Mock).mockResolvedValue({ status: "ok" });
    render(<AssignmentPanel linkedRunId="run-1" />);

    const form = await screen.findByTestId("assignment-formula-guidance-doc");
    fillQuoteFreightGuidance(form);
    fireEvent.change(within(form).getByLabelText("Task label"), {
      target: { value: task },
    });
    expect(within(form).getByTestId("assignment-formula-price-choice-doc"))
      .toBeInTheDocument();
    const priceCell = within(form).getByLabelText("Price cell");
    const priceTreatment = within(form).getByLabelText("Price treatment");
    expect(priceCell).toHaveValue("");
    expect(priceTreatment).toHaveValue("");
    fireEvent.change(priceCell, { target: { value: "F2" } });
    fireEvent.change(priceTreatment, { target: { value: "included" } });
    const approve = within(form).getByRole("button", {
      name: "Approve formula guidance",
    });
    await waitFor(() => expect(approve).toBeEnabled());
    fireEvent.click(approve);
    await waitFor(() => expect(approveFormulaGuidance).toHaveBeenCalledTimes(1));
    const payload = (approveFormulaGuidance as jest.Mock).mock.calls[0][1];
    expect(payload.task).toBe(task);
    expect(payload.price_cell).toBe("F2");
    expect(payload.price_treatment).toBe("included");
  },
);

test("quote freight guidance omits stale price treatment when the task changes to unsupported after opting in", async () => {
  const reviewed = quoteFreightPriceChoiceDetail(["F2", "F4"]);
  (getAssignment as jest.Mock).mockResolvedValue(reviewed);
  (approveFormulaGuidance as jest.Mock).mockResolvedValue({ status: "ok" });
  render(<AssignmentPanel linkedRunId="run-1" />);

  const form = await screen.findByTestId("assignment-formula-guidance-doc");
  fillQuoteFreightGuidance(form);
  const priceCell = within(form).getByLabelText("Price cell");
  const priceTreatment = within(form).getByLabelText("Price treatment");
  fireEvent.change(priceCell, { target: { value: "F4" } });
  fireEvent.change(priceTreatment, { target: { value: "separate" } });
  expect(priceCell).toHaveValue("F4");
  expect(priceTreatment).toHaveValue("separate");

  fireEvent.change(within(form).getByLabelText("Task label"), {
    target: { value: "invoice" },
  });
  await waitFor(() => expect(within(form).queryByTestId(
    "assignment-formula-price-choice-doc",
  )).not.toBeInTheDocument());
  expect(within(form).queryByLabelText("Price cell")).not.toBeInTheDocument();
  expect(within(form).queryByLabelText("Price treatment")).not.toBeInTheDocument();

  const approve = within(form).getByRole("button", {
    name: "Approve formula guidance",
  });
  expect(approve).toBeEnabled();
  fireEvent.click(approve);
  await waitFor(() => expect(approveFormulaGuidance).toHaveBeenCalledTimes(1));
  const payload = (approveFormulaGuidance as jest.Mock).mock.calls[0][1];
  expect(payload.task).toBe("invoice");
  expect(payload.output_role).toBe("freight_amount");
  expect(payload).not.toHaveProperty("price_cell");
  expect(payload).not.toHaveProperty("price_treatment");
  await screen.findByText("Formula guidance saved.");

  fireEvent.change(within(form).getByLabelText("Task label"), {
    target: { value: "quote" },
  });
  expect(within(form).getByLabelText("Price cell")).toHaveValue("");
  expect(within(form).getByLabelText("Price treatment")).toHaveValue("");
});

function quoteItemCorrectionDetail(
  extraGaps: Record<string, unknown>[] = [],
) {
  const gapped = JSON.parse(JSON.stringify(detail));
  gapped.open_gaps = [
    {
      question_id: "q-item",
      question: "Which item IDs should the corrected quote use?",
      reason:
        "One requested item is missing and one item ID appears more than once.",
      kind: "business_decision",
      concept: "quote_item",
      next_retrieval: "check the source item column",
      resolver: "owner",
      inputs: {
        missing_items: ["MISSING-1"],
        duplicate_items: ["DUP-1"],
      },
    },
    ...extraGaps,
  ];
  return gapped;
}

test("quote item business decision submits edited and source-corrected IDs together once", async () => {
  const gapped = quoteItemCorrectionDetail();
  const resolved = JSON.parse(JSON.stringify(gapped));
  resolved.open_gaps = [];
  (getAssignment as jest.Mock)
    .mockResolvedValueOnce(gapped)
    .mockResolvedValue(resolved);
  let resolveGap!: (value: any) => void;
  (resolveAssignmentGap as jest.Mock).mockReturnValueOnce(
    new Promise((resolve) => {
      resolveGap = resolve;
    }),
  );
  render(<AssignmentPanel linkedRunId="run-1" />);
  const gap = await waitFor(() => {
    const node = document.getElementById("assignment-question-q-item");
    expect(node).not.toBeNull();
    return node as HTMLElement;
  });

  expect(gap).toHaveTextContent("Which item IDs should the corrected quote use?");
  expect(gap).toHaveTextContent(
    "One requested item is missing and one item ID appears more than once.",
  );
  expect(gap).toHaveTextContent("check the source item column");
  expect(gap).toHaveTextContent("Resolver: owner");
  expect(within(gap).getByText("Missing item IDs")).toBeVisible();
  expect(within(gap).getByText("Duplicate item IDs")).toBeVisible();

  const missing = within(gap).getByLabelText("MISSING-1") as HTMLInputElement;
  const duplicate = within(gap).getByLabelText("DUP-1") as HTMLInputElement;
  expect(missing).toHaveValue("MISSING-1");
  expect(duplicate).toHaveValue("DUP-1");
  expect(within(gap).queryByLabelText("Gap answer")).not.toBeInTheDocument();
  const submit = within(gap).getByTestId("assignment-quote-item-submit");
  expect(submit).toBeDisabled();
  expect(resolveAssignmentGap).not.toHaveBeenCalled();

  fireEvent.change(missing, { target: { value: "FOUND-1" } });
  expect(submit).toBeEnabled();
  fireEvent.click(submit);
  fireEvent.click(submit);
  await waitFor(() => expect(resolveAssignmentGap).toHaveBeenCalledTimes(1));
  expect(resolveAssignmentGap).toHaveBeenCalledWith(
    "run-1",
    "q-item",
    "",
    "",
    { "MISSING-1": "FOUND-1", "DUP-1": "DUP-1" },
  );
  expect(submit).toBeDisabled();

  await act(async () => {
    resolveGap(resolved);
  });
  await waitFor(() =>
    expect(document.getElementById("assignment-question-q-item")).toBeNull(),
  );
  expect(resolveAssignmentGap).toHaveBeenCalledTimes(1);
});

test("quote item correction keeps edits and shows the server error until retry succeeds", async () => {
  const gapped = quoteItemCorrectionDetail();
  const resolved = JSON.parse(JSON.stringify(gapped));
  resolved.open_gaps = [];
  (getAssignment as jest.Mock)
    .mockResolvedValueOnce(gapped)
    .mockResolvedValue(resolved);
  (resolveAssignmentGap as jest.Mock).mockRejectedValueOnce({
    response: {
      status: 422,
      data: { detail: "The corrected item ID is still missing from the source." },
    },
  });
  render(<AssignmentPanel linkedRunId="run-1" />);
  const gap = await waitFor(() => {
    const node = document.getElementById("assignment-question-q-item");
    expect(node).not.toBeNull();
    return node as HTMLElement;
  });
  const missing = within(gap).getByLabelText("MISSING-1") as HTMLInputElement;
  const duplicate = within(gap).getByLabelText("DUP-1") as HTMLInputElement;
  fireEvent.change(missing, { target: { value: "STILL-WRONG" } });
  fireEvent.click(within(gap).getByTestId("assignment-quote-item-submit"));

  await screen.findByText(
    "The corrected item ID is still missing from the source.",
  );
  expect(resolveAssignmentGap).toHaveBeenCalledTimes(1);
  expect(resolveAssignmentGap).toHaveBeenLastCalledWith(
    "run-1",
    "q-item",
    "",
    "",
    { "MISSING-1": "STILL-WRONG", "DUP-1": "DUP-1" },
  );
  expect(missing).toHaveValue("STILL-WRONG");
  expect(duplicate).toHaveValue("DUP-1");
  const retry = within(gap).getByTestId("assignment-quote-item-submit");
  expect(retry).toBeEnabled();

  fireEvent.change(missing, { target: { value: "FOUND-1" } });
  fireEvent.click(retry);
  await waitFor(() => expect(resolveAssignmentGap).toHaveBeenCalledTimes(2));
  expect(resolveAssignmentGap).toHaveBeenLastCalledWith(
    "run-1",
    "q-item",
    "",
    "",
    { "MISSING-1": "FOUND-1", "DUP-1": "DUP-1" },
  );
  await waitFor(() =>
    expect(document.getElementById("assignment-question-q-item")).toBeNull(),
  );
  expect(
    screen.queryByText("The corrected item ID is still missing from the source."),
  ).not.toBeInTheDocument();
});

test("quote item correction checks unchanged IDs once and keeps the edit button disabled", async () => {
  const gapped = quoteItemCorrectionDetail();
  const resolved = JSON.parse(JSON.stringify(gapped));
  resolved.open_gaps = [];
  (getAssignment as jest.Mock)
    .mockResolvedValueOnce(gapped)
    .mockResolvedValue(resolved);
  let resolveGap!: (value: any) => void;
  (resolveAssignmentGap as jest.Mock).mockReturnValueOnce(
    new Promise((resolve) => {
      resolveGap = resolve;
    }),
  );
  render(<AssignmentPanel linkedRunId="run-1" />);
  const gap = await waitFor(() => {
    const node = document.getElementById("assignment-question-q-item");
    expect(node).not.toBeNull();
    return node as HTMLElement;
  });

  const missing = within(gap).getByLabelText("MISSING-1") as HTMLInputElement;
  const duplicate = within(gap).getByLabelText("DUP-1") as HTMLInputElement;
  const editButton = within(gap).getByTestId("assignment-quote-item-submit");
  const checkButton = within(gap).getByTestId(
    "assignment-quote-item-check-unchanged",
  );
  expect(editButton).toBeDisabled();
  expect(checkButton).toBeEnabled();

  fireEvent.change(missing, { target: { value: "  " } });
  expect(checkButton).toBeDisabled();
  expect(editButton).toBeDisabled();

  fireEvent.change(missing, { target: { value: "MISSING-1" } });
  expect(checkButton).toBeEnabled();
  expect(editButton).toBeDisabled();

  fireEvent.change(missing, { target: { value: "FOUND-1" } });
  expect(checkButton).toBeDisabled();
  expect(editButton).toBeEnabled();

  fireEvent.change(missing, { target: { value: "MISSING-1" } });
  expect(checkButton).toBeEnabled();
  expect(editButton).toBeDisabled();

  fireEvent.click(checkButton);
  fireEvent.click(checkButton);
  fireEvent.click(editButton);
  await waitFor(() => expect(resolveAssignmentGap).toHaveBeenCalledTimes(1));
  expect(resolveAssignmentGap).toHaveBeenCalledWith(
    "run-1",
    "q-item",
    "",
    "",
    { "MISSING-1": "MISSING-1", "DUP-1": "DUP-1" },
  );
  expect(checkButton).toBeDisabled();
  expect(editButton).toBeDisabled();
  expect(missing).toBeDisabled();
  expect(duplicate).toBeDisabled();

  await act(async () => {
    resolveGap(resolved);
  });
  await waitFor(() =>
    expect(document.getElementById("assignment-question-q-item")).toBeNull(),
  );
  expect(resolveAssignmentGap).toHaveBeenCalledTimes(1);
});

test("quote item correction leaves plain quote_item and other mentor answers unchanged", async () => {
  const gapped = quoteItemCorrectionDetail([
    {
      question_id: "q-item-plain",
      question: "What item description should the quote show?",
      reason: "The description needs a mentor answer.",
      kind: "business_decision",
      concept: "quote_item",
      inputs: { note: "plain answer" },
    },
    {
      question_id: "q-other",
      question: "What note should appear on the quote?",
      reason: "The note needs a mentor answer.",
      kind: "business_decision",
      concept: "quote_note",
      inputs: {
        missing_items: ["NOT-APPLICABLE"],
        duplicate_items: [],
      },
    },
  ]);
  (getAssignment as jest.Mock).mockResolvedValue(gapped);
  render(<AssignmentPanel linkedRunId="run-1" />);
  await screen.findByTestId("assignment-quote-item-correction");
  expect(screen.getAllByTestId("assignment-quote-item-correction"))
    .toHaveLength(1);

  const plain = document.getElementById(
    "assignment-question-q-item-plain",
  ) as HTMLElement;
  const other = document.getElementById(
    "assignment-question-q-other",
  ) as HTMLElement;
  expect(plain).not.toBeNull();
  expect(other).not.toBeNull();
  expect(within(plain).queryByTestId("assignment-quote-item-correction"))
    .not.toBeInTheDocument();
  expect(within(other).queryByTestId("assignment-quote-item-correction"))
    .not.toBeInTheDocument();
  expect(within(plain).getByLabelText("Gap answer")).toBeVisible();
  expect(within(other).getByLabelText("Gap answer")).toBeVisible();
  expect(within(other).queryByLabelText("NOT-APPLICABLE"))
    .not.toBeInTheDocument();

  fireEvent.change(within(plain).getByLabelText("Gap answer"), {
    target: { value: "Blue widget" },
  });
  fireEvent.click(within(plain).getByRole("button", {
    name: /Resolve gap: What item description should the quote show/i,
  }));
  await waitFor(() => expect(resolveAssignmentGap).toHaveBeenCalledWith(
    "run-1", "q-item-plain", "Blue widget",
  ));

  fireEvent.change(within(other).getByLabelText("Gap answer"), {
    target: { value: "Handle with care" },
  });
  fireEvent.click(within(other).getByRole("button", {
    name: /Resolve gap: What note should appear on the quote/i,
  }));
  await waitFor(() => expect(resolveAssignmentGap).toHaveBeenCalledWith(
    "run-1", "q-other", "Handle with care",
  ));
  expect(resolveAssignmentGap).toHaveBeenCalledTimes(2);
});

test("quote item correction submits replacements for all 51 affected IDs", async () => {
  const gapped = quoteItemCorrectionDetail();
  const missingItems = Array.from(
    { length: 51 },
    (_, index) => `MISSING-${index + 1}`,
  );
  gapped.open_gaps[0].inputs = {
    missing_items: missingItems,
    duplicate_items: [],
  };
  const resolved = JSON.parse(JSON.stringify(gapped));
  resolved.open_gaps = [];
  (getAssignment as jest.Mock)
    .mockResolvedValueOnce(gapped)
    .mockResolvedValue(resolved);
  render(<AssignmentPanel linkedRunId="run-1" />);
  const gap = await waitFor(() => {
    const node = document.getElementById("assignment-question-q-item");
    expect(node).not.toBeNull();
    return node as HTMLElement;
  });

  expect(within(gap).getAllByPlaceholderText("Corrected item ID")).toHaveLength(51);
  const last = within(gap).getByLabelText("MISSING-51") as HTMLInputElement;
  expect(last).toBeVisible();
  expect(last).toHaveValue("MISSING-51");
  expect(within(gap).getByTestId("assignment-quote-item-missing-50")).toBe(last);

  const replacements = Object.fromEntries(
    missingItems.map((id, index) => [id, `FOUND-${index + 1}`]),
  );
  for (const [itemId, replacement] of Object.entries(replacements)) {
    fireEvent.change(within(gap).getByLabelText(itemId), {
      target: { value: replacement },
    });
  }
  fireEvent.click(within(gap).getByTestId("assignment-quote-item-submit"));
  await waitFor(() => expect(resolveAssignmentGap).toHaveBeenCalledTimes(1));
  expect(resolveAssignmentGap).toHaveBeenCalledWith(
    "run-1",
    "q-item",
    "",
    "",
    replacements,
  );
});

test("noncatalog email draft task rules start collapsed and stay editable with a persistent active indicator", async () => {
  const user = userEvent.setup();
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");
  expect(screen.getByText("New assignment")).toBeInTheDocument();

  fireEvent.change(screen.getByTestId("assignment-deliverable-kind"), {
    target: { value: "email_draft" },
  });

  const summary = screen.getByText("Task rules (optional)").closest("summary");
  const rules = summary?.closest("details") ?? null;
  if (!summary || !rules) {
    throw new Error("Task rules disclosure not found");
  }
  expect(rules).not.toHaveAttribute("open");
  expect(
    screen.queryByTestId("assignment-task-rules-active"),
  ).not.toBeInTheDocument();

  const terms = screen.getByTestId("assignment-teaching-terms-input");
  const qualification = screen.getByTestId("assignment-qualification-input");
  const taskScope = screen.getByTestId("assignment-task-scope-input");
  expect(rules).toContainElement(terms);
  expect(rules).toContainElement(qualification);
  expect(rules).toContainElement(taskScope);
  expect(terms).not.toBeVisible();
  expect(qualification).not.toBeVisible();
  expect(taskScope).not.toBeVisible();

  await user.click(summary);
  expect(rules).toHaveAttribute("open");
  expect(terms).toBeVisible();
  expect(qualification).toBeVisible();
  expect(taskScope).toBeVisible();
  expect(screen.getByLabelText("Teaching terms")).toBe(terms);
  expect(screen.getByText("Teaching terms")).toBeInTheDocument();

  await user.type(terms, '{{"currency":"USD"}');
  expect(rules).toHaveAttribute("open");
  expect(screen.getByTestId("assignment-task-rules-active")).toBeVisible();
  expect(screen.getByTestId("assignment-task-rules-active")).toHaveTextContent(
    "Active",
  );

  await user.type(qualification, "Licensed contractor");
  await user.type(taskScope, "Roof repair");
  expect(terms).toHaveValue('{"currency":"USD"}');
  expect(qualification).toHaveValue("Licensed contractor");
  expect(taskScope).toHaveValue("Roof repair");
  expect(rules).toHaveAttribute("open");
  expect(screen.getByTestId("assignment-task-rules-active")).toBeVisible();

  await user.click(summary);
  expect(rules).not.toHaveAttribute("open");
  expect(terms).not.toBeVisible();
  expect(qualification).not.toBeVisible();
  expect(taskScope).not.toBeVisible();
  expect(screen.getByTestId("assignment-task-rules-active")).toBeVisible();
  expect(screen.getByTestId("assignment-task-rules-active")).toHaveTextContent(
    "Active",
  );

  await user.click(summary);
  expect(rules).toHaveAttribute("open");
  expect(terms).toBeVisible();
  expect(qualification).toBeVisible();
  expect(taskScope).toBeVisible();
  expect(terms).toHaveValue('{"currency":"USD"}');
  expect(qualification).toHaveValue("Licensed contractor");
  expect(taskScope).toHaveValue("Roof repair");
  expect(screen.getByTestId("assignment-task-rules-active")).toBeVisible();
});

test("deliverable and calculation selects wrap in narrow drawers and sit side by side when space allows", async () => {
  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-start");

  const kind = screen.getByTestId("assignment-deliverable-kind");
  const measure = screen.getByTestId("assignment-measure-select");
  expect(kind.parentElement).toHaveClass("flex", "flex-wrap", "gap-2");
  expect(kind.parentElement).not.toHaveClass("flex-col", "sm:flex-row");
  expect(measure.parentElement).toBe(kind.parentElement);
  for (const select of [kind, measure]) {
    expect(select).toHaveClass(
      "min-h-11",
      "w-full",
      "min-w-0",
      "flex-[1_1_15rem]",
      "text-base",
    );
    expect(select).not.toHaveClass("sm:flex-1", "flex-1");
  }

  fireEvent.change(kind, { target: { value: "document_reply" } });
  const quoteMode = screen.getByTestId("assignment-quote-mode-select");
  expect(quoteMode.parentElement).toBe(kind.parentElement);
  expect(quoteMode).toHaveClass(
    "min-h-11",
    "w-full",
    "min-w-0",
    "flex-[1_1_15rem]",
    "text-base",
  );
  expect(quoteMode).not.toHaveClass("sm:flex-1", "flex-1");
  expect(
    screen.getByRole("option", { name: "Quote line items" }),
  ).toBeInTheDocument();
});

test("mentor research sends only the explicit public query and reloads cited evidence", async () => {
  const before = reviewedFormulaDetail();
  before.can_research_questions = true;
  before.open_gaps = [{
    question_id: "q-research",
    question: "Which public guide applies to this private task?",
    kind: "business_decision",
    concept: "source_research",
  }];
  const after = JSON.parse(JSON.stringify(before));
  after.task_version = 8;
  after.open_gaps[0].research_evidence = [{
    status: "sources_found",
    sources: [{
      url: "https://example.org/public-guide",
      title: "Public guide",
      publisher_host: "example.org",
      excerpt: "Evidence from the public guide.",
      published_date: "2026-01-15",
    }],
  }];
  (getAssignment as jest.Mock).mockResolvedValue(before);
  (submitQuestionResearch as jest.Mock).mockImplementation(async () => {
    (getAssignment as jest.Mock).mockResolvedValue(after);
  });

  render(<AssignmentPanel linkedRunId="run-1" />);
  fireEvent.click(await screen.findByText("Research with sources", { exact: true }));
  const query = await screen.findByRole("searchbox", { name: "Search terms" });
  expect(query).toHaveValue("");
  expect(submitQuestionResearch).not.toHaveBeenCalled();
  fireEvent.change(query, { target: { value: "public guide" } });
  fireEvent.click(screen.getByRole("button", { name: "Search", exact: true }));
  await waitFor(() => expect(submitQuestionResearch).toHaveBeenCalledWith(
    "run-1", "q-research", "public guide", 7,
  ));
  expect(await screen.findByText("Public guide", { exact: true })).toHaveAttribute(
    "href", "https://example.org/public-guide",
  );
  expect(resolveAssignmentGap).not.toHaveBeenCalled();
  expect(approveFormulaGuidance).not.toHaveBeenCalled();
});

test("mentor sees retained citations in place after the latest research attempt is unavailable", async () => {
  const detail = reviewedFormulaDetail();
  detail.can_research_questions = true;
  detail.open_gaps = [{
    question_id: "q-research",
    question: "Which public guide applies?",
    kind: "business_decision",
    concept: "source_research",
    research_evidence: [
      {
        status: "sources_found",
        attached_at: "2026-02-03T09:15:00Z",
        sources: [{
          url: "https://example.org/guide",
          title: "Earlier public guide",
          publisher_host: "example.org",
          excerpt: "The earlier evidence still applies to the review.",
          published_date: "2025-01-20",
        }],
      },
      {
        status: "sources_found",
        attached_at: "2026-03-12T16:40:00Z",
        sources: [{
          url: "https://example.org/revision",
          title: "Newer earlier guide",
          publisher_host: "example.org",
          excerpt: "The newer evidence also applies to the review.",
          published_date: "2025-11-05",
        }, {
          url: "https://example.org/companion",
          title: "Companion guide",
          publisher_host: "example.org",
          excerpt: "A companion source from the same attempt.",
          published_date: "2025-11-06",
        }],
      },
      {
        status: "unavailable",
        attached_at: "2026-04-10T08:45:00.123456+00:00",
        sources: [],
      },
    ],
  }];
  (getAssignment as jest.Mock).mockResolvedValue(detail);

  render(<AssignmentPanel linkedRunId="run-1" />);
  fireEvent.click(await screen.findByText("Research with sources", { exact: true }));
  expect(await screen.findByText(/Public research is unavailable/)).toBeVisible();

  const unavailable = screen.getByText(/Public research is unavailable/);
  expect(unavailable).toHaveTextContent(/check earlier evidence/i);
  expect(unavailable).toHaveTextContent(/ask an administrator to check Tavily if this persists/i);
  expect(within(unavailable).getByText("Saved 2026-04-10 08:45 UTC"))
    .toHaveAttribute("datetime", "2026-04-10T08:45:00.123456+00:00");
  expect(within(unavailable).queryByText(/try again|retry/i)).toBeNull();

  const advisory = screen.getByText(/excerpts may disagree\. check the original sources before deciding\./i);
  expect(advisory).toBeVisible();
  expect(advisory).toHaveTextContent(/Excerpts may disagree\. Check the original sources before deciding\./);

  const earlier = screen.getByText("Earlier sources", { exact: true }).closest("details");
  expect(earlier).not.toHaveAttribute("open");
  earlier!.open = true;
  expect(within(earlier!).getByRole("link", { name: "Earlier public guide" }))
    .toHaveAttribute("href", "https://example.org/guide");

  expect(within(earlier!).getAllByRole("link").map((link) => link.textContent)).toEqual([
    "Newer earlier guide",
    "Companion guide",
    "Earlier public guide",
  ]);
  expect(within(earlier!).getByText("Saved 2026-03-12 16:40 UTC"))
    .toHaveAttribute("datetime", "2026-03-12T16:40:00Z");
  expect(within(earlier!).getByText("Saved 2026-02-03 09:15 UTC"))
    .toHaveAttribute("datetime", "2026-02-03T09:15:00Z");
  expect(within(earlier!).getByText("2025-11-05", { selector: "time" }))
    .toHaveAttribute("datetime", "2025-11-05");
  expect(within(earlier!).getByText("2025-01-20", { selector: "time" }))
    .toHaveAttribute("datetime", "2025-01-20");
  expect(within(earlier!).getByText("2025-11-05", { selector: "time" }).parentElement)
    .toHaveTextContent(/Published/);
  expect(within(earlier!).getByText("2025-01-20", { selector: "time" }).parentElement)
    .toHaveTextContent(/Published/);

  expect(screen.queryByText(/Searching public sources/)).toBeNull();
  expect(screen.getByRole("button", { name: "Search" })).toBeDisabled();
  expect(getAssignment).toHaveBeenCalledTimes(1);
  expect(resolveAssignmentGap).not.toHaveBeenCalled();
  expect(approveFormulaGuidance).not.toHaveBeenCalled();
  expect(submitQuestionResearch).not.toHaveBeenCalled();
});

test("shows the reviewed public query beside the existing approval action", async () => {
  const scoped = JSON.parse(JSON.stringify(detail));
  const step = scoped.assignment.steps.find(
    (item: { status: string }) => item.status === "awaiting_approval",
  );
  step.public_search_preview = {
    query: "Synthetic warranty terms for Model B",
    publisher_domain: "example.org",
  };
  (getAssignment as jest.Mock).mockResolvedValue(scoped);

  render(<AssignmentPanel linkedRunId="run-1" />);
  const preview = await screen.findByRole("region", { name: "Public search preview" });
  expect(within(preview).getByText(step.public_search_preview.query)).toBeVisible();
  expect(within(preview).getByText("example.org")).toBeVisible();
  expect(within(preview).getByText(/Approving sends these search terms/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Approve this payload" })).toBeVisible();
  expect(approveAssignmentStep).not.toHaveBeenCalled();
});

test("lets a reviewer inspect retained public citations without leaving the assignment", async () => {
  const scoped = JSON.parse(JSON.stringify(detail));
  scoped.assignment.steps.push({
    step_id: "completed-research",
    title: "Public search for citations",
    status: "applied",
    adapter: "external.research",
    public_search_evidence: {
      status: "sources_found",
      sources: [{
        title: "Published service guide",
        url: "https://example.org/guide",
        publisher_host: "example.org",
        excerpt: "The calibration procedure applies to model B.",
        published_date: "2026-10-06",
      }],
    },
  });
  (getAssignment as jest.Mock).mockResolvedValue(scoped);

  render(<AssignmentPanel linkedRunId="run-1" />);
  const disclosure = (await screen.findByText(/Read sources/)).closest("details")!;
  expect(disclosure).not.toHaveAttribute("open");
  disclosure.open = true;
  expect(within(disclosure).getByRole("link", { name: "Published service guide" }))
    .toHaveAttribute("href", "https://example.org/guide");
  expect(within(disclosure).getByText("2026-10-06")).toBeVisible();
  expect(within(disclosure).getByText(/calibration procedure applies/)).toBeVisible();
  expect(approveAssignmentStep).not.toHaveBeenCalled();
});

test("chat draft opens the employee-decides form with the exact objective and no side effects", async () => {
  const objective = "Draft a supplier response for the attached invoice";
  (apiClient.post as jest.Mock).mockImplementation(
    async (_url, request) => launchResult(request),
  );
  render(<AssignmentPanel chatDraft={{ objective, documentIds: [] }} />);

  const objectiveGroup = screen.getByTestId("assignment-chat-draft-objective");
  const objectiveInput = screen.getByTestId("assignment-objective-input");
  expect(objectiveInput).toHaveValue(objective);
  expect(within(objectiveGroup).getAllByRole("textbox")).toEqual([objectiveInput]);
  expect(screen.getAllByTestId("assignment-objective-input")).toHaveLength(1);
  expect(screen.getByTestId("assignment-employee-decides-checkbox"))
    .toBeChecked();
  await screen.findByTestId("assignment-source-checkbox-supplier-invoices");
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("chat draft selects no catalog source or employee by default", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-first",
    name: "First employee",
  }]);
  render(<AssignmentPanel chatDraft={{
    objective: "Draft with no attached documents",
    documentIds: [],
  }} />);

  const source = await screen.findByTestId(
    "assignment-source-checkbox-supplier-invoices",
  );
  await screen.findByRole("option", { name: /First employee/ });
  expect(source).not.toBeChecked();
  expect(screen.getByTestId("assignment-agent-select")).toHaveValue("");
  expect(screen.getByTestId("assignment-chat-draft-agent-notice"))
    .toHaveTextContent(/choose an employee/i);
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
});

test("chat draft requires explicit employee selection before starting", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([
    { id: "agent-first", name: "First employee" },
    { id: "agent-second", name: "Second employee" },
  ]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel chatDraft={{
    objective: "Draft a summary",
    documentIds: [],
  }} />);

  const employee = screen.getByTestId("assignment-agent-select");
  await screen.findByRole("option", { name: /First employee/ });
  expect(employee).toHaveValue("");
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  fireEvent.change(employee, { target: { value: "agent-second" } });
  await waitFor(() => expect(
    screen.getByTestId("assignment-start-button"),
  ).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/from-objective",
    expect.objectContaining({
      objective: "Draft a summary",
      agent_id: "agent-second",
    }),
    { timeout: 300000, retry: false },
  ));
});

test("chat draft respects a provided agentId over catalog order", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([
    { id: "agent-first", name: "First employee" },
    { id: "agent-provided", name: "Provided employee" },
  ]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel
    agentId="agent-provided"
    chatDraft={{ objective: "Draft a provided employee task", documentIds: [] }}
  />);

  await screen.findByRole("option", { name: /First employee/ });
  expect(screen.getByTestId("assignment-agent-select"))
    .toHaveValue("agent-provided");
  await waitFor(() => expect(
    screen.getByTestId("assignment-start-button"),
  ).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/from-objective",
    expect.objectContaining({
      objective: "Draft a provided employee task",
      agent_id: "agent-provided",
    }),
    { timeout: 300000, retry: false },
  ));
});

test("chat draft leaves an absent provided agentId unselected until explicit selection", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-first",
    name: "First employee",
  }]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel
    agentId="agent-missing"
    chatDraft={{ objective: "Draft for an absent employee", documentIds: [] }}
  />);

  await screen.findByRole("option", { name: /First employee/ });
  const employee = screen.getByTestId("assignment-agent-select");
  expect(employee).toHaveValue("");
  expect(screen.getByTestId("assignment-chat-draft-agent-notice"))
    .toHaveTextContent(/choose an employee/i);
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  fireEvent.change(employee, { target: { value: "agent-first" } });
  await waitFor(() => expect(
    screen.getByTestId("assignment-start-button"),
  ).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/from-objective",
    expect.objectContaining({
      objective: "Draft for an absent employee",
      agent_id: "agent-first",
    }),
    { timeout: 300000, retry: false },
  ));
});

test("chat draft keeps a cleared employee selection cleared after catalog retry", async () => {
  localStorage.removeItem("auth_token");
  localStorage.removeItem("token");
  (listAssignmentAgents as jest.Mock).mockResolvedValue([
    { id: "agent-provided", name: "Provided employee" },
    { id: "agent-first", name: "First employee" },
  ]);
  render(<AssignmentPanel
    agentId="agent-provided"
    chatDraft={{ objective: "Draft then clear employee", documentIds: [] }}
  />);

  await screen.findByRole("option", { name: /Provided employee/ });
  const employee = screen.getByTestId("assignment-agent-select");
  expect(employee).toHaveValue("agent-provided");
  fireEvent.change(employee, { target: { value: "" } });
  expect(employee).toHaveValue("");
  localStorage.setItem("auth_token", "test-session");
  await waitFor(() => expect(listAssignmentAgents).toHaveBeenCalledTimes(2), {
    timeout: 2000,
  });
  expect(employee).toHaveValue("");
  expect(screen.getByTestId("assignment-chat-draft-agent-notice"))
    .toHaveTextContent(/choose an employee/i);
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
});

test("chat draft preselects only unique exact document_id matches", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Service Desk",
  }]);
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "matched-doc",
      file_name: "renamed.xlsx",
      sheet: "Sheet1",
      kind: "workbook",
      source: "upload",
      external_id: "doc-1-sheet",
      source_version: "v1",
      document_id: "doc-1",
    },
    {
      dataset_name: "filename-lookalike",
      file_name: "doc-1",
      sheet: "Sheet1",
      kind: "workbook",
      source: "upload",
      external_id: "doc-2-sheet",
      source_version: "v1",
      document_id: "doc-2",
    },
    {
      dataset_name: "unrelated-doc",
      file_name: "unrelated.xlsx",
      sheet: "Sheet1",
      kind: "workbook",
      source: "upload",
      external_id: "doc-3-sheet",
      source_version: "v1",
      document_id: "doc-3",
    },
  ]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{ objective: "Use attached docs", documentIds: ["doc-1", "doc-3"] }}
  />);

  expect(listAssignmentSources).toHaveBeenCalledWith("", ["doc-1", "doc-3"]);
  expect(await screen.findByTestId("assignment-source-checkbox-renamed-xlsx"))
    .toBeChecked();
  expect(screen.getByTestId("assignment-source-checkbox-unrelated-xlsx"))
    .toBeChecked();
  expect(screen.getByTestId("assignment-source-checkbox-doc-1"))
    .not.toBeChecked();
  expect(screen.queryByTestId("assignment-chat-draft-document-error"))
    .not.toBeInTheDocument();
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/from-objective",
    expect.objectContaining({
      sources: [
        expect.objectContaining({
          document_id: "doc-1",
          dataset_name: "matched-doc",
        }),
        expect.objectContaining({
          document_id: "doc-3",
          dataset_name: "unrelated-doc",
        }),
      ],
    }),
    { timeout: 300000, retry: false },
  ));
});

test("chat draft matches a unique uploaded workbook sheet by source_document_id and hands off its dataset without document_id", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Service Desk",
  }]);
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "unique-upload-dataset",
      file_name: "renamed-upload.xlsx",
      sheet: "Catalog",
      kind: "workbook",
      source: "upload",
      external_id: "upload-doc-1-catalog",
      source_version: "v1",
      source_document_id: "doc-upload-1",
    },
    {
      dataset_name: "filename-lookalike",
      file_name: "doc-upload-1",
      sheet: "Catalog",
      kind: "workbook",
      source: "upload",
      external_id: "upload-doc-2-catalog",
      source_version: "v1",
      source_document_id: "doc-upload-2",
    },
    {
      dataset_name: "connector-lookalike",
      file_name: "doc-upload-1.xlsx",
      sheet: "Catalog",
      kind: "workbook",
      source: "onedrive",
      external_id: "drive-doc-1",
      source_version: "v1",
      source_document_id: "doc-upload-1",
      document_id: "drive-doc-1",
    },
    {
      dataset_name: "uploaded-csv-lookalike",
      file_name: "doc-upload-1.csv",
      sheet: "Catalog",
      kind: "dataset",
      source: "upload",
      external_id: "upload-csv-1",
      source_version: "v1",
      source_document_id: "doc-upload-1",
    },
  ]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{ objective: "Use the uploaded workbook", documentIds: ["doc-upload-1"] }}
  />);

  expect(await screen.findByTestId(
    "assignment-source-checkbox-renamed-upload-xlsx",
  )).toBeChecked();
  expect(screen.getByTestId("assignment-source-checkbox-doc-upload-1"))
    .not.toBeChecked();
  expect(screen.getByTestId("assignment-source-checkbox-doc-upload-1-xlsx"))
    .not.toBeChecked();
  expect(screen.getByTestId("assignment-source-checkbox-doc-upload-1-csv"))
    .not.toBeChecked();
  expect(screen.queryByTestId("assignment-chat-draft-document-error"))
    .not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-chat-draft-document-count"))
    .toHaveTextContent("1 selected document");
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/from-objective",
    expect.objectContaining({
      sources: [expect.objectContaining({
        kind: "workbook",
        dataset_name: "unique-upload-dataset",
        source: "upload",
        external_id: "upload-doc-1-catalog",
        source_version: "v1",
        sheet: "Catalog",
      })],
    }),
    { timeout: 300000, retry: false },
  ));
  const launch = (apiClient.post as jest.Mock).mock.calls.find(
    ([url]) => url === "/api/assignments/from-objective",
  );
  expect(launch?.[1].sources).toHaveLength(1);
  expect(launch?.[1].sources[0].document_id).toBeUndefined();
  expect(launch?.[1].sources[0]).not.toHaveProperty("source_document_id");
});

test("chat draft requires an explicit sheet choice for multi-sheet uploads and sends only the chosen dataset", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Service Desk",
  }]);
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "upload-sheet-one",
      file_name: "multi-sheet.xlsx",
      sheet: "Sheet1",
      kind: "workbook",
      source: "upload",
      external_id: "upload-doc-multi-sheet1",
      source_version: "v1",
      source_document_id: "doc-upload-multi",
    },
    {
      dataset_name: "upload-sheet-two",
      file_name: "multi-sheet.xlsx",
      sheet: "Sheet2",
      kind: "workbook",
      source: "upload",
      external_id: "upload-doc-multi-sheet2",
      source_version: "v1",
      source_document_id: "doc-upload-multi",
    },
    {
      dataset_name: "unique-upload",
      file_name: "unique.xlsx",
      sheet: "Data",
      kind: "workbook",
      source: "upload",
      external_id: "unique-upload-data",
      source_version: "v1",
      source_document_id: "doc-upload-unique",
    },
  ]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{
      objective: "Use one sheet from the upload",
      documentIds: ["doc-upload-multi", "doc-upload-unique"],
    }}
  />);

  const select = await screen.findByLabelText(
    "Choose sheet for multi-sheet.xlsx",
  ) as HTMLSelectElement;
  await screen.findByRole("option", { name: /Service Desk/ });
  expect(select).toHaveValue("");
  expect(within(select).getAllByRole("option")
    .map((option) => option.textContent)).toEqual([
    "Select a sheet",
    "multi-sheet.xlsx / Sheet1",
    "multi-sheet.xlsx / Sheet2",
  ]);
  expect(screen.queryByTestId("assignment-chat-draft-document-error"))
    .not.toBeInTheDocument();
  expect(await screen.findByTestId(
    "assignment-source-checkbox-unique-xlsx",
  )).toBeChecked();
  const sheetCheckboxes = screen.getAllByTestId(
    "assignment-source-checkbox-multi-sheet-xlsx",
  );
  expect(sheetCheckboxes).toHaveLength(2);
  for (const checkbox of sheetCheckboxes) expect(checkbox).not.toBeChecked();
  const start = screen.getByTestId("assignment-start-button");
  expect(start).toBeDisabled();
  expect(apiClient.post).not.toHaveBeenCalled();

  const sheetTwoKey = sourceOptionKey(
    "upload-sheet-two",
    "Sheet2",
    "upload",
    "upload-doc-multi-sheet2",
  );
  fireEvent.change(select, { target: { value: sheetTwoKey } });
  await waitFor(() => expect(start).toBeEnabled());
  expect(sheetCheckboxes[0]).not.toBeChecked();
  expect(sheetCheckboxes[1]).toBeChecked();
  fireEvent.click(start);
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/from-objective",
    expect.objectContaining({
      sources: expect.arrayContaining([
        expect.objectContaining({
          dataset_name: "upload-sheet-two",
          sheet: "Sheet2",
          kind: "workbook",
          source: "upload",
          external_id: "upload-doc-multi-sheet2",
          source_version: "v1",
        }),
        expect.objectContaining({
          dataset_name: "unique-upload",
          sheet: "Data",
          kind: "workbook",
          source: "upload",
          external_id: "unique-upload-data",
          source_version: "v1",
        }),
      ]),
    }),
    { timeout: 300000, retry: false },
  ));
  const launch = (apiClient.post as jest.Mock).mock.calls.find(
    ([url]) => url === "/api/assignments/from-objective",
  );
  expect(launch?.[1].sources).toHaveLength(2);
  expect(launch?.[1].sources.find(
    (source: any) => source.dataset_name === "upload-sheet-one",
  )).toBeUndefined();
  for (const source of launch?.[1].sources ?? []) {
    expect(source).not.toHaveProperty("source_document_id");
    expect(source).not.toHaveProperty("document_id");
  }
});

test("chat draft sheet choices clear on refresh and version change without substitution", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Service Desk",
  }]);
  const catalog = (version: string) => [
    {
      dataset_name: "upload-sheet-one",
      file_name: "multi-sheet.xlsx",
      sheet: "Sheet1",
      kind: "workbook",
      source: "upload",
      external_id: "upload-doc-multi-sheet1",
      source_version: version,
      source_document_id: "doc-upload-multi",
    },
    {
      dataset_name: "upload-sheet-two",
      file_name: "multi-sheet.xlsx",
      sheet: "Sheet2",
      kind: "workbook",
      source: "upload",
      external_id: "upload-doc-multi-sheet2",
      source_version: version,
      source_document_id: "doc-upload-multi",
    },
  ];
  (listAssignmentSources as jest.Mock)
    .mockResolvedValueOnce(catalog("v1"))
    .mockResolvedValueOnce(catalog("v2"))
    .mockResolvedValue(catalog("v2"));
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{
      objective: "Keep the sheet choice current",
      documentIds: ["doc-upload-multi"],
    }}
  />);

  await screen.findByRole("option", { name: /Service Desk/ });
  const selection = () => screen.getByLabelText(
    "Choose sheet for multi-sheet.xlsx",
  ) as HTMLSelectElement;
  const start = () => screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(selection()).toHaveValue(""));
  const taskOptions = screen.getByTestId(
    "assignment-chat-draft-options",
  ) as HTMLDetailsElement;
  taskOptions.open = true;
  const sheetOneKey = sourceOptionKey(
    "upload-sheet-one",
    "Sheet1",
    "upload",
    "upload-doc-multi-sheet1",
  );
  fireEvent.change(selection(), { target: { value: sheetOneKey } });
  await waitFor(() => expect(start()).toBeEnabled());

  fireEvent.click(screen.getByRole("button", { name: /refresh data/i }));
  await waitFor(() => expect(listAssignmentSources).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(selection()).toHaveValue(""));
  expect(start()).toBeDisabled();
  for (const checkbox of screen.getAllByTestId(
    "assignment-source-checkbox-multi-sheet-xlsx",
  )) expect(checkbox).not.toBeChecked();

  fireEvent.change(selection(), { target: { value: sheetOneKey } });
  await waitFor(() => expect(start()).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: /refresh data/i }));
  await waitFor(() => expect(listAssignmentSources).toHaveBeenCalledTimes(3));
  await waitFor(() => expect(selection()).toHaveValue(""));
  expect(start()).toBeDisabled();
  for (const checkbox of screen.getAllByTestId(
    "assignment-source-checkbox-multi-sheet-xlsx",
  )) expect(checkbox).not.toBeChecked();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("chat draft keeps ordinary ambiguous attachments blocked without sheet choices", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Service Desk",
  }]);
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "ambiguous-one",
      file_name: "ambiguous.xlsx",
      sheet: "Sheet1",
      kind: "workbook",
      source: "onedrive",
      external_id: "drive-1",
      source_version: "v1",
      document_id: "doc-ambiguous",
    },
    {
      dataset_name: "ambiguous-two",
      file_name: "ambiguous.xlsx",
      sheet: "Sheet2",
      kind: "workbook",
      source: "onedrive",
      external_id: "drive-2",
      source_version: "v1",
      document_id: "doc-ambiguous",
    },
  ]);
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{
      objective: "Use the ambiguous document",
      documentIds: ["doc-ambiguous"],
    }}
  />);

  const notice = await screen.findByTestId(
    "assignment-chat-draft-document-error",
  );
  expect(notice).toHaveTextContent(/more than one catalog source/i);
  expect(screen.queryByLabelText(/choose sheet for/i)).not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("chat draft fails closed when a supplied document_id is missing", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "supplier-invoices",
    file_name: "doc-missing",
    sheet: "Invoices",
    kind: "workbook",
    source: "onedrive",
    external_id: "invoice-drive-1",
    source_version: "v1",
    document_id: "doc-present",
  }]);
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{ objective: "Use the attached document", documentIds: ["doc-missing"] }}
  />);

  const notice = await screen.findByTestId("assignment-chat-draft-document-error");
  expect(notice).toHaveTextContent(/were not found in the data catalog/i);
  expect(notice).toHaveTextContent(/refresh data or reopen the draft from chat/i);
  expect(notice).not.toHaveTextContent(/doc-missing/);
  expect(screen.getByTestId("assignment-source-checkbox-doc-missing"))
    .not.toBeChecked();
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("chat draft blocks on catalog failure and recovers after Refresh data", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Employee One",
  }]);
  const catalog = [{
    dataset_name: "supplier-invoices",
    file_name: "invoices.xlsx",
    sheet: "Invoices",
    kind: "workbook",
    source: "onedrive",
    external_id: "invoice-drive-1",
    source_version: "v1",
    document_id: "doc-1",
  }];
  (listAssignmentSources as jest.Mock)
    .mockRejectedValueOnce(new Error("catalog offline"))
    .mockResolvedValue(catalog);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{ objective: "Use the attached invoice", documentIds: ["doc-1"] }}
  />);

  const notice = await screen.findByTestId("assignment-chat-draft-document-error");
  expect(notice).toHaveTextContent(/could not load the data catalog/i);
  expect(notice).toHaveTextContent(/refresh data before starting/i);
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  await screen.findByRole("option", { name: /Employee One/ });
  const taskOptions = screen.getByTestId(
    "assignment-chat-draft-options",
  ) as HTMLDetailsElement;
  taskOptions.open = true;

  fireEvent.click(screen.getByRole("button", { name: /refresh data/i }));

  const source = await screen.findByTestId(
    "assignment-source-checkbox-invoices-xlsx",
  );
  await waitFor(() => expect(source).toBeChecked());
  await waitFor(() => expect(
    screen.queryByTestId("assignment-chat-draft-document-error"),
  ).not.toBeInTheDocument());
  await waitFor(() => expect(
    screen.getByTestId("assignment-start-button"),
  ).toBeEnabled());
  fireEvent.click(screen.getByTestId("assignment-start-button"));
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/from-objective",
    expect.objectContaining({
      objective: "Use the attached invoice",
      agent_id: "agent-1",
      sources: [expect.objectContaining({ document_id: "doc-1" })],
    }),
    { timeout: 300000, retry: false },
  ));
  expect(listAssignmentSources).toHaveBeenCalledTimes(2);
});

test("chat draft keeps essentials compact and parks advanced controls in Task options", async () => {
  (listAssignments as jest.Mock).mockResolvedValue([]);
  (listAssignmentAgents as jest.Mock).mockResolvedValue([
    { id: "agent-1", name: "Service Desk" },
  ]);
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "alpha-doc",
      file_name: "alpha.xlsx",
      kind: "workbook",
      source: "upload",
      external_id: "alpha-1",
      source_version: "v1",
      document_id: "doc-alpha",
    },
    {
      dataset_name: "beta-doc",
      file_name: "beta.xlsx",
      kind: "workbook",
      source: "upload",
      external_id: "beta-1",
      source_version: "v1",
      document_id: "doc-beta",
    },
  ]);
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{
      objective: "Draft a concise summary",
      documentIds: ["doc-alpha", "doc-beta"],
    }}
  />);

  const objective = screen.getByTestId("assignment-objective-input");
  expect(objective).toHaveValue("Draft a concise summary");
  expect(objective).toHaveClass("text-base", "min-h-11");
  expect(screen.getByText("Task objective", { selector: "label" }))
    .toHaveAttribute("for", "assignment-objective-input");
  const employee = screen.getByTestId("assignment-agent-select");
  await screen.findByRole("option", { name: /Service Desk/ });
  expect(employee).toHaveClass("text-base", "min-h-11");
  expect(screen.getByText("Employee", { selector: "label" }))
    .toHaveAttribute("for", "assignment-agent-select");

  const documents = screen.getByTestId("assignment-chat-draft-documents");
  const count = await within(documents).findByTestId(
    "assignment-chat-draft-document-count",
  );
  expect(count).toHaveTextContent("2 selected documents");
  const names = within(documents).getByTestId(
    "assignment-chat-draft-document-names",
  );
  expect(names).toHaveTextContent("alpha.xlsx");
  expect(names).toHaveTextContent("beta.xlsx");

  const start = screen.getByTestId("assignment-start-button");
  expect(start).toBeVisible();
  expect(start).toHaveClass("min-h-11");
  const options = screen.getByTestId(
    "assignment-chat-draft-options",
  ) as HTMLDetailsElement;
  expect(options.open).toBe(false);
  expect(
    start.compareDocumentPosition(options) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(screen.queryByRole("heading", { name: "Assignments" }))
    .not.toBeInTheDocument();
  expect(screen.queryByText("New assignment")).not.toBeInTheDocument();
  expect(screen.queryByText("No assignments yet.")).not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-context-input")).toBeInTheDocument();
  expect(screen.getByTestId("assignment-source-query")).toBeInTheDocument();
});

test("chat draft Task options disclosure preserves edits across collapse and expand", () => {
  render(<AssignmentPanel chatDraft={{
    objective: "Keep edits through the disclosure",
    documentIds: [],
  }} />);

  const options = screen.getByTestId(
    "assignment-chat-draft-options",
  ) as HTMLDetailsElement;
  expect(options.open).toBe(false);
  options.open = true;
  const context = screen.getByTestId("assignment-context-input");
  const taskScope = screen.getByTestId("assignment-task-scope-input");
  const sourceQuery = screen.getByTestId("assignment-source-query");
  expect(context).toBeVisible();
  expect(sourceQuery).toBeVisible();
  fireEvent.change(context, {
    target: { value: "Retain this business context" },
  });
  fireEvent.change(taskScope, { target: { value: "Exception match" } });
  fireEvent.change(sourceQuery, { target: { value: "invoice" } });

  options.open = false;
  expect(screen.getByTestId("assignment-context-input"))
    .toHaveValue("Retain this business context");
  expect(screen.getByTestId("assignment-task-scope-input"))
    .toHaveValue("Exception match");
  expect(screen.getByTestId("assignment-source-query")).toHaveValue("invoice");

  options.open = true;
  expect(screen.getByTestId("assignment-context-input")).toBeVisible();
  expect(screen.getByTestId("assignment-context-input"))
    .toHaveValue("Retain this business context");
  expect(screen.getByTestId("assignment-task-scope-input"))
    .toHaveValue("Exception match");
  expect(screen.getByTestId("assignment-source-query")).toHaveValue("invoice");
});

test("chat draft shows document failure with a visible retry outside Task options", async () => {
  const catalog = [{
    dataset_name: "supplier-invoices",
    file_name: "invoices.xlsx",
    sheet: "Invoices",
    kind: "workbook",
    source: "onedrive",
    external_id: "invoice-drive-1",
    source_version: "v1",
    document_id: "doc-1",
  }];
  (listAssignmentSources as jest.Mock)
    .mockRejectedValueOnce(new Error("catalog offline"))
    .mockResolvedValue(catalog);
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{ objective: "Retry the documents", documentIds: ["doc-1"] }}
  />);

  const options = screen.getByTestId(
    "assignment-chat-draft-options",
  ) as HTMLDetailsElement;
  expect(options.open).toBe(false);
  const notice = await screen.findByTestId(
    "assignment-chat-draft-document-error",
  );
  expect(notice).toBeVisible();
  expect(screen.getByTestId("assignment-source-search-error")).toBeVisible();
  const retry = screen.getByRole("button", { name: "Retry loading documents" });
  expect(retry).toBeVisible();
  expect(options).not.toContainElement(retry);

  fireEvent.click(retry);
  const source = await screen.findByTestId(
    "assignment-source-checkbox-invoices-xlsx",
  );
  await waitFor(() => expect(source).toBeChecked());
  await waitFor(() => expect(
    screen.queryByTestId("assignment-chat-draft-document-error"),
  ).not.toBeInTheDocument());
  expect(screen.getByTestId("assignment-chat-draft-document-names"))
    .toHaveTextContent("invoices.xlsx");
});

test("chat draft keeps active configuration and send permissions visible when collapsed", () => {
  render(<AssignmentPanel chatDraft={{
    objective: "Configured draft",
    documentIds: [],
  }} />);

  const options = screen.getByTestId(
    "assignment-chat-draft-options",
  ) as HTMLDetailsElement;
  options.open = true;
  fireEvent.change(screen.getByTestId("assignment-qualification-input"), {
    target: { value: "Licensed reviewer" },
  });
  fireEvent.change(screen.getByTestId("assignment-recipient-input"), {
    target: { value: "billing@example.com" },
  });
  options.open = false;

  const active = screen.getByTestId("assignment-chat-draft-options-active");
  expect(active).toBeVisible();
  expect(active).toHaveTextContent(/Task rules/);
  expect(active).toHaveTextContent(/Send permissions/);
  const permissions = screen.getByTestId("assignment-send-permissions-summary");
  expect(permissions).toBeVisible();
  expect(options).not.toContainElement(permissions);
  expect(screen.getByTestId("assignment-recipient-input"))
    .toHaveValue("billing@example.com");
});

test("chat draft chosen sheet cannot be overridden by advanced source controls", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Service Desk",
  }]);
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "upload-sheet-one",
      file_name: "multi-sheet.xlsx",
      sheet: "Sheet1",
      kind: "workbook",
      source: "upload",
      external_id: "upload-doc-multi-sheet1",
      source_version: "v1",
      source_document_id: "doc-upload-multi",
    },
    {
      dataset_name: "upload-sheet-two",
      file_name: "multi-sheet.xlsx",
      sheet: "Sheet2",
      kind: "workbook",
      source: "upload",
      external_id: "upload-doc-multi-sheet2",
      source_version: "v1",
      source_document_id: "doc-upload-multi",
    },
    {
      dataset_name: "unique-upload",
      file_name: "unique.xlsx",
      sheet: "Data",
      kind: "workbook",
      source: "upload",
      external_id: "unique-upload-data",
      source_version: "v1",
      source_document_id: "doc-upload-unique",
    },
  ]);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{
      objective: "Use the chosen sheet only",
      documentIds: ["doc-upload-multi", "doc-upload-unique"],
    }}
  />);

  const options = screen.getByTestId(
    "assignment-chat-draft-options",
  ) as HTMLDetailsElement;
  options.open = true;
  const sheetSelect = await screen.findByLabelText(
    "Choose sheet for multi-sheet.xlsx",
  ) as HTMLSelectElement;
  const sheetTwoKey = sourceOptionKey(
    "upload-sheet-two",
    "Sheet2",
    "upload",
    "upload-doc-multi-sheet2",
  );
  fireEvent.change(sheetSelect, { target: { value: sheetTwoKey } });
  const start = screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(start).toBeEnabled());
  expect(screen.getByTestId("assignment-chat-draft-document-names"))
    .toHaveTextContent("multi-sheet.xlsx / Sheet2");

  const employeeDecides = screen.getByTestId(
    "assignment-employee-decides-checkbox",
  ) as HTMLInputElement;
  const discover = screen.getByTestId(
    "assignment-discover-checkbox",
  ) as HTMLInputElement;
  const kind = screen.getByTestId(
    "assignment-deliverable-kind",
  ) as HTMLSelectElement;
  const catalogQuote = screen.getByTestId(
    "assignment-employee-catalog-quote",
  ) as HTMLInputElement;
  expect(employeeDecides).toBeChecked();
  expect(employeeDecides).toBeDisabled();
  expect(discover).not.toBeChecked();
  expect(discover).toBeDisabled();
  expect(screen.getByTestId("assignment-chat-draft-source-lock-note"))
    .toHaveTextContent(/chat attachments stay selected/i);
  expect(screen.getByTestId("assignment-chat-draft-source-checklist-note"))
    .toHaveTextContent(/attached chat documents are required/i);
  expect(catalogQuote).toBeDisabled();
  expect(screen.getByTestId("assignment-chat-draft-catalog-quote-note"))
    .toBeInTheDocument();
  expect(within(kind).getByRole("option", {
    name: "Document + total reply",
  })).toBeDisabled();
  expect(screen.getByTestId("assignment-chat-draft-guided-note"))
    .toHaveTextContent(/locked for chat attachments/i);
  for (const checkbox of within(
    screen.getByTestId("assignment-source-checklist"),
  ).getAllByRole("checkbox")) {
    expect(checkbox).toBeDisabled();
  }

  fireEvent.click(employeeDecides);
  fireEvent.click(discover);
  fireEvent.change(kind, { target: { value: "document_reply" } });
  const sheetCheckboxes = screen.getAllByTestId(
    "assignment-source-checkbox-multi-sheet-xlsx",
  );
  fireEvent.click(sheetCheckboxes[0]);
  fireEvent.click(sheetCheckboxes[1]);
  expect(employeeDecides).toBeChecked();
  expect(discover).not.toBeChecked();
  expect(kind).toHaveValue("document");
  expect(sheetCheckboxes[0]).not.toBeChecked();
  expect(sheetCheckboxes[1]).toBeChecked();
  expect(sheetSelect).toHaveValue(sheetTwoKey);

  fireEvent.click(start);
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/from-objective",
    expect.objectContaining({
      objective: "Use the chosen sheet only",
      agent_id: "agent-1",
      sources: expect.arrayContaining([
        expect.objectContaining({
          dataset_name: "upload-sheet-two",
          sheet: "Sheet2",
        }),
        expect.objectContaining({
          dataset_name: "unique-upload",
          sheet: "Data",
        }),
      ]),
    }),
    { timeout: 300000, retry: false },
  ));
  const launch = (apiClient.post as jest.Mock).mock.calls.find(
    ([url]) => url === "/api/assignments/from-objective",
  );
  expect(launch?.[1].sources).toHaveLength(2);
  expect(launch?.[1].source_scope).toBeUndefined();
  expect(launch?.[1].sources.find(
    (source: any) => source.dataset_name === "upload-sheet-one",
  )).toBeUndefined();
  expect(launch?.[1].sources.find(
    (source: any) => source.sheet === "Sheet1",
  )).toBeUndefined();
});

test("chat draft single attachment keeps compatible catalog quote while locking source overrides", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Service Desk",
  }]);
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "matched-doc",
    file_name: "invoice.xlsx",
    sheet: "Invoices",
    kind: "workbook",
    source: "upload",
    external_id: "doc-1-sheet",
    source_version: "v1",
    document_id: "doc-1",
  }]);
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{
      objective: "Use one attached document",
      documentIds: ["doc-1"],
    }}
  />);

  await screen.findByTestId("assignment-source-checkbox-invoice-xlsx");
  const options = screen.getByTestId(
    "assignment-chat-draft-options",
  ) as HTMLDetailsElement;
  options.open = true;
  const catalogQuote = screen.getByTestId(
    "assignment-employee-catalog-quote",
  ) as HTMLInputElement;
  expect(catalogQuote).toBeEnabled();
  expect(screen.queryByTestId("assignment-chat-draft-catalog-quote-note"))
    .not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-source-checkbox-invoice-xlsx"))
    .toBeDisabled();
  expect(screen.getByTestId("assignment-chat-draft-source-lock-note"))
    .toBeInTheDocument();

  fireEvent.click(catalogQuote);
  expect(catalogQuote).toBeChecked();
  const kind = screen.getByTestId(
    "assignment-deliverable-kind",
  ) as HTMLSelectElement;
  expect(within(kind).getByRole("option", {
    name: "Document + total reply",
  })).toBeEnabled();
  expect(screen.queryByTestId("assignment-chat-draft-guided-note"))
    .not.toBeInTheDocument();
});

test("chat draft refresh blocks stale launch until the explicit sheet is chosen again", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Service Desk",
  }]);
  const catalog = [
    {
      dataset_name: "upload-sheet-one",
      file_name: "multi-sheet.xlsx",
      sheet: "Sheet1",
      kind: "workbook",
      source: "upload",
      external_id: "upload-doc-multi-sheet1",
      source_version: "v1",
      source_document_id: "doc-upload-multi",
    },
    {
      dataset_name: "upload-sheet-two",
      file_name: "multi-sheet.xlsx",
      sheet: "Sheet2",
      kind: "workbook",
      source: "upload",
      external_id: "upload-doc-multi-sheet2",
      source_version: "v1",
      source_document_id: "doc-upload-multi",
    },
  ];
  (listAssignmentSources as jest.Mock).mockResolvedValue(catalog);
  (apiClient.post as jest.Mock).mockImplementation(async (_url, request) => {
    const result = launchResult(request);
    result.data.launch_kind = "employee_objective";
    return result;
  });
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{
      objective: "Refresh then keep the chosen sheet",
      documentIds: ["doc-upload-multi"],
    }}
  />);

  const selection = () => screen.getByLabelText(
    "Choose sheet for multi-sheet.xlsx",
  ) as HTMLSelectElement;
  const start = () => screen.getByTestId("assignment-start-button");
  await waitFor(() => expect(selection()).toHaveValue(""));
  const taskOptions = screen.getByTestId(
    "assignment-chat-draft-options",
  ) as HTMLDetailsElement;
  taskOptions.open = true;
  const sheetTwoKey = sourceOptionKey(
    "upload-sheet-two",
    "Sheet2",
    "upload",
    "upload-doc-multi-sheet2",
  );
  fireEvent.change(selection(), { target: { value: sheetTwoKey } });
  await waitFor(() => expect(start()).toBeEnabled());

  fireEvent.click(screen.getByRole("button", { name: /refresh data/i }));
  await waitFor(() => expect(listAssignmentSources).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(selection()).toHaveValue(""));
  expect(start()).toBeDisabled();
  expect(screen.getByTestId("assignment-employee-decides-checkbox"))
    .toBeDisabled();
  expect(screen.getByTestId("assignment-discover-checkbox"))
    .toBeDisabled();
  fireEvent.click(start());
  expect(apiClient.post).not.toHaveBeenCalled();
  for (const checkbox of screen.getAllByTestId(
    "assignment-source-checkbox-multi-sheet-xlsx",
  )) expect(checkbox).not.toBeChecked();

  fireEvent.change(selection(), { target: { value: sheetTwoKey } });
  await waitFor(() => expect(start()).toBeEnabled());
  fireEvent.click(start());
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/from-objective",
    expect.objectContaining({
      objective: "Refresh then keep the chosen sheet",
      sources: [expect.objectContaining({
        dataset_name: "upload-sheet-two",
        sheet: "Sheet2",
      })],
    }),
    { timeout: 300000, retry: false },
  ));
  const launch = (apiClient.post as jest.Mock).mock.calls.find(
    ([url]) => url === "/api/assignments/from-objective",
  );
  expect(launch?.[1].sources).toHaveLength(1);
  expect(launch?.[1].source_scope).toBeUndefined();
});

test("chat draft without attachments and standalone keep source controls editable", async () => {
  const { unmount } = render(<AssignmentPanel chatDraft={{
    objective: "Draft without attachments",
    documentIds: [],
  }} />);
  const chatSource = await screen.findByTestId(
    "assignment-source-checkbox-supplier-invoices",
  );
  expect(chatSource).toBeEnabled();
  expect(screen.getByTestId("assignment-employee-decides-checkbox"))
    .toBeEnabled();
  expect(screen.getByTestId("assignment-discover-checkbox")).toBeEnabled();
  expect(screen.queryByTestId("assignment-chat-draft-source-lock-note"))
    .not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-chat-draft-source-checklist-note"))
    .not.toBeInTheDocument();
  expect(screen.queryByTestId("assignment-chat-draft-catalog-quote-note"))
    .not.toBeInTheDocument();
  unmount();

  render(<AssignmentPanel />);
  await screen.findByTestId("assignment-source-select");
  expect(screen.getByTestId("assignment-employee-decides-checkbox"))
    .toBeEnabled();
  expect(screen.getByTestId("assignment-discover-checkbox")).toBeEnabled();
  expect(screen.queryByTestId("assignment-chat-draft-source-lock-note"))
    .not.toBeInTheDocument();
});

test("chat draft launch scope failure shows a visible Retry that preserves edits", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Service Desk",
  }]);
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "matched-doc",
    file_name: "invoice.xlsx",
    sheet: "Invoices",
    kind: "workbook",
    source: "upload",
    external_id: "doc-1-sheet",
    source_version: "v1",
    document_id: "doc-1",
  }]);
  (apiClient.get as jest.Mock)
    .mockRejectedValueOnce(new Error("scope temporarily unavailable"))
    .mockResolvedValue({ data: { scope: launchScope } });
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{ objective: "Retry chat draft access", documentIds: ["doc-1"] }}
  />);

  const recovery = await screen.findByText(/scope temporarily unavailable/i);
  expect(recovery).toHaveTextContent(/Retry task access/i);
  const options = screen.getByTestId(
    "assignment-chat-draft-options",
  ) as HTMLDetailsElement;
  const retry = screen.getByRole("button", { name: "Retry task access" });
  expect(retry).toBeVisible();
  expect(retry).toHaveAttribute(
    "data-testid",
    "assignment-chat-draft-launch-retry",
  );
  expect(options).not.toContainElement(retry);
  const start = screen.getByTestId("assignment-start-button");
  expect(start).toBeDisabled();

  fireEvent.change(screen.getByTestId("assignment-objective-input"), {
    target: { value: "Keep my edited chat draft" },
  });
  fireEvent.change(screen.getByTestId("assignment-context-input"), {
    target: { value: "Keep my context" },
  });
  const source = await screen.findByTestId(
    "assignment-source-checkbox-invoice-xlsx",
  );
  await waitFor(() => expect(source).toBeChecked());

  fireEvent.click(retry);
  await waitFor(() => expect(start).toBeEnabled());
  expect(apiClient.get).toHaveBeenCalledTimes(2);
  expect(apiClient.post).not.toHaveBeenCalled();
  expect(screen.queryByText(/scope temporarily unavailable/i))
    .not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-objective-input")).toHaveValue(
    "Keep my edited chat draft",
  );
  expect(screen.getByTestId("assignment-context-input")).toHaveValue(
    "Keep my context",
  );
  expect(screen.getByTestId("assignment-source-checkbox-invoice-xlsx"))
    .toBeChecked();
});

test("chat draft catalog quote stays disabled until every attachment resolves to one source", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Service Desk",
  }]);
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "unique-doc",
      file_name: "unique.xlsx",
      sheet: "Data",
      kind: "workbook",
      source: "upload",
      external_id: "unique-1",
      source_version: "v1",
      document_id: "doc-unique",
    },
    {
      dataset_name: "upload-sheet-one",
      file_name: "multi-sheet.xlsx",
      sheet: "Sheet1",
      kind: "workbook",
      source: "upload",
      external_id: "upload-doc-multi-sheet1",
      source_version: "v1",
      source_document_id: "doc-multi",
    },
    {
      dataset_name: "upload-sheet-two",
      file_name: "multi-sheet.xlsx",
      sheet: "Sheet2",
      kind: "workbook",
      source: "upload",
      external_id: "upload-doc-multi-sheet2",
      source_version: "v1",
      source_document_id: "doc-multi",
    },
  ]);
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{
      objective: "Resolve all attachments before catalog quote",
      documentIds: ["doc-unique", "doc-multi"],
    }}
  />);

  await screen.findByTestId("assignment-source-checkbox-unique-xlsx");
  const sheetSelect = await screen.findByLabelText(
    "Choose sheet for multi-sheet.xlsx",
  ) as HTMLSelectElement;
  const catalogQuote = screen.getByTestId(
    "assignment-employee-catalog-quote",
  ) as HTMLInputElement;
  expect(catalogQuote).not.toBeChecked();
  expect(catalogQuote).toBeDisabled();

  const sheetTwoKey = sourceOptionKey(
    "upload-sheet-two",
    "Sheet2",
    "upload",
    "upload-doc-multi-sheet2",
  );
  fireEvent.change(sheetSelect, { target: { value: sheetTwoKey } });
  await waitFor(() => expect(sheetSelect).toHaveValue(sheetTwoKey));
  expect(screen.getByTestId("assignment-source-checkbox-unique-xlsx"))
    .toBeChecked();
  expect(catalogQuote).toBeDisabled();
  expect(catalogQuote).not.toBeChecked();
  fireEvent.click(catalogQuote);
  expect(catalogQuote).not.toBeChecked();
  expect(screen.queryByTestId("assignment-catalog-quote-lines"))
    .not.toBeInTheDocument();
});

test("chat draft catalog quote can be unchecked after refresh invalidates its source", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Service Desk",
  }]);
  const catalog = [
    {
      dataset_name: "upload-sheet-one",
      file_name: "multi-sheet.xlsx",
      sheet: "Sheet1",
      kind: "workbook",
      source: "upload",
      external_id: "upload-doc-multi-sheet1",
      source_version: "v1",
      source_document_id: "doc-multi",
    },
    {
      dataset_name: "upload-sheet-two",
      file_name: "multi-sheet.xlsx",
      sheet: "Sheet2",
      kind: "workbook",
      source: "upload",
      external_id: "upload-doc-multi-sheet2",
      source_version: "v1",
      source_document_id: "doc-multi",
    },
  ];
  (listAssignmentSources as jest.Mock).mockResolvedValue(catalog);
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{
      objective: "Check then invalidate the catalog quote",
      documentIds: ["doc-multi"],
    }}
  />);

  const sheetSelect = await screen.findByLabelText(
    "Choose sheet for multi-sheet.xlsx",
  ) as HTMLSelectElement;
  const catalogQuote = screen.getByTestId(
    "assignment-employee-catalog-quote",
  ) as HTMLInputElement;
  expect(catalogQuote).toBeDisabled();

  const sheetOneKey = sourceOptionKey(
    "upload-sheet-one",
    "Sheet1",
    "upload",
    "upload-doc-multi-sheet1",
  );
  fireEvent.change(sheetSelect, { target: { value: sheetOneKey } });
  await waitFor(() => expect(catalogQuote).toBeEnabled());
  fireEvent.click(catalogQuote);
  expect(catalogQuote).toBeChecked();
  expect(screen.getByTestId("assignment-catalog-quote-lines"))
    .toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: /refresh data/i }));
  await waitFor(() => expect(listAssignmentSources).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(screen.getByLabelText(
    "Choose sheet for multi-sheet.xlsx",
  )).toHaveValue(""));
  const refreshedSheetSelect = screen.getByLabelText(
    "Choose sheet for multi-sheet.xlsx",
  ) as HTMLSelectElement;
  const refreshedCatalogQuote = screen.getByTestId(
    "assignment-employee-catalog-quote",
  ) as HTMLInputElement;
  expect(refreshedSheetSelect).toHaveValue("");
  expect(refreshedCatalogQuote).toBeChecked();
  expect(refreshedCatalogQuote).toBeEnabled();

  fireEvent.click(refreshedCatalogQuote);
  expect(refreshedCatalogQuote).not.toBeChecked();
  expect(screen.queryByTestId("assignment-catalog-quote-lines"))
    .not.toBeInTheDocument();
});

test("chat draft price-list shortcut opens Task options, activates the catalog quote and focuses its field", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Service Desk",
  }]);
  (listAssignmentSources as jest.Mock).mockResolvedValue([{
    dataset_name: "matched-doc",
    file_name: "price-list.xlsx",
    sheet: "Prices",
    kind: "workbook",
    source: "upload",
    external_id: "doc-1-sheet",
    source_version: "v1",
    document_id: "doc-1",
    columns: ["Item", "Price"],
  }]);
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{
      objective: "Prepare the requested summary",
      documentIds: ["doc-1"],
    }}
  />);

  await screen.findByTestId("assignment-source-checkbox-price-list-xlsx");
  const action = await screen.findByRole("button", {
    name: "Set up price-list quote",
  });
  expect(action).toBeVisible();
  const options = screen.getByTestId(
    "assignment-chat-draft-options",
  ) as HTMLDetailsElement;
  expect(options.open).toBe(false);
  expect(options).not.toContainElement(action);
  expect(action.parentElement?.parentElement).toBe(
    screen.getByTestId("assignment-agent-select").parentElement,
  );
  expect(screen.queryByRole("button", {
    name: "Set up approved service-rate quote",
  })).not.toBeInTheDocument();
  const catalogQuote = screen.getByTestId(
    "assignment-employee-catalog-quote",
  ) as HTMLInputElement;
  expect(catalogQuote).not.toBeChecked();

  fireEvent.click(action);

  expect(options.open).toBe(true);
  expect(catalogQuote).toBeChecked();
  const itemColumn = await screen.findByTestId(
    "assignment-catalog-quote-item-column",
  );
  expect(screen.getByTestId("assignment-catalog-quote-lines")).toBeVisible();
  await waitFor(() => expect(itemColumn).toHaveFocus());
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("chat draft price-list shortcut without source options focuses the source chooser heading", async () => {
  (listAssignmentSources as jest.Mock).mockResolvedValue([]);
  render(<AssignmentPanel chatDraft={{
    objective: "Prepare the requested summary",
    documentIds: [],
  }} />);

  const action = await screen.findByRole("button", {
    name: "Set up price-list quote",
  });
  const checklist = await screen.findByTestId("assignment-source-checklist");
  await screen.findByTestId("assignment-empty-source-notice");
  const options = screen.getByTestId(
    "assignment-chat-draft-options",
  ) as HTMLDetailsElement;
  const catalogQuote = screen.getByTestId(
    "assignment-employee-catalog-quote",
  ) as HTMLInputElement;
  expect(options.open).toBe(false);

  fireEvent.click(action);

  expect(options.open).toBe(true);
  expect(catalogQuote).toBeChecked();
  await waitFor(() => expect(checklist).toHaveFocus());
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("chat draft price-list shortcut leaves focus on the objective when sources arrive late", async () => {
  let resolveSources!: (rows: any[]) => void;
  (listAssignmentSources as jest.Mock).mockReturnValueOnce(
    new Promise<any[]>((resolve) => { resolveSources = resolve; }),
  );
  render(<AssignmentPanel chatDraft={{
    objective: "Keep focus on the objective",
    documentIds: [],
  }} />);

  const action = await screen.findByRole("button", {
    name: "Set up price-list quote",
  });
  const checklist = await screen.findByTestId("assignment-source-checklist");
  const objective = screen.getByTestId("assignment-objective-input");
  fireEvent.click(action);
  expect(checklist).toHaveFocus();

  objective.focus();
  expect(objective).toHaveFocus();

  await act(async () => {
    resolveSources([{
      dataset_name: "matched-doc",
      file_name: "price-list.xlsx",
      sheet: "Prices",
      kind: "workbook",
      source: "upload",
      external_id: "doc-1-sheet",
      source_version: "v1",
      columns: ["Item", "Price"],
    }]);
  });
  await screen.findByTestId("assignment-source-checkbox-price-list-xlsx");
  expect(objective).toHaveFocus();
  expect(checklist).not.toHaveFocus();
});

test("chat draft price-list shortcut does not focus checklist options after Task options closes while loading", async () => {
  let resolveSources!: (rows: any[]) => void;
  (listAssignmentSources as jest.Mock).mockReturnValueOnce(
    new Promise<any[]>((resolve) => { resolveSources = resolve; }),
  );
  render(<AssignmentPanel chatDraft={{
    objective: "Close Task options before sources arrive",
    documentIds: [],
  }} />);

  const action = await screen.findByRole("button", {
    name: "Set up price-list quote",
  });
  const checklist = await screen.findByTestId("assignment-source-checklist");
  const options = screen.getByTestId(
    "assignment-chat-draft-options",
  ) as HTMLDetailsElement;
  fireEvent.click(action);
  expect(options.open).toBe(true);
  expect(checklist).toHaveFocus();

  options.open = false;
  fireEvent(options, new Event("toggle"));
  await act(async () => {
    resolveSources([{
      dataset_name: "matched-doc",
      file_name: "price-list.xlsx",
      sheet: "Prices",
      kind: "workbook",
      source: "upload",
      external_id: "doc-1-sheet",
      source_version: "v1",
      columns: ["Item", "Price"],
    }]);
  });
  const sourceOption = await screen.findByTestId(
    "assignment-source-checkbox-price-list-xlsx",
  );
  expect(sourceOption).not.toHaveFocus();
  expect(options.open).toBe(false);
});

test("chat draft price-list shortcut focuses loaded source options when the checklist is still waiting", async () => {
  let resolveSources!: (rows: any[]) => void;
  (listAssignmentSources as jest.Mock).mockReturnValueOnce(
    new Promise<any[]>((resolve) => { resolveSources = resolve; }),
  );
  render(<AssignmentPanel chatDraft={{
    objective: "Focus the source option after loading",
    documentIds: [],
  }} />);

  const action = await screen.findByRole("button", {
    name: "Set up price-list quote",
  });
  const checklist = await screen.findByTestId("assignment-source-checklist");
  fireEvent.click(action);
  expect(checklist).toHaveFocus();

  await act(async () => {
    resolveSources([{
      dataset_name: "matched-doc",
      file_name: "price-list.xlsx",
      sheet: "Prices",
      kind: "workbook",
      source: "upload",
      external_id: "doc-1-sheet",
      source_version: "v1",
      columns: ["Item", "Price"],
    }]);
  });
  const sourceOption = await screen.findByTestId(
    "assignment-source-checkbox-price-list-xlsx",
  );
  await waitFor(() => expect(sourceOption).toHaveFocus());
});

test("chat draft service-rate shortcut opens the source-free setup and switches away from a price-list quote", async () => {
  render(<AssignmentPanel chatDraft={{
    objective: "Prepare the requested summary",
    documentIds: [],
  }} />);

  const priceList = await screen.findByRole("button", {
    name: "Set up price-list quote",
  });
  const serviceRate = await screen.findByRole("button", {
    name: "Set up approved service-rate quote",
  });
  const options = screen.getByTestId(
    "assignment-chat-draft-options",
  ) as HTMLDetailsElement;
  const catalogQuote = screen.getByTestId(
    "assignment-employee-catalog-quote",
  ) as HTMLInputElement;
  const serviceQuote = screen.getByTestId(
    "assignment-reviewed-service-rate",
  ) as HTMLInputElement;
  const sourceOption = await screen.findByTestId(
    "assignment-source-checkbox-supplier-invoices",
  );
  expect(options.open).toBe(false);
  expect(catalogQuote).not.toBeChecked();
  expect(serviceQuote).not.toBeChecked();

  fireEvent.click(priceList);
  expect(options.open).toBe(true);
  expect(catalogQuote).toBeChecked();
  expect(serviceQuote).not.toBeChecked();
  await waitFor(() => expect(sourceOption).toHaveFocus());

  fireEvent.click(serviceRate);
  expect(catalogQuote).not.toBeChecked();
  expect(serviceQuote).toBeChecked();
  expect(screen.getByTestId("assignment-deliverable-kind"))
    .toHaveValue("document_reply");
  expect(screen.queryByTestId("assignment-catalog-quote-item-column"))
    .not.toBeInTheDocument();
  await waitFor(() => expect(
    screen.getByTestId("assignment-quote-item-id-0"),
  ).toHaveFocus());
  expect(screen.getByTestId("assignment-reviewed-service-customer"))
    .not.toHaveFocus();
  expect(screen.queryByTestId("assignment-qualification-input"))
    .not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("chat draft hides quote shortcuts when multiple attachments cannot use one source", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Service Desk",
  }]);
  (listAssignmentSources as jest.Mock).mockResolvedValue([
    {
      dataset_name: "alpha-doc",
      file_name: "alpha.xlsx",
      sheet: "Sheet1",
      kind: "workbook",
      source: "upload",
      external_id: "alpha-1",
      source_version: "v1",
      document_id: "doc-alpha",
    },
    {
      dataset_name: "beta-doc",
      file_name: "beta.xlsx",
      sheet: "Sheet1",
      kind: "workbook",
      source: "upload",
      external_id: "beta-1",
      source_version: "v1",
      document_id: "doc-beta",
    },
  ]);
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{
      objective: "Use both attached documents",
      documentIds: ["doc-alpha", "doc-beta"],
    }}
  />);

  await waitFor(() => expect(
    screen.getByTestId("assignment-chat-draft-document-count"),
  ).toHaveTextContent("2 selected documents"));
  expect(screen.queryByRole("button", {
    name: "Set up price-list quote",
  })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", {
    name: "Set up approved service-rate quote",
  })).not.toBeInTheDocument();
  expect(screen.getByTestId("assignment-employee-catalog-quote"))
    .toBeDisabled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("chat draft hides quote shortcuts for unresolved attachments and restores the catalog shortcut after resolution", async () => {
  (listAssignmentAgents as jest.Mock).mockResolvedValue([{
    id: "agent-1",
    name: "Service Desk",
  }]);
  const catalog = [{
    dataset_name: "matched-doc",
    file_name: "invoice.xlsx",
    sheet: "Invoices",
    kind: "workbook",
    source: "upload",
    external_id: "doc-1-sheet",
    source_version: "v1",
    document_id: "doc-1",
    columns: ["Item", "Price"],
  }];
  (listAssignmentSources as jest.Mock)
    .mockRejectedValueOnce(new Error("catalog offline"))
    .mockResolvedValue(catalog);
  render(<AssignmentPanel
    agentId="agent-1"
    chatDraft={{
      objective: "Use the attached invoice",
      documentIds: ["doc-1"],
    }}
  />);

  const notice = await screen.findByTestId(
    "assignment-chat-draft-document-error",
  );
  expect(notice).toHaveTextContent(/could not load the data catalog/i);
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  expect(screen.queryByRole("button", {
    name: "Set up price-list quote",
  })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", {
    name: "Set up approved service-rate quote",
  })).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", {
    name: "Retry loading documents",
  }));

  const action = await screen.findByRole("button", {
    name: "Set up price-list quote",
  });
  expect(action).toBeVisible();
  expect(screen.queryByRole("button", {
    name: "Set up approved service-rate quote",
  })).not.toBeInTheDocument();
  fireEvent.click(action);
  expect(screen.getByTestId("assignment-start-button")).toBeDisabled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("chat draft quote shortcuts do not infer a quote type from text and follow employee and source guards", async () => {
  render(<AssignmentPanel chatDraft={{
    objective: "Set up a price-list quote and an approved service-rate quote",
    documentIds: [],
  }} />);

  const priceList = await screen.findByRole("button", {
    name: "Set up price-list quote",
  });
  const serviceRate = await screen.findByRole("button", {
    name: "Set up approved service-rate quote",
  });
  const catalogQuote = screen.getByTestId(
    "assignment-employee-catalog-quote",
  ) as HTMLInputElement;
  const serviceQuote = screen.getByTestId(
    "assignment-reviewed-service-rate",
  ) as HTMLInputElement;
  expect(catalogQuote).not.toBeChecked();
  expect(serviceQuote).not.toBeChecked();
  expect(screen.getByTestId("assignment-chat-draft-options"))
    .toHaveProperty("open", false);
  expect(screen.queryByTestId("assignment-catalog-quote-lines"))
    .not.toBeInTheDocument();

  const source = await screen.findByTestId(
    "assignment-source-checkbox-supplier-invoices",
  );
  fireEvent.click(source);
  await waitFor(() => expect(screen.queryByRole("button", {
    name: "Set up approved service-rate quote",
  })).not.toBeInTheDocument());
  expect(priceList).toBeVisible();
  expect(serviceRate).not.toBeInTheDocument();

  fireEvent.click(source);
  await screen.findByRole("button", {
    name: "Set up approved service-rate quote",
  });
  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  await waitFor(() => expect(screen.queryByRole("button", {
    name: "Set up price-list quote",
  })).not.toBeInTheDocument());
  expect(screen.queryByRole("button", {
    name: "Set up approved service-rate quote",
  })).not.toBeInTheDocument();

  fireEvent.click(screen.getByTestId("assignment-employee-decides-checkbox"));
  expect(await screen.findByRole("button", {
    name: "Set up price-list quote",
  })).toBeVisible();
  expect(screen.getByRole("button", {
    name: "Set up approved service-rate quote",
  })).toBeVisible();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("standalone assignment keeps quote setup inside Task options without chat draft shortcuts", async () => {
  render(<AssignmentPanel />);

  await screen.findByTestId("assignment-start");
  expect(screen.queryByTestId("assignment-chat-draft-quote-setup-actions"))
    .not.toBeInTheDocument();
  expect(screen.queryByRole("button", {
    name: "Set up price-list quote",
  })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", {
    name: "Set up approved service-rate quote",
  })).not.toBeInTheDocument();
});
