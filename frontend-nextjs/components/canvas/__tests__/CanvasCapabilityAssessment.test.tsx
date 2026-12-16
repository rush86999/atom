import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom";

jest.mock("@/lib/api", () => ({
  __esModule: true,
  apiClient: {
    get: jest.fn(),
    post: jest.fn(),
    put: jest.fn(),
  },
}));

import { apiClient } from "@/lib/api";
import { CanvasCapabilityPanel } from "../CanvasCapabilityPanel";

const STATE = {
  success: true,
  canvas_id: "canvas-1",
  manifest: {
    schema_version: 1,
    base_component: "table",
    operations: ["read", "select", "calculate", "assess", "edit", "export", "bind"],
    data_binding: { subject_field: "Ref", measure_field: "Amount", status_field: "Status" },
    editable_fields: [],
    teaching_binding: { agent_id: "agent-1", scope_id: "task-1" },
    decision_options: ["APPROVE", "REVIEW"],
    task_policy: "policy",
    outputs: ["xlsx"],
    required_approvals: [],
  },
  operations: {
    effective: ["read", "select", "calculate", "assess", "edit", "export", "bind"],
  },
  revision: 1,
  dataset: { columns: ["Ref", "Amount"], row_count: 2 },
};

const DRAFT = {
  success: true,
  canvas_id: "canvas-1",
  operation: "assess",
  certified: true,
  authorized: false,
  rendered: "",
  rendered_suppressed: true,
  execution_id: "exec-1",
  assessments: [
    { subject_id: "R-1", decision: "APPROVE", evidence_refs: [] },
  ],
  authorization: {
    state: "draft",
    binding: { execution_id: "exec-1", assessment_content_sha256: "sha-exec-1" },
  },
  clarification: { state: "none", requirements: [], open_count: 0 },
};

const APPROVAL = {
  success: true,
  canvas_id: "canvas-1",
  authorization: {
    state: "authorized",
    approved_by: "owner-1",
    binding: { execution_id: "exec-1", assessment_content_sha256: "sha-exec-1" },
  },
};

const REOPENED_STATE = {
  ...STATE,
  authorization: {
    state: "authorized",
    binding: { execution_id: "exec-1", assessment_content_sha256: "sha-exec-1" },
    approval: { approved_by: "owner-1", approved_at: "2026-01-02T00:00:00Z" },
  },
};

function decisionsReadback(overrides: any = {}) {
  return {
    success: true,
    canvas_id: "canvas-1",
    execution_id: "exec-1",
    assessment_content_sha256: "sha-exec-1",
    authorization: {
      state: "authorized",
      binding: { execution_id: "exec-1", assessment_content_sha256: "sha-exec-1" },
    },
    decisions: { "R-1": "APPROVE" },
    assessments: [{ subject_id: "R-1", unresolved_requirements: [] }],
    ...overrides,
  };
}

function openClarification(requirements: any[]) {
  return {
    ...DRAFT,
    certified: true,
    authorized: false,
    clarification: {
      state: "open",
      open_count: requirements.filter((item) => !item.answer).length,
      requirements,
    },
  };
}

function fullClarification() {
  return {
    ...DRAFT,
    certified: true,
    authorized: true,
    execution_id: "exec-2",
    authorization: {
      state: "authorized",
      binding: { execution_id: "exec-2", assessment_content_sha256: "sha-exec-2" },
    },
    clarification_resumed: true,
    clarification: { state: "none", requirements: [], open_count: 0 },
  };
}

function mockApi() {
  (apiClient.get as jest.Mock).mockImplementation(async (url: string) => {
    if (String(url).includes("/capability/decisions")) {
      return { data: decisionsReadback() };
    }
    return { data: STATE };
  });
  (apiClient.post as jest.Mock).mockImplementation(async (url: string) => {
    if (String(url).endsWith("/clarify")) {
      return { data: fullClarification() };
    }
    if (String(url).endsWith("/approve")) {
      return { data: APPROVAL };
    }
    return { data: DRAFT };
  });
}

async function openAndAssess() {
  render(<CanvasCapabilityPanel canvasId="canvas-1" />);
  await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
  fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));
  fireEvent.click(screen.getByTestId("capability-assess"));
  await waitFor(() => expect(screen.getByTestId("capability-assessment-state")).toBeInTheDocument());
}

function clarificationCalls() {
  return (apiClient.post as jest.Mock).mock.calls
    .filter(([url]) => String(url).endsWith("/clarify"));
}

function decisionsCalls() {
  return (apiClient.get as jest.Mock).mock.calls
    .filter(([url]) => String(url).includes("/capability/decisions"));
}

describe("CanvasCapabilityPanel assessment treatment", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockApi();
  });

it("expands only the requested record's evidence details without fetching or approving", async () => {
  const record = (id: string, decision: string, source: string) => ({
    subject_id: id, decision,
    evidence_refs: [{ row_ref: `row ${id}`, evidence_id: `ev-${id}`, values: [`v-${id}-a`, `v-${id}-b`], source_identity: `evidence-${source}` }],
    basis: [`b-${id}-a`, `b-${id}-b`, `u-${id}`], unresolved_requirements: [`u-${id}`], source_identity: source,
  });
  (apiClient.post as jest.Mock).mockImplementationOnce(async () => ({
    data: { ...DRAFT, assessments: [record("0007", "APPROVE", "src-0007"), record("7", "REVIEW", "src-7")] },
  }));
  await openAndAssess();
  const summary = (id: string) => screen.getByLabelText(`Review evidence for ${id}`);
  const details = (id: string) => summary(id).closest("details") as HTMLElement;
  expect(details("0007")).not.toHaveAttribute("open");
  expect(details("7")).not.toHaveAttribute("open");
  const before = [apiClient.get, apiClient.post].map(c => (c as jest.Mock).mock.calls.length);
  fireEvent.click(summary("0007"));
  const first = details("0007"), second = details("7"), text = first.textContent ?? "";
  expect(first).toHaveAttribute("open");
  expect(second).not.toHaveAttribute("open");
  ["row 0007", "ev-0007", "v-0007-a", "v-0007-b", "b-0007-a", "b-0007-b", "u-0007"].forEach(s => expect(text).toContain(s));
  expect((text.match(/u-0007/g) ?? []).length).toBe(1);
  ["row 7", "ev-7", "v-7-a", "v-7-b", "b-7-a", "b-7-b", "u-7", "src-0007", "evidence-src-0007", "src-7", "evidence-src-7"].forEach(s => expect(text).not.toContain(s));
  expect([apiClient.get, apiClient.post].map(c => (c as jest.Mock).mock.calls.length)).toEqual(before);
  expect((apiClient.post as jest.Mock).mock.calls.some(([url]) => String(url).endsWith("/approve"))).toBe(false);
});

it("keeps malformed evidence entries and missing fields readable without raw objects", async () => {
  (apiClient.post as jest.Mock).mockImplementationOnce(async () => ({
    data: { ...DRAFT, assessments: [
      { subject_id: "malformed-1", decision: "REVIEW", evidence_refs: [null, "broken-evidence-entry", { row_ref: null, evidence_id: { raw: "RAW_EVIDENCE_ID_OBJECT" }, values: [null, { raw: "RAW_VALUE_OBJECT" }], source_identity: "evidence-src-malformed" }], source_identity: "src-malformed" },
      { subject_id: "empty-1", decision: "APPROVE", evidence_refs: [], source_identity: "src-empty" },
    ] },
  }));
  await openAndAssess();
  const summary = (id: string) => screen.getByLabelText(`Review evidence for ${id}`);
  fireEvent.click(summary("malformed-1"));
  fireEvent.click(summary("empty-1"));
  const malformed = (summary("malformed-1").closest("details") as HTMLElement).textContent ?? "";
  const empty = (summary("empty-1").closest("details") as HTMLElement).textContent ?? "";
  expect(summary("malformed-1").closest("details")).toHaveAttribute("open");
  expect(summary("empty-1").closest("details")).toHaveAttribute("open");
  ["[object Object]", "RAW_EVIDENCE_ID_OBJECT", "RAW_VALUE_OBJECT", '{"', "src-malformed", "evidence-src-malformed"].forEach(s => expect(malformed).not.toContain(s));
  [/\bundefined\b/, /\bnull\b/].forEach(r => expect(malformed).not.toMatch(r));
  expect(empty).toContain("No evidence recorded");
  ["[object Object]", "src-empty"].forEach(s => expect(empty).not.toContain(s));
  expect(empty).not.toMatch(/\bundefined\b/);
});

  it("renders deterministic rule clarifications as cell corrections without free text", async () => {
    (apiClient.post as jest.Mock).mockImplementationOnce(async () => ({
      data: {
        ...DRAFT,
        clarification: {
          state: "open",
          open_count: 1,
          requirements: [{
            subject: "R-2",
            requirement: "Amount is blank.",
            answer: null,
          }],
        },
        qualification: { status: "deterministic_rules" },
      },
    }));
    await openAndAssess();
    expect(screen.getByTestId("capability-deterministic-clarification")).toBeInTheDocument();
    expect(screen.getByText(/R-2: Amount is blank\./)).toBeInTheDocument();
    expect(screen.queryByTestId("capability-clarification")).not.toBeInTheDocument();
    expect(screen.queryByTestId("capability-clarification-submit")).not.toBeInTheDocument();
    expect(screen.getByText(/Row \(header row 1\), Column, and Value/)).toBeInTheDocument();
    expect(screen.getByText(/source file remains unchanged/i)).toBeInTheDocument();
  });

  it("guides valid decimal values between rule ranges without a free text answer", async () => {
    (apiClient.post as jest.Mock).mockImplementationOnce(async () => ({
      data: {
        ...DRAFT,
        clarification: {
          state: "open",
          open_count: 1,
          requirements: [{
            subject: "R-4",
            requirement: "Distance 2.5 is between rule ranges 1-2 and 3-5.",
            answer: null,
          }],
        },
        qualification: { status: "deterministic_rules" },
      },
    }));
    await openAndAssess();
    expect(screen.getByTestId("capability-deterministic-clarification")).toBeInTheDocument();
    expect(screen.getByText("R-4: Distance 2.5 is between rule ranges 1-2 and 3-5.", { exact: true })).toBeInTheDocument();
    expect(screen.queryByTestId("capability-clarification")).not.toBeInTheDocument();
    expect(screen.queryByTestId("capability-clarification-submit")).not.toBeInTheDocument();
    expect(screen.getByText("Check the data and rules")).toBeInTheDocument();
    expect(screen.getByText("Use guided rules for exact numeric limits", { exact: false })).toBeInTheDocument();
    expect(screen.getByText("Edit only verified data errors", { exact: false })).toBeInTheDocument();
    expect(screen.getByText("leave cells unchanged", { exact: false })).toBeInTheDocument();
    expect(screen.getByText("ask the policy owner", { exact: false })).toBeInTheDocument();
    expect(screen.getByText("Assess again", { exact: false })).toBeInTheDocument();
    expect(screen.getByText("source file remains unchanged", { exact: false })).toBeInTheDocument();
  });

  it("labels an unapproved assessment as a draft and approves the exact execution", async () => {
    await openAndAssess();
    expect(screen.getByText(/Draft assessment — not authorized/i)).toBeInTheDocument();
    expect(screen.getByTestId("capability-assessment-execution")).toHaveTextContent("exec-1");
    expect(screen.getByTestId("capability-assess-approve")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("capability-assess-approve"));
    await waitFor(() =>
      expect(screen.getByText(/Authorized assessment/i)).toBeInTheDocument());
    expect(screen.getByTestId("capability-decisions")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("capability-decisions"));
    await waitFor(() =>
      expect(screen.getByTestId("capability-decisions-result")).toHaveTextContent("R-1: APPROVE"));
  });

  it("keeps the unverified model notice before and after approval", async () => {
    (apiClient.post as jest.Mock).mockImplementationOnce(async () => ({
      data: {
        ...DRAFT,
        route: { served_model: "  model-u  ", served_provider: "  provider-u  " },
        qualification: { status: "model_assessment", qualified: false, revoked: false },
      },
    }));
    await openAndAssess();
    expect(screen.getByText("Model: model-u · Provider: provider-u")).toBeInTheDocument();
    expect(screen.getByText(/This model has not been verified for this assessment/)).toBeInTheDocument();
    expect(screen.getByText(/Check the evidence and any thresholds\. Approval applies only to this result\./)).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("capability-assess-approve"));
    await waitFor(() => expect(screen.getByText(/Authorized assessment/i)).toBeInTheDocument());
    expect(screen.getByText(/This model has not been verified for this assessment/)).toBeInTheDocument();
    expect(screen.getByText(/Check the evidence and any thresholds\. Approval applies only to this result\./)).toBeInTheDocument();
  });

  it("shows the unverified notice for a revoked qualification", async () => {
    (apiClient.post as jest.Mock).mockImplementationOnce(async () => ({
      data: {
        ...DRAFT,
        route: { served_model: "model-r", served_provider: "provider-r" },
        qualification: { status: "model_assessment", qualified: true, revoked: true },
      },
    }));
    await openAndAssess();
    expect(screen.getByText(/This model has not been verified for this assessment/)).toBeInTheDocument();
  });

  it("shows only the served model and provider for a qualified result", async () => {
    (apiClient.post as jest.Mock).mockImplementationOnce(async () => ({
      data: {
        ...DRAFT,
        route: { served_model: "  model-q  ", served_provider: "  provider-q  " },
        qualification: { status: "model_assessment", qualified: true, revoked: false },
      },
    }));
    await openAndAssess();
    expect(screen.getByText("Model: model-q · Provider: provider-q")).toBeInTheDocument();
    expect(screen.queryByText(/not been verified/i)).not.toBeInTheDocument();
  });

  it("reports guided rules without a model warning", async () => {
    (apiClient.post as jest.Mock).mockImplementationOnce(async () => ({
      data: {
        ...DRAFT,
        route: { served_model: "model-rules", served_provider: "provider-rules" },
        qualification: { status: "deterministic_rules", qualified: false, revoked: true },
      },
    }));
    await openAndAssess();
    expect(screen.getByText("Guided rules evaluated these rows.")).toBeInTheDocument();
    expect(screen.queryByText(/model-rules|provider-rules/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/not been verified/i)).not.toBeInTheDocument();
  });

  it("omits missing or malformed served model and provider values", async () => {
    (apiClient.post as jest.Mock).mockImplementationOnce(async () => ({
      data: {
        ...DRAFT,
        route: { served_model: "   ", served_provider: 42 },
        qualification: { status: "model_assessment", qualified: true, revoked: false },
      },
    }));
    await openAndAssess();
    expect(screen.queryByTestId("capability-assessment-note")).not.toBeInTheDocument();
  });

  it("handles legacy payloads without route or qualification", async () => {
    (apiClient.post as jest.Mock).mockImplementationOnce(async () => ({
      data: { ...DRAFT, route: undefined, qualification: undefined },
    }));
    await openAndAssess();
    expect(screen.queryByTestId("capability-assessment-note")).not.toBeInTheDocument();
    expect(screen.queryByText(/undefined|null/i)).not.toBeInTheDocument();
  });

  it("preserves the single-subject legacy payload without a requirement id", async () => {
    (apiClient.post as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).endsWith("/clarify")) {
        return { data: fullClarification() };
      }
      return {
        data: openClarification([{
          subject: "R-2",
          requirement: "Confirm the amount for R-2.",
          answer: null,
        }]),
      };
    });

    await openAndAssess();
    expect(screen.getByTestId("capability-clarification")).toBeInTheDocument();
    const input = screen.getByLabelText("Clarification answer R-2");
    fireEvent.change(input, { target: { value: "95.00" } });
    fireEvent.click(screen.getByTestId("capability-clarification-submit"));

    await waitFor(() =>
      expect(screen.getByText(/Authorized assessment/i)).toBeInTheDocument());
    expect(clarificationCalls()[0][1]).toEqual({
      answers: [{ subject: "R-2", answer: "95.00" }],
    });
  });

  it("keeps independent inputs and ids for multiple requirements on the same subject", async () => {
    const amountRequirement = {
      requirement_id: "req-amount",
      subject: "R-2",
      requirement: "Confirm the amount for R-2.",
      answer: null,
    };
    const dateRequirement = {
      requirement_id: "req-date",
      subject: "R-2",
      requirement: "Confirm the date for R-2.",
      answer: null,
    };
    (apiClient.post as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).endsWith("/clarify")) {
        return { data: fullClarification() };
      }
      return { data: openClarification([amountRequirement, dateRequirement]) };
    });

    await openAndAssess();
    const amountInput = screen.getByLabelText("Clarification answer R-2: Confirm the amount for R-2.");
    const dateInput = screen.getByLabelText("Clarification answer R-2: Confirm the date for R-2.");
    expect(amountInput).not.toBe(dateInput);
    expect(screen.getByTestId("capability-clarification-req-amount")).toBe(amountInput);
    expect(screen.getByTestId("capability-clarification-req-date")).toBe(dateInput);

    fireEvent.change(amountInput, { target: { value: "95.00" } });
    fireEvent.change(dateInput, { target: { value: "2026-01-02" } });
    fireEvent.click(screen.getByTestId("capability-clarification-submit"));

    await waitFor(() =>
      expect(screen.getByText(/Authorized assessment/i)).toBeInTheDocument());
    expect(clarificationCalls()[0][1]).toEqual({
      answers: [
        { requirement_id: "req-amount", subject: "R-2", answer: "95.00" },
        { requirement_id: "req-date", subject: "R-2", answer: "2026-01-02" },
      ],
    });
  });

  it("keeps the execution after partial success and submits only the remaining answered item", async () => {
    const amountRequirement = {
      requirement_id: "req-amount",
      subject: "R-2",
      requirement: "Confirm the amount for R-2.",
      answer: null,
    };
    const dateRequirement = {
      requirement_id: "req-date",
      subject: "R-2",
      requirement: "Confirm the date for R-2.",
      answer: null,
    };
    let clarifyCount = 0;
    (apiClient.post as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).endsWith("/clarify")) {
        clarifyCount += 1;
        if (clarifyCount === 1) {
          return {
            data: {
              success: true,
              canvas_id: "canvas-1",
              state: "open",
              clarification: {
                state: "open",
                open_count: 1,
                execution_id: "exec-1",
                requirements: [{ ...amountRequirement, answer: "95.00" }, dateRequirement],
              },
              ready_to_resume: false,
            },
          };
        }
        return { data: fullClarification() };
      }
      return { data: openClarification([amountRequirement, dateRequirement]) };
    });

    await openAndAssess();
    fireEvent.change(
      screen.getByLabelText("Clarification answer R-2: Confirm the amount for R-2."),
      { target: { value: "95.00" } },
    );
    fireEvent.click(screen.getByTestId("capability-clarification-submit"));

    await waitFor(() =>
      expect(screen.getByTestId("capability-clarification-progress"))
        .toHaveTextContent("Saved progress: 1 answer accepted. 1 clarification question still open."));
    expect(screen.getByTestId("capability-assessment-state")).toBeInTheDocument();
    expect(screen.getByTestId("capability-assess-approve")).toBeInTheDocument();
    expect(screen.queryByLabelText("Clarification answer R-2: Confirm the amount for R-2.")).not.toBeInTheDocument();

    fireEvent.change(
      screen.getByLabelText("Clarification answer R-2: Confirm the date for R-2."),
      { target: { value: "2026-01-02" } },
    );
    fireEvent.click(screen.getByTestId("capability-clarification-submit"));

    await waitFor(() =>
      expect(screen.getByText(/Authorized assessment/i)).toBeInTheDocument());
    const calls = clarificationCalls();
    expect(calls[0][0]).toContain("/assess/exec-1/clarify");
    expect(calls[0][1]).toEqual({
      answers: [{ requirement_id: "req-amount", subject: "R-2", answer: "95.00" }],
    });
    expect(calls[1][0]).toContain("/assess/exec-1/clarify");
    expect(calls[1][1]).toEqual({
      answers: [{ requirement_id: "req-date", subject: "R-2", answer: "2026-01-02" }],
    });
  });

  it("warns about open gaps before approval and keeps one warning afterward", async () => {
    (apiClient.post as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).endsWith("/approve")) return { data: APPROVAL };
      return {
        data: {
          ...openClarification([{
            subject: "R-2",
            requirement: "Confirm the amount for R-2.",
            answer: null,
          }]),
          unresolved_subjects: ["R-2", "R-3"],
        },
      };
    });

    await openAndAssess();
    const warning = screen.getByTestId("capability-assessment-gaps-warning");
    expect(warning).toHaveTextContent("R-2, R-3");
    expect(warning).toHaveTextContent(/does not resolve missing facts/i);
    expect(screen.getByTestId("capability-assess-approve")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("capability-assess-approve"));
    await waitFor(() =>
      expect(screen.getByText(/Authorized assessment/i)).toBeInTheDocument());
    expect(screen.getByTestId("capability-decisions")).toBeInTheDocument();
    expect(screen.getAllByTestId("capability-assessment-gaps-warning")).toHaveLength(1);
    expect(screen.getByTestId("capability-assessment-gaps-warning")).toHaveTextContent("R-2, R-3");
  });

  it("keeps the draft when a 200 approval response is ambiguous", async () => {
    (apiClient.post as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).endsWith("/approve")) return { data: { success: true } };
      return { data: DRAFT };
    });

    await openAndAssess();
    fireEvent.click(screen.getByTestId("capability-assess-approve"));
    await waitFor(() =>
      expect(screen.getByTestId("capability-error")).toHaveTextContent(/not confirmed/i));
    expect(screen.getByText(/Draft assessment — not authorized/i)).toBeInTheDocument();
    expect(screen.queryByTestId("capability-decisions")).not.toBeInTheDocument();
    expect((apiClient.post as jest.Mock).mock.calls
      .filter(([url]) => String(url).endsWith("/approve"))).toHaveLength(1);
  });

  it("keeps the draft when approval is confirmed for a different canvas", async () => {
    (apiClient.post as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).endsWith("/approve")) return { data: { ...APPROVAL, canvas_id: "canvas-2" } };
      return { data: DRAFT };
    });

    await openAndAssess();
    fireEvent.click(screen.getByTestId("capability-assess-approve"));
    await waitFor(() =>
      expect(screen.getByTestId("capability-error")).toHaveTextContent(/not confirmed/i));
    expect(screen.getByText(/Draft assessment — not authorized/i)).toBeInTheDocument();
    expect(screen.queryByTestId("capability-decisions")).not.toBeInTheDocument();
  });

  it("keeps the draft when approval binds a different execution", async () => {
    (apiClient.post as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).endsWith("/approve")) {
        return {
          data: {
            ...APPROVAL,
            authorization: {
              ...APPROVAL.authorization,
              binding: { ...APPROVAL.authorization.binding, execution_id: "exec-other" },
            },
          },
        };
      }
      return { data: DRAFT };
    });

    await openAndAssess();
    fireEvent.click(screen.getByTestId("capability-assess-approve"));
    await waitFor(() =>
      expect(screen.getByTestId("capability-error")).toHaveTextContent(/not confirmed/i));
    expect(screen.getByText(/Draft assessment — not authorized/i)).toBeInTheDocument();
    expect(screen.queryByTestId("capability-decisions")).not.toBeInTheDocument();
  });

  it("keeps the draft when the approved content digest does not match", async () => {
    (apiClient.post as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).endsWith("/approve")) {
        return {
          data: {
            ...APPROVAL,
            authorization: {
              ...APPROVAL.authorization,
              binding: { ...APPROVAL.authorization.binding, assessment_content_sha256: "sha-other" },
            },
          },
        };
      }
      return { data: DRAFT };
    });

    await openAndAssess();
    fireEvent.click(screen.getByTestId("capability-assess-approve"));
    await waitFor(() =>
      expect(screen.getByTestId("capability-error")).toHaveTextContent(/not confirmed/i));
    expect(screen.getByText(/Draft assessment — not authorized/i)).toBeInTheDocument();
    expect(screen.queryByTestId("capability-decisions")).not.toBeInTheDocument();
  });

  it("preserves an explicit approval rejection message", async () => {
    (apiClient.post as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).endsWith("/approve")) {
        return { data: { success: false, error: { message: "Approval denied by owner" } } };
      }
      return { data: DRAFT };
    });

    await openAndAssess();
    fireEvent.click(screen.getByTestId("capability-assess-approve"));
    await waitFor(() =>
      expect(screen.getByTestId("capability-error")).toHaveTextContent("Approval denied by owner"));
    expect(screen.queryByTestId("capability-decisions")).not.toBeInTheDocument();
  });

  it("offers explicit decisions after reopen without requesting them automatically", async () => {
    (apiClient.get as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).includes("/capability/decisions")) {
        return {
          data: decisionsReadback({
            assessments: [
              { subject_id: "R-1", unresolved_requirements: [] },
              { subject_id: "R-2", unresolved_requirements: [{ requirement: "Amount is blank." }] },
            ],
          }),
        };
      }
      return { data: REOPENED_STATE };
    });

    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-reopened-authorization")).toBeInTheDocument());
    expect(screen.getByTestId("capability-reopened-execution")).toHaveTextContent("exec-1");
    expect(screen.getByTestId("capability-decisions")).toBeInTheDocument();
    expect(decisionsCalls()).toHaveLength(0);
    expect(screen.queryByTestId("capability-decisions-result")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("capability-decisions"));
    await waitFor(() =>
      expect(screen.getByTestId("capability-decisions-result")).toHaveTextContent("R-1: APPROVE"));
    expect(screen.getByTestId("capability-decisions-outstanding")).toHaveTextContent("R-2");
    expect(decisionsCalls()).toHaveLength(1);
  });

  it.each([
    { executionId: "exec-1", showsUnverifiedNote: true },
    { executionId: "exec-other", showsUnverifiedNote: false },
  ])(
    "shows the saved unverified note only for $executionId without fetching decisions",
    async ({ executionId, showsUnverifiedNote }) => {
      (apiClient.get as jest.Mock).mockImplementation(async (url: string) => {
        if (String(url).includes("/capability/decisions")) {
          return { data: decisionsReadback({ assessments: [] }) };
        }
        return {
          data: {
            ...REOPENED_STATE,
            assessment_provenance: {
              execution_id: executionId,
              route: { served_model: "saved-model", served_provider: "saved-provider" },
              qualification: { qualified: false, revoked: false, status: "unverified" },
            },
          },
        };
      });

      render(<CanvasCapabilityPanel canvasId="canvas-1" />);
      await waitFor(() => expect(screen.getByTestId("capability-reopened-authorization")).toBeInTheDocument());

      if (showsUnverifiedNote) {
        expect(screen.getByTestId("capability-assessment-note")).toHaveTextContent("Model: saved-model");
        expect(screen.getByTestId("capability-assessment-note")).toHaveTextContent("Provider: saved-provider");
        expect(screen.getByTestId("capability-assessment-note")).toHaveTextContent(
          "This model has not been verified for this assessment. Check the evidence and any thresholds. Approval applies only to this result.",
        );
      } else {
        expect(screen.queryByTestId("capability-assessment-note")).not.toBeInTheDocument();
        expect(screen.queryByText(/has not been verified for this assessment/)).not.toBeInTheDocument();
      }
      expect(decisionsCalls()).toHaveLength(0);
    },
  );

  it("does not restore a draft authorization", async () => {
    (apiClient.get as jest.Mock).mockImplementation(async () => ({
      data: {
        ...REOPENED_STATE,
        authorization: { ...REOPENED_STATE.authorization, state: "draft" },
      },
    }));

    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    expect(screen.queryByTestId("capability-reopened-authorization")).not.toBeInTheDocument();
    expect(screen.queryByTestId("capability-decisions")).not.toBeInTheDocument();
  });

  it("refuses decisions readback that moved to another execution", async () => {
    (apiClient.get as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).includes("/capability/decisions")) {
        return {
          data: decisionsReadback({
            execution_id: "exec-2",
            assessment_content_sha256: "sha-exec-2",
            authorization: {
              state: "authorized",
              binding: { execution_id: "exec-2", assessment_content_sha256: "sha-exec-2" },
            },
          }),
        };
      }
      return { data: REOPENED_STATE };
    });

    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-decisions")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("capability-decisions"));
    await waitFor(() =>
      expect(screen.getByTestId("capability-error")).toHaveTextContent(/not confirmed/i));
    expect(screen.getByTestId("capability-error")).toHaveTextContent(/Reload/i);
    expect(screen.queryByTestId("capability-decisions-result")).not.toBeInTheDocument();
  });

  it("surfaces a refused decisions response with reload guidance", async () => {
    (apiClient.get as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).includes("/capability/decisions")) {
        return { data: { success: false, error: { message: "Approval is no longer current" } } };
      }
      return { data: REOPENED_STATE };
    });

    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-decisions")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("capability-decisions"));
    await waitFor(() =>
      expect(screen.getByTestId("capability-error")).toHaveTextContent("Approval is no longer current"));
    expect(screen.getByTestId("capability-error")).toHaveTextContent(/Reload/i);
    expect(screen.queryByTestId("capability-decisions-result")).not.toBeInTheDocument();
  });
});
